import base64
import zlib
from datetime import date

from pypdf import PdfReader

import stamp
import stamp_draw
import stamp_pdf as sp
from app import create_app
from test_stamp_pdf import make_pdf

CARD = "0123456789ABCDEF"
OTHER = "1111111122222222"
LAN_A = {"REMOTE_ADDR": "192.168.1.20"}
LAN_B = {"REMOTE_ADDR": "192.168.1.30"}


def setup(tmp_path):
    docs = tmp_path / "documents" / "doc1"
    docs.mkdir(parents=True)
    make_pdf(docs / "回覧.pdf")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "stamp_users.csv").write_text(
        f"カード番号,苗字,所属・役職\n{CARD},青木,製造部第一製造課主任\n{OTHER},佐々木,品質保証課\n", encoding="utf-8-sig")
    c = create_app(tmp_path, today_func=lambda: date(2026, 12, 20)).test_client()
    return c, docs / "回覧.pdf"


def sign_in(c, card=CARD, env=LAN_A):
    assert c.post("/api/card", json={"card": card}, environ_base=env).status_code == 200
    return c.get("/api/card/me", environ_base=env).get_json()


def info(c, env=LAN_A):
    return c.get("/api/stamps", query_string={"doc": 0, "file": "回覧.pdf"}, environ_base=env).get_json()


def press(c, env=LAN_A, **kw):
    body = {"doc": 0, "file": "回覧.pdf", "version": info(c, env)["version"], "page": 1, "x": 300.0, "y": 400.0}
    body.update(kw)
    return c.post("/api/stamps", json=body, environ_base=env)


def test_card_reaches_only_the_same_pc_and_gives_name_and_date(tmp_path):
    c, _ = setup(tmp_path)
    c.post("/api/card", json={"card": "01 23 45 67 89 ab cd ef"}, environ_base=LAN_A)
    assert c.get("/api/card/me", environ_base=LAN_B).get_json()["user"] is None
    me = c.get("/api/card/me", environ_base=LAN_A).get_json()
    assert me == {"user": {"name": "青木", "title": "製造部第一製造課主任"}, "unknown": None, "date": "'26.12.20"}
    c.post("/api/card/end", json={}, environ_base=LAN_A)
    assert c.get("/api/card/me", environ_base=LAN_A).get_json()["user"] is None


def test_card_me_with_touch_keeps_the_session(tmp_path, monkeypatch):
    clock = [0.0]
    desk_class = stamp.CardDesk
    monkeypatch.setattr(stamp, "CardDesk", lambda: desk_class(lambda: clock[0]))
    c, _ = setup(tmp_path)
    sign_in(c)
    for t in (50, 100):
        clock[0] = t
        assert c.get("/api/card/me?touch=1", environ_base=LAN_A).get_json()["user"]["name"] == "青木"
    clock[0] = 150
    assert press(c).status_code == 200
    clock[0] = 211
    assert c.get("/api/card/me", environ_base=LAN_A).get_json()["user"] is None

def test_version_alone_is_cheap_and_matches_the_stamp_list(tmp_path):
    c, pdf = setup(tmp_path)
    q = {"doc": 0, "file": "回覧.pdf"}
    v = c.get("/api/stamps/version", query_string=q).get_json()["version"]
    assert v == info(c)["version"]
    pdf.write_bytes(pdf.read_bytes() + b"%")  # 差し替えられた
    assert c.get("/api/stamps/version", query_string=q).get_json()["version"] != v
    assert c.get("/api/stamps/version", query_string={"doc": 0, "file": "ない.pdf"}).status_code == 404

def test_unknown_card_and_bad_number(tmp_path):
    c, _ = setup(tmp_path)
    assert c.post("/api/card", json={"card": "xyz"}, environ_base=LAN_A).status_code == 400
    me = sign_in(c, card="9999999999999999")
    assert me["user"] is None and me["unknown"] == "9999999999999999"
    r = press(c)
    assert r.status_code == 401 and "登録されていない" in r.get_json()["error"]


