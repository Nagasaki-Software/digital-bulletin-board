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
powershell -NoProfile -ExecutionPolicy Bypass -Command "$l=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path ([Environment]::GetFolderPath('Startup')) 'デジタル掲示板カード読み取り.lnk')); $l.TargetPath=(Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'); $q=[char]34; $l.Arguments='-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File '+$q+'%~dp0nfc-reader.ps1'+$q; $l.WorkingDirectory='%~dp0'; $l.Save()"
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
