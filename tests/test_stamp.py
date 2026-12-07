from datetime import date

import pytest

import stamp

HEAD = "カード番号,苗字,所属・役職\n"


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_normalize_card():
    assert stamp.normalize_card("01 23 45 67 89 ab cd ef") == "0123456789ABCDEF"
    assert stamp.normalize_card("01:23:45:67") == "01234567"
    assert stamp.normalize_card("04-A2-1B-3C-4D-5E-6F") == "04A21B3C4D5E6F"
    for bad in ("", "xyz", "0123456", "G" * 16, "0" * 33, None, 123):
        assert stamp.normalize_card(bad) is None


def test_date_text():
    assert stamp.date_text(date(2026, 12, 20)) == "'26.12.20"
    assert stamp.date_text(date(2027, 1, 5)) == "'27.01.05"


def test_users_reads_csv_and_reloads_when_changed(tmp_path):
    p = tmp_path / "users.csv"
    p.write_text(HEAD + "0123456789abcdef,青木,製造部第一製造課主任\n", encoding="utf-8-sig")
    users = stamp.Users(lambda: p)
    assert users.get("0123456789ABCDEF") == {"name": "青木", "title": "製造部第一製造課主任"}
    p.write_text(HEAD + "0123456789ABCDEF,青木,製造部長\n11111111,佐々木,品質保証課\n", encoding="utf-8")
    assert users.get("0123456789ABCDEF")["title"] == "製造部長"
    assert users.get("11111111")["name"] == "佐々木"
    assert users.warnings == []


def test_users_skips_bad_rows_with_warnings(tmp_path):
    p = tmp_path / "users.csv"
    p.write_text(HEAD + "22222222,田中\nXYZ,山田,総務\n33333333,,総務\n44444444,伊藤,総務\n44444444,加藤,総務\n\n", encoding="utf-8-sig")
    users = stamp.Users(lambda: p)
    assert users.get("44444444")["name"] == "伊藤"
    assert users.get("22222222") is None and users.get("33333333") is None
    assert len(users.warnings) == 4 and "2行目" in users.warnings[0]


def test_users_reads_excel_shift_jis_csv(tmp_path):
    # Excel の「CSV（コンマ区切り）」で保存すると Shift-JIS になる
    p = tmp_path / "users.csv"
    p.write_bytes((HEAD + "0123456789ABCDEF,青木,第一製造課主任\n").encode("cp932"))
    users = stamp.Users(lambda: p)
    assert users.get("0123456789ABCDEF") == {"name": "青木", "title": "第一製造課主任"}
    assert users.warnings == []


def test_users_warns_when_excel_turned_the_number_into_1e15(tmp_path):
    p = tmp_path / "users.csv"
    p.write_text(HEAD + "1.11111E+15,佐々木,品質保証課\n", encoding="utf-8-sig")
    users = stamp.Users(lambda: p)
    assert users.get("1111111122222222") is None
    assert "Excel" in users.warnings[0] and "2行目" in users.warnings[0]


def test_users_missing_file(tmp_path):
    users = stamp.Users(lambda: tmp_path / "none.csv")
    assert users.get("11111111") is None
    assert "見つかりません" in users.warnings[0]


def test_tap_then_take_starts_a_session_only_for_that_ip():
    clock = Clock()
    desk = stamp.CardDesk(clock)
    desk.tap("192.168.1.20", "11111111")
    assert desk.take("192.168.1.30") is None
    assert desk.take("192.168.1.20") == "11111111"
    assert desk.take("192.168.1.20") == "11111111"  # 押印中のあいだは同じ人
    assert desk.active("192.168.1.20") == "11111111"


def test_tap_expires_after_60_seconds():
    clock = Clock()
    desk = stamp.CardDesk(clock)
    desk.tap("a", "11111111")
    clock.t = 61
    assert desk.take("a") is None


def test_polling_does_not_extend_but_actions_do():
    clock = Clock()
    desk = stamp.CardDesk(clock)
    desk.tap("a", "11111111")
    desk.take("a")
    clock.t = 30
    desk.take("a")
    clock.t = 61
    assert desk.take("a") is None  # 問い合わせだけでは延びない
    desk.tap("a", "11111111")
    desk.take("a")
    clock.t = 110
    assert desk.active("a") == "11111111"  # 操作で延びる
    clock.t = 165
    assert desk.active("a") == "11111111"
    clock.t = 226
    assert desk.active("a") is None


def test_take_with_touch_keeps_the_session_while_the_screen_is_in_use():
    clock = Clock()
    desk = stamp.CardDesk(clock)
    desk.tap("a", "11111111")
    desk.take("a")
    for t in (50, 100, 150):
        clock.t = t
        assert desk.take("a", touch=True) == "11111111"  # 押印中の画面が問い合わせているあいだは続く
    clock.t = 211
    assert desk.take("a") is None  # 画面が問い合わせをやめれば60秒で終わる

def test_new_card_replaces_the_session_and_end_clears():
    clock = Clock()
    desk = stamp.CardDesk(clock)
    desk.tap("a", "11111111")
    desk.take("a")
    desk.tap("a", "22222222")
    assert desk.take("a") == "22222222"
    desk.end("a")
    assert desk.take("a") is None and desk.active("a") is None


def test_peek_does_not_start_a_session():
    desk = stamp.CardDesk(Clock())
    desk.tap("a", "11111111")
    assert desk.peek("a") == "11111111"
    assert desk.active("a") is None
    assert desk.take("a") == "11111111"


@pytest.mark.parametrize("addr, key", [
    ("127.0.0.1", "self"), ("::1", "self"), ("192.168.1.5", "self"), ("::ffff:192.168.1.5", "self"),
    ("192.168.1.20", "192.168.1.20"), (None, ""),
])
def test_client_key(addr, key):
    assert stamp.client_key(addr, {"127.0.0.1", "::1", "192.168.1.5"}) == key


def test_own_addresses_include_loopback():
    assert {"127.0.0.1", "::1"} <= stamp.own_addresses()
