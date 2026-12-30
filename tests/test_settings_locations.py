"""フォルダやファイルの場所は、管理者キーを入れるまで、ほかのPCには見せない。"""
import json
import logging
import os
from datetime import date

import app as app_mod
import masters as mst
from app import create_app

LAN = {"REMOTE_ADDR": "192.168.1.20"}
SECRET = "himitsu"
CONFIG = {
    "company_name": "架空工業",
    "accident_seconds": 21,
    "documents": {"buttons": [{"label": "手順書", "folder": f"{SECRET}/doc"}], "idle_return_seconds": 77},
    "telop": {"speed": 60, "folder": f"{SECRET}/telop"},
    "accident_folder": f"{SECRET}/accident",
    "companies_folder": f"{SECRET}/companies",
    "constructions_folder": f"{SECRET}/constructions",
    "custom_holidays_file": f"{SECRET}/holidays.csv",
    "whiteboard_save_folder": f"{SECRET}/wb",
    "whiteboard_pdf_folder": f"{SECRET}/wbpdf",
    "stamp_users_file": f"{SECRET}/users.csv",
    "stamp_backup_folder": f"{SECRET}/backup",
    "links": {"items": [{"label": "点検", "url": f"{SECRET}/index.html"}], "max_stay_seconds": 90},
}


def make(tmp_path, config=CONFIG):
    (tmp_path / "config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    return create_app(tmp_path, today_func=lambda: date(2026, 11, 2)).test_client()


def key_of(tmp_path):
    return (tmp_path / "admin_key.txt").read_text(encoding="utf-8").strip()


def text(r):
    return json.dumps(r.get_json(), ensure_ascii=False)


def test_another_pc_without_the_key_sees_everything_but_the_locations(tmp_path):
    c = make(tmp_path)
    r = c.get("/api/admin-settings", environ_overrides=LAN)
    assert r.status_code == 200 and SECRET not in text(r)
    s = r.get_json()
    assert s["locked"] is True
    assert s["company_name"] == "架空工業" and s["accident_seconds"] == 21 and s["telop"] == {"speed": 60}
    assert s["document_labels"] == ["手順書"] and s["document_idle_return_seconds"] == 77
    assert s["links"] == {"labels": ["点検"], "max_stay_seconds": 90}
    # 前の版の画面が残っていても、空の場所を読み込んで保存しないよう、その画面が最初に読む項目は返さない
    assert "documents" not in s


def test_the_key_or_the_server_pc_itself_shows_the_locations(tmp_path):
    c = make(tmp_path)
    full = c.get("/api/admin-settings").get_json()
    assert full["documents"]["buttons"][0]["folder"] == f"{SECRET}/doc" and "locked" not in full
    keyed = c.get("/api/admin-settings", headers={"X-Admin-Key": key_of(tmp_path)}, environ_overrides=LAN)
    assert keyed.status_code == 200 and keyed.get_json() == full
    # サーバーPCでも、IPアドレスや名前で開いたときは、ほかのPCと同じ扱い
    assert SECRET not in text(c.get("/api/admin-settings", headers={"Host": "board-pc:5100"}))


def test_wrong_key_is_refused_and_logged_without_the_key(tmp_path, caplog):
    c = make(tmp_path)
    logging.getLogger(app_mod.LOGGER_NAME).addHandler(caplog.handler)
    try:
        for bad in ("wrong-key", "ちがう".encode("utf-8").decode("latin-1")):
            r = c.get("/api/admin-settings", headers={"X-Admin-Key": bad}, environ_overrides=LAN)
            assert r.status_code == 403 and r.get_json() == {"error": "管理者キーが違います"}
    finally:
        logging.getLogger(app_mod.LOGGER_NAME).removeHandler(caplog.handler)
    assert "管理者キーが違います" in caplog.text and "wrong-key" not in caplog.text


def test_warnings_on_the_board_do_not_show_the_locations_but_the_log_does(tmp_path):
    (tmp_path / SECRET).write_text("この下にフォルダは作れない", encoding="utf-8")
    c = make(tmp_path)
    b = c.get("/api/board", environ_overrides=LAN).get_json()
    warnings = b["warnings"]
    assert SECRET not in json.dumps(b, ensure_ascii=False)
    for word in ("災害事例", "手順書", "お知らせ", "ホワイトボード", "所属・会社名", "工事件名", "会社の休日ファイル"):
        assert any(word in w for w in warnings), (word, warnings)
    for h in logging.getLogger(app_mod.LOGGER_NAME).handlers:
        h.flush()
    log = (tmp_path / "logs" / "app.log").read_text(encoding="utf-8")
    for name in ("accident", "doc", "telop", "wbpdf", "companies", "constructions", "holidays.csv"):
        assert f"{SECRET}/{name}" in log.replace("\\", "/"), name


def test_default_folder_names_stay_in_the_warnings(tmp_path):
    c = make(tmp_path, {})
    warnings = c.get("/api/board", environ_overrides=LAN).get_json()["warnings"]
    assert "data/companies フォルダがありません" in warnings


def test_card_check_does_not_show_the_location_of_the_user_list(tmp_path):
    c = make(tmp_path)
    c.post("/api/card", json={"card": "0123456789ABCDEF"}, environ_overrides=LAN)
    r = c.get("/api/card/peek", environ_overrides=LAN)
    assert SECRET not in text(r) and "見つかりません" in r.get_json()["warnings"][0]
    (tmp_path / SECRET).mkdir(exist_ok=True)
    (tmp_path / SECRET / "users.csv").mkdir()  # ファイルとして読めない
    r = c.get("/api/card/peek", environ_overrides=LAN)
    assert SECRET not in text(r) and "読めません" in r.get_json()["warnings"][0]


def test_reasons_for_unreadable_files_do_not_contain_the_path(tmp_path, monkeypatch):
    def denied(p, *_a, **_k):
        raise PermissionError(13, "Permission denied", str(p))

    folder = tmp_path / SECRET
    folder.mkdir()
    (folder / "a.csv").write_text("name\n", encoding="utf-8")
    monkeypatch.setattr("builtins.open", denied)
    monkeypatch.setattr(os, "scandir", denied)
    for warn in (mst.read_csv(folder / "a.csv", ["name"])[1], mst.read_item_file(folder / "a.csv", mst.COMPANY_COLUMNS)[1],
                 mst.list_csv_files(folder, "所属・会社名")[1]):
        assert SECRET not in warn and "読めません" in warn and "Permission denied" in warn
