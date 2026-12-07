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


def test_ps1_rereads_the_address_when_the_setting_changes():
    # 設定.bat をやり直して送り先を変えたとき、Windows を再起動しなくても新しい送り先へ送る（2つ目は起動できないため）
    text = PS1.read_text(encoding="utf-8-sig")
    loop = text[text.index("while ($true)"):]
    assert "LastWriteTimeUtc" in loop and "Read-Server" in loop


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
