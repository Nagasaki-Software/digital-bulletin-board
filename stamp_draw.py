"""日付印の絵を描く。画面から届いた絵は使わない（別の名前や日付の絵に差し替えられないように）。

文字は Windows の描画機能（GDI）で描くので、追加の部品は要らない。
寸法と配置は、画面の見本（static/js/stamp-core.mjs）と同じ。片方を変えたら、もう片方も直す。
"""
import ctypes
import math
import struct
from ctypes import wintypes
from functools import lru_cache

from stamp_pdf import MASK_PX, StampError

STAMP_MM = 20  # 直径
LINE_MM = 0.35  # 線の太さ
R_MM = (STAMP_MM - LINE_MM) / 2
BAND_MM = 3  # 横線は中心から上下 3mm
GAP_MM = 0.4
SIDE_MM = 0.5
MIN_MM = 1.4
STEP_MM = 0.05
PX = MASK_PX / STAMP_MM  # 1mm の画素数
FINE = 4  # 文字は4倍の大きさで描いて縮める（縁をなめらかにする）
FONTS = (("Yu Mincho", ("Yu Mincho", "游明朝")), ("MS Mincho", ("MS Mincho", "ＭＳ 明朝")))
MIDDLE = (R_MM + BAND_MM) / 2


def _chord_half(y):
    v = R_MM * R_MM - y * y
    return math.sqrt(v) if v > 0 else 0


def _lower_center():
    h = _chord_half(BAND_MM)
    area = R_MM * R_MM * math.acos(BAND_MM / R_MM) - BAND_MM * h
    return (2 / 3) * h ** 3 / area


LOWER_CENTER = _lower_center()
# 段 → (いちばん大きいときの大きさ, 大きさ s のときの中心の候補)
ROWS = {
    "name": (4.0, (lambda s: -MIDDLE, lambda s: -(BAND_MM + GAP_MM + s / 2))),
    "date": (3.6, (lambda s: 0,)),
    "title": (3.2, (lambda s: LOWER_CENTER,)),
}


def _room(edge):
    return 2 * (_chord_half(edge) - SIDE_MM)


def fit_row(row, w1):
    """大きさ1のときの横幅 w1 の文字を段に収める（大きさ mm, 中心の位置 mm, 横の詰め）。"""
    size, centers = ROWS[row]
    while size >= MIN_MM - 1e-9:
        for center in centers:
            y = center(size)
            if size * w1 <= _room(abs(y) + size / 2) + 1e-9:
                return size, y, 1
        size = round(size - STEP_MM, 3)
    y = centers[-1](MIN_MM)
    fit = _room(abs(y) + MIN_MM / 2)
    return MIN_MM, y, min(1, fit / (MIN_MM * w1)) if w1 > 0 else 1


def _gdi():
    w, c = wintypes, ctypes
    gdi = c.WinDLL("gdi32")
    for name, result, args in (
        ("CreateCompatibleDC", w.HDC, [w.HDC]),
        ("DeleteDC", w.BOOL, [w.HDC]),
        ("SelectObject", w.HGDIOBJ, [w.HDC, w.HGDIOBJ]),
        ("DeleteObject", w.BOOL, [w.HGDIOBJ]),
        ("CreateFontW", w.HFONT, [c.c_int] * 5 + [w.DWORD] * 8 + [w.LPCWSTR]),
        ("GetTextFaceW", c.c_int, [w.HDC, c.c_int, w.LPWSTR]),
        ("GetTextExtentPoint32W", w.BOOL, [w.HDC, w.LPCWSTR, c.c_int, c.POINTER(w.SIZE)]),
        ("CreateDIBSection", w.HBITMAP, [w.HDC, c.c_void_p, w.UINT, c.POINTER(c.c_void_p), w.HANDLE, w.DWORD]),
        ("SetTextColor", w.DWORD, [w.HDC, w.DWORD]),
        ("SetBkMode", c.c_int, [w.HDC, c.c_int]),
        ("TextOutW", w.BOOL, [w.HDC, c.c_int, c.c_int, w.LPCWSTR, c.c_int]),
        ("GdiFlush", w.BOOL, []),
    ):
        fn = getattr(gdi, name)
        fn.restype, fn.argtypes = result, args
    return gdi


