@echo off
cd /d "%~dp0"
echo カードをかざすと、番号を送った記録がここに出ます。終わるときはこの窓を閉じてください。
echo.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0nfc-reader.ps1" -Show
pause
