"""別サイトからの操作・知らない宛先の名前・長すぎる連絡事項・過去の日の行を断る。"""
import json
import socket
from datetime import date

import pytest

from app import NOTICE_MAX, create_app
from board_db import BoardDB

TODAY = date(2026, 12, 30)  # 水曜日
LAN = {"REMOTE_ADDR": "192.168.50.9"}
LAN_HOST = "192.168.50.1:5100"


@pytest.fixture
def c(tmp_path):
    return create_app(tmp_path, today_func=lambda: TODAY).test_client()


def db_of(tmp_path):
    return BoardDB(tmp_path / "data" / "board.db")


# ---- 別サイトからの操作 ----
@pytest.mark.parametrize("url", ["/api/schedule", "/api/equipment", "/api/notices", "/api/card/end"])
@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://192.168.50.1:8080", "http://localhost:5100"])
def test_write_from_another_site_is_refused(c, url, origin):
    before = len(c.get("/api/board").get_json()["schedule"])
    r = c.post(url, headers={"Host": LAN_HOST, "Origin": origin}, environ_overrides=LAN)
    assert r.status_code == 403
    assert "error" in r.get_json()
    assert len(c.get("/api/board").get_json()["schedule"]) == before


@pytest.mark.parametrize("host", [LAN_HOST, "localhost:5100", "BoardPC:5100", "192.168.50.1"])
def test_write_from_the_board_itself_is_accepted(c, host):
    r = c.post("/api/schedule", headers={"Host": host, "Origin": "http://" + host.lower()}, environ_overrides=LAN)
    assert r.status_code == 200


def test_card_reader_without_origin_is_accepted(c):
    r = c.post("/api/card", json={"card": "0123456789ABCDEF"}, headers={"Host": LAN_HOST}, environ_overrides=LAN)
    assert r.status_code == 200


def test_reading_with_foreign_origin_gets_no_permission_header(c):
    r = c.get("/api/board", headers={"Origin": "https://evil.example"})
    assert "Access-Control-Allow-Origin" not in r.headers


# ---- 宛先の名前（Host） ----
@pytest.mark.parametrize("host", ["evil.example:5100", "evil.example", "192.168.50.1.evil.example:5100", "localhost.evil.example", "ai.", "[bad"])
@pytest.mark.parametrize("url", ["/", "/api/board", "/api/health", "/js/board.js"])
def test_unknown_host_name_is_refused(c, host, url):
    r = c.get(url, headers={"Host": host}, environ_overrides=LAN)
    assert r.status_code == 403
    assert "server.allowed_hosts" in r.get_data(as_text=True)


@pytest.mark.parametrize("host", [LAN_HOST, "10.0.0.5", "[::1]:5100", "[fe80::1]:5100", "localhost:5100", "127.0.0.1:5100", "BOARD-PC:5100", "board-pc"])
def test_ip_address_and_pc_name_are_accepted(c, host):
    assert c.get("/api/board", headers={"Host": host}, environ_overrides=LAN).status_code == 200


def test_full_name_of_this_pc_is_accepted(tmp_path, monkeypatch):
    monkeypatch.setattr(socket, "gethostbyname_ex", lambda _n: ("Board-PC.corp.example", [], ["192.168.50.1"]))
    monkeypatch.setattr(socket, "gethostname", lambda: "Board-PC")
    c = create_app(tmp_path).test_client()
    for host, code in (("board-pc.corp.example:5100", 200), ("Board-PC.local:5100", 200), ("other.corp.example", 403)):
        assert c.get("/api/health", headers={"Host": host}).status_code == code, host


def test_allowed_hosts_in_config(tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({"server": {"allowed_hosts": ["Keijiban.example.co.jp"]}}), encoding="utf-8")
    c = create_app(tmp_path).test_client()
    assert c.get("/api/board", headers={"Host": "keijiban.example.co.jp:5100"}).status_code == 200
    assert c.get("/api/board", headers={"Host": "evil.example"}).status_code == 403


