import hmac
import http.client
import ipaddress
import json
import logging
import mimetypes
import os
import re
import secrets
import socket
import sys
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote, urlsplit

from flask import Flask, jsonify, request, send_from_directory
from werkzeug.exceptions import HTTPException, InternalServerError, NotFound

import accident as acc
import masters as mst
import telop
import whiteboard as wb
from stamp_api import register_stamp_routes
from board_db import EQUIPMENT_FIELDS, HOLIDAY_FIELDS, SCHEDULE_FIELDS, BoardDB
from config import DEFAULTS, clean_admin_settings, is_link_page, load_config, save_admin_settings

APP_VERSION = "0.12.0"  # 画面と /api/health に出す。版数の出どころはここだけ
APP_ID = "digital-bulletin-board"  # /api/health に出す。起動.bat が、隣のポートの別アプリと見分けるのに使う
PORT_FILE = "server_port.txt"  # 実際に使っているポート番号。起動.bat が読む
ADMIN_KEY_FILE = "admin_key.txt"
PORT_TRIES = 10  # 設定のポート番号から +9 まで順に空きを探す
# 表の欄のうち、選択肢に無い言葉を手入力できるもの（時刻と日付は選ぶだけ）
FREE_TEXT_FIELDS = ("company", "person", "leader", "user", "work", "construction", "equipment")
FREE_TEXT_MAX = 30
NOTICE_MAX = 500  # 連絡事項1行の文字数（board.js の NOTICE_MAX と同じ）
REFUSED_LOG_MAX = 20  # 断った宛先の名前を記録する数（同じ名前は1回だけ。ログが埋まらないように）
LOOPBACK = ("127.0.0.1", "::1")
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")  # 管理者キーが要らないのは、接続元が自分自身で、かつ宛先もこの名前のとき

mimetypes.add_type("text/javascript", ".mjs")
mimetypes.add_type("text/javascript", ".js")

LOGGER_NAME = "digital_bulletin_board"
log = logging.getLogger(LOGGER_NAME)
_log_handlers = []  # このアプリが付けたハンドラー（作り直すときに外して閉じる）


def close_logging():
    while _log_handlers:
        h = _log_handlers.pop()
        log.removeHandler(h)
        h.close()  # 開いたままだと、Windows ではログのフォルダを消せなくなる


def setup_logging(log_dir):
    """logs/app.log に書く（1MB × 5世代）。何度呼んでも付くのは1つだけ。ログのフォルダを使えないときは画面（コンソール）だけに出す。"""
    close_logging()
    log.setLevel(logging.INFO)
    log.propagate = False  # waitress が root にもハンドラーを付けるので、流すと警告が画面に二重に出る
    problem = None
    try:
        Path(log_dir).mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(Path(log_dir) / "app.log", maxBytes=1024 * 1024, backupCount=5, encoding="utf-8")
    except OSError as e:
        problem = e
        handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
    log.addHandler(handler)
    _log_handlers.append(handler)
    if problem:
        log.warning("ログフォルダを使えないため、ログは画面（コンソール）だけに出します: %s（%s）", log_dir, problem)


def _read_admin_key(path):
    """キーを返す。ファイルが無い・空なら None。読めない（文字コードなど）ときは OSError / ValueError。"""
    try:
        return path.read_text(encoding="utf-8-sig").strip() or None
    except FileNotFoundError:
        return None


def load_admin_key(path):
    """管理者キーを返す。ファイルが無い・空・読めないときは作り直して保存する（保存できなければ今回の起動だけ有効）。キーはログに書かない。
    保存は一時ファイルに書いてから置く（途中の中身を誰も読まない）。無かったときに作る場合、同時に別の起動が先に作っていたら、そちらを使う。"""
    path = Path(path)
    missing = not path.exists()
    try:
        key = _read_admin_key(path)
        if key:
            return key
    except (OSError, ValueError) as e:
        log.warning("%s を読めないため、管理者キーを作り直します（%s）", ADMIN_KEY_FILE, type(e).__name__)
    key = secrets.token_urlsafe(16)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(key + "\n")
        if not missing:
            os.replace(tmp, path)
        else:
            try:
                os.link(tmp, path)  # 先に誰かが作っていれば FileExistsError（上書きしない）
            except FileExistsError:
                other = _read_admin_key(path)
                if other:
                    return other
                os.replace(tmp, path)
            except OSError:  # ハードリンクを作れない場所。確かめてから置く
                other = _read_admin_key(path) if path.exists() else None
                if other:
                    return other
                os.replace(tmp, path)
    except (OSError, ValueError) as e:
        log.warning("%s に管理者キーを書けませんでした。今回の起動の間だけ有効なキーを使います（%s）", ADMIN_KEY_FILE, type(e).__name__)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    return key