def _check(value):
    if not value:
        raise OSError("Windows の描画機能が使えませんでした")
    return value


def _text(text, height, draw):
    """高さ height 画素の明朝で文字を扱う。draw=False は横幅だけ、True は (横, 縦, 1画素1バイトの濃さ)。"""
    gdi = _gdi()
    count = len(text.encode("utf-16-le", "surrogatepass")) // 2
    dc = _check(gdi.CreateCompatibleDC(None))
    made = []
    try:
        first = None
        for font_name, faces in FONTS:  # 無い字体を頼むと別の字体になるので、入ったものの名前を確かめる
            font = _check(gdi.CreateFontW(-height, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 4, 0, font_name))
            made.append(font)
            old = _check(gdi.SelectObject(dc, font))
            first = first or old
            face = ctypes.create_unicode_buffer(64)
            gdi.GetTextFaceW(dc, 64, face)
            if face.value in faces:
                break
        size = wintypes.SIZE()
        _check(gdi.GetTextExtentPoint32W(dc, text, count, ctypes.byref(size)))
        if not draw:
            return size.cx
        width, tall = size.cx + 2 * FINE, size.cy
        header = struct.pack("<IiiHHIIiiII", 40, width, -tall, 1, 32, 0, 0, 0, 0, 0, 0)
        bits = ctypes.c_void_p()
        bitmap = _check(gdi.CreateDIBSection(dc, header, 0, ctypes.byref(bits), None, 0))
        made.append(bitmap)
        old_bitmap = _check(gdi.SelectObject(dc, bitmap))
        gdi.SetTextColor(dc, 0xFFFFFF)
        gdi.SetBkMode(dc, 1)
        _check(gdi.TextOutW(dc, FINE, 0, text, count))
        gdi.GdiFlush()
        data = ctypes.string_at(bits, width * tall * 4)[1::4]
        gdi.SelectObject(dc, old_bitmap)
        gdi.SelectObject(dc, first)
        return width, tall, data
    finally:
        gdi.DeleteDC(dc)
        for obj in made:
            gdi.DeleteObject(obj)


def _draw_lines(out):
    mid, radius, half = MASK_PX / 2, R_MM * PX, LINE_MM * PX / 2
    for y in range(MASK_PX):
        for x in range(MASK_PX):
            d = abs(math.hypot(x + 0.5 - mid, y + 0.5 - mid) - radius)
            if d < half + 0.5:
                out[y * MASK_PX + x] = int(255 * min(1, half + 0.5 - d))
    reach = _chord_half(BAND_MM) * PX
    for band in (-BAND_MM, BAND_MM):
        for y in range(MASK_PX):
            cover = min(1, half + 0.5 - abs(y + 0.5 - mid - band * PX))
            if cover > 0:
                for x in range(math.ceil(mid - reach), int(mid + reach)):
                    out[y * MASK_PX + x] = max(out[y * MASK_PX + x], int(255 * cover))


def _draw_row(out, row, text):
    size, center, squeeze = fit_row(row, _text(text, 1000, False) / 1000)
    width, tall, data = _text(text, round(size * PX * FINE), True)
    w, h = int(width * squeeze / FINE), tall // FINE
    left, top = round(MASK_PX / 2 - w / 2), round(MASK_PX / 2 + center * PX - h / 2)
    columns = [(int(x * FINE / squeeze), max(int((x + 1) * FINE / squeeze), int(x * FINE / squeeze) + 1)) for x in range(w)]
    for y in range(h):
        lines = [data[(y * FINE + j) * width:(y * FINE + j + 1) * width] for j in range(FINE)]
        for x, (a, b) in enumerate(columns):
            v = sum(sum(line[a:b]) for line in lines) // (FINE * (b - a))
            if v:
                at = (top + y) * MASK_PX + left + x
                out[at] = max(out[at], v)


@lru_cache(maxsize=16)
def draw_mask(name, date, title):
    """印の濃さ（MASK_PX 四方、1画素1バイト。0 は透明）。同じ印は作り直さない。"""
    out = bytearray(MASK_PX * MASK_PX)
    try:
        _draw_lines(out)
        for row, text in (("name", name), ("date", date), ("title", title)):
            if text:
                _draw_row(out, row, text)
    except OSError as e:
        raise StampError("印の絵を作れませんでした", 500) from e
    return bytes(out)
