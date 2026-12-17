"""リンクボタンで、サーバーPCに置いた HTML（とその同じフォルダのファイル）を、掲示板から切り離して表示する。"""
import json
from datetime import date
from pathlib import Path
from urllib.parse import quote

import pytest

from app import create_app
from config import clean_admin_settings, load_config
from migrate import config_paths

CASES = json.loads((Path(__file__).parent / "link_url_cases.json").read_text(encoding="utf-8"))
DOCS = {"buttons": [{"label": "文書", "folder": "documents/doc1"}]}
WEB = {"label": "設備点検システム", "url": "http://localhost:5000/"}
SANDBOX = "sandbox allow-scripts allow-forms allow-popups allow-modals"
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 16


def write_cfg(folder, data):
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / "config.json"
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return p


def body(items):
    return {"documents": dict(DOCS), "telop": {"speed": 100}, "links": {"items": items}}


def make_site(tmp_path):
    """表示したい HTML のフォルダ。表示に使わないもの（プログラム・Git の記録・データ）も一緒に入っている。"""
    site = tmp_path / "site"
    for d in ("img", ".git", ".hidden", "sub"):
        (site / d).mkdir(parents=True)
    (site / "index.html").write_bytes('<meta charset="shift_jis"><p>サイネージ</p>'.encode("cp932"))
    (site / "app.js").write_text("console.log(1);", encoding="utf-8")
    (site / "style.css").write_text("p{color:red}", encoding="utf-8")
    (site / "img" / "a.png").write_bytes(PNG)
    (site / "sub" / "page.htm").write_text("<p>sub</p>", encoding="utf-8")
    (site / "サイネージ.html").write_text("<p>日本語の名前</p>", encoding="utf-8")
    (site / "main.py").write_text("SECRET = 1", encoding="utf-8")
    (site / "secret.json").write_text('{"token": "x"}', encoding="utf-8")
    (site / ".git" / "config").write_text("[core]", encoding="utf-8")
    (site / ".hidden" / "x.js").write_text("1", encoding="utf-8")
    return site


def board_app(tmp_path, items):
    base = tmp_path / "app"
    write_cfg(base, {"links": {"items": items}})
    return create_app(base, today_func=lambda: date(2026, 11, 2)).test_client()


# ---- 設定: アドレスの欄に HTML ファイルの場所を書ける ----

@pytest.mark.parametrize("good", CASES["page_ok"])
def test_html_file_location_is_accepted_on_load_and_on_save(tmp_path, good):
    cfg = load_config(write_cfg(tmp_path, {"links": {"items": [{"label": "サイネージ", "url": good}]}}))
    assert cfg["links"]["items"] == [{"label": "サイネージ", "url": good}] and cfg["_warnings"] == []
    saved = clean_admin_settings(body([{"label": "サイネージ", "url": good}]))
    assert saved["links"]["items"] == [{"label": "サイネージ", "url": good}]


@pytest.mark.parametrize("bad", CASES["page_ng"], ids=[repr(b)[:30] for b in CASES["page_ng"]])
def test_bad_file_location_is_skipped_on_load_and_refused_on_save(tmp_path, bad):
    cfg = load_config(write_cfg(tmp_path, {"links": {"items": [{"label": "悪い", "url": bad}, WEB]}}))
    assert cfg["links"]["items"] == [WEB]
    assert len(cfg["_warnings"]) == 1 and "1番目" in cfg["_warnings"][0] and "HTML" in cfg["_warnings"][0]
    with pytest.raises(ValueError, match="HTML ファイルの場所"):
        clean_admin_settings(body([{"label": "悪い", "url": bad}]))


# ---- 画面に渡すリンク ----

def test_board_gets_a_served_address_for_a_file_link_and_web_links_stay_as_they_are(tmp_path):
    site = make_site(tmp_path)
    c = board_app(tmp_path, [WEB, {"label": "サイネージ", "url": str(site / "サイネージ.html")}])
    links = c.get("/api/board").get_json()["links"]["items"]
    assert links == [WEB, {"label": "サイネージ", "url": "/links/1/" + quote("サイネージ.html"), "page": True}]
    # 設定の窓には、書いたとおりの場所を返す（直すときに使う）
    got = c.get("/api/admin-settings").get_json()["links"]["items"]
    assert got[1]["url"] == str(site / "サイネージ.html")


def test_network_and_relative_locations_become_served_addresses(tmp_path):
    c = board_app(tmp_path, [{"label": "共有", "url": "//server/share/サイネージ/index.html"},
                             {"label": "中", "url": "pages/top.htm"}])
    links = c.get("/api/board").get_json()["links"]["items"]
    assert [i["url"] for i in links] == ["/links/0/index.html", "/links/1/top.htm"]


def test_relative_location_is_read_from_the_app_folder(tmp_path):
    base = tmp_path / "app"
    (base / "pages").mkdir(parents=True)
    (base / "pages" / "top.htm").write_text("<p>top</p>", encoding="utf-8")
    c = board_app(tmp_path, [{"label": "中", "url": "pages/top.htm"}])
    assert c.get("/links/0/top.htm").data == b"<p>top</p>"


# ---- 配り方 ----