def bind_port(port, host):
    """そのポートが空いていれば、bind 済みの待ち受け用ソケットを返す（開いたまま。使う側が閉じる）。使用中なら None。
    まず 127.0.0.1 につないでみて、つながれば使用中。Windows では、使用中のポートにも bind が通ってしまうことがあるため。
    （使われていないポートへの接続は Windows だと拒否の返事まで約2秒かかるので、0.3秒で見切る）
    bind は他の起動と共有しない設定（SO_EXCLUSIVEADDRUSE）で行うので、続けて2つ起動しても同じポートを取り合わない。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.3)
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            return None
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows
            s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, port))
    except OSError:
        s.close()
        return None
    return s


def find_available_socket(preferred, host, tries=PORT_TRIES):
    """preferred から順に tries 個まで調べ、最初に空いていたポートを (ポート番号, bind 済みソケット) で返す。全部使用中なら (None, None)。"""
    for port in range(preferred, preferred + tries):
        sock = bind_port(port, host)
        if sock is not None:
            return port, sock
    return None, None


def _is_our_health(port, timeout):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # 環境のプロキシ設定を通さない
    try:
        with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=timeout) as r:
            body = json.loads(r.read(4096).decode("utf-8"))
    except (OSError, ValueError, http.client.HTTPException):
        return False
    return isinstance(body, dict) and body.get("app") == APP_ID


def find_running_instance(preferred, tries=PORT_TRIES, timeout=0.5):
    """すでにこのアプリが preferred から tries 個のポートのどれかで動いていれば、そのポート番号を返す（無ければ None）。
    /api/health が app: digital-bulletin-board と答えたものだけを、このアプリと見なす。"""
    ports = list(range(preferred, preferred + tries))
    with ThreadPoolExecutor(max_workers=len(ports)) as pool:  # 返事のないポートで待ち時間が積み重ならないよう、いっせいに調べる
        found = list(pool.map(lambda p: _is_our_health(p, timeout), ports))
    return next((p for p, ok in zip(ports, found) if ok), None)


def write_port_file(path, port):
    """使うポート番号だけを書く。書けなくても起動は続ける（起動.bat は既定の番号を使う）。"""
    try:
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(f"{port}\n")
        return True
    except OSError as e:
        log.warning("%s を書けませんでした（起動.bat は既定のポートを使います）: %s", PORT_FILE, e)
        return False


def _changed_groups(old, clean):
    """保存で変わる設定の項目名だけを返す（お知らせなどの自由な文字は含めない。フォルダの場所は含める）。"""
    out = []
    new_buttons = clean["documents"]["buttons"]
    if new_buttons != [{"label": b["label"], "folder": b["folder"]} for b in old["documents"]["buttons"]]:
        out.append("文書ボタン（フォルダ: " + ", ".join(b["folder"] for b in new_buttons) + "）")
    if clean["telop"]["speed"] != old["telop"]["speed"]:
        out.append(f"テロップ速度（{clean['telop']['speed']}）")
    if "folder" in clean["telop"] and clean["telop"]["folder"] != old["telop"]["folder"]:
        out.append(f"テロップフォルダ（{clean['telop']['folder']}）")
    if "company_name" in clean and clean["company_name"] != old["company_name"]:
        out.append("会社名")
    for key, label in (("manager_title", "役職"), ("manager_name", "氏名"), ("manager_phone", "電話番号")):
        if key in clean and clean[key] != old[key]:
            out.append(label)
    for key, label in (("start", "スリープ開始"), ("end", "スリープ終了"), ("wake_idle_seconds", "スリープに戻る秒数")):
        if key in clean.get("standby", {}) and clean["standby"][key] != old["standby"][key]:
            out.append(f"{label}（{clean['standby'][key]}）")
    for key, label in (("accident_seconds", "災害事例の表示秒数"), ("edit_lock_seconds", "編集の自動終了")):
        if key in clean and clean[key] != old[key]:
            out.append(f"{label}（{clean[key]}）")
    idle = clean["documents"].get("idle_return_seconds")
    if idle is not None and idle != old["documents"]["idle_return_seconds"]:
        out.append(f"文書の操作なし戻り（{idle}）")
    if "custom_holidays_file" in clean and clean["custom_holidays_file"] != old["custom_holidays_file"]:
        out.append(f"会社の休日ファイル（{clean['custom_holidays_file']}）")
    for key, label in (("whiteboard_save_folder", "ホワイトボードの保存フォルダ"), ("whiteboard_pdf_folder", "ホワイトボードの背景用PDFフォルダ"), ("whiteboard_idle_seconds", "ホワイトボードの操作なし戻り"),
                       ("accident_folder", "災害事例のフォルダ"), ("companies_folder", "所属・会社名のフォルダ"), ("constructions_folder", "工事件名のフォルダ"),
                       ("stamp_users_file", "押印者のCSV"), ("stamp_backup_folder", "押印前の控えのフォルダ")):
        if key in clean and clean[key] != old[key]:
            out.append(f"{label}（{clean[key]}）")
    links = clean.get("links", {})
    if "items" in links and links["items"] != old["links"]["items"]:
        out.append(f"リンクボタン（{len(links['items'])}件）")  # 名前・アドレスはログに書かない
    if "max_stay_seconds" in links and links["max_stay_seconds"] != old["links"]["max_stay_seconds"]:
        out.append(f"リンクの最大滞在（{links['max_stay_seconds']}）")
    return out


def _resolve(base, p):
    p = Path(p)
    return p if p.is_absolute() else base / p


# リンクボタンで開く HTML のフォルダから配るファイルの種類（表示に使うものだけ。プログラム・データ・Git の記録などは配らない）。
# 種類は Windows の設定に頼らず、ここで決める（.js が text/plain と見なされると、nosniff で読み込まれなくなるため）
LINK_PAGE_TYPES = {
    ".html": "text/html", ".htm": "text/html", ".css": "text/css", ".js": "text/javascript", ".mjs": "text/javascript",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".svg": "image/svg+xml",
    ".webp": "image/webp", ".bmp": "image/bmp", ".ico": "image/x-icon",
    ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf", ".otf": "font/otf",
}
# 配る HTML を掲示板から切り離す（allow-same-origin なし = 掲示板とは別のページ扱い。中の動きは使えるが、掲示板の入力・設定には触れない）
LINK_PAGE_SANDBOX = "sandbox allow-scripts allow-forms allow-popups allow-modals"
LINK_PAGE_MISSING = ('<!DOCTYPE html><html lang="ja"><head><meta charset="utf-8"><title>ページが見つかりません</title></head>'
                     '<body style="font-family:Meiryo,sans-serif;padding:2em"><p>ページが見つかりません。'
                     'リンクボタンに書いた HTML ファイルの場所と、そのフォルダをサーバーPCから開けるかを確かめてください。</p></body></html>')


def _link_page_parts(base, url):
    """リンクボタンのアドレスが HTML ファイルの場所なら（フォルダ, ファイル名）。http(s) のアドレスなら None。"""
    if not is_link_page(url):
        return None
    p = _resolve(base, url)
    return p.parent, p.name


def _own_host_names():
    """このPCの正式な名前（PC名.local と、社内の名前の仕組みで付いた「.」入りの名前）。"""
    name = socket.gethostname()
    names = {f"{name}.local".lower()}
    try:
        names.add(socket.gethostbyname_ex(name)[0].lower())
    except OSError:
        pass
    return names


def _is_ip_address(host):
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _file_version(folder, name):
    try:
        st = (Path(folder) / name).stat()
    except OSError:
        return "0"
    return f"{st.st_mtime_ns}-{st.st_size}"


def _dir_signature(path):
    try:
        return str(Path(path).stat().st_mtime_ns)
    except OSError:
        return "-"


def create_app(base_dir=None, today_func=date.today, port=None, cfg=None, log_ready=False):
    """port は実際に使うポート（ログ用）。省略すると config.json の server.port を書く。
    cfg: 読み込み済みの設定（起動時に1回だけ読むため、main() が渡す）。log_ready: ログの用意が済んでいるとき True。"""
    base = Path(base_dir) if base_dir else Path(__file__).resolve().parent
    config_path = base / "config.json"
    if not log_ready:
        setup_logging(base / "logs")
    admin_key = load_admin_key(base / ADMIN_KEY_FILE)
    data_dir = base / "data"
    data_dir.mkdir(exist_ok=True)
    db = BoardDB(data_dir / "board.db")

    def holidays_source():
        r = live["rt"]
        return r.holidays_file, r.holidays_label

    def folders_source():
        # 所属・会社名、工事件名のフォルダ（読むだけ）。警告はだれの画面にも出るので、設定で変えた場所は書かない
        r = live["rt"]
        names = {k: DEFAULTS[k + "_folder"] if r.cfg[k + "_folder"] == DEFAULTS[k + "_folder"] else f"{what}（設定した場所）"
                 for k, what in (("companies", "所属・会社名"), ("constructions", "工事件名"))}
        return {"companies": (r.companies_dir, names["companies"]), "constructions": (r.constructions_dir, names["constructions"])}

    masters = mst.Masters(data_dir, holidays_source, folders_source)

    def build_runtime(gen, loaded=None):
        """config.json を読み直し（loaded があればそれを使い）、フォルダの場所などをひとまとめにして返す（フォルダはまだ作らない）。"""
        cfg = loaded or load_config(config_path)
        doc_buttons = cfg["documents"]["buttons"]
        return SimpleNamespace(
            cfg=cfg, gen=gen, problems=[], warnings=list(cfg["_warnings"]),
            accident_dir=_resolve(base, cfg["accident_folder"]),
            doc_buttons=doc_buttons, doc_dirs=[_resolve(base, b["folder"]) for b in doc_buttons],
            telop_dir=_resolve(base, cfg["telop"]["folder"]),
            wb_save_dir=_resolve(base, cfg["whiteboard_save_folder"]),
            wb_pdf_dir=_resolve(base, cfg["whiteboard_pdf_folder"]),
            companies_dir=_resolve(base, cfg["companies_folder"]),
            constructions_dir=_resolve(base, cfg["constructions_folder"]),
            # 会社の休日ファイル（読むだけ）。既定の場所のときは、無くても警告しない
            holidays_file=_resolve(base, cfg["custom_holidays_file"]),
            holidays_label=None if cfg["custom_holidays_file"] == DEFAULTS["custom_holidays_file"] else "設定した場所",
            stamp_users_file=_resolve(base, cfg["stamp_users_file"]),
            stamp_backup_dir=_resolve(base, cfg["stamp_backup_folder"]),
            link_pages=[_link_page_parts(base, i["url"]) for i in cfg["links"]["items"]],
        )

    def ensure_folders(r):
        # 時間のかかることがある（ネットワークの場所など）ので、保存の排他（save_lock）の外で呼ぶ。
        # 作れない場所（存在しないドライブなど）でも動きは続ける。中身は空として扱われる
        targets = [(r.accident_dir, "災害事例")]
        targets += [(d, f"文書「{b['label']}」") for b, d in zip(r.doc_buttons, r.doc_dirs)]
        targets.append((r.telop_dir, "お知らせ"))
        targets.append((r.wb_pdf_dir, "ホワイトボードの背景PDF"))
        for folder, what in targets:
            try:
                folder.mkdir(parents=True, exist_ok=True)
            except (OSError, ValueError) as e:
                r.problems.append((what, folder, e))
                # 警告はだれの画面にも出るので、場所は記録にだけ残す
                r.warnings.append(f"{what}のフォルダを使えません（場所はサーバーPCの設定で確かめてください）")
                log.warning("%sのフォルダを使えません: %s（%s）", what, folder, e)

    # 実行中の設定。保存のたびに丸ごと差し替える（1回の要求の途中で新旧が混ざらないよう、各要求の最初に rt() で取り出す）
    live = {"rt": build_runtime(0, cfg)}
    server_cfg = live["rt"].cfg["server"]
    log.info("デジタル掲示板を起動します（バージョン %s, ホスト %s, ポート %s）", APP_VERSION, server_cfg["host"], port or server_cfg["port"])
    ensure_folders(live["rt"])
    # 起動時の警告は、ここで1回だけ記録する（画面が数秒ごとに読む処理では記録しない）
    master_warnings = masters.load_all()["warnings"]
    for w in live["rt"].warnings + master_warnings:
        log.warning("起動時の警告: %s", w)
    if master_warnings:
        r = live["rt"]
        log.warning("登録リストの場所: %s / %s / %s", r.companies_dir, r.constructions_dir, r.holidays_file)
    save_lock = threading.Lock()

    def rt():
        return live["rt"]

    app = Flask(__name__, static_folder=str(Path(__file__).resolve().parent / "static"), static_url_path="")
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0
    app.config["MAX_CONTENT_LENGTH"] = 120 * 1024 * 1024  # ホワイトボードの画像など。これより大きい本文は 413 で断る
    app.json.ensure_ascii = False
    app.config["ADMIN_KEY"] = admin_key  # 起動時に黒い窓へ出すためだけ。どの API にも載せない

    @app.after_request
    def json_charset(resp):
        if resp.mimetype == "application/json":
            resp.headers["Content-Type"] = "application/json; charset=utf-8"
        return resp

    def bad(message, code=400):
        return jsonify({"error": message}), code

    @app.errorhandler(OverflowError)
    def too_large_id(_e):
        return bad("行が見つかりません", 404)

    api_messages = {
        400: "リクエストが正しくありません",
        404: "見つかりません",
        405: "この操作はできません",
        413: "送った内容が大きすぎます",
        500: "サーバーでエラーが起きました",
    }

    @app.errorhandler(HTTPException)
    def http_error(e):
        # /api/ のエラーだけ JSON にする（画面のファイルなどは従来どおり）
        if request.path.startswith("/api/"):
            return bad(api_messages.get(e.code, e.name), e.code)
        return e

    @app.errorhandler(Exception)
    def unhandled_error(e):
        log.error("予期しないエラー: %s %s", request.method, request.path, exc_info=e)
        return http_error(InternalServerError())

    allowed_hosts = _own_host_names() | set(server_cfg["allowed_hosts"])
    refused_hosts = set()

    @app.before_request
    def check_host():
        """知らない名前で来た要求を断る（外のサイトが、自分の名前の行き先を掲示板に切り替えて中身を読むのを防ぐ）。
        IPアドレスと「.」の無い名前（PC名・localhost）は、外のサイトの名前にはならないので通す。"""
        raw = request.headers.get("Host", "")
        try:
            host = urlsplit("//" + raw).hostname or ""
        except ValueError:
            host = ""
        if host and ("." not in host or host in allowed_hosts) or _is_ip_address(host):
            return None
        if raw not in refused_hosts and len(refused_hosts) < REFUSED_LOG_MAX:
            refused_hosts.add(raw)
            log.warning("知らない名前で開こうとした要求を断りました: %r（接続元 %s）", raw[:200], request.remote_addr)
        message = "この名前では開けません。IPアドレスかPC名で開いてください（この名前を使うときは config.json の server.allowed_hosts に書きます）"
        if request.path.startswith("/api/"):
            return bad(message, 403)
        return app.response_class(message, status=403, mimetype="text/plain")

    @app.before_request
    def check_origin():
        """ほかのサイトのページから送られた書き込みを断る。ブラウザは、書き込みのときに元のページ（Origin）を必ず付ける。
        カード読み取りプログラムなど、ブラウザ以外からの要求には付かない。"""
        origin = request.headers.get("Origin")
        if request.method in ("GET", "HEAD", "OPTIONS") or origin is None:
            return None
        if origin.lower().partition("://")[2] == request.headers.get("Host", "").lower():
            return None
        return bad("ほかのページからの操作は受け付けません", 403)

    def is_local_request():
        """接続元が自分自身で、宛先（Host）も localhost / 127.0.0.1 / ::1 のときだけ True（別の名前で来たものは、中継されたものかもしれない）。"""
        if request.remote_addr not in LOOPBACK:
            return False
        try:
            host = urlsplit("//" + request.headers.get("Host", "")).hostname
        except ValueError:
            return False
        return host in LOOPBACK_HOSTS

    def wrong_key(what):
        """送られた管理者キーが無い・違うときに断る返事。正しければ None。"""
        sent = request.headers.get("X-Admin-Key", "")
        if not sent:
            log.warning("%sを拒否しました: 管理者キーがありません（接続元 %s）", what, request.remote_addr)
            return bad("管理者キーが必要です（サーバーPCの黒い窓、または admin_key.txt に書かれています）", 403)
        if not hmac.compare_digest(sent.encode("utf-8"), admin_key.encode("utf-8")):
            log.warning("%sを拒否しました: 管理者キーが違います（接続元 %s）", what, request.remote_addr)
            return bad("管理者キーが違います", 403)
        return None

    def json_body():
        body = request.get_json(silent=True)
        return body if isinstance(body, dict) else None

    def prepare():
        today = today_func()
        d = today.isoformat()
        db.ensure_day(d)
        # 今週の休日の行を、最初から1日1行ずつ用意しておく（作るのは1回だけ。消した行は戻らない）
        db.seed_holidays([w["date"] for w in mst.week_holidays(today, masters.load_all()["custom_holidays"])])
        return d

    def clean_fields(body, allowed):
        fields = {}
        for key in allowed:
            if key in body:
                if not isinstance(body[key], str):
                    return None
                fields[key] = body[key].strip()
        return fields

    def validate(m, fields, company):
        # 時刻は登録リストから選ぶ。ほかの欄は、選択肢に無い言葉も手入力として保存する（30文字まで・1行）
        for key, value in fields.items():
            if value == "":
                continue
            if key in FREE_TEXT_FIELDS:
                if len(value) > FREE_TEXT_MAX or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
                    return f"{FREE_TEXT_MAX}文字までの1行で入力してください"
                continue
            if key == "workers":
                # 作業者数：半角数字で 0〜999。先頭の 0 は取って保存する
                if not (value.isascii() and value.isdigit() and int(value) <= 999):
                    return "作業者数は 0〜999 の数字で入力してください"
                fields[key] = str(int(value))
                continue
            if key in ("start_time", "end_time"):
                ok = value in m["times"]
            else:
                ok = False
            if not ok:
                return f"登録リストにありません: {value}"
        return None

    def apply_work_rule(m, fields, row):
        """作業内容の選択肢は、その行の工事件名に対応表の登録があるときは、そこに絞る（本日の作業予定・休日出勤予定で共通）。
        手入力の作業内容は受け付ける。工事件名を変える要求で、保存済みの作業内容が新しい工事件名の選択肢に無いときは、同じ更新で空にする。"""
        allowed = m["construction_works"].get(fields.get("construction", row["construction"]))
        if not allowed:
            return None
        # 作業内容を送ってきたときは、選択肢に無くても手入力として受け付ける
        if "work" not in fields and fields.get("construction", row["construction"]) != row["construction"] and row["work"] not in allowed:
            fields["work"] = ""
        return None

    def week_holidays(m):
        return mst.week_holidays(today_func(), m["custom_holidays"])

    def is_week_holiday(value, m):
        # 今週の休日一覧にある「YYYY-MM-DD」と完全一致するものだけを受け付ける
        return isinstance(value, str) and value in {w["date"] for w in week_holidays(m)}

    # ---- 画面 ----
    @app.get("/")
    def index():
        return send_from_directory(app.static_folder, "board.html")

    def current_rev():
        r = rt()
        return ":".join(
            [
                str(db.get_rev()),
                masters.signature(),
                _dir_signature(r.accident_dir),
                telop.signature(r.telop_dir),
                f"{r.gen}-{_dir_signature(config_path)}",
            ]
        )

    @app.get("/api/rev")
    def api_rev():
        # version: 開いたままの画面が、サーバーを新しい版に替えたことに気付いて開き直すため
        return jsonify({"rev": current_rev(), "today": today_func().isoformat(), "version": APP_VERSION})

    @app.get("/api/health")
    def api_health():
        return jsonify({"status": "ok", "version": APP_VERSION, "app": APP_ID})

    @app.get("/api/telop")
    def api_telop():
        return jsonify({"items": telop.read_items(rt().telop_dir)})

    # ---- 全端末共通の設定（文書ボタン・お知らせ・スリープと時間・会社の休日ファイル・リンクボタン） ----
    @app.get("/api/admin-settings")
    def api_get_admin_settings():
        cfg = rt().cfg
        common = {
            "company_name": cfg["company_name"],
            "manager_title": cfg["manager_title"],
            "manager_name": cfg["manager_name"],
            "manager_phone": cfg["manager_phone"],
            "standby": dict(cfg["standby"]),
            "accident_seconds": cfg["accident_seconds"],
            "edit_lock_seconds": cfg["edit_lock_seconds"],
            "whiteboard_idle_seconds": cfg["whiteboard_idle_seconds"],
        }
        if not is_local_request():
            if not request.headers.get("X-Admin-Key"):
                # キーが無い別のPCには、フォルダやファイルの場所を返さない。
                # documents を返さないのは、前の版の画面が場所を空として読み込み、そのまま保存するのを防ぐため（その画面は読み込みの誤りで止まる）
                return jsonify(
                    {
                        **common,
                        "locked": True,
                        "document_labels": [b["label"] for b in cfg["documents"]["buttons"]],
                        "document_idle_return_seconds": cfg["documents"]["idle_return_seconds"],
                        "telop": {"speed": cfg["telop"]["speed"]},
                        "links": {"labels": [i["label"] for i in cfg["links"]["items"]], "max_stay_seconds": cfg["links"]["max_stay_seconds"]},
                    }
                )
            refused = wrong_key("設定の場所の表示")
            if refused:
                return refused
        return jsonify(
            {
                **common,
                "documents": {
                    "buttons": [{"label": b["label"], "folder": b["folder"]} for b in cfg["documents"]["buttons"]],
                    "idle_return_seconds": cfg["documents"]["idle_return_seconds"],
                },
                "telop": {"speed": cfg["telop"]["speed"], "folder": cfg["telop"]["folder"]},
                "custom_holidays_file": cfg["custom_holidays_file"],
                "whiteboard_save_folder": cfg["whiteboard_save_folder"],
                "whiteboard_pdf_folder": cfg["whiteboard_pdf_folder"],
                "accident_folder": cfg["accident_folder"],
                "companies_folder": cfg["companies_folder"],
                "constructions_folder": cfg["constructions_folder"],
                "stamp_users_file": cfg["stamp_users_file"],
                "stamp_backup_folder": cfg["stamp_backup_folder"],
                "links": {"items": [dict(i) for i in cfg["links"]["items"]], "max_stay_seconds": cfg["links"]["max_stay_seconds"]},
            }
        )

    @app.post("/api/admin-settings")
    def api_post_admin_settings():
        # 別のPCから変えるときだけ管理者キーが要る。本文を見る前に確かめる（キーが違うとき、中身については何も答えない）
        if not is_local_request():
            refused = wrong_key("設定の保存")
            if refused:
                return refused
        try:
            clean = clean_admin_settings(json_body())
        except ValueError as e:
            log.warning("設定の保存を拒否しました: %s", e)
            return bad(str(e))
        with save_lock:
            changed = _changed_groups(rt().cfg, clean)
            try:
                save_admin_settings(config_path, clean)
            except ValueError as e:  # config.json に書き間違いがある（利用者の設定を消さないよう保存しない）
                log.warning("設定の保存を拒否しました: %s", e)
                return bad(str(e))
            except OSError as e:
                log.error("設定を保存できませんでした: %s", e)
                return bad(f"設定ファイルを読めない、または保存できませんでした（{e.strerror or e}）", 500)
            live["rt"] = new = build_runtime(rt().gen + 1)
        log.info("設定を保存しました（変更: %s）", "、".join(changed) or "変更なし")
        ensure_folders(new)
        warnings = [f"{what}のフォルダを作れませんでした: {folder}" for what, folder, _e in new.problems]
        for w in warnings:
            log.warning("%s", w)
        return jsonify({"ok": True, "warnings": warnings} if warnings else {"ok": True})

    @app.get("/api/board")
    def api_board():
        cur = rt()
        cfg = cur.cfg
        d = prepare()
        # その日の準備（行を用意すると版が進む）のあと、中身を読む前に版を取る（読んでいる間に変わったら、次の確認で取り直す）
        rev = current_rev()
        today = today_func()
        m = masters.load_all()
        monday, sunday = mst.week_range(today, m["custom_holidays"])

        def add_contact(r, company):
            leader = next(
                (l for l in m["leaders"] if l["company"] == company and l["leader_name"] == r["leader"]),
                None,
            )
            r["ext"] = leader["ext"] if leader else ""
            r["outside"] = leader["outside"] if leader else ""
            return r

        schedule = [add_contact(r, r["company"]) for r in db.list_schedule(d)]

        holiday_rows = []
        for r in db.list_holiday_rows(monday.isoformat(), sunday.isoformat()):
            day = date.fromisoformat(r["date"])
            info = mst.holiday_info(day, m["custom_holidays"])
            r["label"] = mst.date_label(day)
            r["kind"] = info["kind"]
            holiday_rows.append(add_contact(r, r["person"]))

        checked = [g for g in db.get_checked_genres(d) if g in m["genres"]]
        names = acc.playlist(cur.accident_dir, m["genres"], set(checked))
        return jsonify(
            {
                "rev": rev,
                "today": d,
                "date_label": mst.day_title(today),
                "company_name": cfg["company_name"],
                "manager_title": cfg["manager_title"],
                "manager_name": cfg["manager_name"],
                "manager_phone": cfg["manager_phone"],
                "settings": {
                    "accident_seconds": cfg["accident_seconds"],
                    "edit_lock_seconds": cfg["edit_lock_seconds"],
                    "documents_idle_seconds": cfg["documents"]["idle_return_seconds"],
                    "whiteboard_idle_seconds": cfg["whiteboard_idle_seconds"],
                    "default_theme": cfg["default_theme"],
                    "default_edit_button": cfg["default_edit_button"],
                    "standby": cfg["standby"],
                    "telop": {"speed": cfg["telop"]["speed"]},
                },
                "notices": db.list_notices(d),
                "equipment": db.list_equipment(d),
                "schedule": schedule,
                "holiday_rows": holiday_rows,
                "week_holidays": week_holidays(m),
                "checked_genres": checked,
                # url に版（更新日時と大きさ）を付ける。同じ版のあいだ、画面とブラウザは一度読んだ PDF を使い回す
                "accident": [{"name": n, "url": "/api/accident/file/" + quote(n) + "?v=" + _file_version(cur.accident_dir, n)} for n in names],
                "masters": {k: m[k] for k in ("companies", "leaders", "works", "constructions", "genres", "times", "construction_works", "equipment")},
                "doc_buttons": [{"index": i, "label": b["label"]} for i, b in enumerate(cur.doc_buttons)],
                "links": {"items": board_links(cur), "max_stay_seconds": cfg["links"]["max_stay_seconds"]},
                "warnings": cur.warnings + m["warnings"],
            }
        )

    # ---- 連絡事項 ----
    @app.post("/api/notices")
    def api_add_notice():
        return jsonify({"id": db.add_notice(prepare())})

    @app.patch("/api/notices/<int:row_id>")
    def api_patch_notice(row_id):
        d = prepare()
        row = next((n for n in db.list_notices(d) if n["id"] == row_id), None)
        if row is None:
            return bad("行が見つかりません", 404)
        body = json_body()
        if body is None:
            return bad("JSONオブジェクトが必要です")
        fields = {}
        if "text" in body:
            if not isinstance(body["text"], str):
                return bad("text は文字列です")
            fields["text"] = body["text"].strip()
            if len(fields["text"]) > NOTICE_MAX and fields["text"] != row["text"]:  # 前の版で入れた長い文章は、色だけ変えられる
                return bad(f"連絡事項は{NOTICE_MAX}文字までで入力してください")
        if "red" in body:
            fields["red"] = 1 if body["red"] else 0
        if not fields:
            return bad("更新する項目がありません")
        if not db.update_notice(row_id, fields):
            return bad("行が見つかりません", 404)
        return jsonify({"ok": True})

    @app.delete("/api/notices/<int:row_id>")
    def api_delete_notice(row_id):
        prepare()
        try:
            found = db.delete_notice(row_id)
        except ValueError as e:
            return bad(str(e))
        if not found:
            return bad("行が見つかりません", 404)
        return jsonify({"ok": True})

    # ---- 機器使用予定（その日の行だけ。前の日の行は ensure_day で消える） ----
    @app.post("/api/equipment")
    def api_add_equipment():
        return jsonify({"id": db.add_equipment_row(prepare())})

    @app.patch("/api/equipment/<int:row_id>")
    def api_patch_equipment(row_id):
        d = prepare()
        row = db.get_equipment_row(row_id)
        if row is None or row["date"] != d:
            return bad("行が見つかりません", 404)
        body = json_body()
        if body is None:
            return bad("JSONオブジェクトが必要です")
        fields = clean_fields(body, EQUIPMENT_FIELDS)
        if fields is None:
            return bad("値が文字列ではありません")
        if not fields:
            return bad("更新する項目がありません")
        if "company" in fields and fields["company"] != row["company"] and "user" not in fields:
            fields["user"] = ""
        error = validate(masters.load_all(), fields, fields.get("company", row["company"]))
        if error:
            return bad(error)
        db.update_equipment_row(row_id, fields)
        return jsonify({"ok": True})

    @app.delete("/api/equipment/<int:row_id>")
    def api_delete_equipment(row_id):
        d = prepare()
        row = db.get_equipment_row(row_id)
        if row is None or row["date"] != d or not db.delete_equipment_row(row_id):
            return bad("行が見つかりません", 404)
        return jsonify({"ok": True})

    # ---- 本日の作業予定 ----
    @app.post("/api/schedule")
    def api_add_schedule():
        return jsonify({"id": db.add_schedule_row(prepare())})

    @app.patch("/api/schedule/<int:row_id>")
    def api_patch_schedule(row_id):
        d = prepare()
        row = db.get_schedule_row(row_id)
        if row is None or row["date"] != d:
            return bad("行が見つかりません", 404)
        body = json_body()
        if body is None:
            return bad("JSONオブジェクトが必要です")
        fields = clean_fields(body, SCHEDULE_FIELDS)
        if fields is None:
            return bad("値が文字列ではありません")
        if not fields:
            return bad("更新する項目がありません")
        if "company" in fields and fields["company"] != row["company"] and "leader" not in fields:
            fields["leader"] = ""
        company = fields.get("company", row["company"])
        m = masters.load_all()
        error = validate(m, fields, company) or apply_work_rule(m, fields, row)
        if error:
            return bad(error)
        db.update_schedule_row(row_id, fields)
        return jsonify({"ok": True})

    @app.delete("/api/schedule/<int:row_id>")
    def api_delete_schedule(row_id):
        d = prepare()
        row = db.get_schedule_row(row_id)
        if row is None or row["date"] != d or not db.delete_schedule_row(row_id):
            return bad("行が見つかりません", 404)
        return jsonify({"ok": True})

    @app.post("/api/schedule/<int:row_id>/move")
    def api_move_schedule(row_id):
        d = prepare()
        row = db.get_schedule_row(row_id)
        if row is None or row["date"] != d:
            return bad("行が見つかりません", 404)
        direction = (json_body() or {}).get("direction")
        if direction not in ("up", "down"):
            return bad("direction は up / down")
        db.move_schedule_row(row_id, direction)
        return jsonify({"ok": True})

    # ---- 休日出勤予定 ----
    def shown_holiday_row(row_id):
        """画面に出している範囲（今週）の行だけを返す。過去の週の行は直させない。"""
        row = db.get_holiday_row(row_id)
        start, end = mst.week_range(today_func(), masters.load_all()["custom_holidays"])
        return row if row and start.isoformat() <= row["date"] <= end.isoformat() else None

    @app.post("/api/holiday-rows")
    def api_add_holiday():
        prepare()
        date_str = (json_body() or {}).get("date")
        if not is_week_holiday(date_str, masters.load_all()):
            return bad("今週の休日ではありません")
        return jsonify({"id": db.add_holiday_row(date_str)})

    @app.patch("/api/holiday-rows/<int:row_id>")
    def api_patch_holiday(row_id):
        prepare()
        row = shown_holiday_row(row_id)
        if row is None:
            return bad("行が見つかりません", 404)
        body = json_body()
        if body is None:
            return bad("JSONオブジェクトが必要です")
        fields = clean_fields(body, HOLIDAY_FIELDS)
        if fields is None:
            return bad("値が文字列ではありません")
        if not fields:
            return bad("更新する項目がありません")
        m = masters.load_all()
        if "person" in fields and fields["person"] != row["person"] and "leader" not in fields:
            fields["leader"] = ""
        if "date" in fields:
            if not is_week_holiday(fields["date"], m):
                return bad("今週の休日ではありません")
            fields_to_check = {k: v for k, v in fields.items() if k != "date"}
        else:
            fields_to_check = fields
        error = validate(m, fields_to_check, fields.get("person", row["person"])) or apply_work_rule(m, fields, row)
        if error:
            return bad(error)
        db.update_holiday_row(row_id, fields)
        return jsonify({"ok": True})

    @app.delete("/api/holiday-rows/<int:row_id>")
    def api_delete_holiday(row_id):
        prepare()
        if shown_holiday_row(row_id) is None or not db.delete_holiday_row(row_id):
            return bad("行が見つかりません", 404)
        return jsonify({"ok": True})

    # ---- 作業ジャンル ----
    @app.post("/api/genres/toggle")
    def api_toggle_genre():
        d = prepare()
        body = json_body() or {}
        name = body.get("name")
        if not isinstance(name, str) or name not in masters.load_all()["genres"]:
            return bad("登録されていないジャンルです")
        db.set_genre(d, name, bool(body.get("checked")))
        return jsonify({"ok": True})

    # ---- リンクボタンの HTML ----
    def board_links(cur):
        """画面に渡すリンク。HTML ファイルの場所は、このサーバーが配るアドレス（/links/番号/ファイル名）にして page を付ける。"""
        out = []
        for i, (item, page) in enumerate(zip(cur.cfg["links"]["items"], cur.link_pages)):
            if page is None:
                out.append(dict(item))
            else:
                out.append({"label": item["label"], "url": f"/links/{i}/" + quote(page[1]), "page": True})
        return out

    def link_page_response(resp, kind=None):
        if kind:
            resp.headers["Content-Type"] = kind  # charset を付けない（Excel で保存した Shift-JIS の HTML は、中の meta の文字コードで読む）
        resp.headers["Content-Security-Policy"] = LINK_PAGE_SANDBOX
        resp.headers["X-Content-Type-Options"] = "nosniff"
        return resp

    def link_page_missing():
        return link_page_response(app.response_class(LINK_PAGE_MISSING, status=404, mimetype="text/html"))

    # HTML のフォルダ（とその下のフォルダ）から、表示に使う種類のファイルだけを配る。
    # 「.」で始まるフォルダ・ファイル（.git など）、「:」「\」を含む名前、フォルダの外は配らない
    @app.get("/links/<int:idx>/<path:name>")
    def link_page_file(idx, name):
        pages = rt().link_pages
        page = pages[idx] if 0 <= idx < len(pages) else None
        parts = name.split("/")
        kind = LINK_PAGE_TYPES.get(Path(name).suffix.lower())
        if page is None or kind is None or any(not p or p.startswith(".") or ":" in p or "\\" in p for p in parts):
            return link_page_missing()
        try:
            resp = send_from_directory(page[0], name)
        except (NotFound, OSError, ValueError):
            return link_page_missing()
        return link_page_response(resp, kind)

    # ---- ファイル配信 ----
    def send_listed_pdf(folder, name):
        # 実際のファイル一覧にある名前だけを返す（../ や サブフォルダ指定は一覧に無いので404）
        if name not in acc.list_pdfs(folder):
            return bad("ファイルがありません", 404)
        return send_from_directory(folder, name)

    @app.get("/api/accident/file/<path:name>")
    def api_accident_file(name):
        resp = send_listed_pdf(rt().accident_dir, name)
        if request.args.get("v") and resp.status_code == 200:
            # 版つきの url は、中身が変わると url も変わるので、ブラウザに1日覚えさせてよい
            resp.cache_control.no_cache = None  # send_from_directory が付ける「毎回確かめる」を外す
            resp.cache_control.max_age = 86400
        return resp

    # 画面で「この資料は表示できません」が出たとき、その理由を記録に残す（LAN のパソコンで起きたものも、ここに集まる）
    @app.post("/api/accident/fail-report")
    def api_accident_fail_report():
        body = json_body()
        if not body or not isinstance(body.get("name"), str):
            return bad("リクエストが正しくありません")

        def one_line(v, n):
            return re.sub(r"[\x00-\x1f\x7f]+", " ", str(v))[:n]

        def mb(b):
            return f"{b / 1048576:.1f}MB" if b >= 1048576 else f"{b / 1024:.0f}KB"

        def num(v):
            return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 else None

        name = one_line(body["name"], 200)
        try:
            size = mb((Path(rt().accident_dir) / name).stat().st_size) if name in acc.list_pdfs(rt().accident_dir) else "ファイルが見つかりません"
        except OSError:
            size = "ファイルが見つかりません"
        # 画面が読んだ版と、いまのファイルの版が違えば、表示中に PDF が置き換えられている
        if size != "ファイルが見つかりません" and isinstance(body.get("version"), str):
            size += "、表示中に置き換えあり" if body["version"] != _file_version(rt().accident_dir, name) else ""
        elapsed, loaded = num(body.get("elapsed_ms")), num(body.get("loaded"))
        log.warning(
            "災害事例を表示できませんでした: %s（段階 %s、大きさ %s、受け取れた量 %s、かかった時間 %s、理由 %s、接続元 %s）",
            name,
            "ページの表示" if body.get("stage") == "page" else "読み込み",
            size,
            mb(loaded) if loaded is not None else "不明",
            f"{elapsed / 1000:.1f}秒" if elapsed is not None else "不明",
            one_line(body.get("reason", ""), 300),
            request.remote_addr,
        )
        return jsonify({"ok": True})

    def doc_dir(idx):
        dirs = rt().doc_dirs
        return dirs[idx] if 0 <= idx < len(dirs) else None

    @app.get("/api/documents/<int:idx>/files")
    def api_doc_files(idx):
        folder = doc_dir(idx)
        if folder is None:
            return bad("文書ボタンがありません", 404)
        return jsonify(acc.list_pdfs(folder))

    @app.get("/api/documents/<int:idx>/pdf/<path:name>")
    def api_doc_pdf(idx, name):
        folder = doc_dir(idx)
        if folder is None:
            return bad("文書ボタンがありません", 404)
        return send_listed_pdf(folder, name)

    # ---- ホワイトボード ----
    wb_lock = threading.Lock()

    @app.get("/api/whiteboard/pdfs")
    def api_wb_pdfs():
        return jsonify(acc.list_pdfs(rt().wb_pdf_dir))

    @app.get("/api/whiteboard/pdf/<path:name>")
    def api_wb_pdf(name):
        return send_listed_pdf(rt().wb_pdf_dir, name)

    @app.get("/api/whiteboard/images")
    def api_wb_images():
        return jsonify(wb.list_images(rt().wb_pdf_dir))

    @app.get("/api/whiteboard/image/<path:name>")
    def api_wb_image(name):
        if name not in wb.list_images(rt().wb_pdf_dir):
            return bad("ファイルがありません", 404)
        return send_from_directory(rt().wb_pdf_dir, name)

    @app.get("/api/whiteboard/saved")
    def api_wb_saved():
        return jsonify(wb.list_saved(rt().wb_save_dir))

    @app.get("/api/whiteboard/saved/<path:name>")
    def api_wb_saved_file(name):
        if name not in wb.list_saved(rt().wb_save_dir):
            return bad("ファイルがありません", 404)
        return send_from_directory(rt().wb_save_dir, name)

    @app.get("/api/whiteboard/schedule-days")
    def api_wb_schedule_days():
        try:
            start = mst.parse_date(request.args.get("start", ""))
            end = mst.parse_date(request.args.get("end", ""))
        except ValueError:
            return bad("期間の日付が正しくありません")
        count = (end - start).days + 1
        if count < 1:
            return bad("終了日は開始日より後にしてください")
        if count > wb.MAX_SCHEDULE_DAYS:
            return bad(f"期間が長すぎます（{wb.MAX_SCHEDULE_DAYS}日まで）")
        custom = masters.load_all()["custom_holidays"]
        days = (start + timedelta(days=i) for i in range(count))
        return jsonify([{"date": d.isoformat(), "kind": mst.holiday_info(d, custom)["kind"]} for d in days])

    @app.post("/api/whiteboard/save")
    def api_wb_save():
        body = json_body()
        if body is None:
            return bad("保存の内容が正しくありません")
        auto = body.get("auto", False)
        if not isinstance(auto, bool):
            return bad("保存の内容が正しくありません")
        folder = rt().wb_save_dir
        try:
            images = body.get("images", [body.get("image")])
            if not isinstance(images, list):
                return bad("保存の内容が正しくありません")
            jpegs = [wb.decode_image(t) for t in images]
            with wb_lock:
                name = wb.save_pdf(folder, jpegs, auto)
        except wb.ImageError as e:
            return bad(str(e))
        except OSError as e:
            log.error("ホワイトボードを保存できませんでした: %s（%s）", folder, e)
            return bad(f"保存先に書き込めませんでした（{e.strerror or e}）", 500)
        log.info("ホワイトボードを保存しました: %s", name)
        return jsonify({"ok": True, "name": name})

    def doc_target(idx):
        r = rt()
        return (r.doc_dirs[idx], r.doc_buttons[idx]["label"]) if 0 <= idx < len(r.doc_dirs) else None

    register_stamp_routes(app, rt=rt, db=db, bad=bad, json_body=json_body, today_func=today_func, doc_target=doc_target)
    return app


def _lan_address():
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return "サーバーのIPアドレス"


def _port_file_number(path):
    try:
        return int(Path(path).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def main(base=None, serve_func=None):
    """起動の流れ。終了コードを返す（0: 正常 / すでに起動済み、1: 空きポートなし）。serve_func は試験用に差し替えられる。"""
    base = Path(base) if base else Path(__file__).resolve().parent
    setup_logging(base / "logs")
    cfg = load_config(base / "config.json")
    host, preferred = cfg["server"]["host"], cfg["server"]["port"]
    port_file = base / PORT_FILE
    running = find_running_instance(preferred)
    if running is not None:  # 2つ目のサーバーは起動しない。起動.bat は、動いているほうを開く
        print(f"すでに起動しています: http://localhost:{running}")
        log.info("すでに起動しています: http://localhost:%s（2つ目は起動しません）", running)
        if _port_file_number(port_file) != running:
            write_port_file(port_file, running)
        return 0
    port, sock = find_available_socket(preferred, host)
    if port is None:
        msg = f"ポート {preferred}～{preferred + PORT_TRIES - 1} がすべて使用中のため起動できません"
        print(f"エラー: {msg}")
        print("  ほかのアプリを終了するか、config.json の server の port を変えてから、もう一度起動してください")
        log.error(msg)
        return 1
    try:
        if port != preferred:
            msg = f"ポート {preferred} は使用中のため、ポート {port} で起動します"
            print(f"注意: {msg}")
            log.warning(msg)
        write_port_file(port_file, port)  # 起動.bat が開く先を知るため。待ち受けを始める前に書く
        app = create_app(base, port=port, cfg=cfg, log_ready=True)
        print("デジタル掲示板を起動します")
        print(f"  このPCで開く: http://localhost:{port}")
        if host not in ("127.0.0.1", "localhost"):
            print(f"  他のPCで開く: http://{_lan_address()}:{port}")
        print(f"  管理者キー: {app.config['ADMIN_KEY']}（他のPCから全端末共通の設定を変えるときに使います）")
        print("  終了するときは Ctrl + C を押してください")
        if serve_func is None:
            from waitress import serve as serve_func
        try:
            serve_func(app, sockets=[sock], threads=8)  # bind 済みのソケットを渡す（ポートを取ってから起動までの間に横取りされない）
        except Exception:
            log.exception("サーバーが異常終了しました")
            raise
        log.info("デジタル掲示板を終了しました")
        return 0
    finally:
        sock.close()


if __name__ == "__main__":
    sys.exit(main())
