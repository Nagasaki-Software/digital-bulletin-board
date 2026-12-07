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

    waits = []
    monkeypatch.setattr(sp.os, "replace", locked)
    monkeypatch.setattr(sp.time, "sleep", waits.append)
    with pytest.raises(sp.StampError, match="開いているため") as e:
        stamp(pdf, tmp_path / "bk")
    assert e.value.code == 409
    assert pdf.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.pdf", "bk"]  # 仮ファイルは残らない
    assert 2 <= sum(waits) <= 3  # 少し待ってから諦める


def test_briefly_busy_file_is_retried(tmp_path, monkeypatch):
    # 掲示板が同じ PDF を画面へ送っている最中は、Windows が置き換えを一瞬断る。少し待てば押せる
    pdf = make_pdf(tmp_path / "a.pdf")
    real = sp.os.replace
    calls = []

    def busy_twice(src, dst):
        calls.append(src)
        if len(calls) <= 2:
            raise PermissionError(13, "使用中")
        real(src, dst)

    monkeypatch.setattr(sp.os, "replace", busy_twice)
    monkeypatch.setattr(sp.time, "sleep", lambda s: None)
    stamp(pdf, tmp_path / "bk")
    assert len(calls) == 3 and len(annots(pdf)) == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.pdf", "bk"]


def test_file_replaced_while_waiting_is_refused(tmp_path, monkeypatch):
    pdf = make_pdf(tmp_path / "a.pdf")

    def busy(src, dst):
        raise PermissionError(13, "使用中")

    def someone_replaces(s):
        pdf.write_bytes(pdf.read_bytes() + b"%")  # 待っている間に、別の人が差し替えた
        monkeypatch.setattr(sp.time, "sleep", lambda s: None)

    monkeypatch.setattr(sp.os, "replace", busy)
    monkeypatch.setattr(sp.time, "sleep", someone_replaces)
    with pytest.raises(sp.StampError, match="更新されています"):
        stamp(pdf, tmp_path / "bk")
    assert annots(pdf) == []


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