def test_picture_is_drawn_by_the_server_and_a_sent_picture_is_ignored(tmp_path):
    c, pdf = setup(tmp_path)
    sign_in(c)
    fake = base64.b64encode(zlib.compress(bytes([255]) * (sp.MASK_PX * sp.MASK_PX))).decode()
    assert press(c, mask=fake, name="佐々木", title="社長", date="'20.01.01").status_code == 200
    (a,) = PdfReader(pdf).pages[0]["/Annots"]
    img = a.get_object()["/AP"]["/N"]["/Resources"]["/XObject"]["/Im0"]
    assert img["/SMask"].get_object().get_data() == stamp_draw.draw_mask("青木", "'26.12.20", "製造部第一製造課主任")


def test_stamp_needs_a_card(tmp_path):
    c, pdf = setup(tmp_path)
    before = pdf.read_bytes()
    r = press(c)
    assert r.status_code == 401 and "カードをかざして" in r.get_json()["error"]
    assert pdf.read_bytes() == before


def test_stamp_then_only_the_owner_can_erase(tmp_path):
    c, pdf = setup(tmp_path)
    sign_in(c)
    r = press(c)
    assert r.status_code == 200, r.get_json()
    nm = r.get_json()["nm"]
    (s,) = info(c)["stamps"]
    assert s["nm"] == nm and s["mine"] is True and s["name"] == "青木"
    assert [a.get_object()["/NM"] for a in PdfReader(pdf).pages[0]["/Annots"]] == [nm]
    assert list((tmp_path / "data" / "stamp_backups" / "文書1").iterdir())  # 控え
    sign_in(c, card=OTHER, env=LAN_B)
    assert info(c, LAN_B)["stamps"][0]["mine"] is False
    r = c.post("/api/stamps/delete", json={"doc": 0, "file": "回覧.pdf", "nm": nm}, environ_base=LAN_B)
    assert r.status_code == 403 and "消せません" in r.get_json()["error"]
    r = c.post("/api/stamps/delete", json={"doc": 0, "file": "回覧.pdf", "nm": nm}, environ_base=LAN_A)
    assert r.get_json() == {"ok": True, "removed": True}
    assert info(c)["stamps"] == []
    r = c.post("/api/stamps/delete", json={"doc": 0, "file": "回覧.pdf", "nm": nm}, environ_base=LAN_A)
    assert r.status_code == 403  # 消した印は2回は消せない


def test_server_pc_itself_matches_localhost_and_lan_address(tmp_path):
    c, _ = setup(tmp_path)
    c.post("/api/card", json={"card": CARD})  # 127.0.0.1
    assert c.get("/api/card/me", environ_base={"REMOTE_ADDR": "::1"}).get_json()["user"]["name"] == "青木"


def test_unknown_document_and_bad_input(tmp_path):
    c, pdf = setup(tmp_path)
    sign_in(c)
    for name in ("none.pdf", "../config.json", "sub/x.pdf"):
        assert press(c, file=name).status_code == 404, name
    assert press(c, doc=9).status_code == 404
    assert press(c, page="1").status_code == 400
    assert press(c, x=float("nan")).status_code == 400
    assert press(c, page=3).status_code == 400
    assert info(c)["stamps"] == []


def test_changed_pdf_is_refused(tmp_path):
    c, pdf = setup(tmp_path)
    sign_in(c)
    old = info(c)["version"]
    make_pdf(pdf, sizes=((595.28, 841.89), (595.28, 841.89)))
    r = press(c, version=old)
    assert r.status_code == 409 and "更新" in r.get_json()["error"]


def test_db_records_who_and_when(tmp_path):
    c, _ = setup(tmp_path)
    sign_in(c)
    nm = press(c).get_json()["nm"]
    from board_db import BoardDB

    rec = BoardDB(tmp_path / "data" / "board.db").stamp_records([nm])[nm]
    assert (rec["name"], rec["title"], rec["card"], rec["file"], rec["page"], rec["doc_label"], rec["ip"]) == \
        ("青木", "製造部第一製造課主任", CARD, "回覧.pdf", 1, "文書1", "192.168.1.20")
    assert rec["deleted_at"] is None and rec["stamped_at"]
