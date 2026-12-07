# 日付印（NFC カードで押印） Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 「文書」ボタンで開いた PDF に、NFC カードで本人を確かめてから、苗字・日付・所属役職入りの日付印（直径20mm）をスタンプ注釈として書き込み、本人だけが消せるようにする。

**Architecture:** 各端末の PowerShell 常駐プログラムがカード番号をサーバーへ送り、サーバーは送信元 IP ごとに「押印中」を覚える。画面（同じ IP）は印の絵をメイリオで描いてサーバーへ送り、サーバーが pypdf の追記保存で元の PDF に注釈を足す（控えを取り、仮ファイル→置き換え）。押した記録は board.db に残し、本人確認に使う。

**Tech Stack:** Flask 3.1・SQLite・waitress（既存）、pypdf 7.3.0（新規）、素の JavaScript＋PDF.js 4.10.38（既存）、PowerShell 5.1＋winscard.dll（Windows 標準）。

**Spec:** `docs/superpowers/specs/2026-12-07-date-stamp-design.md`

## Global Constraints

- Python は本体の venv を使う: `PY=<本体のフォルダ>/.venv/Scripts/python.exe`（worktree からも同じ venv。pypdf を入れると本体側にも入る）。テストは worktree のルートで `"$PY" -m pytest -q` と `node --test tests/js/*.test.mjs`。
- 新しく入れる部品は pypdf 7.3.0 だけ。入れる前に package-security-scan スキルで調べ、ユーザーの許可を得る。ほかの部品は足さない。
- 印の寸法: 直径20mm（`STAMP_MM = 20`）、線の太さ 0.35mm、横線は中心から上下 3mm（間隔 6.0mm）。PDF 上の大きさは `20 * 72 / 25.4 = 56.6929pt` 四方。印の絵は 472×472 画素。
- 日付の形: `'YY.MM.DD`（例 `'26.12.20`）。日付はサーバーの `today_func()` で決める。
- 印の色は赤（RGB 255,0,0）。文字のフォントはメイリオ（`"Meiryo", "メイリオ", sans-serif`）。
- 注釈: `/Subtype /Stamp`、`/F 132`（印刷する 4 ＋ ロック 128）、`/NM` は `dbb-stamp-` で始まる。
- 画面の文言・エラー文はすべて日本語。
- ファイルの文字コード: .py/.js/.mjs/.html/.css/.md は UTF-8・LF（`tests/test_line_endings.py` が確かめる）。`.ps1` は BOM 付き UTF-8・CRLF、`.bat` は cp932・CRLF。
- バックスラッシュを含むファイル（.ps1・.bat・パス）は heredoc や sed で書かない。Write ツールで書き、文字コードの変換は scratchpad の Python スクリプトで行い、書いたあと制御文字が無いことを確かめる。
- コミットは毎回ユーザーの許可を得てから（作業を始める前に「各タスクの終わりにコミットしてよいか」をまとめて聞く）。コミットの説明文は英語、最後に `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`。
- 1ファイルが1000行を超えたら、完了報告で分割を提案する（承認なしに分けない）。`app.py`（いま958行）には経路を足さず、新しい `stamp_api.py` に置く。
- 一時ファイル・確認用のスクリプトは scratchpad（`<scratchpad>`）に置く。プロジェクトの中に作らない。

## Review Focus

1. **Acrobat などでその PDF が開かれている** → 置き換えに失敗しても元の PDF はそのまま、仮ファイルも残らず、「ほかの人がこの PDF を開いているため押せません」と出る（Task 2 のテスト `test_locked_file_keeps_original`、Task 3 で実物確認）。
2. **画面で表示している間に、別の人が PDF を差し替えた** → 押さずに 409 と「PDF が更新されています」を返し、元のまま（Task 2 `test_external_change_is_refused`）。
3. **2台の端末から同時に同じ PDF へ押した** → 2つとも印が残る（Task 2 `test_two_threads_on_same_file_both_succeed`）。
4. **回転したページ（/Rotate 90）・A3 と A4 の混在** → 印は正立し、どちらも20mm（Task 2 `test_rotated_page_gets_counter_rotation` `test_a3_and_a4_get_the_same_20mm`、Task 3 で実寸確認）。
5. **Acrobat で押した印（ほかの注釈）がすでにある PDF** → 押しても消しても、ほかの注釈は残る（Task 2 `test_other_annotations_are_kept`）。

---

## File Structure

| ファイル | 役目 |
|---|---|
| `stamp_pdf.py`（新規） | PDF への書き込み・消去・一覧。控え・仮ファイル→置き換え・版の確認・同じファイルの順番待ち |
| `stamp.py`（新規） | 押印者 CSV の読み込み、カードと IP の受け渡し（メモリ）、日付の文字、接続元の見分け |
| `stamp_api.py`（新規） | `/api/card*`・`/api/stamps*` の経路。`create_app` から `register_stamp_routes()` で登録 |
| `board_db.py` | 表 `stamps` と、記録の追加・取得・消去済みの印 |
| `config.py` | 設定 `stamp_users_file`・`stamp_backup_folder` |
| `app.py` | 実行中の設定に2つの場所を足す・設定の窓の項目・`register_stamp_routes()` の呼び出し |
| `migrate.py` | 引き継ぎで写す場所に2つの設定を足す |
| `static/js/stamp-core.mjs`（新規） | 印の寸法・文字の配置計算・印の当たり判定・Base64（画面に依存しない） |
| `static/js/stamp.js`（新規） | 押印の帯・カードの問い合わせ・タッチ・見本・押す／消す・カード番号を調べる |
| `static/js/documents.js` | 押印のためのつなぎ口（表示中の PDF・canvas とページの対応・読み直し） |
| `static/board.html`・`static/board.css`・`static/js/board.js`・`static/js/admin-settings.js` | 帯・設定の項目・読み込み |
| `nfc-reader/nfc-reader.ps1`・`nfc-reader/カード読み取りの設定.bat`・`nfc-reader/カード読み取りの確認.bat`（新規） | 端末の読み取りプログラム |
| `tests/test_stamp_pdf.py`・`tests/test_stamp.py`・`tests/test_stamp_settings.py`・`tests/test_stamp_api.py`・`tests/test_nfc_reader.py`・`tests/js/stamp-core.test.mjs`（新規） | テスト |

---

### Task 1: pypdf を入れる

**Files:**
- Modify: `requirements.txt`
- Modify: `THIRD_PARTY_NOTICES.md`

**Interfaces:**
- Produces: `import pypdf`（7.3.0）が本体の venv で使える。

- [ ] **Step 1: 安全チェック**

package-security-scan スキルを使い、`pypdf==7.3.0` を調べる（OSV-Scanner は `requirements.txt` という名前の、==で固定した一覧で渡す）。結果（件数・問題の有無）をユーザーに伝える。

- [ ] **Step 2: ユーザーの許可を得る**

次の3点を説明して許可を待つ: 何を入れるか（pypdf 7.3.0）／なぜ（PDF に印を追記保存するため）／どこに入るか（本体の `.venv` だけ。PC全体には入らない）。

- [ ] **Step 3: 入れる**

Run: `"$PY" -m pip install pypdf==7.3.0`
Expected: `Successfully installed pypdf-7.3.0`

- [ ] **Step 4: requirements.txt に足す**

`requirements.txt` の `jpholiday==1.0.3` の次の行に足す:

```
pypdf==7.3.0
```

- [ ] **Step 5: ライセンスを確かめて THIRD_PARTY_NOTICES.md に足す**

Run: `"$PY" -m pip show -f pypdf | grep -i -E "^License|LICENSE"`
`pypdf-7.3.0.dist-info` の METADATA と LICENSE を Read で開き、ライセンス名と著作権者を確かめる（推測で書かない）。`THIRD_PARTY_NOTICES.md` の jpholiday の行（18行目）の下に、同じ表の形で1行足す（例: `| pypdf | 7.3.0 | <METADATA で確かめた名前> | pypdf-7.3.0.dist-info/METADATA、licenses/LICENSE |`。実際のファイル名に合わせる）。

- [ ] **Step 6: 既存のテストが通ることを確かめる**

Run: `"$PY" -m pytest -q`
Expected: 全件 PASS（1165件前後）

- [ ] **Step 7: コミット（許可を得てから）**

```bash
git add requirements.txt THIRD_PARTY_NOTICES.md
git commit -m "Add pypdf 7.3.0 for writing date stamps into PDFs"
```

---

### Task 2: PDF への書き込み（stamp_pdf.py）

**Files:**
- Create: `stamp_pdf.py`
- Test: `tests/test_stamp_pdf.py`

**Interfaces:**
- Produces:
  - `STAMP_PT: float`（56.6929…）、`MASK_PX = 472`、`NM_PREFIX = "dbb-stamp-"`、`FLAGS = 132`、`BACKUP_KEEP = 10`
  - `class StampError(Exception)`: `str(e)` は日本語の理由、`e.code` は HTTP の番号（400 または 409）
  - `file_version(path) -> str`（`"<mtime_ns>-<size>"`）
  - `decode_mask(raw: bytes) -> bytes`（zlib 圧縮の 472×472 の濃さを確かめ、展開したものを返す。だめなら `StampError(…, 400)`）
  - `appearance_matrix(rotate: int) -> tuple | None`
  - `add_stamp(path, *, version, page, x, y, mask_raw, name, title, date_str, backup_dir, now=None) -> str`（`/NM` を返す）
  - `remove_stamp(path, nm, *, backup_dir, now=None) -> bool`
  - `list_stamps(path) -> list[dict]`（`{"nm", "page", "rect": [x1, y1, x2, y2]}`。page は1から）

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_stamp_pdf.py`:

```python
import threading
import zlib

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DictionaryObject, FloatObject, NameObject, TextStringObject

import stamp_pdf as sp

MASK = bytes([255]) * (sp.MASK_PX * sp.MASK_PX)
A4 = (595.28, 841.89)
A3_LANDSCAPE = (1190.55, 841.89)


def make_pdf(path, sizes=(A4,), rotate=0, other_annot=False, password=None):
    """試験用の PDF。other_annot は Acrobat の印の代わり（/NM が acrobat-1 の四角の注釈）。"""
    w = PdfWriter()
    for width, height in sizes:
        w.add_blank_page(width, height)
    if rotate:
        w.pages[0].rotate(rotate)
    if other_annot:
        w.add_annotation(0, DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Square"),
            NameObject("/Rect"): ArrayObject([FloatObject(10), FloatObject(10), FloatObject(50), FloatObject(50)]),
            NameObject("/NM"): TextStringObject("acrobat-1"),
        }))
    if password:
        w.encrypt(password)
    with open(path, "wb") as f:
        w.write(f)
    return path


def stamp(path, backup, **kw):
    args = dict(version=sp.file_version(path), page=1, x=300.0, y=400.0, mask_raw=MASK, name="青木",
                title="製造部第一製造課主任", date_str="'26.12.20", backup_dir=backup)
    args.update(kw)
    return sp.add_stamp(path, **args)


def annots(path, page=0):
    return [a.get_object() for a in PdfReader(path).pages[page].get("/Annots") or []]


