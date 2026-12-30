"""デジタル掲示板の動作確認（verify スキルの自動部分）

プログラムと画面だけを一時フォルダに写し、架空のデータで、空いているポートで起動して、主な操作を通す。
本番のフォルダ・設定・記録には触れない（前後で変わっていないことも確かめる）。

使い方（アプリのフォルダで）:
    .venv\\Scripts\\python.exe .claude\\skills\\verify\\smoke.py
終了コード: 全部通れば 0、1つでも失敗すれば 1
"""
import base64
import json
import re
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import date, timedelta
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[3]
MARK = "確認用" + uuid.uuid4().hex[:8]  # 本番の記録に紛れ込んでいないかを探すための目印
CARD = "0123456789ABCDEF"
SKIP = {".git", ".venv", ".claude", ".browser", "logs", "__pycache__", ".pytest_cache", "server_port.txt"}
FAILS = []


def check(name, ok, detail=""):
    print(("OK   " if ok else "NG   ") + name + (f"  ({detail})" if detail and not ok else ""))
    if not ok:
        FAILS.append(name)


def production_dir():
    # worktree の中で動かしたときは、本体のフォルダが本番
    parts = ROOT.parts
    if ".claude" in parts and "worktrees" in parts:
        return Path(*parts[:parts.index(".claude")])
    return ROOT


def snapshot(base):
    """本番のファイルの一覧（大きさと更新時刻）。board.db は動いている掲示板が書き換えるので、目印の有無で別に確かめる。"""
    out = {}
    for top in base.iterdir():
        if top.name in SKIP:
            continue
        for p in [top] if top.is_file() else top.rglob("*"):
            if p.is_file() and "__pycache__" not in p.parts and not p.name.startswith("board.db"):
                st = p.stat()
                out[str(p.relative_to(base))] = (st.st_size, st.st_mtime_ns)
    return out


def mark_in_production(base):
    return any(MARK.encode("utf-8") in p.read_bytes() for p in (base / "data").glob("board.db*"))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def fake_jpeg():
    """PDF に包む試験用の、最小の JPEG 見出し（tests/test_whiteboard.py と同じ形）。"""
    parts = b"".join(bytes([i + 1, 0x11, 0]) for i in range(3))
    return b"\xff\xd8\xff\xc0" + struct.pack(">HBHHB", 17, 8, 1080, 1920, 3) + parts + b"\xff\xd9"


def make_app(app_dir, port):
    """プログラムと画面だけを写し、データと設定は架空のものを作る。"""
    app_dir.mkdir()
    for p in ROOT.glob("*.py"):
        shutil.copy2(p, app_dir / p.name)
    shutil.copytree(ROOT / "static", app_dir / "static")

    def put(rel, text):
        (app_dir / rel).parent.mkdir(parents=True, exist_ok=True)
        (app_dir / rel).write_text(text, encoding="utf-8-sig", newline="")

    put("data/genres.csv", "name\n高所作業\n")
    put("data/companies/架空建設.csv", "責任者,内線,外線\n架空一郎,0000,\n")
    put("data/constructions/架空工事.csv", "作業内容\n点検\n")
    put("data/stamp_users.csv", f"カード番号,苗字,所属・役職\n{CARD},架空,試験係\n")
    put("site/index.html", "<!DOCTYPE html><meta charset=utf-8><h1>リンク先</h1>")
    from pypdf import PdfWriter
    w = PdfWriter()
    w.add_blank_page(595, 842)
    (app_dir / "documents").mkdir()
    w.write(app_dir / "documents" / "試験.pdf")
    (app_dir / "config.json").write_text(json.dumps({
        "server": {"host": "127.0.0.1", "port": port},
        "documents": {"buttons": [{"label": "文書", "folder": "documents"}]},
        "links": {"items": [{"label": "試験リンク", "url": "site/index.html"}]},
        "whiteboard_save_folder": "himitsu/wb",
    }, ensure_ascii=False), encoding="utf-8")


class Client:
    def __init__(self, port):
        self.port = port
        self.lan = {"Host": f"192.168.50.1:{port}"}  # ほかのPCから、IPアドレスで開いたときの宛先

    def __call__(self, path, method="GET", body=None, headers=None, raw=None):
        """(状態, 本文) を返す。JSON なら中身を読み取って返す。"""
        data = raw if raw is not None else None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{urllib.parse.quote(path, safe='/?=&%')}", method=method, data=data,
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                status, content, kind = r.status, r.read(), r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            status, content, kind = e.code, e.read(), e.headers.get("Content-Type", "")
        return status, json.loads(content) if "application/json" in kind else content


def wait_ready(call, proc):
    for _ in range(60):
        if proc.poll() is not None:
            return None
        try:
            st, b = call("/api/health")
            if st == 200:
                return b
        except OSError:
            pass
        time.sleep(0.5)
    return None


