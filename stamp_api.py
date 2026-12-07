"""日付印の API（カードの受け取り・押す・消す）。app.create_app から register_stamp_routes() で登録する。"""
import base64
import binascii
import logging
import math
from datetime import datetime

from flask import jsonify, request

import accident as acc
import stamp
import stamp_pdf as sp

log = logging.getLogger("digital_bulletin_board")
MAX_MASK_B64 = 2 * 1024 * 1024
_UNSAFE = str.maketrans({c: "_" for c in '\\/:*?"<>|'})


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def register_stamp_routes(app, *, rt, db, bad, json_body, today_func, doc_target):
    """doc_target(番号) は (フォルダ, ボタン名) か None を返す。"""
    users = stamp.Users(lambda: rt().stamp_users_file)
    desk = stamp.CardDesk()
    own = stamp.own_addresses()

    def me():
        return stamp.client_key(request.remote_addr, own)

    def person(card):
        u = users.get(card) if card else None
        return {"name": u["name"], "title": u["title"]} if u else None

    def target(src):
        try:
            idx = int(src.get("doc"))
        except (TypeError, ValueError):
            return None
        t = doc_target(idx)
        name = src.get("file")
        if t is None or not isinstance(name, str) or name not in acc.list_pdfs(t[0]):
            return None
        folder, label = t
        return folder / name, label, name

    def signed_in():
        card = desk.active(me())
        if not card:
            return None, None, bad("カードをかざしてください", 401)
        u = person(card)
        if not u:
            return None, None, bad("登録されていないカードです", 401)
        return card, u, None

    def backup_dir(label):
        return rt().stamp_backup_dir / (label.translate(_UNSAFE).strip() or "文書")

    @app.post("/api/card")
    def api_card():
        card = stamp.normalize_card((json_body() or {}).get("card"))
        if not card:
            return bad("カード番号の形が正しくありません")
        desk.tap(me(), card)
        return jsonify({"ok": True})

    @app.get("/api/card/me")
    def api_card_me():
        card = desk.take(me(), touch=request.args.get("touch") == "1")
        u = person(card)
        return jsonify({"user": u, "unknown": card if card and not u else None, "date": stamp.date_text(today_func())})

    @app.post("/api/card/end")
    def api_card_end():
        desk.end(me())
        return jsonify({"ok": True})

    @app.get("/api/card/peek")
    def api_card_peek():
        card = desk.peek(me())
        u = person(card)
        return jsonify({"ip": request.remote_addr, "card": card, "user": u, "warnings": list(users.warnings)})

    @app.get("/api/stamps")
    def api_stamps():
        t = target(request.args)
        if t is None:
            return bad("文書が見つかりません", 404)
        path = t[0]
        try:
            found = sp.list_stamps(path)
            version = sp.file_version(path)
        except sp.StampError as e:
            return bad(str(e), e.code)
        except OSError:
            return bad("文書が見つかりません", 404)
        card = desk.active(me(), touch=False)
        recs = db.stamp_records(s["nm"] for s in found)
        for s in found:
            r = recs.get(s["nm"])
            s["name"] = r["name"] if r else ""
            s["mine"] = bool(r and card and r["card"] == card and not r["deleted_at"])
        return jsonify({"version": version, "stamps": found})

    # 画面が PDF を読み込む直前に聞く版（中を読まないので軽い）。押すときにこの版を送り、差し替えに気づく
    @app.get("/api/stamps/version")
    def api_stamps_version():
        t = target(request.args)
        if t is None:
            return bad("文書が見つかりません", 404)
        try:
            return jsonify({"version": sp.file_version(t[0])})
        except OSError:
            return bad("文書が見つかりません", 404)

    @app.post("/api/stamps")
    def api_stamp_add():
        card, u, err = signed_in()
        if err:
            return err
        body = json_body() or {}
        t = target(body)
        if t is None:
            return bad("文書が見つかりません", 404)
        path, label, name = t
        page, x, y, version, mask = (body.get(k) for k in ("page", "x", "y", "version", "mask"))
        if not (isinstance(page, int) and not isinstance(page, bool)) or not (_number(x) and _number(y)) or not isinstance(version, str):
            return bad("押す場所が正しくありません")
        if not isinstance(mask, str) or len(mask) > MAX_MASK_B64:
            return bad("印の絵が正しくありません")
        try:
            raw = base64.b64decode(mask, validate=True)
        except (binascii.Error, ValueError):
            return bad("印の絵が正しくありません")
        try:
            nm = sp.add_stamp(path, version=version, page=page, x=float(x), y=float(y), mask_raw=sp.decode_mask(raw),
                              name=u["name"], title=u["title"], date_str=stamp.date_text(today_func()), backup_dir=backup_dir(label))
        except sp.StampError as e:
            log.warning("日付印を押せませんでした: %s / %s %sページ（%s）: %s", label, name, page, u["name"], e, exc_info=e.__cause__)
            return bad(str(e), e.code)
        db.add_stamp_record(nm=nm, doc_label=label, file=name, page=page, card=card, name=u["name"], title=u["title"],
                            stamped_at=datetime.now().isoformat(timespec="seconds"), ip=request.remote_addr or "")
        log.info("日付印を押しました: %s / %s %sページ（%s）", label, name, page, u["name"])
        return jsonify({"ok": True, "nm": nm})

    @app.post("/api/stamps/delete")
    def api_stamp_delete():
        card, u, err = signed_in()
        if err:
            return err
        body = json_body() or {}
        t = target(body)
        nm = body.get("nm")
        if t is None or not isinstance(nm, str) or not nm.startswith(sp.NM_PREFIX):
            return bad("消す印が見つかりません", 404)
        path, label, name = t
        rec = db.stamp_records([nm]).get(nm)
        if not rec or rec["deleted_at"] or rec["card"] != card:
            return bad("この印は消せません（自分が押した印だけ消せます）", 403)
        try:
            removed = sp.remove_stamp(path, nm, backup_dir=backup_dir(label))
        except sp.StampError as e:
            log.warning("日付印を消せませんでした: %s / %s（%s）: %s", label, name, u["name"], e, exc_info=e.__cause__)
            return bad(str(e), e.code)
        db.mark_stamp_deleted(nm, datetime.now().isoformat(timespec="seconds"))
        log.info("日付印を消しました: %s / %s（%s）%s", label, name, u["name"], "" if removed else "（PDF にはもうありませんでした）")
        return jsonify({"ok": True, "removed": removed})