def test_the_html_is_served_cut_off_from_the_board_without_changing_its_text_encoding(tmp_path):
    site = make_site(tmp_path)
    c = board_app(tmp_path, [{"label": "サイネージ", "url": str(site / "index.html")}])
    r = c.get("/links/0/index.html")
    assert r.status_code == 200 and r.data == (site / "index.html").read_bytes()
    # charset を付けない（Excel で保存した Shift-JIS の HTML は、中の meta の文字コードで読む）
    assert r.headers["Content-Type"] == "text/html"
    assert r.headers["Content-Security-Policy"] == SANDBOX  # allow-same-origin なし = 掲示板とは別のページ扱い
    assert "allow-same-origin" not in r.headers["Content-Security-Policy"]
    assert r.headers["X-Content-Type-Options"] == "nosniff"


@pytest.mark.parametrize("name, kind", [
    ("app.js", "text/javascript"), ("style.css", "text/css"), ("img/a.png", "image/png"), ("sub/page.htm", "text/html"),
    (quote("サイネージ.html"), "text/html"),
])
def test_files_used_for_showing_the_page_are_served_from_the_same_folder(tmp_path, name, kind):
    site = make_site(tmp_path)
    c = board_app(tmp_path, [{"label": "サイネージ", "url": str(site / "index.html")}])
    r = c.get(f"/links/0/{name}")
    assert r.status_code == 200 and r.headers["Content-Type"] == kind
    assert r.headers["Content-Security-Policy"] == SANDBOX


@pytest.mark.parametrize("name", [
    "main.py", "secret.json", ".git/config", ".hidden/x.js", "img/../main.py", "%2e%2e/app/config.json",
    "..%2fapp%2fconfig.json", "index.html:stream", "img%5ca.png", "nothing.html", "img/", "INDEX.PY",
])
def test_other_files_and_places_outside_the_folder_are_not_served(tmp_path, name):
    site = make_site(tmp_path)
    c = board_app(tmp_path, [{"label": "サイネージ", "url": str(site / "index.html")}])
    r = c.get(f"/links/0/{name}")
    assert r.status_code == 404
    assert b"SECRET" not in r.data and b"token" not in r.data and b"[core]" not in r.data
    assert "ページが見つかりません" in r.get_data(as_text=True)
    assert r.headers["Content-Security-Policy"] == SANDBOX


def test_a_web_link_or_a_missing_button_has_no_files(tmp_path):
    site = make_site(tmp_path)
    c = board_app(tmp_path, [WEB, {"label": "サイネージ", "url": str(site / "index.html")}])
    assert c.get("/links/0/index.html").status_code == 404
    assert c.get("/links/2/index.html").status_code == 404
    assert c.get("/links/1/index.html").status_code == 200


def test_a_missing_folder_shows_page_not_found(tmp_path):
    c = board_app(tmp_path, [{"label": "無い", "url": str(tmp_path / "nowhere" / "index.html")}])
    r = c.get("/links/0/index.html")
    assert r.status_code == 404 and "ページが見つかりません" in r.get_data(as_text=True)


def test_saving_a_new_location_applies_without_restart(tmp_path):
    site = make_site(tmp_path)
    c = board_app(tmp_path, [WEB])
    assert c.get("/links/0/index.html").status_code == 404
    r = c.post("/api/admin-settings", json=body([{"label": "サイネージ", "url": str(site / "index.html")}]))
    assert r.status_code == 200
    assert c.get("/links/0/index.html").status_code == 200


# ---- データ引き継ぎ: アプリのフォルダの中に置いた HTML のフォルダも写す ----

def test_migrate_copies_the_folder_of_a_relative_html_location(tmp_path):
    write_cfg(tmp_path, {"links": {"items": [
        WEB, {"label": "中", "url": "pages/signage/index.html"}]}})
    assert "pages/signage" in [p.replace("\\", "/") for p in config_paths(tmp_path)]


def test_migrate_does_not_copy_the_whole_app_for_an_html_right_in_the_app_folder(tmp_path):
    write_cfg(tmp_path, {"links": {"items": [{"label": "中", "url": "index.html"}]}})
    assert config_paths(tmp_path) == []


# ---- 画面: ファイルのリンクは、枠（iframe）でも掲示板から切り離す ----

def test_board_opens_a_file_link_in_a_frame_cut_off_from_the_board(tmp_path):
    import re
    from app import LINK_PAGE_SANDBOX
    js = board_app(tmp_path, []).get("/js/links.js").get_data(as_text=True)
    m = re.search(r'export const PAGE_SANDBOX = "([^"]*)";', js)
    assert m and "sandbox " + m[1] == LINK_PAGE_SANDBOX
    open_link = js[js.index("function openLink"):js.index("export function closeLink")]
    # 開くたびに、ファイルのリンクは PAGE_SANDBOX、http(s) のリンクは元の設定（board.html に書いたもの）にしてから src を入れる
    assert 'setAttribute("sandbox", item.page ? PAGE_SANDBOX : webSandbox)' in open_link
    assert open_link.index('setAttribute("sandbox"') < open_link.index('setAttribute("src"')


def test_settings_hint_explains_html_file_locations(tmp_path):
    html = board_app(tmp_path, []).get("/").get_data(as_text=True)
    shared = html[html.index("リンクボタン（最大2つ）"):html.index('id="settings-save"')]
    assert ("サーバーPCに置いた HTML ファイルを開くときは、サーバーPCから見た場所を書きます（例: D:/サイネージ/index.html）。"
            "同じフォルダとその下のフォルダにある、表示に使うファイル（画像・CSS・JavaScript など）も読み込めます。"
            "HTML は掲示板から切り離して表示します") in shared