def check_screens(call, app_dir):
    st, page = call("/")
    check("掲示板の画面が開く", st == 200 and b"<html" in page, f"status={st}")
    bad = [p.relative_to(app_dir / "static").as_posix() for p in (app_dir / "static").rglob("*")
           if p.is_file() and p.suffix in (".js", ".mjs", ".css") and call("/" + p.relative_to(app_dir / "static").as_posix())[0] != 200]
    check("画面のプログラムがすべて読める", not bad, ", ".join(bad))


def check_rows(call, app_dir):
    row = call("/api/schedule", "POST")[1]["id"]
    st, _ = call(f"/api/schedule/{row}", "PATCH", {"company": "架空建設", "leader": "架空一郎", "work": MARK})
    shown = next((r for r in call("/api/board")[1]["schedule"] if r["id"] == row), {})
    check("作業予定を足して保存できる", st == 200 and shown.get("work") == MARK and shown.get("company") == "架空建設", f"status={st} {shown}")
    st1, _ = call(f"/api/schedule/{row}", "PATCH", raw=b"{broken")
    st2, _ = call(f"/api/schedule/{row}", "PATCH", {"work": 5})
    same = next((r for r in call("/api/board")[1]["schedule"] if r["id"] == row), {})
    check("壊れた入力は断り（400）、行は元のまま", (st1, st2) == (400, 400) and same == shown, f"{st1} {st2}")

    note = call("/api/notices", "POST")[1]["id"]
    st1, _ = call(f"/api/notices/{note}", "PATCH", {"text": "あ" * 500})
    st2, _ = call(f"/api/notices/{note}", "PATCH", {"text": "い" * 501})
    texts = [n["text"] for n in call("/api/board")[1]["notices"] if n["id"] == note]
    check("連絡事項は500文字まで（501文字は400で、元のまま）", (st1, st2) == (200, 400) and texts == ["あ" * 500], f"{st1} {st2}")

    yesterday = (date.today() - timedelta(days=1)).isoformat()
    db = sqlite3.connect(app_dir / "data" / "board.db", timeout=10)
    with db:
        past = db.execute("INSERT INTO schedule_rows(date, position, company) VALUES (?, 1, '元のまま')", (yesterday,)).lastrowid
    st1, _ = call(f"/api/schedule/{past}", "PATCH", {"company": "架空建設"})
    st2, _ = call(f"/api/schedule/{past}", "DELETE")
    left = db.execute("SELECT company FROM schedule_rows WHERE id = ?", (past,)).fetchall()
    db.close()
    check("過去の日の作業予定は、直すことも消すこともできない（404）", (st1, st2) == (404, 404) and left == [("元のまま",)], f"{st1} {st2} {left}")


def check_guards(call):
    before = len(call("/api/board")[1]["schedule"])
    st, _ = call("/api/schedule", "POST", headers={**call.lan, "Origin": "http://example.invalid"})
    check("別のサイトからの書き込みは断る（403）", st == 403 and len(call("/api/board")[1]["schedule"]) == before, f"status={st}")
    st, _ = call("/api/board", headers={"Host": "example.invalid"})
    check("知らない名前で来た要求は断る（403）", st == 403, f"status={st}")
    codes = [call("/api/board", headers={"Host": h})[0] for h in (call.lan["Host"], "BOARD-PC:5100")]
    st, _ = call("/api/schedule", "POST", headers={**call.lan, "Origin": "http://" + call.lan["Host"]})
    check("IPアドレスやPC名で開いた画面からは、読み書きできる", codes == [200, 200] and st == 200, f"{codes} {st}")


def check_settings(call, app_dir):
    conf = app_dir / "config.json"
    st, s = call("/api/admin-settings", headers=call.lan)
    check("ほかのPCには、キーを入れるまでフォルダの場所を返さない",
          st == 200 and s.get("locked") is True and "himitsu" not in json.dumps(s) and "documents" not in s, f"status={st}")
    before = conf.read_bytes()
    st, full = call("/api/admin-settings")
    check("サーバーPCからは設定がすべて見える", st == 200 and full.get("whiteboard_save_folder") == "himitsu/wb", f"status={st}")
    full["accident_seconds"] = 21
    codes = [call("/api/admin-settings", "POST", full, h)[0] for h in (call.lan, {**call.lan, "X-Admin-Key": "wrong"})]
    check("ほかのPCからは、正しいキーが無いと設定を変えられない（403）", codes == [403, 403] and conf.read_bytes() == before, str(codes))
    key = {**call.lan, "X-Admin-Key": (app_dir / "admin_key.txt").read_text(encoding="utf-8").strip()}
    st, _ = call("/api/admin-settings", "POST", full, key)
    saved = json.loads(conf.read_text(encoding="utf-8"))
    check("正しいキーなら設定を保存でき、ほかの設定は残る",
          st == 200 and saved["accident_seconds"] == 21 and saved["whiteboard_save_folder"] == "himitsu/wb"
          and saved["documents"]["buttons"] == [{"label": "文書", "folder": "documents"}], f"status={st}")


