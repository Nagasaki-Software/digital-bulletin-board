import sqlite3
from contextlib import contextmanager

SCHEDULE_FIELDS = ("company", "leader", "work", "start_time", "end_time", "construction", "workers")
HOLIDAY_FIELDS = ("date", "person", "leader", "work", "start_time", "end_time", "construction")
NOTICE_FIELDS = ("text", "red")
EQUIPMENT_FIELDS = ("equipment", "company", "user", "start_time", "end_time")
MIN_NOTICES = 3
EQUIPMENT_ROWS = 2  # 機器使用予定は、毎日この行数の空の行から始める（前の日の内容は引き継がない）

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value INTEGER NOT NULL);
INSERT OR IGNORE INTO meta(key, value) VALUES ('rev', 0);
CREATE TABLE IF NOT EXISTS days(
    date TEXT PRIMARY KEY,
    schedule_initialized INTEGER NOT NULL DEFAULT 0,
    genres_initialized INTEGER NOT NULL DEFAULT 0,
    notices_initialized INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS notice_rows(
    id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, position INTEGER NOT NULL,
    text TEXT NOT NULL DEFAULT '', red INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS schedule_rows(
    id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, position INTEGER NOT NULL,
    company TEXT NOT NULL DEFAULT '', leader TEXT NOT NULL DEFAULT '',
    work TEXT NOT NULL DEFAULT '', start_time TEXT NOT NULL DEFAULT '',
    end_time TEXT NOT NULL DEFAULT '', construction TEXT NOT NULL DEFAULT '',
    workers TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS holiday_rows(
    id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL,
    person TEXT NOT NULL DEFAULT '', work TEXT NOT NULL DEFAULT '',
    start_time TEXT NOT NULL DEFAULT '', end_time TEXT NOT NULL DEFAULT '',
    construction TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS holiday_seeded(date TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS equipment_rows(
    id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT NOT NULL, position INTEGER NOT NULL,
    equipment TEXT NOT NULL DEFAULT '', company TEXT NOT NULL DEFAULT '', user TEXT NOT NULL DEFAULT '',
    start_time TEXT NOT NULL DEFAULT '', end_time TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS equipment_seeded(date TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS checked_genres(
    date TEXT NOT NULL, genre TEXT NOT NULL, PRIMARY KEY(date, genre));
CREATE TABLE IF NOT EXISTS stamps(
    id INTEGER PRIMARY KEY AUTOINCREMENT, nm TEXT NOT NULL UNIQUE, doc_label TEXT NOT NULL, file TEXT NOT NULL,
    page INTEGER NOT NULL, card TEXT NOT NULL, name TEXT NOT NULL, title TEXT NOT NULL,
    stamped_at TEXT NOT NULL, ip TEXT NOT NULL, deleted_at TEXT);
"""


class BoardDB:
    def __init__(self, path):
        self.path = str(path)
        with self._tx(write=False) as c:
            c.executescript(SCHEMA)
        self._migrate()

    def _migrate(self):
        # 古い board.db に「工事件名」列を足す。毎回の起動で実行しても安全（列があれば何もしない）。
        # 書き込みロックを取ってから確認するので、同時に起動しても二重には足されない
        with self._tx() as c:
            for table in ("schedule_rows", "holiday_rows"):
                cols = [r["name"] for r in c.execute(f"PRAGMA table_info({table})")]
                if "construction" not in cols:
                    c.execute(f"ALTER TABLE {table} ADD COLUMN construction TEXT NOT NULL DEFAULT ''")
            # 休日出勤予定の「責任者」列（v0.6.0 で追加）
            if "leader" not in [r["name"] for r in c.execute("PRAGMA table_info(holiday_rows)")]:
                c.execute("ALTER TABLE holiday_rows ADD COLUMN leader TEXT NOT NULL DEFAULT ''")
            # 本日の作業予定の「作業者数」列（v0.7.0 で追加。数字の文字列、空は未入力）
            if "workers" not in [r["name"] for r in c.execute("PRAGMA table_info(schedule_rows)")]:
                c.execute("ALTER TABLE schedule_rows ADD COLUMN workers TEXT NOT NULL DEFAULT ''")

    @contextmanager
    def _tx(self, write=True):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            if write:
                # 読み取り→書き込みの間に他のリクエストが割り込まないよう、最初に書き込みロックを取る
                conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def _bump(c):
        c.execute("UPDATE meta SET value = value + 1 WHERE key = 'rev'")

    def get_rev(self):
        with self._tx(write=False) as c:
            return c.execute("SELECT value FROM meta WHERE key = 'rev'").fetchone()["value"]

    # ---- 日付の初期化（前日の引き継ぎ） ----
    def ensure_day(self, d):
        with self._tx() as c:
            c.execute("INSERT OR IGNORE INTO days(date) VALUES (?)", (d,))
            flags = c.execute(
                "SELECT schedule_initialized AS s, genres_initialized AS g, notices_initialized AS n "
                "FROM days WHERE date = ?",
                (d,),
            ).fetchone()
            changed = False
            if not flags["s"]:
                prev = c.execute("SELECT MAX(date) AS m FROM schedule_rows WHERE date < ?", (d,)).fetchone()["m"]
                if prev:
                    c.execute(
                        "INSERT INTO schedule_rows(date, position, company, leader, work, start_time, end_time, construction, workers) "
                        "SELECT ?, position, company, leader, work, start_time, end_time, construction, workers "
                        "FROM schedule_rows WHERE date = ? ORDER BY position",
                        (d, prev),
                    )
                c.execute("UPDATE days SET schedule_initialized = 1 WHERE date = ?", (d,))
                changed = True
            if not flags["g"]:
                prev = c.execute("SELECT MAX(date) AS m FROM checked_genres WHERE date < ?", (d,)).fetchone()["m"]
                if prev:
                    c.execute(
                        "INSERT INTO checked_genres(date, genre) SELECT ?, genre FROM checked_genres WHERE date = ?",
                        (d, prev),
                    )
                c.execute("UPDATE days SET genres_initialized = 1 WHERE date = ?", (d,))
                changed = True
            if not flags["n"]:
                # 連絡事項も、いちばん最近の日の行を写して始める（無ければ空の3行）
                prev = c.execute("SELECT MAX(date) AS m FROM notice_rows WHERE date < ?", (d,)).fetchone()["m"]
                if prev:
                    c.execute(
                        "INSERT INTO notice_rows(date, position, text, red) "
                        "SELECT ?, position, text, red FROM notice_rows WHERE date = ? ORDER BY position",
                        (d, prev),
                    )
                else:
                    c.executemany(
                        "INSERT INTO notice_rows(date, position) VALUES (?, ?)",
                        [(d, i) for i in range(1, MIN_NOTICES + 1)],
                    )
                c.execute("UPDATE days SET notices_initialized = 1 WHERE date = ?", (d,))
                changed = True
            if self._tidy_notices(c, d):
                changed = True
            if c.execute("INSERT OR IGNORE INTO equipment_seeded(date) VALUES (?)", (d,)).rowcount:
                # その日の最初の1回だけ: 前の日までの行を消して、空の行を用意する
                c.execute("DELETE FROM equipment_rows WHERE date < ?", (d,))
                c.executemany(
                    "INSERT INTO equipment_rows(date, position) VALUES (?, ?)",
                    [(d, i) for i in range(1, EQUIPMENT_ROWS + 1)],
                )
                changed = True
            if changed:
                self._bump(c)

    # ---- 連絡事項 ----
    def list_notices(self, d):
        with self._tx(write=False) as c:
            rows = c.execute("SELECT * FROM notice_rows WHERE date = ? ORDER BY position", (d,)).fetchall()
        return [{**dict(r), "red": bool(r["red"])} for r in rows]

    @staticmethod
    def _tidy_notices(c, d):
        """文字のある行を上に詰め、最後に空欄の行を1つだけ置く（全部で3行より少なくはしない）。変えたら True"""
        rows = [dict(r) for r in c.execute(
            "SELECT id, position, text, red FROM notice_rows WHERE date = ? ORDER BY position", (d,))]
        filled = [r for r in rows if r["text"] != ""]
        empties = [r for r in rows if r["text"] == ""]
        keep = max(MIN_NOTICES, len(filled) + 1) - len(filled)
        changed = False
        for r in empties[keep:]:
            c.execute("DELETE FROM notice_rows WHERE id = ?", (r["id"],))
            changed = True
        for _ in range(keep - len(empties)):
            cur = c.execute("INSERT INTO notice_rows(date, position) VALUES (?, 0)", (d,))
            empties.append({"id": cur.lastrowid, "position": 0, "red": 0})
            changed = True
        for pos, r in enumerate(filled + empties[:keep], start=1):
            red = r["red"] if r in filled else 0
            if r["position"] != pos or r["red"] != red:
                c.execute("UPDATE notice_rows SET position = ?, red = ? WHERE id = ?", (pos, red, r["id"]))
                changed = True
        return changed

    def add_notice(self, d):
        # 書き込み用の空欄の行は、いつも最後に1つある。それを返す
        with self._tx() as c:
            if self._tidy_notices(c, d):
                self._bump(c)
            return c.execute(
                "SELECT id FROM notice_rows WHERE date = ? AND text = '' ORDER BY position LIMIT 1", (d,)
            ).fetchone()["id"]

    def update_notice(self, row_id, fields):
        bad = [k for k in fields if k not in NOTICE_FIELDS]
        if bad:
            raise ValueError(f"更新できない列: {bad}")
        if not fields:
            return False
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self._tx() as c:
            row = c.execute("SELECT date FROM notice_rows WHERE id = ?", (row_id,)).fetchone()
            if not row:
                return False
            c.execute(f"UPDATE notice_rows SET {sets} WHERE id = ?", (*fields.values(), row_id))
            self._tidy_notices(c, row["date"])
            self._bump(c)
            return True

    def delete_notice(self, row_id):
        with self._tx() as c:
            row = c.execute("SELECT date, position FROM notice_rows WHERE id = ?", (row_id,)).fetchone()
            if not row:
                return False
            # 3行より少なくなる分と、最後の空欄の行は、_tidy_notices が補う
            c.execute("DELETE FROM notice_rows WHERE id = ?", (row_id,))
            self._tidy_notices(c, row["date"])
            self._bump(c)
            return True

    # ---- 共通 ----
    def _update(self, table, allowed, row_id, fields):
        bad = [k for k in fields if k not in allowed]
        if bad:
            raise ValueError(f"更新できない列: {bad}")
        if not fields:
            return False
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self._tx() as c:
            cur = c.execute(f"UPDATE {table} SET {sets} WHERE id = ?", (*fields.values(), row_id))
            if cur.rowcount:
                self._bump(c)
            return cur.rowcount > 0

    def _get(self, table, row_id):
        with self._tx(write=False) as c:
            r = c.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()
        return dict(r) if r else None

    # ---- 本日の作業予定 ----
    def list_schedule(self, d):
        with self._tx(write=False) as c:
            rows = c.execute("SELECT * FROM schedule_rows WHERE date = ? ORDER BY position", (d,)).fetchall()
        return [dict(r) for r in rows]

    def get_schedule_row(self, row_id):
        return self._get("schedule_rows", row_id)

    def add_schedule_row(self, d):
        with self._tx() as c:
            pos = c.execute(
                "SELECT COALESCE(MAX(position), 0) + 1 AS p FROM schedule_rows WHERE date = ?", (d,)
            ).fetchone()["p"]
            cur = c.execute("INSERT INTO schedule_rows(date, position) VALUES (?, ?)", (d, pos))
            self._bump(c)
            return cur.lastrowid

    def update_schedule_row(self, row_id, fields):
        return self._update("schedule_rows", SCHEDULE_FIELDS, row_id, fields)

    def delete_schedule_row(self, row_id):
        with self._tx() as c:
            row = c.execute("SELECT date, position FROM schedule_rows WHERE id = ?", (row_id,)).fetchone()
            if not row:
                return False
            c.execute("DELETE FROM schedule_rows WHERE id = ?", (row_id,))
            c.execute(
                "UPDATE schedule_rows SET position = position - 1 WHERE date = ? AND position > ?",
                (row["date"], row["position"]),
            )
            self._bump(c)
            return True

    def move_schedule_row(self, row_id, direction):
        if direction not in ("up", "down"):
            raise ValueError("direction は up / down")
        with self._tx() as c:
            row = c.execute("SELECT date, position FROM schedule_rows WHERE id = ?", (row_id,)).fetchone()
            if not row:
                return False
            target = row["position"] + (-1 if direction == "up" else 1)
            other = c.execute(
                "SELECT id FROM schedule_rows WHERE date = ? AND position = ?", (row["date"], target)
            ).fetchone()
            if not other:
                return False
            c.execute("UPDATE schedule_rows SET position = ? WHERE id = ?", (target, row_id))
            c.execute("UPDATE schedule_rows SET position = ? WHERE id = ?", (row["position"], other["id"]))
            self._bump(c)
            return True

    # ---- 機器使用予定 ----
    def list_equipment(self, d):
        with self._tx(write=False) as c:
            rows = c.execute("SELECT * FROM equipment_rows WHERE date = ? ORDER BY position", (d,)).fetchall()
        return [dict(r) for r in rows]

    def get_equipment_row(self, row_id):
        return self._get("equipment_rows", row_id)

    def add_equipment_row(self, d):
        with self._tx() as c:
            pos = c.execute(
                "SELECT COALESCE(MAX(position), 0) + 1 AS p FROM equipment_rows WHERE date = ?", (d,)
            ).fetchone()["p"]
            cur = c.execute("INSERT INTO equipment_rows(date, position) VALUES (?, ?)", (d, pos))
            self._bump(c)
            return cur.lastrowid

    def update_equipment_row(self, row_id, fields):
        return self._update("equipment_rows", EQUIPMENT_FIELDS, row_id, fields)

    def delete_equipment_row(self, row_id):
        with self._tx() as c:
            row = c.execute("SELECT date, position FROM equipment_rows WHERE id = ?", (row_id,)).fetchone()
            if not row:
                return False
            c.execute("DELETE FROM equipment_rows WHERE id = ?", (row_id,))
            c.execute(
                "UPDATE equipment_rows SET position = position - 1 WHERE date = ? AND position > ?",
                (row["date"], row["position"]),
            )
            self._bump(c)
            return True

    # ---- 休日出勤予定 ----
    def list_holiday_rows(self, start, end):
        with self._tx(write=False) as c:
            rows = c.execute(
                "SELECT * FROM holiday_rows WHERE date >= ? AND date <= ? ORDER BY date, id", (start, end)
            ).fetchall()
        return [dict(r) for r in rows]

    def get_holiday_row(self, row_id):
        return self._get("holiday_rows", row_id)

    def add_holiday_row(self, d):
        with self._tx() as c:
            cur = c.execute("INSERT INTO holiday_rows(date) VALUES (?)", (d,))
            self._bump(c)
            return cur.lastrowid

    def update_holiday_row(self, row_id, fields):
        return self._update("holiday_rows", HOLIDAY_FIELDS, row_id, fields)

    def delete_holiday_row(self, row_id):
        with self._tx() as c:
            cur = c.execute("DELETE FROM holiday_rows WHERE id = ?", (row_id,))
            if cur.rowcount:
                self._bump(c)
            return cur.rowcount > 0

    def seed_holidays(self, dates):
        # 休日1日につき、空の行を1回だけ作る。一度作った日付は holiday_seeded に残すので、利用者が消した行は戻らない
        # すでにその日の行がある日付（この仕組みより前の board.db）には足さない
        with self._tx() as c:
            changed = False
            for d in dates:
                if c.execute("INSERT OR IGNORE INTO holiday_seeded(date) VALUES (?)", (d,)).rowcount:
                    if not c.execute("SELECT 1 FROM holiday_rows WHERE date = ?", (d,)).fetchone():
                        c.execute("INSERT INTO holiday_rows(date) VALUES (?)", (d,))
                    changed = True
            if changed:
                self._bump(c)
            return changed

    # ---- 作業ジャンル ----
    def get_checked_genres(self, d):
        with self._tx(write=False) as c:
            rows = c.execute("SELECT genre FROM checked_genres WHERE date = ? ORDER BY genre", (d,)).fetchall()
        return [r["genre"] for r in rows]

    def set_genre(self, d, genre, checked):
        with self._tx() as c:
            if checked:
                c.execute("INSERT OR IGNORE INTO checked_genres(date, genre) VALUES (?, ?)", (d, genre))
            else:
                c.execute("DELETE FROM checked_genres WHERE date = ? AND genre = ?", (d, genre))
            self._bump(c)

    # ---- 日付印の記録（掲示板の表示は変わらないので rev は上げない） ----
    def add_stamp_record(self, **f):
        with self._tx() as c:
            c.execute(
                "INSERT INTO stamps(nm, doc_label, file, page, card, name, title, stamped_at, ip) "
                "VALUES (:nm, :doc_label, :file, :page, :card, :name, :title, :stamped_at, :ip)",
                f,
            )

    def stamp_records(self, nms):
        nms = list(nms)
        if not nms:
            return {}
        with self._tx(write=False) as c:
            rows = c.execute(f"SELECT * FROM stamps WHERE nm IN ({','.join('?' * len(nms))})", nms).fetchall()
        return {r["nm"]: dict(r) for r in rows}

    def mark_stamp_deleted(self, nm, when):
        with self._tx() as c:
            c.execute("UPDATE stamps SET deleted_at = ? WHERE nm = ? AND deleted_at IS NULL", (when, nm))
