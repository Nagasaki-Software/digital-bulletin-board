import re
from datetime import date

import app as app_module
from app import APP_VERSION, create_app


def client(tmp_path):
    return create_app(tmp_path, today_func=lambda: date(2026, 11, 2)).test_client()


def test_app_version_is_semver_and_0_2_0():
    assert re.fullmatch(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", APP_VERSION)
    assert APP_VERSION == "0.11.1"


def test_health_returns_version_and_is_cheap(tmp_path):
    c = client(tmp_path)
    rev = c.get("/api/rev").get_json()["rev"]
    r = c.get("/api/health")
    assert r.status_code == 200
    assert r.get_json() == {"status": "ok", "version": APP_VERSION, "app": "digital-bulletin-board"}
    assert "charset=utf-8" in r.headers["Content-Type"].lower()
    for _ in range(3):
        assert c.get("/api/health").status_code == 200
    assert c.get("/api/rev").get_json()["rev"] == rev
    assert not (tmp_path / "config.json").exists()  # 設定には触れない


def test_health_does_not_touch_db_or_masters(tmp_path, monkeypatch):
    c = client(tmp_path)

    def boom(*a, **k):
        raise AssertionError("health must not read the DB or CSVs")

    monkeypatch.setattr(app_module.mst.Masters, "load_all", boom)
    monkeypatch.setattr(app_module.BoardDB, "ensure_day", boom)
    monkeypatch.setattr(app_module.BoardDB, "get_rev", boom)
    assert c.get("/api/health").get_json()["status"] == "ok"


def test_version_has_one_source_and_overlay_shows_it_from_health(tmp_path):
    c = client(tmp_path)
    html = c.get("/").get_data(as_text=True)
    settings = html[html.index('id="settings"'):html.index('id="standby"')]
    assert 'id="app-version-line"' in settings and 'id="app-version"' in settings
    line = settings[settings.index('id="app-version-line"'):]
    assert "hidden" in line[:80] and "バージョン" in line and "0.11.1" not in settings  # 画面に版数を直書きしない
    js = c.get("/js/admin-settings.js").get_data(as_text=True)
    assert "/api/health" in js and "0.11.1" not in js
    assert settings.index("閉じる") < settings.index("バージョン")  # 一番下に出す


def test_rev_tells_the_server_version_so_open_screens_can_reload(tmp_path):
    # 開きっぱなしの LAN の PC が、サーバーを新しい版に替えたあとも古い画面のまま動き続けたことがある
    r = client(tmp_path).get("/api/rev").get_json()
    assert r["version"] == APP_VERSION


def test_board_reloads_itself_when_the_server_version_changes_but_not_in_the_middle_of_work(tmp_path):
    js = client(tmp_path).get("/js/board.js").get_data(as_text=True)
    poll = js[js.index("async function poll()"):]
    poll = poll[:poll.index("\n}\n")]
    assert "r.version" in poll and "location.reload()" in poll
    busy = js[js.index("function busyForReload()"):]
    busy = busy[:busy.index("\n}\n")]
    # 保存中・入力の窓・設定・文書・ホワイトボード・リンク先を開いている間は、開き直さない
    for word in ("saving", '"picker"', '"settings"', '"documents"', "isWhiteboardOpen()", "isLinkOpen()"):
        assert word in busy, word
    assert "0.11.1" not in js