def check_whiteboard(call, app_dir):
    st, r = call("/api/whiteboard/save", "POST", {"image": base64.b64encode(fake_jpeg()).decode()})
    files = list((app_dir / "himitsu" / "wb").glob("*.pdf"))
    check("ホワイトボードをPDFで保存できる", st == 200 and [f.name for f in files] == [r["name"]] and files[0].read_bytes()[:5] == b"%PDF-", f"status={st}")
    st, _ = call("/api/whiteboard/save", "POST", {"image": base64.b64encode(b"hello").decode()})
    check("画像でないものは保存しない（400）", st == 400 and len(list((app_dir / "himitsu" / "wb").iterdir())) == 1, f"status={st}")


def check_documents(call, app_dir):
    from pypdf import PdfReader
    pdf = app_dir / "documents" / "試験.pdf"
    original = pdf.read_bytes()
    check("文書の一覧と中身を読める", call("/api/documents/0/files")[1] == ["試験.pdf"] and call("/api/documents/0/pdf/試験.pdf")[1] == original)
    codes = [call("/api/documents/0/pdf/" + n)[0] for n in ("../config.json", "..%5Cconfig.json")]
    check("文書のフォルダの外は読めない（404）", codes == [404, 404], str(codes))
    st, b = call("/links/0/index.html")
    check("リンクボタンのページが開く", st == 200 and "リンク先".encode() in b, f"status={st}")

    def info():
        return call("/api/stamps?doc=0&file=試験.pdf")[1]

    body = {"doc": 0, "file": "試験.pdf", "version": info()["version"], "page": 1, "x": 300.0, "y": 400.0}
    st, _ = call("/api/stamps", "POST", body)
    check("カードなしでは日付印を押せない（401）", st == 401 and pdf.read_bytes() == original, f"status={st}")
    call("/api/card", "POST", {"card": CARD})
    call("/api/card/me")  # 画面と同じ順番（問い合わせたときに、押せる状態になる）
    st, r = call("/api/stamps", "POST", {**body, "name": "別人", "mask": "AAAA"})
    annots = [a.get_object() for a in PdfReader(pdf).pages[0].get("/Annots", [])]
    owner = [s["name"] for s in info()["stamps"]]
    ink = bool(annots) and any(annots[0]["/AP"]["/N"]["/Resources"]["/XObject"]["/Im0"]["/SMask"].get_object().get_data())
    check("カードの持ち主の日付印を押せる（画面から送った名前や絵は使わない）", st == 200 and len(annots) == 1 and owner == ["架空"] and ink, f"status={st} {r}")
    st, _ = call("/api/stamps/delete", "POST", {"doc": 0, "file": "試験.pdf", "nm": r.get("nm", "")})
    check("押した本人が日付印を消せる", st == 200 and info()["stamps"] == [] and not PdfReader(pdf).pages[0].get("/Annots"), f"status={st}")


def main():
    prod = production_dir()
    before = snapshot(prod)
    work = Path(tempfile.mkdtemp(prefix="dbb_verify_"))
    app_dir = work / "app"
    port = free_port()
    make_app(app_dir, port)
    # この確認を動かした Python でアプリも動かす（部品の版を確かめたいときに食い違わないように）
    proc = subprocess.Popen([sys.executable, "app.py"], cwd=app_dir, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port_file = app_dir / "server_port.txt"
        for _ in range(40):  # 決めたポートがほかに取られたときは、アプリが別の番号を選んで書く
            if port_file.exists() and port_file.read_text(encoding="utf-8").strip() or proc.poll() is not None:
                break
            time.sleep(0.25)
        call = Client(int(port_file.read_text(encoding="utf-8")) if port_file.exists() else port)
        health = wait_ready(call, proc)
        version = re.search(r'^APP_VERSION = "([^"]+)"', (app_dir / "app.py").read_text(encoding="utf-8"), re.M)[1]
        check("起動して、版が app.py と一致する", bool(health) and health["version"] == version, str(health))
        if health:
            for name, step in (("画面", lambda: check_screens(call, app_dir)), ("予定・連絡", lambda: check_rows(call, app_dir)),
                               ("受け付けない要求", lambda: check_guards(call)), ("設定", lambda: check_settings(call, app_dir)),
                               ("ホワイトボード", lambda: check_whiteboard(call, app_dir)), ("文書・日付印", lambda: check_documents(call, app_dir))):
                try:
                    step()
                except Exception as e:  # 1つが途中で止まっても、残りの確認を続ける
                    check(f"{name}の確認を最後まで進められる", False, f"{type(e).__name__}: {e}")
            log = (app_dir / "logs" / "app.log").read_text(encoding="utf-8")
            check("動きの記録に、想定外のエラーが無い", "Traceback" not in log)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        after = snapshot(prod)
        changed = [k for k in before.keys() | after.keys() if before.get(k) != after.get(k)]
        check("本番のファイルが変わっていない", not changed, ", ".join(changed[:5]))
        check("本番の記録に、確認用のデータが入っていない", not mark_in_production(prod))
        print(f"（一時フォルダ: {work}）")

    print("結果:", "すべて合格" if not FAILS else f"{len(FAILS)}件 不合格")


if __name__ == "__main__":
    main()
    sys.exit(1 if FAILS else 0)