def test_stamp_is_a_locked_printable_20mm_stamp(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf")
    nm = stamp(pdf, tmp_path / "bk")
    assert nm.startswith("dbb-stamp-")
    (a,) = annots(pdf)
    assert a["/Subtype"] == "/Stamp" and a["/NM"] == nm and a["/T"] == "青木"
    assert a["/F"] == 132
    assert "'26.12.20" in a["/Contents"] and "製造部第一製造課主任" in a["/Contents"]
    x1, y1, x2, y2 = (float(v) for v in a["/Rect"])
    assert abs((x2 - x1) - sp.STAMP_PT) < 0.01 and abs((y2 - y1) - sp.STAMP_PT) < 0.01
    assert abs((x1 + x2) / 2 - 300) < 0.01 and abs((y1 + y2) / 2 - 400) < 0.01
    form = a["/AP"]["/N"].get_object()
    img = form["/Resources"]["/XObject"]["/Im0"].get_object()
    assert img["/Width"] == sp.MASK_PX and img["/SMask"].get_object()["/Width"] == sp.MASK_PX
    assert img["/SMask"].get_object().get_data() == MASK


def test_output_keeps_the_original_bytes_in_front(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf")
    before = pdf.read_bytes()
    stamp(pdf, tmp_path / "bk")
    after = pdf.read_bytes()
    assert after.startswith(before) and len(after) > len(before)


def test_a3_and_a4_get_the_same_20mm(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", sizes=(A4, A3_LANDSCAPE))
    stamp(pdf, tmp_path / "bk", page=1)
    stamp(pdf, tmp_path / "bk", page=2, x=900.0)
    for i in (0, 1):
        (a,) = annots(pdf, i)
        x1, _y1, x2, _y2 = (float(v) for v in a["/Rect"])
        assert abs((x2 - x1) - sp.STAMP_PT) < 0.01


def test_rotated_page_gets_counter_rotation(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", rotate=90)
    stamp(pdf, tmp_path / "bk")
    (a,) = annots(pdf)
    assert [float(v) for v in a["/AP"]["/N"].get_object()["/Matrix"]] == [0, 1, -1, 0, 0, 0]
    assert sp.appearance_matrix(0) is None
    assert sp.appearance_matrix(-90) == (0, -1, 1, 0, 0, 0)


def test_other_annotations_are_kept(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", other_annot=True)
    nm = stamp(pdf, tmp_path / "bk")
    assert {str(a["/NM"]) for a in annots(pdf)} == {"acrobat-1", nm}
    assert sp.remove_stamp(pdf, nm, backup_dir=tmp_path / "bk") is True
    assert [str(a["/NM"]) for a in annots(pdf)] == ["acrobat-1"]


def test_remove_only_the_given_stamp_and_report_missing(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf")
    first = stamp(pdf, tmp_path / "bk")
    second = stamp(pdf, tmp_path / "bk", x=100.0)
    assert sp.remove_stamp(pdf, first, backup_dir=tmp_path / "bk") is True
    assert [str(a["/NM"]) for a in annots(pdf)] == [second]
    before = pdf.read_bytes()
    assert sp.remove_stamp(pdf, first, backup_dir=tmp_path / "bk") is False
    assert pdf.read_bytes() == before


def test_list_stamps_returns_only_board_stamps(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", sizes=(A4, A4), other_annot=True)
    nm = stamp(pdf, tmp_path / "bk", page=2)
    (s,) = sp.list_stamps(pdf)
    assert s["nm"] == nm and s["page"] == 2
    x1, y1, x2, y2 = s["rect"]
    assert x1 < x2 and y1 < y2


def test_backup_keeps_the_original_and_only_the_last_10(tmp_path):
    pdf = make_pdf(tmp_path / "回覧.pdf")
    original = pdf.read_bytes()
    bk = tmp_path / "bk"
    for i in range(12):
        stamp(pdf, bk, x=50.0 + i * 30)
    files = sorted(bk.iterdir())
    assert len(files) == 10 and all(f.name.startswith("回覧_") for f in files)
    assert not any(f.read_bytes() == original for f in files)  # 最初の2つは押し出された
    pdf2 = make_pdf(tmp_path / "別.pdf")
    stamp(pdf2, bk)
    assert pdf2.read_bytes().startswith(next(f for f in bk.iterdir() if f.name.startswith("別_")).read_bytes())


def test_external_change_is_refused(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf")
    old = sp.file_version(pdf)
    make_pdf(pdf, sizes=(A4, A4))  # 別の人が差し替えた
    changed = pdf.read_bytes()
    with pytest.raises(sp.StampError, match="更新") as e:
        stamp(pdf, tmp_path / "bk", version=old)
    assert e.value.code == 409 and pdf.read_bytes() == changed


def test_board_own_earlier_version_is_accepted(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf")
    v0 = sp.file_version(pdf)
    stamp(pdf, tmp_path / "bk", version=v0)
    stamp(pdf, tmp_path / "bk", version=v0, x=100.0)  # 別の端末が同じ表示から押した
    assert len(annots(pdf)) == 2


def test_two_threads_on_same_file_both_succeed(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf")
    v0 = sp.file_version(pdf)
    errors = []

    def run(x):
        try:
            stamp(pdf, tmp_path / "bk", version=v0, x=x)
        except Exception as e:  # noqa: BLE001 試験で失敗を集める
            errors.append(e)

    threads = [threading.Thread(target=run, args=(x,)) for x in (100.0, 400.0)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and len(annots(pdf)) == 2


def test_locked_file_keeps_original(tmp_path, monkeypatch):
    pdf = make_pdf(tmp_path / "a.pdf")
    before = pdf.read_bytes()

    def locked(src, dst):
        raise PermissionError(13, "使用中")

    monkeypatch.setattr(sp.os, "replace", locked)
    with pytest.raises(sp.StampError, match="開いているため") as e:
        stamp(pdf, tmp_path / "bk")
    assert e.value.code == 409
    assert pdf.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.pdf", "bk"]  # 仮ファイルは残らない


def test_encrypted_pdf_is_refused(tmp_path):
    pdf = make_pdf(tmp_path / "a.pdf", password="pw")
    with pytest.raises(sp.StampError, match="パスワード"):
        stamp(pdf, tmp_path / "bk")


@pytest.mark.parametrize("kw", [{"x": -100.0}, {"y": 5000.0}, {"page": 2}, {"page": 0}])
def test_outside_the_page_is_refused(tmp_path, kw):
    pdf = make_pdf(tmp_path / "a.pdf")
    before = pdf.read_bytes()
    with pytest.raises(sp.StampError) as e:
        stamp(pdf, tmp_path / "bk", **kw)
    assert e.value.code == 400 and pdf.read_bytes() == before


def test_decode_mask_checks_size_and_content():
    assert sp.decode_mask(zlib.compress(MASK)) == MASK
    for raw in (b"not zlib", zlib.compress(MASK[:-1]), zlib.compress(MASK + b"\0"), zlib.compress(bytes(len(MASK)))):
        with pytest.raises(sp.StampError) as e:
            sp.decode_mask(raw)
        assert e.value.code == 400
```

- [ ] **Step 2: 失敗することを確かめる**

Run: `"$PY" -m pytest tests/test_stamp_pdf.py -q`
Expected: FAIL（`ModuleNotFoundError: No module named 'stamp_pdf'`）

- [ ] **Step 3: stamp_pdf.py を書く**

```python
"""日付印を PDF にスタンプ注釈として書き込む・外す（pypdf の追記保存）。

元の中身はそのまま残し、末尾に注釈だけを足す。書く前に控えを取り、仮のファイルに書いてから置き換える。
"""
import io
import os
import re
import secrets
import threading
import zlib
from datetime import datetime, timedelta
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, FloatObject, NameObject, NumberObject, TextStringObject

STAMP_PT = 20.0 * 72 / 25.4  # 直径20mm（Acrobat の日付印と同じ）
MASK_PX = 472  # 20mm を約600dpiで描いた印の絵
NM_PREFIX = "dbb-stamp-"  # 掲示板が押した印の目印（/NM）
FLAGS = 4 | 128  # 印刷する + ロック
BACKUP_KEEP = 10
_BACKUP_TAIL = re.compile(r"_\d{8}_\d{6}_\d{6}\.pdf")
_MATRIX = {90: (0, 1, -1, 0, 0, 0), 180: (-1, 0, 0, -1, 0, 0), 270: (0, -1, 1, 0, 0, 0)}

_guard = threading.Lock()
_locks = {}  # ファイル → そのファイルへの書き込みの順番待ち
_produced = {}  # ファイル → {掲示板が書いた後の版: 書く前の版}（別の端末が同じ表示から押しても通すため）


class StampError(Exception):
    def __init__(self, message, code=409):
        super().__init__(message)
        self.code = code


def file_version(path):
    st = Path(path).stat()
    return f"{st.st_mtime_ns}-{st.st_size}"


def appearance_matrix(rotate):
    """回転したページでも印が正立して見えるよう、見た目を逆向きに回す行列。回転なしは None。"""
    return _MATRIX.get(int(rotate or 0) % 360)


def decode_mask(raw):
    d = zlib.decompressobj()
    try:
        data = d.decompress(raw, MASK_PX * MASK_PX + 1)
    except zlib.error:
        raise StampError("印の絵が壊れています", 400) from None
    if len(data) != MASK_PX * MASK_PX or d.unconsumed_tail or not d.eof:
        raise StampError("印の絵の大きさが違います", 400)
    if not any(data):
        raise StampError("印の絵が空です", 400)
    return data


def _key(path):
    return os.path.normcase(os.path.abspath(path))


def _lock_for(key):
    with _guard:
        return _locks.setdefault(key, threading.Lock())


def _accepts(key, current, version):
    seen = set()
    v = current
    while v is not None and v not in seen:
        if v == version:
            return True
        seen.add(v)
        v = _produced.get(key, {}).get(v)
    return False


def _read(path):
    try:
        current = file_version(path)
        return path.read_bytes(), current
    except OSError as e:
        raise StampError(f"PDF を読めません（{e.strerror or e}）") from None


def _open(data):
    try:
        reader = PdfReader(io.BytesIO(data))
        encrypted = reader.is_encrypted
    except Exception as e:  # 壊れた PDF では pypdf が色々な例外を出す。理由は呼び出し側のログに残る
        raise StampError("この PDF は読めないため押せません") from e
    if encrypted:
        raise StampError("パスワード付きの PDF には押せません")
    return PdfWriter(clone_from=reader, incremental=True)


def _numbers(*values):
    return ArrayObject(FloatObject(v) for v in values)


def _image(raw, colorspace, smask=None):
    img = DecodedStreamObject()
    img.set_data(raw)
    img.update({
        NameObject("/Type"): NameObject("/XObject"),
        NameObject("/Subtype"): NameObject("/Image"),
        NameObject("/Width"): NumberObject(MASK_PX),
        NameObject("/Height"): NumberObject(MASK_PX),
        NameObject("/ColorSpace"): NameObject(colorspace),
        NameObject("/BitsPerComponent"): NumberObject(8),
    })
    if smask is not None:
        img[NameObject("/SMask")] = smask
    return img.flate_encode()


def _pdf_date(now):
    off = now.astimezone().utcoffset() or timedelta(0)
    minutes = int(off.total_seconds() // 60)
    sign = "+" if minutes >= 0 else "-"
    minutes = abs(minutes)
    return f"D:{now:%Y%m%d%H%M%S}{sign}{minutes // 60:02d}'{minutes % 60:02d}'"


def _annotation(writer, x, y, mask_raw, rotate, nm, name, title, date_str, now):
    s = STAMP_PT
    smask_ref = writer._add_object(_image(mask_raw, "/DeviceGray"))
    img_ref = writer._add_object(_image(bytes((255, 0, 0)) * (MASK_PX * MASK_PX), "/DeviceRGB", smask_ref))
    form = DecodedStreamObject()
    form.set_data(f"q {s:.4f} 0 0 {s:.4f} 0 0 cm /Im0 Do Q".encode("ascii"))
    form.update({
        NameObject("/Type"): NameObject("/XObject"),
        NameObject("/Subtype"): NameObject("/Form"),
        NameObject("/BBox"): _numbers(0, 0, s, s),
        NameObject("/Resources"): DictionaryObject({NameObject("/XObject"): DictionaryObject({NameObject("/Im0"): img_ref})}),
    })
    matrix = appearance_matrix(rotate)
    if matrix:
        form[NameObject("/Matrix")] = _numbers(*matrix)
    form_ref = writer._add_object(form)
    when = TextStringObject(_pdf_date(now))
    return DictionaryObject({
        NameObject("/Type"): NameObject("/Annot"),
        NameObject("/Subtype"): NameObject("/Stamp"),
        NameObject("/Rect"): _numbers(x - s / 2, y - s / 2, x + s / 2, y + s / 2),
        NameObject("/AP"): DictionaryObject({NameObject("/N"): form_ref}),
        NameObject("/F"): NumberObject(FLAGS),
        NameObject("/T"): TextStringObject(name),
        NameObject("/Contents"): TextStringObject(f"日付印 {name} {date_str} {title}".strip()),
        NameObject("/NM"): TextStringObject(nm),
        NameObject("/M"): when,
        NameObject("/CreationDate"): when,
        NameObject("/Name"): NameObject("/DBBDateStamp"),
        NameObject("/C"): _numbers(1, 0, 0),
    })


def _unlink(p):
    try:
        p.unlink()
    except OSError:
        pass


def _backup(path, data, folder, now):
    try:
        folder.mkdir(parents=True, exist_ok=True)
        dest = folder / f"{path.stem}_{now:%Y%m%d_%H%M%S_%f}.pdf"
        while dest.exists():  # 同じ時刻に2回押したとき
            now += timedelta(microseconds=1)
            dest = folder / f"{path.stem}_{now:%Y%m%d_%H%M%S_%f}.pdf"
        dest.write_bytes(data)
        mine = sorted(p for p in folder.iterdir()
                      if p.name.startswith(path.stem) and _BACKUP_TAIL.fullmatch(p.name[len(path.stem):]))
        for old in mine[:-BACKUP_KEEP]:
            old.unlink()
    except OSError as e:
        raise StampError(f"押印前の控えを作れないため、やめました（{e.strerror or e}）") from None


def _save(path, key, original, current, writer, backup_dir, now):
    buf = io.BytesIO()
    writer.write(buf)
    out = buf.getvalue()
    if not out.startswith(original):
        raise StampError("元の中身を残したまま保存できなかったため、やめました")
    _backup(path, original, Path(backup_dir), now)
    tmp = path.with_name(f"~{path.stem}.{secrets.token_hex(4)}.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(out)
            f.flush()
            os.fsync(f.fileno())
    except OSError as e:
        _unlink(tmp)
        raise StampError(f"PDF のフォルダに書き込めません（{e.strerror or e}）") from None
    try:
        if file_version(path) != current:
            raise StampError("PDF が更新されています。表示し直してから押してください")
        os.replace(tmp, path)
    except PermissionError:
        _unlink(tmp)
        raise StampError("ほかの人がこの PDF を開いているため押せません。閉じてから押してください") from None
    except BaseException:
        _unlink(tmp)
        raise
    _produced.setdefault(key, {})[file_version(path)] = current


def add_stamp(path, *, version, page, x, y, mask_raw, name, title, date_str, backup_dir, now=None):
    path = Path(path)
    now = now or datetime.now()
    key = _key(path)
    with _lock_for(key):
        data, current = _read(path)
        if not _accepts(key, current, version):
            raise StampError("PDF が更新されています。表示し直してから押してください")
        writer = _open(data)
        if not (isinstance(page, int) and 1 <= page <= len(writer.pages)):
            raise StampError("ページの番号が正しくありません", 400)
        target = writer.pages[page - 1]
        box = target.cropbox
        left, right = sorted((float(box.left), float(box.right)))
        bottom, top = sorted((float(box.bottom), float(box.top)))
        if not (left <= x <= right and bottom <= y <= top):
            raise StampError("ページの外には押せません", 400)
        nm = NM_PREFIX + secrets.token_hex(8)
        writer.add_annotation(page - 1, _annotation(writer, x, y, mask_raw, target.rotation, nm, name, title, date_str, now))
        _save(path, key, data, current, writer, backup_dir, now)
        return nm


def remove_stamp(path, nm, *, backup_dir, now=None):
    path = Path(path)
    now = now or datetime.now()
    key = _key(path)
    with _lock_for(key):
        data, current = _read(path)
        writer = _open(data)
        for page in writer.pages:
            annots = page.get("/Annots")
            if annots is None:
                continue
            arr = annots.get_object()
            for i, a in enumerate(arr):
                if str(a.get_object().get("/NM", "")) == nm:
                    del arr[i]
                    _save(path, key, data, current, writer, backup_dir, now)
                    return True
        return False


def list_stamps(path):
    try:
        reader = PdfReader(path)
        if reader.is_encrypted:
            return []
        out = []
        for i, page in enumerate(reader.pages, 1):
            for a in page.get("/Annots") or []:
                obj = a.get_object()
                nm = str(obj.get("/NM", ""))
                if obj.get("/Subtype") == "/Stamp" and nm.startswith(NM_PREFIX):
                    x1, y1, x2, y2 = (float(v) for v in obj["/Rect"])
                    out.append({"nm": nm, "page": i, "rect": [min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2)]})
        return out
    except OSError:
        raise
    except Exception as e:  # 壊れた PDF
        raise StampError("この PDF は読めないため押せません") from e
```

- [ ] **Step 4: テストが通ることを確かめる**

Run: `"$PY" -m pytest tests/test_stamp_pdf.py -q`
Expected: 全件 PASS。
失敗したら、pypdf 7.3.0 の実際の振る舞い（`PdfWriter(clone_from=…, incremental=True)`・`flate_encode()` が辞書の項目を引き継ぐか・`page.rotation`・追記で `/Annots` の変更が書かれるか）を、`.venv/Lib/site-packages/pypdf` の該当コードを読んで確かめてから直す。同じ系統の直しを2回失敗したら止めて報告する。

- [ ] **Step 5: わざと壊して、テストが落ちることを確かめる**

`_save` の `if not out.startswith(original):` の行を一時的に `if False:` にし、`FLAGS` を `4` にして `"$PY" -m pytest tests/test_stamp_pdf.py -q` → `test_stamp_is_a_locked_printable_20mm_stamp` が FAIL することを確かめ、元に戻して再び全件 PASS を確かめる。

- [ ] **Step 6: 全体のテスト**

Run: `"$PY" -m pytest -q`
Expected: 全件 PASS

- [ ] **Step 7: コミット（許可を得てから）**

```bash
git add stamp_pdf.py tests/test_stamp_pdf.py
git commit -m "Add stamp_pdf to append date stamp annotations safely"
```

---

### Task 3: 試作の確認（実物のビューア・Acrobat）— 判断の関門

この Task の結果しだいで、残りを進めるかを決める。プロジェクトの中にはファイルを作らない。

**Files:**
- Create（scratchpad）: `proto_make.py`、`proto_measure.py`

**Interfaces:**
- Consumes: `stamp_pdf.add_stamp`（Task 2）

- [ ] **Step 1: 見本の PDF に印を押すスクリプトを書く**

`<scratchpad>\proto_make.py`（Write ツールで書く）:

```python
"""試作: A4 縦・A3 横・A4（/Rotate 90）・Acrobat の印の代わりの注釈付き、の4つに印を押す。
印の絵は、円と左上の四角（向きが分かる目印）。使い方: python proto_make.py <worktree> <出力フォルダ>"""
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]) / "tests"))
import stamp_pdf as sp  # noqa: E402
from test_stamp_pdf import A3_LANDSCAPE, A4, make_pdf  # noqa: E402

out = Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
n = sp.MASK_PX
c = (n - 1) / 2
mask = bytearray(n * n)
for yy in range(n):
    for xx in range(n):
        d = ((xx - c) ** 2 + (yy - c) ** 2) ** 0.5
        if 228 <= d <= 236 or (90 <= xx <= 160 and 90 <= yy <= 160):
            mask[yy * n + xx] = 255
mask = bytes(mask)
cases = {
    "a4.pdf": dict(sizes=(A4,)),
    "a3.pdf": dict(sizes=(A3_LANDSCAPE,)),
    "rot90.pdf": dict(sizes=(A4,), rotate=90),
    "other_annot.pdf": dict(sizes=(A4,), other_annot=True),
}
for name, kw in cases.items():
    p = make_pdf(out / name, **kw)
    sp.add_stamp(p, version=sp.file_version(p), page=1, x=200.0, y=300.0, mask_raw=mask, name="青木",
                 title="製造部第一製造課主任", date_str="'26.12.20", backup_dir=out / "bk")
    print("押しました:", p)
```

Run: `"$PY" "<scratchpad>/proto_make.py" "<worktree>" "<scratchpad>/proto"`
Expected: 4行の「押しました」。

- [ ] **Step 2: 実寸（20mm）を測る**

`proto_measure.py`（facility-logbook の venv の PyMuPDF を使う。プロジェクトには入れない）:

```python
"""PDF を 300dpi で絵にして、赤い画素の範囲から印の大きさ（mm）を測り、PNG も保存する。"""
import sys
from pathlib import Path

import fitz

sys.stdout.reconfigure(encoding="utf-8")
for p in sorted(Path(sys.argv[1]).glob("*.pdf")):
    page = fitz.open(p)[0]
    pix = page.get_pixmap(dpi=300)
    pix.save(str(p.with_suffix(".png")))
    xs, ys = [], []
    s = pix.samples
    for y in range(pix.height):
        row = y * pix.stride
        for x in range(pix.width):
            r, g, b = s[row + x * pix.n], s[row + x * pix.n + 1], s[row + x * pix.n + 2]
            if r > 200 and g < 80 and b < 80:
                xs.append(x)
                ys.append(y)
    mm = 25.4 / 300
    print(p.name, f"幅 {(max(xs) - min(xs) + 1) * mm:.2f}mm 高さ {(max(ys) - min(ys) + 1) * mm:.2f}mm")
```

Run: `<facility-logbook の venv の python> "<scratchpad>/proto_measure.py" "<scratchpad>/proto"`
Expected: 4つとも幅・高さ 19.8〜20.2mm。PNG を Read で開き、rot90 の向き（左上の四角が、見た目で左上にある）と、other_annot に四角の注釈が残っていることを目で確かめる。

- [ ] **Step 3: 掲示板の画面（PDF.js）で見る**

scratchpad に確認用の掲示板フォルダを作る（本番データに触れない）: `<scratchpad>/board_check/` に `config.json`（`{"documents": {"buttons": [{"label": "回覧", "folder": "<scratchpad>/proto"}]}}`）を置き、`create_app("<scratchpad>/board_check")` を waitress で 127.0.0.1:5199 に立てる小さなスクリプトを `run_in_background` で動かす。Edge headless（manual-screenshots スキルの手順）で開き、文書「回覧」→ 各 PDF を1枚表示にして撮る。印が出ていること・向きが Step 2 と同じことを目で確かめる。

- [ ] **Step 4: Edge の PDF 表示で見る**

Edge headless で `file:///<scratchpad>/proto/a4.pdf#page=1&zoom=page-fit` を開いて撮る（about:blank を挟んで開き直す）。印が出ていることを確かめる。

- [ ] **Step 5: Acrobat で見る・開いている間の置き換えを試す**

先に `tasklist | findstr /i acrobat` で Acrobat が動いていないか確かめる。動いていたら、ユーザーが使っている可能性があるので、使ってよいか聞いてから進める。
1. ユーザーに「Acrobat で `<scratchpad>\proto\a4.pdf` を開いてよいか」を聞き、許可を得て `start "" "<scratchpad>\proto\a4.pdf"` で開く。
2. computer-use（Acrobat の窓を撮るため、request_access で許可を得る）で、印が見えること・注釈を選んでロックの表示（プロパティの「ロック」）を確かめる。
3. 開いたまま、次を実行して置き換えが止められるかを試す:

```
"$PY" -c "import stamp_pdf as sp, sys; from pathlib import Path; p=Path(sys.argv[1]); m=bytes([255])*(472*472); print(sp.add_stamp(p, version=sp.file_version(p), page=1, x=400.0, y=600.0, mask_raw=m, name='試験', title='', date_str=\"'26.12.20\", backup_dir=p.parent/'bk'))" "<scratchpad>/proto/a4.pdf"
```

Expected: `StampError: ほかの人がこの PDF を開いているため押せません…`。
4. ユーザーに Acrobat を閉じてもらう（こちらで終了させない）。

- [ ] **Step 6: 結果を報告して判断をもらう**

次の表をユーザーに見せる:

| 確かめたこと | 結果 |
|---|---|
| 実寸20mm（A4・A3・回転） | |
| 回転ページで正立 | |
| ほかの注釈が残る | |
| 掲示板（PDF.js）で見える | |
| Edge で見える | |
| Acrobat で見える・ロック | |
| Acrobat で開いている間は置き換えが止まる | |

全部よければ Task 4 へ進む。どれかがだめなら、ここで止め、原因と番号付きの選択肢（3つ以内、推奨を先頭）を出してユーザーに選んでもらう（例: 置き換えが止まらない場合「1) 書く前に排他で開けるかを試して、開けなければ押さない（推奨） 2) そのまま進めて説明書で注意する 3) 写しの形に戻す」）。

---

### Task 4: 押印者 CSV とカードの受け渡し（stamp.py）

**Files:**
- Create: `stamp.py`
- Test: `tests/test_stamp.py`

**Interfaces:**
- Produces:
  - `CARD_TTL = 60`、`SESSION_TTL = 60`
  - `normalize_card(value) -> str | None`（大文字16進 8〜32桁。空白・コロン・ハイフンは除く）
  - `date_text(d: date) -> str`（`'26.12.20`）
  - `class Users(path_func)`: `.get(card) -> {"name", "title"} | None`、`.warnings: list[str]`
  - `class CardDesk(clock=time.monotonic)`: `.tap(ip, card)`、`.take(ip) -> card | None`、`.active(ip, touch=True) -> card | None`、`.peek(ip) -> card | None`、`.end(ip)`
  - `client_key(remote_addr, own: set) -> str`（自分自身は `"self"`）、`own_addresses() -> set[str]`

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_stamp.py`:

```python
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
```

- [ ] **Step 2: 失敗することを確かめる**

Run: `"$PY" -m pytest tests/test_stamp.py -q`
Expected: FAIL（`ModuleNotFoundError: No module named 'stamp'`）

- [ ] **Step 3: stamp.py を書く**

```python
"""日付印: 押印者の CSV、カードの受け渡し（かざした PC の IP ごと。メモリだけ）、印の日付の文字。"""
import csv
import re
import socket
import threading
import time
from pathlib import Path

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
        with open(path, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f))
        for n, row in enumerate(rows[1:], 2):
            if not row or all(not c.strip() for c in row):
                continue
            if len(row) < 3:
                warnings.append(f"{n}行目: 列が足りません（カード番号,苗字,所属・役職）")
                continue
            card, name, title = normalize_card(row[0]), row[1].strip(), row[2].strip()
            if not card:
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
                    self._data, self.warnings = {}, [f"押印者の CSV が見つかりません: {path}"]
                else:
                    try:
                        self._data, self.warnings = self._load(path)
                    except (OSError, UnicodeDecodeError, csv.Error) as e:
                        self._data, self.warnings = {}, [f"押印者の CSV を読めません: {path}（{e}）"]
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

    def take(self, ip):
        """画面からの問い合わせ。新しくかざされていれば押印中にする（時間は延ばさない）。"""
        now = self._clock()
        with self._lock:
            t = self._tapped.pop(ip, None)
            if t and now - t[1] <= CARD_TTL:
                self._session[ip] = [t[0], now]
            s = self._alive(ip, now)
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
```

- [ ] **Step 4: テストが通ることを確かめる**

Run: `"$PY" -m pytest tests/test_stamp.py -q`
Expected: 全件 PASS

- [ ] **Step 5: コミット（許可を得てから）**

```bash
git add stamp.py tests/test_stamp.py
git commit -m "Add stamp users CSV and per-IP card handoff"
```

---

### Task 5: 設定の2項目（押印者の CSV・押印前の控えのフォルダ）

**Files:**
- Modify: `config.py`（`DEFAULTS` 37〜42行付近、`load_config` 202〜207行付近、`clean_admin_settings` 379〜392行付近、`save_admin_settings` 516〜517行）
- Modify: `app.py`（`_changed_groups` 211〜212行、`build_runtime` 270〜282行、`api_get_admin_settings` 468〜474行）
- Modify: `migrate.py:49-50`
- Modify: `static/board.html`（ホワイトボードの hint の 338行の次）
- Modify: `static/js/admin-settings.js`（113〜119行・199〜205行）
- Test: `tests/test_stamp_settings.py`

**Interfaces:**
- Produces: `cfg["stamp_users_file"]`（既定 `data/stamp_users.csv`）、`cfg["stamp_backup_folder"]`（既定 `data/stamp_backups`）、`rt().stamp_users_file: Path`、`rt().stamp_backup_dir: Path`。画面の入力欄 `#stamp-users-file`・`#stamp-backup-folder`・ボタン `#card-check`・`#card-check-result`・`#card-reader-address`（Task 8 で使う）。

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_stamp_settings.py`:

```python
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
```

- [ ] **Step 2: 失敗することを確かめる**

Run: `"$PY" -m pytest tests/test_stamp_settings.py -q`
Expected: FAIL（`KeyError: 'stamp_users_file'` など）

- [ ] **Step 3: config.py を直す**

`DEFAULTS` の `"whiteboard_idle_seconds": 180,` の次に:

```python
    "stamp_users_file": "data/stamp_users.csv",
    "stamp_backup_folder": "data/stamp_backups",
```

`load_config` の `take(user, "whiteboard_idle_seconds", …)` の次に:

```python
    take(user, "stamp_users_file", "stamp_users_file", _file_path, cfg)
    take(user, "stamp_backup_folder", "stamp_backup_folder", _path, cfg)
```

`clean_admin_settings` の `custom_holidays_file` の処理（379〜388行）の次に:

```python
    if "stamp_users_file" in body:
        path = body["stamp_users_file"]
        if not isinstance(path, str):
            raise ValueError("押印者の CSV は文字で入力してください")
        path = path.strip() or DEFAULTS["stamp_users_file"]  # 空欄は既定の場所
        if _path(path) is _BAD:
            raise ValueError(f"押印者の CSV を正しく入力してください（{MAX_PATH}文字以内）")
        if _file_path(path) is _BAD:
            raise ValueError("押印者の CSV に「..」は使えません")
        clean["stamp_users_file"] = path
```

フォルダの一覧（389〜390行の tuple）に `("stamp_backup_folder", "押印前の控えのフォルダ")` を足す。
`save_admin_settings` の 516〜517行の key の tuple に `"stamp_users_file", "stamp_backup_folder"` を足す。

- [ ] **Step 4: app.py を直す**

`_changed_groups` の 211〜212行の tuple に `("stamp_users_file", "押印者のCSV"), ("stamp_backup_folder", "押印前の控えのフォルダ")` を足す。
`build_runtime` の `holidays_label=…,` の次に:

```python
            stamp_users_file=_resolve(base, cfg["stamp_users_file"]),
            stamp_backup_dir=_resolve(base, cfg["stamp_backup_folder"]),
```

`api_get_admin_settings` の `"constructions_folder": cfg["constructions_folder"],` の次に:

```python
                "stamp_users_file": cfg["stamp_users_file"],
                "stamp_backup_folder": cfg["stamp_backup_folder"],
```

- [ ] **Step 5: migrate.py を直す**

49〜50行の tuple の最後に `"stamp_users_file", "stamp_backup_folder"` を足す。

- [ ] **Step 6: テストが通ることを確かめる**

Run: `"$PY" -m pytest tests/test_stamp_settings.py -q`
Expected: 全件 PASS

- [ ] **Step 7: 設定の窓（HTML・JS）に足す**

`static/board.html` の 338行（ホワイトボードの hint）の次に:

```html
        <p class="setting-title">日付印</p>
        <div class="field-line">
          <label for="stamp-users-file">押印者の CSV</label>
          <input id="stamp-users-file" class="f-folder" type="text" maxlength="260" placeholder="空欄=data/stamp_users.csv">
        </div>
        <div class="field-line">
          <label for="stamp-backup-folder">押印前の控えのフォルダ</label>
          <input id="stamp-backup-folder" class="f-folder" type="text" maxlength="260" placeholder="空欄=data/stamp_backups">
        </div>
        <div class="field-line">
          <button id="card-check" class="opt" type="button">カード番号を調べる</button>
          <span id="card-check-result" class="card-check-result"></span>
        </div>
        <p class="hint">CSV は「カード番号,苗字,所属・役職」の3列で、1行目は見出しです（UTF-8 で保存）。カード番号は［カード番号を調べる］を押してから、この端末のリーダーにかざすと出ます。カード読み取りの設定.bat に入れるアドレス: <span id="card-reader-address"></span></p>
```

`static/js/admin-settings.js` の 119行（`constructions-folder` を入れる行）の次に:

```js
    $("stamp-users-file").value = s.stamp_users_file || "";
    $("stamp-backup-folder").value = s.stamp_backup_folder || "";
```

205行（`constructions_folder: …`）の次に:

```js
      stamp_users_file: $("stamp-users-file").value.trim(),
      stamp_backup_folder: $("stamp-backup-folder").value.trim(),
```

- [ ] **Step 8: 全体のテスト**

Run: `"$PY" -m pytest -q` と `node --test tests/js/*.test.mjs`
Expected: 全件 PASS

- [ ] **Step 9: コミット（許可を得てから）**

```bash
git add config.py app.py migrate.py static/board.html static/js/admin-settings.js tests/test_stamp_settings.py
git commit -m "Add settings for stamp users CSV and stamp backup folder"
```

---

### Task 6: 記録の表と API（board_db.py・stamp_api.py）

**Files:**
- Modify: `board_db.py`（`SCHEMA` の最後、クラスの最後にメソッド3つ）
- Create: `stamp_api.py`
- Modify: `app.py`（import と `return app` の直前）
- Test: `tests/test_stamp_api.py`

**Interfaces:**
- Consumes: `stamp_pdf`（Task 2）、`stamp`（Task 4）、`rt().stamp_users_file`・`rt().stamp_backup_dir`（Task 5）
- Produces（画面が使う。Task 8）:
  - `POST /api/card` `{"card": "<番号>"}` → `{"ok": true}`（400: 形が違う）
  - `GET /api/card/me` → `{"user": {"name", "title"} | null, "unknown": "<番号>" | null, "date": "'26.12.20"}`
  - `POST /api/card/end` → `{"ok": true}`
  - `GET /api/card/peek` → `{"ip", "card", "user", "warnings"}`
  - `GET /api/stamps?doc=<番号>&file=<名前>` → `{"version", "stamps": [{"nm", "page", "rect", "name", "mine"}]}`
  - `POST /api/stamps` `{"doc", "file", "version", "page", "x", "y", "mask"}` → `{"ok": true, "nm"}`（401: カードなし・未登録、404: 文書なし、400・409: StampError）
  - `POST /api/stamps/delete` `{"doc", "file", "nm"}` → `{"ok": true, "removed": bool}`（401、403: 本人の印ではない）
  - `BoardDB.add_stamp_record(**fields)`、`BoardDB.stamp_records(nms) -> {nm: dict}`、`BoardDB.mark_stamp_deleted(nm, when)`

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_stamp_api.py`:

```python
import base64
import zlib
from datetime import date

from pypdf import PdfReader

import stamp_pdf as sp
from app import create_app
from test_stamp_pdf import make_pdf

CARD = "0123456789ABCDEF"
OTHER = "1111111122222222"
LAN_A = {"REMOTE_ADDR": "192.168.1.20"}
LAN_B = {"REMOTE_ADDR": "192.168.1.30"}
MASK = base64.b64encode(zlib.compress(bytes([255]) * (sp.MASK_PX * sp.MASK_PX))).decode()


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
    body = {"doc": 0, "file": "回覧.pdf", "version": info(c, env)["version"], "page": 1, "x": 300.0, "y": 400.0, "mask": MASK}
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


def test_unknown_card_and_bad_number(tmp_path):
    c, _ = setup(tmp_path)
    assert c.post("/api/card", json={"card": "xyz"}, environ_base=LAN_A).status_code == 400
    me = sign_in(c, card="9999999999999999")
    assert me["user"] is None and me["unknown"] == "9999999999999999"
    r = press(c)
    assert r.status_code == 401 and "登録されていない" in r.get_json()["error"]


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
    assert press(c, mask="@@@").status_code == 400
    assert press(c, mask=base64.b64encode(b"x").decode()).status_code == 400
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
```

- [ ] **Step 2: 失敗することを確かめる**

Run: `"$PY" -m pytest tests/test_stamp_api.py -q`
Expected: FAIL（`/api/card` が 404 など）

- [ ] **Step 3: board_db.py に表とメソッドを足す**

`SCHEMA` の最後（`checked_genres` の表の後）に:

```sql
CREATE TABLE IF NOT EXISTS stamps(
    id INTEGER PRIMARY KEY AUTOINCREMENT, nm TEXT NOT NULL UNIQUE, doc_label TEXT NOT NULL, file TEXT NOT NULL,
    page INTEGER NOT NULL, card TEXT NOT NULL, name TEXT NOT NULL, title TEXT NOT NULL,
    stamped_at TEXT NOT NULL, ip TEXT NOT NULL, deleted_at TEXT);
```

クラス `BoardDB` の最後に:

```python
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
```

- [ ] **Step 4: stamp_api.py を書く**

```python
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
        card = desk.take(me())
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
```

- [ ] **Step 5: app.py から登録する**

import の並び（`import whiteboard as wb` の次）に:

```python
from stamp_api import register_stamp_routes
```

`return app`（893行）の直前に:

```python
    def doc_target(idx):
        r = rt()
        return (r.doc_dirs[idx], r.doc_buttons[idx]["label"]) if 0 <= idx < len(r.doc_dirs) else None

    register_stamp_routes(app, rt=rt, db=db, bad=bad, json_body=json_body, today_func=today_func, doc_target=doc_target)
```

- [ ] **Step 6: テストが通ることを確かめる**

Run: `"$PY" -m pytest tests/test_stamp_api.py -q`
Expected: 全件 PASS

- [ ] **Step 7: 全体のテストと行数**

Run: `"$PY" -m pytest -q` と `wc -l app.py`
Expected: 全件 PASS、app.py は1000行未満

- [ ] **Step 8: コミット（許可を得てから）**

```bash
git add board_db.py stamp_api.py app.py tests/test_stamp_api.py
git commit -m "Add card and stamp APIs with per-IP sessions and owner-only erase"
```

---

### Task 7: 印の配置計算（stamp-core.mjs）

**Files:**
- Create: `static/js/stamp-core.mjs`
- Test: `tests/js/stamp-core.test.mjs`

**Interfaces:**
- Produces: `STAMP_MM`、`LINE_MM`、`R_MM`、`BAND_MM`、`MASK_PX`、`STAMP_PT`、`chordHalf(y)`、`layoutStamp({nameW, dateW, titleW}) -> {name, date, title}`（各 `{size, y, squeeze}`、単位 mm、y は中心から下向きが正）、`hitStamp(stamps, page, x, y) -> stamp | null`、`toBase64(Uint8Array) -> string`

- [ ] **Step 1: 失敗するテストを書く**

`tests/js/stamp-core.test.mjs`:

```js
import test from "node:test";
import assert from "node:assert/strict";
import { R_MM, BAND_MM, MASK_PX, STAMP_PT, chordHalf, layoutStamp, hitStamp, toBase64 } from "../../static/js/stamp-core.mjs";

const fits = row => row.size * row.w1 * row.squeeze <= 2 * (chordHalf(Math.abs(row.y) + row.size / 2) - 0.5) + 1e-6;

function check(widths) {
  const lay = layoutStamp(widths);
  for (const [k, w1] of [["name", widths.nameW], ["date", widths.dateW], ["title", widths.titleW]]) {
    assert.ok(fits({ ...lay[k], w1 }), `${k} が円からはみ出す`);
    assert.ok(lay[k].size >= 1.4 - 1e-9, `${k} が小さすぎる`);
  }
  assert.ok(lay.name.y < -BAND_MM && lay.title.y > BAND_MM && lay.date.y === 0);
  assert.ok(Math.abs(lay.name.y) - lay.name.size / 2 >= BAND_MM - 1e-9, "苗字が横線にかかる");
  assert.ok(lay.title.y - lay.title.size / 2 >= BAND_MM - 1e-9, "所属が横線にかかる");
  return lay;
}

test("寸法: 直径20mm・PDF では 56.69pt・絵は472画素", () => {
  assert.equal(MASK_PX, 472);
  assert.ok(Math.abs(STAMP_PT - 56.6929) < 1e-3);
  assert.ok(Math.abs(chordHalf(0) - R_MM) < 1e-9);
  assert.equal(chordHalf(R_MM + 1), 0);
});

test("短い苗字は最大の大きさで、上の段の真ん中に入る", () => {
  const lay = check({ nameW: 2, dateW: 4.6, titleW: 3 });
  assert.equal(lay.name.size, 4);
  assert.ok(Math.abs(lay.name.y + (R_MM + BAND_MM) / 2) < 1e-9);
  assert.equal(lay.date.size, 3.6);
});

test("長い所属・役職（10文字）は縮めて収める", () => {
  const lay = check({ nameW: 2, dateW: 4.6, titleW: 10 });
  assert.ok(lay.title.size < 3.2 && lay.title.squeeze === 1);
});

test("とても長い所属（30文字）は最小の大きさで横に詰める", () => {
  const lay = check({ nameW: 2, dateW: 4.6, titleW: 30 });
  assert.equal(lay.title.size, 1.4);
  assert.ok(lay.title.squeeze < 1);
});

test("当たり判定: 同じページで枠の中、重なりは後から押した印", () => {
  const a = { nm: "a", page: 1, rect: [0, 0, 50, 50] };
  const b = { nm: "b", page: 1, rect: [40, 40, 90, 90] };
  assert.equal(hitStamp([a, b], 1, 45, 45), b);
  assert.equal(hitStamp([a, b], 1, 10, 10), a);
  assert.equal(hitStamp([a, b], 2, 10, 10), null);
  assert.equal(hitStamp([a, b], 1, 95, 95), null);
});

test("Base64 は Node の Buffer と同じ（大きいものも）", () => {
  const bytes = new Uint8Array(100000).map((_, i) => (i * 7) % 256);
  assert.equal(toBase64(bytes), Buffer.from(bytes).toString("base64"));
});
```

- [ ] **Step 2: 失敗することを確かめる**

Run: `node --test tests/js/stamp-core.test.mjs`
Expected: FAIL（`Cannot find module …stamp-core.mjs`）

- [ ] **Step 3: stamp-core.mjs を書く**

```js
// 日付印の寸法と配置の計算（画面に依存しない部分）。単位は mm、y は印の中心から下向きが正
export const STAMP_MM = 20; // 直径（Acrobat の日付印と同じ）
export const LINE_MM = 0.35; // 線の太さ
export const R_MM = (STAMP_MM - LINE_MM) / 2; // 円の線の中心までの半径
export const BAND_MM = 3; // 横線は中心から上下 3mm（間隔 6mm）
export const MASK_PX = 472; // 20mm を約600dpiで描く
export const STAMP_PT = (STAMP_MM * 72) / 25.4; // PDF 上の長さ
const GAP_MM = 0.4; // 横線と文字のすき間
const SIDE_MM = 0.5; // 円と文字の左右のすき間
const MIN_MM = 1.4; // これより小さくはしない（入らなければ横に詰める）
const STEP_MM = 0.05;
const MIDDLE = (R_MM + BAND_MM) / 2; // 上下の段の真ん中

export function chordHalf(y) {
  const v = R_MM * R_MM - y * y;
  return v > 0 ? Math.sqrt(v) : 0;
}

const room = edge => 2 * (chordHalf(edge) - SIDE_MM);

// w1: 文字の大きさ 1 のときの横幅。centers: 大きさ s のときの文字の中心の候補（前ほど優先）
function fitRow(w1, maxMm, centers) {
  for (let s = maxMm; s >= MIN_MM - 1e-9; s = Math.round((s - STEP_MM) * 1000) / 1000) {
    for (const c of centers) {
      const y = c(s);
      if (s * w1 <= room(Math.abs(y) + s / 2) + 1e-9) return { size: s, y, squeeze: 1 };
    }
  }
  const y = centers[centers.length - 1](MIN_MM);
  const fit = room(Math.abs(y) + MIN_MM / 2);
  return { size: MIN_MM, y, squeeze: w1 > 0 ? Math.min(1, fit / (MIN_MM * w1)) : 1 };
}

export function layoutStamp({ nameW, dateW, titleW }) {
  return {
    name: fitRow(nameW, 4.0, [() => -MIDDLE, s => -(BAND_MM + GAP_MM + s / 2)]),
    date: fitRow(dateW, 3.6, [() => 0]),
    title: fitRow(titleW, 3.2, [() => MIDDLE, s => BAND_MM + GAP_MM + s / 2]),
  };
}

// タッチした点（PDF の座標）にある印。重なっていれば後から押したもの
export function hitStamp(stamps, page, x, y) {
  for (let i = stamps.length - 1; i >= 0; i--) {
    const s = stamps[i];
    if (s.page === page && x >= s.rect[0] && x <= s.rect[2] && y >= s.rect[1] && y <= s.rect[3]) return s;
  }
  return null;
}

export function toBase64(bytes) {
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}
```

- [ ] **Step 4: テストが通ることを確かめる**

Run: `node --test tests/js/*.test.mjs`
Expected: 全件 PASS

- [ ] **Step 5: コミット（許可を得てから）**

```bash
git add static/js/stamp-core.mjs tests/js/stamp-core.test.mjs
git commit -m "Add stamp layout and hit-test helpers"
```

---

### Task 8: 画面（押す・消す・3×2・カード番号を調べる）

**Files:**
- Modify: `static/js/documents.js`（142行・253〜302行・334〜339行・416〜429行・496〜509行、最後に export 3つ）
- Create: `static/js/stamp.js`
- Modify: `static/board.html`（119行の `<div class="docs-foot">` の直前）
- Modify: `static/board.css`（287行・297行の後、ファイルの最後）
- Modify: `static/js/board.js`（import と 544行付近）

**Interfaces:**
- Consumes: Task 6 の API、Task 7 の `stamp-core.mjs`、Task 5 の `#card-check`・`#card-check-result`・`#card-reader-address`
- Produces（documents.js）:
  - `stampView() -> {docIndex: number, files: string[]} | null`
  - `canvasTarget(canvas) -> {file, page, vp} | null`（vp は PDF.js の PageViewport）
  - `reloadForStamp(): Promise<void>`（表示中の PDF を最新に読み直す。1枚表示はページ・拡大率・位置を保つ）
  - `stamp.js`: `initStamp()`

- [ ] **Step 1: documents.js につなぎ口を足す**

1. 142行を次に置き換える:

```js
let bust = 0; // 日付印を押した後、ブラウザに残った古い PDF を使わないための値
const canvasInfo = new WeakMap(); // 描いた canvas → { file, page, vp }（押す場所を PDF の座標に直すため）
const pdfUrl = name => `/api/documents/${currentIndex}/pdf/${encodeURIComponent(name)}${bust ? `?t=${bust}` : ""}`;
```

2. 253行 `async function openFile(name, viaGrid = false) {` を `async function openFile(name, viaGrid = false, keep = null) {` にし、283〜287行を次に置き換える:

```js
    const pos = keep
      ? { ...keep, page: Math.min(Math.max(1, keep.page), doc.numPages) }
      : memoryOn() ? recallPos(readPosStore(), posKey(name), doc.fingerprints[0], doc.numPages) : null;
    if (pos) {
      pageNum = pos.page;
      zoom = pos.zoom;
    }
```

3. `renderPage` の 336行 `renderTask = null;` の次に:

```js
    canvasInfo.set(c, { file: currentFile, page: pageNum, vp });
```

4. `renderTile` の 426行 `await p.render(…).promise;` の次に `canvasInfo.set(c, { file: name, page: 1, vp });`、`renderPageTile` の 506行 `await p.render(…).promise;` の次に `canvasInfo.set(c, { file: currentFile, page: n, vp });` を足す。

5. ファイルの最後に:

```js
// ---- 日付印（stamp.js）から使う ----
export function stampView() {
  if (!$("doc-viewer").hidden && currentFile && doc) return { docIndex: currentIndex, files: [currentFile] };
  if (!$("doc-grid-view").hidden) {
    if (gridMode === "files") return { docIndex: currentIndex, files: folderFiles.slice(gridStart, gridStart + GRID_SIZE) };
    if (currentFile) return { docIndex: currentIndex, files: [currentFile] };
  }
  return null;
}

export function canvasTarget(canvas) {
  return canvasInfo.get(canvas) || null;
}

export async function reloadForStamp() {
  bust = Date.now();
  const keep = { page: pageNum, zoom, ...lastScroll };
  if (!$("doc-viewer").hidden && currentFile) {
    await openFile(currentFile, fromGrid, keep);
  } else if (!$("doc-grid-view").hidden) {
    if (gridMode === "files") {
      await showGrid(gridStart);
    } else if (currentFile) {
      const start = pageGridStart;
      await openFile(currentFile, fromGrid, keep);
      if (doc) await showPageGrid(start);
    }
  }
}
```

- [ ] **Step 2: HTML に押印の帯を足す**

`static/board.html` の 119行 `<div class="docs-foot">` の直前に:

```html
    <div id="stamp-bar" hidden>
      <div class="stamp-text">
        <span id="stamp-who"></span>
        <span id="stamp-hint"></span>
        <span id="stamp-msg" role="alert"></span>
      </div>
      <div class="stamp-actions">
        <button id="stamp-start" class="opt" type="button">押す</button>
        <button id="stamp-erase" class="opt" type="button">自分の印を消す</button>
        <button id="stamp-ok" class="opt foot-main" type="button">ここに押す</button>
        <button id="stamp-cancel" class="opt" type="button">やり直す</button>
        <button id="stamp-end" class="opt" type="button">終わる</button>
      </div>
    </div>
```

- [ ] **Step 3: CSS を足す**

287行の `#doc-canvas-wrap { … }` に `position: relative;` を、297行の `.tile-page { … }` に `position: relative;` を足す。ファイルの最後に:

```css
/* 日付印 */
#stamp-bar { display: flex; justify-content: space-between; align-items: center; gap: 1rem; flex: none; padding: .8rem 2rem;
             color: #000000; background: #FFF4E5; border-top: 3px solid #E60012; font-size: 1.8rem; }
#stamp-bar[hidden], #stamp-bar .opt[hidden] { display: none; }
.stamp-text { display: flex; flex-direction: column; gap: .2rem; min-width: 0; }
#stamp-who { font-weight: 700; }
#stamp-msg.error { color: #C00000; font-weight: 700; }
.stamp-actions { display: flex; flex: none; gap: 1rem; }
.stamp-actions .opt { min-width: 8rem; }
.stamp-preview { position: absolute; pointer-events: none; opacity: .8; }
.stamp-preview.in-grid { outline: 3px dashed #E60012; outline-offset: 6px; }
.stamp-erase-mark { position: absolute; pointer-events: none; border: 4px solid #0050C8; border-radius: 50%; }
.card-check-result { white-space: pre-line; }
```

- [ ] **Step 4: stamp.js を書く**

```js
// 日付印: カードをかざした人が、文書の PDF に日付印を押す・自分の印を消す（書き込みはサーバー）
import { api } from "./api.js";
import { stampView, canvasTarget, reloadForStamp } from "./documents.js";
import { MASK_PX, STAMP_MM, STAMP_PT, R_MM, BAND_MM, LINE_MM, chordHalf, layoutStamp, hitStamp, toBase64 } from "./stamp-core.mjs";

const $ = id => document.getElementById(id);
const POLL_MS = 1500;
const IDLE_MS = 60000;
const FONT = '"Meiryo", "メイリオ", sans-serif';
const RED = "#FF0000";
const BUTTONS = {
  menu: ["stamp-start", "stamp-erase", "stamp-end"],
  stamp: ["stamp-erase", "stamp-end"],
  erase: ["stamp-start", "stamp-end"],
  "confirm-stamp": ["stamp-ok", "stamp-cancel"],
  "confirm-erase": ["stamp-ok", "stamp-cancel"],
  unknown: ["stamp-end"],
};
const HINTS = {
  menu: "［押す］を選んでください",
  stamp: "押す場所をタッチしてください",
  erase: "消す印をタッチしてください（自分が押した印だけ消せます）",
  "confirm-stamp": "この場所でよければ［ここに押す］",
  "confirm-erase": "この印を消しますか",
  unknown: "",
};

let who = null; // { name, title, date }
let unknown = null; // 未登録のカード番号
let mode = "menu";
let info = {}; // ファイル名 → { version, stamps }
let pending = null; // 確かめ中の { file, page, x, y } または { file, nm }
let marks = [];
let idleTimer = null;
let busy = false;
let polling = false;

const docsOpen = () => !$("documents").hidden;

function setMsg(text, error = false) {
  $("stamp-msg").textContent = text;
  $("stamp-msg").classList.toggle("error", error);
}

function showBar() {
  const on = !!(who || unknown) && docsOpen();
  $("stamp-bar").hidden = !on;
  if (!on) return;
  const key = unknown ? "unknown" : mode;
  $("stamp-who").textContent = who ? `${who.name}さん（${who.title}）` : `登録されていないカードです（番号: ${unknown}）`;
  for (const id of ["stamp-start", "stamp-erase", "stamp-ok", "stamp-cancel", "stamp-end"]) $(id).hidden = !BUTTONS[key].includes(id);
  $("stamp-ok").textContent = mode === "confirm-erase" ? "消す" : "ここに押す";
  $("stamp-cancel").textContent = mode === "confirm-erase" ? "やめる" : "やり直す";
  $("stamp-end").textContent = unknown ? "閉じる" : "終わる";
  $("stamp-hint").textContent = HINTS[key];
}

function resetIdle() {
  clearTimeout(idleTimer);
  idleTimer = setTimeout(() => end(true), IDLE_MS);
}

function clearMarks() {
  for (const m of marks) m.remove();
  marks = [];
}

async function end(tellServer) {
  clearTimeout(idleTimer);
  const had = who || unknown;
  who = null;
  unknown = null;
  mode = "menu";
  pending = null;
  info = {};
  clearMarks();
  setMsg("");
  showBar();
  if (had && tellServer) {
    try {
      await api("POST", "/api/card/end", {});
    } catch (e) {
      console.error("押印の終わりをサーバーに伝えられませんでした", e); // 60秒でサーバー側も終わる
    }
  }
}

async function loadInfo(docIndex, file) {
  const r = await api("GET", `/api/stamps?doc=${docIndex}&file=${encodeURIComponent(file)}`);
  info[file] = r;
  return r;
}

// カードを受け取ったとき・押した／消したあと: 表示中の PDF を最新に読み直し、版と印の一覧を取り直す
async function refresh() {
  info = {};
  if (!stampView()) return;
  await reloadForStamp();
  const v = stampView();
  if (!v) return;
  for (const f of v.files) {
    try {
      await loadInfo(v.docIndex, f);
    } catch (e) {
      setMsg(e.message, true);
    }
  }
}

async function poll() {
  if (polling || !docsOpen()) return;
  polling = true;
  try {
    const r = await api("GET", "/api/card/me");
    if (r.user) {
      const same = who && who.name === r.user.name && who.title === r.user.title;
      who = { ...r.user, date: r.date };
      unknown = null;
      if (!same) {
        mode = "menu";
        pending = null;
        clearMarks();
        setMsg("");
        showBar();
        resetIdle();
        await refresh();
      }
    } else if (r.unknown) {
      if (unknown !== r.unknown) {
        who = null;
        unknown = r.unknown;
        clearMarks();
        setMsg("");
        showBar();
        resetIdle();
      }
    } else if (who || unknown) {
      await end(false); // サーバー側で時間切れ
    }
  } catch (e) {
    console.error("カードの確認に失敗しました（次の確認で直ります）", e);
  } finally {
    polling = false;
  }
}

// 印の絵を描く（見本は赤、サーバーへ送る濃さは黒で描いて透明度だけを使う）
function stampCanvas(color) {
  const c = document.createElement("canvas");
  c.width = MASK_PX;
  c.height = MASK_PX;
  const ctx = c.getContext("2d");
  const px = MASK_PX / STAMP_MM;
  const mid = MASK_PX / 2;
  ctx.strokeStyle = color;
  ctx.fillStyle = color;
  ctx.lineWidth = LINE_MM * px;
  ctx.beginPath();
  ctx.arc(mid, mid, R_MM * px, 0, Math.PI * 2);
  ctx.stroke();
  for (const y of [-BAND_MM, BAND_MM]) {
    const h = chordHalf(y);
    ctx.beginPath();
    ctx.moveTo(mid - h * px, mid + y * px);
    ctx.lineTo(mid + h * px, mid + y * px);
    ctx.stroke();
  }
  const texts = { name: who.name, date: who.date, title: who.title };
  ctx.font = `100px ${FONT}`;
  const w1 = t => (t ? ctx.measureText(t).width / 100 : 0);
  const lay = layoutStamp({ nameW: w1(texts.name), dateW: w1(texts.date), titleW: w1(texts.title) });
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  for (const k of ["name", "date", "title"]) {
    if (!texts[k]) continue;
    const row = lay[k];
    ctx.save();
    ctx.translate(mid, mid + row.y * px);
    ctx.scale(row.squeeze, 1);
    ctx.font = `${row.size * px}px ${FONT}`;
    ctx.fillText(texts[k], 0, 0);
    ctx.restore();
  }
  return c;
}

async function maskBase64() {
  const c = stampCanvas("#000000");
  const d = c.getContext("2d").getImageData(0, 0, MASK_PX, MASK_PX).data;
  c.width = 0;
  c.height = 0;
  const alpha = new Uint8Array(MASK_PX * MASK_PX);
  for (let i = 0; i < alpha.length; i++) alpha[i] = d[i * 4 + 3];
  const stream = new Blob([alpha]).stream().pipeThrough(new CompressionStream("deflate"));
  return toBase64(new Uint8Array(await new Response(stream).arrayBuffer()));
}

function place(el, canvas, left, top, w, h) {
  el.style.left = canvas.offsetLeft + left + "px";
  el.style.top = canvas.offsetTop + top + "px";
  el.style.width = w + "px";
  el.style.height = h + "px";
  canvas.parentElement.appendChild(el);
  marks.push(el);
}

async function onTap(e) {
  if (!who || mode === "menu") return; // ふだんの操作（3×2 のマスを開くなど）はそのまま
  e.preventDefault();
  e.stopPropagation();
  if (busy || mode.startsWith("confirm")) return;
  const canvas = e.target instanceof HTMLCanvasElement ? e.target : null;
  const t = canvas && canvasTarget(canvas);
  if (!t) return;
  resetIdle();
  const r = canvas.getBoundingClientRect();
  const cx = e.clientX - r.left;
  const cy = e.clientY - r.top;
  const [x, y] = t.vp.convertToPdfPoint(cx, cy);
  if (mode === "stamp") {
    pending = { file: t.file, page: t.page, x, y };
    const size = STAMP_PT * t.vp.scale;
    const img = stampCanvas(RED);
    img.className = "stamp-preview" + (canvas.closest("#doc-grid") ? " in-grid" : "");
    place(img, canvas, cx - size / 2, cy - size / 2, size, size);
    mode = "confirm-stamp";
  } else {
    const v = stampView();
    let list;
    try {
      list = (info[t.file] || (await loadInfo(v.docIndex, t.file))).stamps;
    } catch (err) {
      setMsg(err.message, true);
      return;
    }
    const s = hitStamp(list, t.page, x, y);
    if (!s) return setMsg("ここには、掲示板で押した印がありません", true);
    if (!s.mine) return setMsg("この印は消せません（自分が押した印だけ消せます）", true);
    pending = { file: t.file, nm: s.nm };
    const [ax, ay] = t.vp.convertToViewportPoint(s.rect[0], s.rect[3]);
    const [bx, by] = t.vp.convertToViewportPoint(s.rect[2], s.rect[1]);
    const ring = document.createElement("div");
    ring.className = "stamp-erase-mark";
    place(ring, canvas, Math.min(ax, bx), Math.min(ay, by), Math.abs(bx - ax), Math.abs(by - ay));
    mode = "confirm-erase";
  }
  setMsg("");
  showBar();
}

async function confirm() {
  if (busy || !pending) return;
  busy = true;
  resetIdle();
  const erasing = mode === "confirm-erase";
  try {
    const v = stampView();
    if (!v) throw new Error("文書が開かれていません");
    if (erasing) {
      await api("POST", "/api/stamps/delete", { doc: v.docIndex, file: pending.file, nm: pending.nm }, 30000);
    } else {
      const meta = info[pending.file] || (await loadInfo(v.docIndex, pending.file));
      const mask = await maskBase64();
      await api("POST", "/api/stamps", { doc: v.docIndex, file: pending.file, version: meta.version, page: pending.page, x: pending.x, y: pending.y, mask }, 30000);
    }
    pending = null;
    clearMarks();
    mode = erasing ? "erase" : "stamp";
    setMsg(erasing ? "消しました" : "押しました。続けて押せます");
    await refresh();
  } catch (e) {
    pending = null;
    clearMarks();
    mode = erasing ? "erase" : "stamp";
    if (e.status === 401) {
      await end(false);
    } else {
      setMsg(e.message, true);
      if (e.status === 409) await refresh();
    }
  } finally {
    busy = false;
    showBar();
  }
}

function cancelPending() {
  if (!mode.startsWith("confirm")) return;
  pending = null;
  clearMarks();
  mode = mode === "confirm-erase" ? "erase" : "stamp";
  setMsg("");
  showBar();
}

function choose(next) {
  pending = null;
  clearMarks();
  mode = next;
  setMsg("");
  showBar();
  resetIdle();
}

// 設定の窓の「カード番号を調べる」（この端末のリーダーで、60秒だけ待つ）
function initCardCheck() {
  const out = $("card-check-result");
  let timer = null;
  let until = 0;
  const stop = () => {
    clearInterval(timer);
    timer = null;
  };
  $("card-reader-address").textContent = window.location.origin;
  $("card-check").addEventListener("click", () => {
    stop();
    until = Date.now() + 60000;
    out.textContent = "この端末のリーダーにカードをかざしてください（60秒）";
    timer = setInterval(async () => {
      if ($("settings").hidden) return stop();
      if (Date.now() > until) {
        stop();
        out.textContent = "時間切れです。もう一度［カード番号を調べる］を押してください";
        return;
      }
      try {
        const r = await api("GET", "/api/card/peek");
        const head = `サーバーから見たこの端末: ${r.ip}`;
        const warn = r.warnings && r.warnings.length ? `\nCSV の注意: ${r.warnings.join(" / ")}` : "";
        if (r.card) {
          stop();
          out.textContent = `${head}\nカード番号: ${r.card}　${r.user ? `登録済み: ${r.user.name}（${r.user.title}）` : "CSV に未登録です"}${warn}`;
        } else {
          out.textContent = `${head}\nカードを待っています…${warn}`;
        }
      } catch (e) {
        out.textContent = "確かめられませんでした: " + e.message;
      }
    }, 1000);
  });
}

export function initStamp() {
  setInterval(poll, POLL_MS);
  for (const el of [$("doc-canvas-wrap"), $("doc-grid")]) el.addEventListener("click", onTap, true);
  $("stamp-start").addEventListener("click", () => choose("stamp"));
  $("stamp-erase").addEventListener("click", () => choose("erase"));
  $("stamp-ok").addEventListener("click", confirm);
  $("stamp-cancel").addEventListener("click", cancelPending);
  $("stamp-end").addEventListener("click", () => end(true));
  // 見本を出したまま、ページ送り・拡大・3×2 の切り替えをしたら、見本は取り消す（位置がずれるため）
  $("documents").querySelector(".docs-foot").addEventListener("click", cancelPending, true);
  $("doc-canvas-wrap").addEventListener("wheel", cancelPending, { passive: true });
  $("doc-canvas-wrap").addEventListener("touchstart", e => {
    if (e.touches.length > 1) cancelPending();
  }, { passive: true });
  // 文書を閉じたら（操作なしで戻ったときも）、押印も終わる
  new MutationObserver(() => {
    if (!docsOpen()) end(true);
  }).observe($("documents"), { attributes: true, attributeFilter: ["hidden"] });
  initCardCheck();
}
```

- [ ] **Step 5: board.js から呼ぶ**

16行の import の次に `import { initStamp } from "./stamp.js";` を足し、`initAdminSettings({ … });`（544行から始まる呼び出し）の閉じかっこの次の行に `initStamp();` を足す。

- [ ] **Step 6: テストと構文の確認**

Run: `"$PY" -m pytest -q` と `node --test tests/js/*.test.mjs` と `node --check static/js/stamp.js`
Expected: 全件 PASS。`node --check` は import 先を解かないので、構文の誤りだけを見る（ブラウザでの動作は Task 10 で確かめる）。

- [ ] **Step 7: コミット（許可を得てから）**

```bash
git add static/js/documents.js static/js/stamp.js static/js/board.js static/board.html static/board.css
git commit -m "Add stamp bar to stamp and erase on the document viewer and grid"
```

---

### Task 9: 端末の読み取りプログラム（PowerShell・bat）

**Files:**
- Create: `nfc-reader/nfc-reader.ps1`（BOM 付き UTF-8・CRLF）
- Create: `nfc-reader/カード読み取りの設定.bat`（cp932・CRLF）
- Create: `nfc-reader/カード読み取りの確認.bat`（cp932・CRLF）
- Modify: `.gitignore`
- Test: `tests/test_nfc_reader.py`
- Create（scratchpad）: `to_dist_encoding.py`

**Interfaces:**
- Consumes: `POST /api/card`（Task 6）
- Produces: `nfc-reader.ps1 [-Show] [-SelfTest]`、設定ファイル `nfc-reader/nfc-reader.txt`（1行: 掲示板のアドレス）、ログ `nfc-reader/nfc-reader.log`

- [ ] **Step 1: 失敗するテストを書く**

`tests/test_nfc_reader.py`:

```python
import re
import shutil
import subprocess
from pathlib import Path

import pytest

DIR = Path(__file__).resolve().parent.parent / "nfc-reader"
PS1 = DIR / "nfc-reader.ps1"
BATS = [DIR / "カード読み取りの設定.bat", DIR / "カード読み取りの確認.bat"]
CONTROL = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def test_ps1_is_utf8_with_bom_and_crlf():
    raw = PS1.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # BOM が無いと Windows PowerShell 5.1 が日本語を読み違える
    assert raw.count(b"\r\n") == raw.count(b"\n") > 0
    assert not CONTROL.search(raw)
    text = raw.decode("utf-8-sig")
    assert "0xFF, 0xCA, 0x00, 0x00, 0x00" in text and "/api/card" in text


@pytest.mark.parametrize("bat", BATS, ids=lambda p: p.name)
def test_bat_is_cp932_with_crlf(bat):
    raw = bat.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    raw.decode("cp932")
    assert raw.count(b"\r\n") == raw.count(b"\n") > 0
    assert not CONTROL.search(raw)
    assert "nfc-reader.ps1" in raw.decode("cp932")


@pytest.mark.skipif(shutil.which("powershell") is None, reason="Windows PowerShell が無い")
def test_ps1_compiles_and_self_test_passes():
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(PS1), "-SelfTest"],
                       capture_output=True, timeout=180)
    out = (r.stdout + r.stderr).decode("cp932", "replace")
    assert r.returncode == 0 and "OK" in out, out
```

- [ ] **Step 2: 失敗することを確かめる**

Run: `"$PY" -m pytest tests/test_nfc_reader.py -q`
Expected: FAIL（`FileNotFoundError`）

- [ ] **Step 3: nfc-reader.ps1 を Write ツールで書く（いったん UTF-8・LF）**

```powershell
# デジタル掲示板の日付印: カードリーダー（RC-S300 など PC/SC 対応）にかざしたカードの番号を、掲示板のサーバーへ送る。
# 「カード読み取りの設定.bat」が送り先を nfc-reader.txt に書き、Windows の起動時に窓なしで動くよう登録する。
param([switch]$Show, [switch]$SelfTest)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$logPath = Join-Path $here "nfc-reader.log"

function Write-Log([string]$msg) {
    $line = "{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $msg
    if ($Show) { Write-Host $line }
    try { Add-Content -LiteralPath $logPath -Value $line -Encoding UTF8 } catch { }
}

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;

public static class Pcsc
{
    [DllImport("winscard.dll")]
    static extern int SCardEstablishContext(uint scope, IntPtr r1, IntPtr r2, out IntPtr context);
    [DllImport("winscard.dll")]
    static extern int SCardReleaseContext(IntPtr context);
    [DllImport("winscard.dll", EntryPoint = "SCardListReadersW", CharSet = CharSet.Unicode)]
    static extern int SCardListReaders(IntPtr context, string groups, char[] readers, ref int length);
    [DllImport("winscard.dll", EntryPoint = "SCardConnectW", CharSet = CharSet.Unicode)]
    static extern int SCardConnect(IntPtr context, string reader, uint share, uint protocols, out IntPtr card, out uint active);
    [DllImport("winscard.dll")]
    static extern int SCardDisconnect(IntPtr card, uint disposition);
    [DllImport("winscard.dll")]
    static extern int SCardTransmit(IntPtr card, IntPtr sendPci, byte[] send, int sendLength, IntPtr recvPci, byte[] recv, ref int recvLength);

    const uint ScopeSystem = 2, ShareShared = 2, ProtocolAny = 3, LeaveCard = 0;
    static readonly int[] ReaderGone = {
        unchecked((int)0x80100009), unchecked((int)0x80100017), unchecked((int)0x8010002E), unchecked((int)0x8010001D)
    };

    static IntPtr Open()
    {
        IntPtr context;
        return SCardEstablishContext(ScopeSystem, IntPtr.Zero, IntPtr.Zero, out context) == 0 ? context : IntPtr.Zero;
    }

    public static string FirstReader()
    {
        IntPtr context = Open();
        if (context == IntPtr.Zero) return null;
        try
        {
            int length = 0;
            if (SCardListReaders(context, null, null, ref length) != 0 || length <= 0) return null;
            char[] buffer = new char[length];
            if (SCardListReaders(context, null, buffer, ref length) != 0) return null;
            foreach (string name in new string(buffer, 0, length).Split('\0'))
                if (name.Length > 0) return name;
            return null;
        }
        finally { SCardReleaseContext(context); }
    }

    // カードがあれば番号（16進）、無ければ null、リーダーが外れたら "NO-READER"
    public static string ReadId(string reader)
    {
        IntPtr context = Open();
        if (context == IntPtr.Zero) return "NO-READER";
        try
        {
            IntPtr card;
            uint protocol;
            int rc = SCardConnect(context, reader, ShareShared, ProtocolAny, out card, out protocol);
            if (rc != 0) return Array.IndexOf(ReaderGone, rc) >= 0 ? "NO-READER" : null;
            IntPtr pci = Marshal.AllocHGlobal(8);
            try
            {
                Marshal.WriteInt32(pci, 0, (int)protocol);
                Marshal.WriteInt32(pci, 4, 8);
                byte[] command = { 0xFF, 0xCA, 0x00, 0x00, 0x00 };
                byte[] answer = new byte[258];
                int length = answer.Length;
                if (SCardTransmit(card, pci, command, command.Length, IntPtr.Zero, answer, ref length) != 0 || length < 3) return null;
                if (answer[length - 2] != 0x90 || answer[length - 1] != 0x00) return null;
                StringBuilder sb = new StringBuilder();
                for (int i = 0; i < length - 2; i++) sb.Append(answer[i].ToString("X2"));
                return sb.ToString();
            }
            finally
            {
                Marshal.FreeHGlobal(pci);
                SCardDisconnect(card, LeaveCard);
            }
        }
        finally { SCardReleaseContext(context); }
    }
}
'@

if ($SelfTest) {
    $null = [Pcsc]::FirstReader()
    Write-Host "OK"
    exit 0
}

# 同じ PC で2つ動かない（確認用の -Show は別に動かせる）
if (-not $Show) {
    $mutex = New-Object System.Threading.Mutex($false, "DigitalBulletinBoardNfcReader")
    if (-not $mutex.WaitOne(0)) { exit 0 }
}

$configPath = Join-Path $here "nfc-reader.txt"
if (-not (Test-Path -LiteralPath $configPath)) {
    Write-Log "nfc-reader.txt がありません。カード読み取りの設定.bat を実行してください"
    exit 1
}
$server = (Get-Content -LiteralPath $configPath -Encoding UTF8 -TotalCount 1).Trim().TrimEnd("/")
Write-Log "開始しました（送り先 $server）"

$reader = $null
$last = $null
while ($true) {
    if (-not $reader) {
        $reader = [Pcsc]::FirstReader()
        if (-not $reader) { Start-Sleep -Seconds 5; continue }
        Write-Log "リーダーを見つけました: $reader"
    }
    $id = [Pcsc]::ReadId($reader)
    if ($id -eq "NO-READER") {
        Write-Log "リーダーが外れました"
        $reader = $null
        $last = $null
        continue
    }
    if ($id -and $id -ne $last) {
        try {
            $body = @{ card = $id } | ConvertTo-Json -Compress
            Invoke-RestMethod -Uri "$server/api/card" -Method Post -ContentType "application/json" -Body $body -TimeoutSec 5 | Out-Null
            Write-Log ("カードを送りました（番号の末尾 {0}）" -f $id.Substring([Math]::Max(0, $id.Length - 4)))
        } catch {
            Write-Log "送れませんでした: $($_.Exception.Message)"
        }
    }
    $last = $id
    Start-Sleep -Milliseconds 300
}
```

- [ ] **Step 4: 2つの bat を Write ツールで書く（いったん UTF-8・LF）**

`nfc-reader/カード読み取りの設定.bat`:

```bat
@echo off
cd /d "%~dp0"
echo ============================================
echo  デジタル掲示板 日付印 カード読み取りの設定
echo ============================================
echo.
echo 掲示板を開くときのアドレスを入力してください。
echo   例: http://192.168.1.10:5100
echo   （掲示板の歯車 → 全端末共通 → 日付印 の欄にも出ています）
set "SERVER="
set /p "SERVER=アドレス: "
if not defined SERVER (
    echo 入力がないため、やめました。
    pause
    exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "Set-Content -LiteralPath (Join-Path '%~dp0' 'nfc-reader.txt') -Value $env:SERVER.Trim() -Encoding UTF8"
if errorlevel 1 goto fail
powershell -NoProfile -ExecutionPolicy Bypass -Command "$l=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Startup')) 'デジタル掲示板カード読み取り.lnk')); $l.TargetPath=(Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'); $l.Arguments='-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File ""%~dp0nfc-reader.ps1""'; $l.WorkingDirectory='%~dp0'; $l.Save()"
if errorlevel 1 goto fail
start "" powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "%~dp0nfc-reader.ps1"
echo.
echo 設定しました。次から Windows を起動すると、自動でカードの読み取りが始まります。
echo 確かめるには「カード読み取りの確認.bat」を実行して、カードをかざしてください。
pause
exit /b 0

:fail
echo [エラー] 設定できませんでした。会社の設定で PowerShell が止められている可能性があります。
pause
exit /b 1
```

`nfc-reader/カード読み取りの確認.bat`:

```bat
@echo off
cd /d "%~dp0"
echo カードをかざすと、番号を送った記録がここに出ます。終わるときはこの窓を閉じてください。
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0nfc-reader.ps1" -Show
pause
```

- [ ] **Step 5: 文字コードと改行を変換する**

scratchpad に `to_dist_encoding.py` を Write ツールで書く:

```python
"""Write ツールで書いた UTF-8・LF のファイルを、配布用の形にする（1回だけ実行する）。
.ps1 → BOM 付き UTF-8・CRLF、.bat → cp932・CRLF。"""
import re
import sys
from pathlib import Path

for p in map(Path, sys.argv[1:]):
    text = p.read_bytes().decode("utf-8-sig").replace("\r\n", "\n").replace("\n", "\r\n")
    data = b"\xef\xbb\xbf" + text.encode("utf-8") if p.suffix == ".ps1" else text.encode("cp932")
    assert not re.search(rb"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", data), p
    p.write_bytes(data)
    print("変換しました:", p.name, len(data), "バイト")
```

Run: `"$PY" "<scratchpad>/to_dist_encoding.py" nfc-reader/nfc-reader.ps1 "nfc-reader/カード読み取りの設定.bat" "nfc-reader/カード読み取りの確認.bat"`
Expected: 3行の「変換しました」。

- [ ] **Step 6: .gitignore に足す**

```
nfc-reader/nfc-reader.txt
nfc-reader/nfc-reader.log
```

- [ ] **Step 7: テストが通ることを確かめる**

Run: `"$PY" -m pytest tests/test_nfc_reader.py -q`
Expected: 3件 PASS（`-SelfTest` で C# の組み立てと winscard の呼び出しが通る。リーダーが無いので FirstReader は null）

- [ ] **Step 8: 読み取りプログラムの送信を、試験用のサーバーで確かめる（リーダーなし）**

Task 3 の確認用サーバーを使う。`nfc-reader.txt` を scratchpad にコピーした `nfc-reader` フォルダの中に `http://127.0.0.1:5199` で作り、`-Show` で起動して「開始しました」「（リーダーが無いので）待つ」状態になることをログで確かめたら止める。リーダーの実物での読み取りは**未検証**として残す。
「カード読み取りの設定.bat」は、この PC のスタートアップにショートカットを作ってしまうため、ここでは実行しない（**未検証**として報告し、実際の端末で試す手順を説明書 14-4 に書く）。

- [ ] **Step 9: コミット（許可を得てから）**

```bash
git add nfc-reader .gitignore tests/test_nfc_reader.py
git commit -m "Add PowerShell card reader that posts card numbers to the board"
```

---

### Task 10: ブラウザでの通し確認と Acrobat での確認

**Files:**
- Create（scratchpad）: `board_check/`（確認用の掲示板フォルダ）、`serve_check.py`、`send_card.py`

**Interfaces:**
- Consumes: Task 2〜9 のすべて

- [ ] **Step 1: 確認用の掲示板を用意する**

`serve_check.py`（scratchpad）: `create_app(<scratchpad>/board_check, today_func=lambda: date(2026, 12, 20))` を waitress で `127.0.0.1:5199` に立てる。`board_check/config.json` の文書ボタン「回覧」のフォルダに、Task 3 の `proto_make.py` と同じ作り方で A4・A3 横・A4（回転90）・注釈付きの4つの PDF と、1ページの PDF を8つ（3×2 の2ページ目まで出るように）置く。`board_check/data/stamp_users.csv` に `0123456789ABCDEF,青木,製造部第一製造課主任` と `1111111122222222,佐々木,品質保証課` を入れる。`run_in_background` で起動する。

`send_card.py`（scratchpad）:

```python
"""試験用: カードをかざした代わりに、番号を確認用の掲示板へ送る。使い方: python send_card.py <番号>"""
import json
import sys
import urllib.request

req = urllib.request.Request("http://127.0.0.1:5199/api/card", data=json.dumps({"card": sys.argv[1]}).encode(),
                             headers={"Content-Type": "application/json"}, method="POST")
print(urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))
```

- [ ] **Step 2: 1枚表示で押す・続けて押す・消す**

Edge headless（manual-screenshots スキルの cdp の手順、1920×1080）で `http://127.0.0.1:5199/` を開き、文書「回覧」→ a4.pdf を1枚表示。`send_card.py 0123456789ABCDEF` → 2秒以内に帯に「青木さん（製造部第一製造課主任）」が出ることを確かめる。［押す］→ ページの右下をタップ（`Input.dispatchMouseEvent`）→ 見本が出る → 撮る → ［ここに押す］→「押しました」と本物の印 → 撮る。続けて別の場所に押せること、［自分の印を消す］→ 印をタップ → 青い丸 →［消す］で消えることを確かめる。撮った写真は全部 Read で見る。

- [ ] **Step 3: 本人以外は消せない・未登録・時間切れ**

`send_card.py 1111111122222222` で佐々木に替わり、青木の印をタップ →「この印は消せません」。`send_card.py 9999999999999999` →「登録されていないカードです（番号: 9999…）」と［閉じる］だけ。何もせず60秒待つ → 帯が消える。

- [ ] **Step 4: 3×2 で押す**

一覧の「6枚ずつ表示（3×2）」で、2つ目のマスに押す → そのファイルの1ページ目に印が入る（1枚表示で開いて確かめる）。開いた PDF の「6枚ずつ表示」（ページの並び）でも、2ページ目のマスに押せることを確かめる。押印中でないときは、マスのタップで今までどおり開くことも確かめる。

- [ ] **Step 5: 回転・A3・ほかの注釈**

rot90.pdf・a3.pdf・注釈付きのそれぞれに押し、印が正立していること・タップした場所に中心があること・ほかの注釈が残ることを写真で確かめる。押した PDF を `proto_measure.py` で測り、20mm（19.8〜20.2）を確かめる。

- [ ] **Step 6: 印の文字の見た目**

押した a4.pdf を `proto_measure.py` の PNG（300dpi）で拡大して見る。苗字・日付・所属役職が丸と横線にかからず読めること、長い所属（製造部第一製造課主任）が縮んで収まっていることを確かめる。CSV の所属を30文字にして押し、横に詰まって円からはみ出さないことも確かめる。

- [ ] **Step 7: カード番号を調べる**

歯車 → 全端末共通 →［カード番号を調べる］→ `send_card.py 0123456789ABCDEF` → 「サーバーから見たこの端末: 127.0.0.1」「カード番号: 0123456789ABCDEF 登録済み: 青木（…）」が出ることを確かめる。CSV にわざと壊れた行を入れて「CSV の注意」が出ることも確かめる。

- [ ] **Step 8: Acrobat で見る**

Task 3 Step 5 と同じ手順（Acrobat が動いていないか確かめ、ユーザーの許可を得てから開く）で、掲示板で押した a4.pdf を Acrobat で開き、印が見えること・注釈の一覧に作成者「青木」が出ること・ロックされていることを確かめる。

- [ ] **Step 9: 後片付けと報告**

確認用サーバーを止める。結果を「完了／未完了／要確認」に分けてユーザーに報告する。**未検証**: RC-S300 の実物での読み取り、おサイフケータイ、職場の PowerShell の設定、職場の LAN での IP の見え方。

---

### Task 11: 説明書・写真・版 0.11.0・README

**Files:**
- Modify: `app.py:30`、`README.md`（版2か所と機能の説明）、`docs/manual/取扱説明書.md`（版3・95・96・586・1079行付近、目次、10章、12-1、新しい章）、`tests/test_version.py`（4か所）
- Create: `docs/manual/images/stamp-viewer.png`、`docs/manual/images/stamp-grid.png`、`docs/manual/images/settings-stamp.png`
- Modify: `docs/manual/images/settings-shared-2.png`、`docs/manual/取扱説明書.pdf`

- [ ] **Step 1: 版を 0.11.0 にする**

`app.py` の `APP_VERSION = "0.10.0"` → `"0.11.0"`。`tests/test_version.py` の 0.10.0 の4か所、README の2か所、説明書の版の箇所（3・95・96・586・1079行付近）を、行を指定して直す（「0.9.3 以前は F5」のような古い版の表記は残す）。`grep -n "0\.10\.0" -r --include=*.py --include=*.md .` で直し漏れを確かめる。

- [ ] **Step 2: 説明書に章を足す**

目次と本文の最後（「13. 困ったとき」の後、付録の前）に「## 14. 日付印を押す」を足す。中身:
- 14-1. できること（文書の PDF に、カードで本人を確かめて日付印。Acrobat の印と同じファイルに混在できる。消せるのは本人だけ）
- 14-2. 用意するもの（SONY RC-S300、FeliCa のカードかおサイフケータイ付きの Android。おサイフケータイの無いスマホは使えない）
- 14-3. 押印者の CSV の書き方（3列・見出し・UTF-8 で保存・Excel では「CSV UTF-8」で保存）と、カード番号の調べ方
- 14-4. 各端末に読み取りプログラムを入れる（nfc-reader フォルダを端末にコピー → カード読み取りの設定.bat → カード読み取りの確認.bat）。やめるときは、スタートアップの「デジタル掲示板カード読み取り」を消す
- 14-5. 押し方（1枚表示・3×2・続けて押す）と消し方（写真 stamp-viewer.png・stamp-grid.png）
- 14-6. 押印前の控え（data/stamp_backups、1ファイル10個まで）と戻し方
- 14-7. うまくいかないとき（帯が出ない → 確認.bat と「カード番号を調べる」の IP、プロキシで全端末が同じ IP に見える場合は使えない／「開いているため押せません」→ Acrobat を閉じる／「更新されています」→ 表示し直す／パスワード付き PDF には押せない）
- 14-8. 限界（なりすまし・Acrobat でのロック解除・文字は検索できない）

10章の config.json の表に `stamp_users_file`・`stamp_backup_folder` を、12-1 のバックアップするものに「押印者の CSV（data 以外に置いたとき）と押印前の控え」を足す。

- [ ] **Step 3: 写真を撮る**

manual-screenshots スキルの手順で、Task 10 の確認用の掲示板から撮る: `stamp-viewer.png`（1枚表示で見本を出したところ）、`stamp-grid.png`（3×2 で押したところ）、`settings-stamp.png`（設定の日付印の欄とカード番号を調べた結果）、`settings-shared-2.png`（版 0.11.0 が写る設定の窓。scratchpad に前の版の撮影スクリプト `shoot_v0100.py` があればコピーして使う。無ければ manual-screenshots スキルの部品で作る）。撮った写真は全部 Read で見る。

- [ ] **Step 4: PDF を作り直して確かめる**

Run: `"$PY" docs/manual/make_pdf.py`
PDF の更新時刻とページ数を確かめ、新しい章のページを画像にして目で見る。`check_manual_sync.py`（scratchpad に無ければ、説明書の版・写真のファイル名が実在するかを調べる小さなスクリプトを書く）で直し漏れを確かめる。

- [ ] **Step 5: README**

機能の一覧に「日付印（NFC カードで本人確認して、文書の PDF に押印）」を1行、必要なものに pypdf を足す。

- [ ] **Step 6: 全体のテスト**

Run: `"$PY" -m pytest -q` と `node --test tests/js/*.test.mjs`
Expected: 全件 PASS。件数をメモする。

- [ ] **Step 7: コミット（許可を得てから）**

```bash
git add app.py README.md tests/test_version.py docs/manual
git commit -m "Document date stamps and bump version to 0.11.0"
```

- [ ] **Step 8: 完了の報告**

「完了／未完了／要確認」に分けて報告する。1000行を超えたファイルがあれば分割を提案する（`wc -l app.py static/js/documents.js static/js/stamp.js`）。Release（zip・GitHub への送信）は別の作業として、ユーザーの許可を得てから github-publish スキルの手順で行う。
