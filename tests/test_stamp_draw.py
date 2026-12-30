"""日付印の絵をサーバーで描く（stamp_draw.py）。"""
import re
from pathlib import Path

import pytest

import stamp_draw as sd
import stamp_pdf as sp

N = sp.MASK_PX
CORE = Path(__file__).resolve().parent.parent / "static" / "js" / "stamp-core.mjs"


def ink(mask, top_mm, bottom_mm, left_mm=-8.0, right_mm=8.0):
    """印の中心から見た範囲（mm）にある濃さの合計。"""
    k, mid = N / 20, N / 2
    rows = range(int(mid + top_mm * k), int(mid + bottom_mm * k))
    return sum(sum(mask[y * N + int(mid + left_mm * k):y * N + int(mid + right_mm * k)]) for y in rows)


def test_size_circle_and_lines():
    m = sd.draw_mask("青木", "'26.12.20", "第一製造課主任")
    assert len(m) == N * N
    assert m is not None and m[0] == 0 and m[N - 1] == 0  # 角は空き
    mid = N // 2
    assert m[4 * N + mid] == 255 and m[mid * N + 4] == 255  # 円の線
    for y in (-3, 3):
        assert m[round(N / 2 + y * N / 20) * N + 20] == 255  # 横線


def test_each_text_goes_to_its_own_band():
    empty = sd.draw_mask("", "", "")
    bands = {"name": (-8.5, -3.3), "date": (-2.7, 2.7), "title": (3.3, 8.5)}
    for args, own in ((("青木", "", ""), "name"), (("", "'26.12.20", ""), "date"), (("", "", "製造課"), "title")):
        m = sd.draw_mask(*args)
        for band, area in bands.items():
            assert (ink(m, *area) > ink(empty, *area)) == (band == own), (args, band)


def test_different_text_gives_a_different_picture():
    a = sd.draw_mask("青木", "'26.12.20", "製造課")
    assert a == sd.draw_mask("青木", "'26.12.20", "製造課")
    assert a != sd.draw_mask("佐木", "'26.12.20", "製造課")
    assert a != sd.draw_mask("青木", "'26.12.21", "製造課")
    assert a != sd.draw_mask("青木", "'26.12.20", "品質課")


@pytest.mark.parametrize("name,title", [("長谷川髙﨑", "生産技術部設備保全課係長代理"), ("𠮷田", "課長"), ("あ" * 60, "い" * 200), ("a\nb", "\t")])
def test_long_or_unusual_text_stays_inside_the_circle(name, title):
    m = sd.draw_mask(name, "'26.12.20", title)
    r = N / 2 + 1
    outside = [i for i in range(N * N) if m[i] and (i % N + 0.5 - N / 2) ** 2 + (i // N + 0.5 - N / 2) ** 2 > r * r]
    assert outside == []
    assert ink(m, -8.5, -3.3) > 0


def test_same_sizes_as_the_preview_on_the_screen():
    js = CORE.read_text(encoding="utf-8")
    for name in ("STAMP_MM", "LINE_MM", "BAND_MM", "MASK_PX", "GAP_MM", "SIDE_MM", "MIN_MM", "STEP_MM"):
        value = float(re.search(rf"const {name} = ([\d.]+)", js)[1])
        assert value == getattr(sd, name), name


# 画面側（stamp-core.mjs の layoutStamp）を node で計算した値: 横幅 → (大きさ, 位置, 横の詰め)
LAYOUT = [
    ("name", 1, (4, -6.4125, 1)),
    ("name", 2, (4, -6.4125, 1)),
    ("name", 3, (3.95, -5.375, 1)),
    ("name", 5, (2.8, -4.8, 1)),
    ("name", 12, (1.4, -4.1, 0.9610318239525868)),
    ("date", 3.5, (3.6, 0, 1)),
    ("date", 4.2, (3.6, 0, 1)),
    ("title", 2, (3.2, 5.832168566160992, 1)),
    ("title", 7, (1.85, 5.832168566160992, 1)),
    ("title", 14, (1.4, 5.832168566160992, 0.6978604646562432)),
    ("title", 60, (1.4, 5.832168566160992, 0.16283410841979004)),
]


@pytest.mark.parametrize("row,width,want", LAYOUT)
def test_layout_matches_the_screen(row, width, want):
    assert sd.fit_row(row, width) == pytest.approx(want, abs=1e-6)


def test_failure_of_windows_drawing_is_reported(monkeypatch):
    monkeypatch.setattr(sd, "_text", lambda *_a: (_ for _ in ()).throw(OSError("x")))
    sd.draw_mask.cache_clear()
    with pytest.raises(sp.StampError) as e:
        sd.draw_mask("青木", "'26.12.20", "製造課")
    assert e.value.code == 500
