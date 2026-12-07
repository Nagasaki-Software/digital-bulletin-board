import json
from datetime import date

import pytest

from app import create_app
from config import clean_admin_settings, load_config
from migrate import config_paths

BASE = {"documents": {"buttons": [{"label": "a", "folder": "documents/x"}]}, "telop": {"speed": 100}}


def make(tmp_path, config=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    if config is not None:
        (tmp_path / "config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    return create_app(tmp_path, today_func=lambda: date(2026, 12, 20)).test_client()


def test_defaults(tmp_path):
    got = make(tmp_path).get("/api/admin-settings").get_json()
    assert got["stamp_users_file"] == "data/stamp_users.csv"
    assert got["stamp_backup_folder"] == "data/stamp_backups"


def test_post_saves_both_and_empty_means_default(tmp_path):
    c = make(tmp_path)
    body = {**BASE, "stamp_users_file": "//server/share/押印者.csv", "stamp_backup_folder": "D:/控え"}
    assert c.post("/api/admin-settings", json=body).status_code == 200
    got = c.get("/api/admin-settings").get_json()
    assert (got["stamp_users_file"], got["stamp_backup_folder"]) == ("//server/share/押印者.csv", "D:/控え")
    clean = clean_admin_settings({**BASE, "stamp_users_file": " ", "stamp_backup_folder": ""})
    assert clean["stamp_users_file"] == "data/stamp_users.csv" and clean["stamp_backup_folder"] == "data/stamp_backups"
    assert "stamp_users_file" not in clean_admin_settings(BASE)


@pytest.mark.parametrize("key", ["stamp_users_file", "stamp_backup_folder"])
def test_dot_dot_is_refused(key):
    with pytest.raises(ValueError, match=r"\.\."):
        clean_admin_settings({**BASE, key: "data/../x"})


def test_bad_value_in_config_falls_back_with_warning(tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({"stamp_users_file": 5}), encoding="utf-8")
    cfg = load_config(tmp_path / "config.json")
    assert cfg["stamp_users_file"] == "data/stamp_users.csv"
    assert any("stamp_users_file" in w for w in cfg["_warnings"])


def test_migrate_copies_custom_places(tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({"stamp_users_file": "D:/押印者.csv", "stamp_backup_folder": "D:/控え"}), encoding="utf-8")
    assert {"D:/押印者.csv", "D:/控え"} <= set(config_paths(tmp_path))