@pytest.mark.parametrize("bad", ["keijiban.example.co.jp", [1], ["http://keijiban.example.co.jp"], ["a.example:5100"], [""]])
def test_wrong_allowed_hosts_warns_and_is_ignored(tmp_path, bad):
    (tmp_path / "config.json").write_text(json.dumps({"server": {"allowed_hosts": bad, "port": 5200}}), encoding="utf-8")
    from config import load_config

    cfg = load_config(tmp_path / "config.json")
    assert cfg["server"]["allowed_hosts"] == []
    assert cfg["server"]["port"] == 5200
    assert any("allowed_hosts" in w for w in cfg["_warnings"])


def test_refusals_are_logged_once_per_name(tmp_path):
    c = create_app(tmp_path).test_client()
    for _ in range(5):
        c.get("/api/rev", headers={"Host": "evil.example"})
    log = (tmp_path / "logs" / "app.log").read_text(encoding="utf-8")
    assert log.count("evil.example") == 1


def test_refusal_log_does_not_grow_without_limit(tmp_path):
    c = create_app(tmp_path).test_client()
    for i in range(60):
        c.get("/api/rev", headers={"Host": f"n{i}.evil.example"})
    log = (tmp_path / "logs" / "app.log").read_text(encoding="utf-8")
    assert log.count("evil.example") == 20


# ---- 連絡事項の長さ ----
def test_notice_length_limit(c):
    nid = c.get("/api/board").get_json()["notices"][0]["id"]
    assert c.patch(f"/api/notices/{nid}", json={"text": "あ" * NOTICE_MAX}).status_code == 200
    r = c.patch(f"/api/notices/{nid}", json={"text": "い" * (NOTICE_MAX + 1)})
    assert r.status_code == 400
    assert str(NOTICE_MAX) in r.get_json()["error"]
    assert c.get("/api/board").get_json()["notices"][0]["text"] == "あ" * NOTICE_MAX


def test_old_long_notice_can_still_change_color(c, tmp_path):
    nid = c.get("/api/board").get_json()["notices"][0]["id"]
    db_of(tmp_path).update_notice(nid, {"text": "あ" * (NOTICE_MAX + 100)})
    body = {"text": "あ" * (NOTICE_MAX + 100), "red": True}  # 画面は、色だけ変えても文章を一緒に送る
    assert c.patch(f"/api/notices/{nid}", json=body).status_code == 200
    assert c.get("/api/board").get_json()["notices"][0]["red"] is True


# ---- 過去の日の行 ----
def test_past_schedule_row_cannot_be_changed(c, tmp_path):
    c.get("/api/board")
    db = db_of(tmp_path)
    db.add_schedule_row("2026-12-29")
    past = db.add_schedule_row("2026-12-29")
    db.update_schedule_row(past, {"company": "元のまま"})
    before = db.list_schedule("2026-12-29")
    assert c.patch(f"/api/schedule/{past}", json={"company": "書き換え"}).status_code == 404
    assert c.delete(f"/api/schedule/{past}").status_code == 404
    assert c.post(f"/api/schedule/{past}/move", json={"direction": "up"}).status_code == 404
    assert db.list_schedule("2026-12-29") == before


def test_past_holiday_row_cannot_be_changed(c, tmp_path):
    c.get("/api/board")
    db = db_of(tmp_path)
    past = db.add_holiday_row("2026-12-20")
    assert c.patch(f"/api/holiday-rows/{past}", json={"person": "書き換え"}).status_code == 404
    assert c.delete(f"/api/holiday-rows/{past}").status_code == 404
    assert db.get_holiday_row(past)["person"] == ""


def test_every_holiday_row_on_the_board_can_be_changed_and_deleted(c, tmp_path):
    # 休日の登録を外した日の行も、画面に出ているあいだは直せる・消せる（画面に出す範囲と同じ）
    c.get("/api/board")
    db_of(tmp_path).add_holiday_row("2026-12-29")
    rows = c.get("/api/board").get_json()["holiday_rows"]
    assert any(r["date"] == "2026-12-29" for r in rows)
    for r in rows:
        assert c.patch(f"/api/holiday-rows/{r['id']}", json={"person": "架空"}).status_code == 200
        assert c.delete(f"/api/holiday-rows/{r['id']}").status_code == 200
