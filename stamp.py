"""日付印: 押印者の CSV、カードの受け渡し（かざした PC の IP ごと。メモリだけ）、印の日付の文字。"""
import csv
import logging
import re
import socket
import threading
import time
from pathlib import Path

log = logging.getLogger("digital_bulletin_board")
CARD_TTL = 60  # かざしてから、画面が受け取るまで
SESSION_TTL = 60  # 最後の操作から、押印をやめるまで
_CARD = re.compile(r"[0-9A-F]{8,32}")


def normalize_card(value):
    if not isinstance(value, str):
        return None
    v = re.sub(r"[\s:\-]", "", value).upper()
    return v if _CARD.fullmatch(v) else None


def date_text(d):
    return d.strftime("'%y.%m.%d")


def client_key(remote_addr, own):
    a = (remote_addr or "").removeprefix("::ffff:")
    return "self" if a in own else a


def own_addresses():
    addrs = {"127.0.0.1", "::1"}
    try:
        addrs.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    return addrs


_EXCEL_NUMBER = re.compile(r"\d+(\.\d+)?E\+\d+", re.IGNORECASE)  # Excel が長い数字を 1.11111E+15 のように変えたもの


class Users:
    """押印者の CSV（カード番号,苗字,所属・役職。1行目は見出し）。更新時刻か大きさが変わったら読み直す。"""

    def __init__(self, path_func):
        self._path_func = path_func
        self._lock = threading.Lock()
        self._key = None
        self._data = {}
        self.warnings = []

    @staticmethod
    def _load(path):
        data, warnings = {}, []
        try:
            with open(path, encoding="utf-8-sig", newline="") as f:
                rows = list(csv.reader(f))
        except UnicodeDecodeError:
            # Excel の「CSV（コンマ区切り）」は Shift-JIS で保存される
            with open(path, encoding="cp932", newline="") as f:
                rows = list(csv.reader(f))
        for n, row in enumerate(rows[1:], 2):
            if not row or all(not c.strip() for c in row):
                continue
            if len(row) < 3:
                warnings.append(f"{n}行目: 列が足りません（カード番号,苗字,所属・役職）")
                continue
            card, name, title = normalize_card(row[0]), row[1].strip(), row[2].strip()
            if not card and _EXCEL_NUMBER.fullmatch(row[0].strip()):
                warnings.append(f"{n}行目: カード番号が Excel で数字（{row[0].strip()}）に変わっています。メモ帳で直してください")
            elif not card:
                warnings.append(f"{n}行目: カード番号の形が正しくありません")
            elif not name:
                warnings.append(f"{n}行目: 苗字が空です")
            elif card in data:
                warnings.append(f"{n}行目: カード番号が上の行と重なっています（上の行を使います）")
            else:
                data[card] = {"name": name, "title": title}
        return data, warnings

    def get(self, card):
        path = Path(self._path_func())
        try:
            st = path.stat()
            key = (str(path), st.st_mtime_ns, st.st_size)
        except OSError:
            key = (str(path), None, None)
        with self._lock:
            if key != self._key:
                if key[1] is None:
                    # 警告はだれの画面にも出るので、場所は記録にだけ残す
                    self._data, self.warnings = {}, ["押印者の CSV が見つかりません（設定の場所を確かめてください）"]
                    log.warning("押印者の CSV が見つかりません: %s", path)
                else:
                    try:
                        self._data, self.warnings = self._load(path)
                    except (OSError, UnicodeDecodeError, csv.Error) as e:
                        self._data, self.warnings = {}, ["押印者の CSV を読めません（文字コードと、設定の場所を確かめてください）"]
                        log.warning("押印者の CSV を読めません: %s（%s）", path, e)
                self._key = key
            return self._data.get(card)


class CardDesk:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._tapped = {}  # ip -> (カード番号, かざした時刻)
        self._session = {}  # ip -> [カード番号, 最後に操作した時刻]

    def tap(self, ip, card):
        with self._lock:
            self._tapped[ip] = (card, self._clock())

    def _alive(self, ip, now):
        s = self._session.get(ip)
        if s and now - s[1] > SESSION_TTL:
            del self._session[ip]
            return None
        return s

    def take(self, ip, touch=False):
        """画面からの問い合わせ。新しくかざされていれば押印中にする。
        touch=True は押印中の画面からの問い合わせで、時間を延ばす（終わりは画面の60秒で決める）。"""
        now = self._clock()
        with self._lock:
            t = self._tapped.pop(ip, None)
            if t and now - t[1] <= CARD_TTL:
                self._session[ip] = [t[0], now]
            s = self._alive(ip, now)
            if s and touch:
                s[1] = now
            return s[0] if s else None

    def active(self, ip, touch=True):
        now = self._clock()
        with self._lock:
            s = self._alive(ip, now)
            if s and touch:
                s[1] = now
            return s[0] if s else None

    def peek(self, ip):
        now = self._clock()
        with self._lock:
            t = self._tapped.get(ip)
            return t[0] if t and now - t[1] <= CARD_TTL else None

    def end(self, ip):
        with self._lock:
            self._session.pop(ip, None)
            self._tapped.pop(ip, None)
