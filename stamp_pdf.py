"""日付印を PDF にスタンプ注釈として書き込む・外す（pypdf の追記保存）。

元の中身はそのまま残し、末尾に注釈だけを足す。書く前に控えを取り、仮のファイルに書いてから置き換える。
"""
import io
import os
import re
import secrets
import threading
import time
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
REPLACE_TRIES = 11  # 置き換えを断られたときの試す回数（間に0.25秒ずつ、計2.5秒待つ）
REPLACE_WAIT_S = 0.25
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
    return PdfWriter(reader, incremental=True)  # 追記モードは clone_from ではなく第1引数で受け取る（pypdf 7.3.0）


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
        # 掲示板が同じ PDF を画面へ送っている最中は、Windows が置き換えを一瞬断る。0.25秒ごとに約2.5秒まで待つ
        for i in range(REPLACE_TRIES):
            if file_version(path) != current:
                raise StampError("PDF が更新されています。表示し直してから押してください")
            try:
                os.replace(tmp, path)
                break
            except PermissionError:
                if i == REPLACE_TRIES - 1:
                    raise
                time.sleep(REPLACE_WAIT_S)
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
