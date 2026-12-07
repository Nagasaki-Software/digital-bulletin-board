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

    // つながっているリーダーの名前すべて（ノートPCの内蔵 IC カードリーダーなども含む）
    public static string[] Readers()
    {
        IntPtr context = Open();
        if (context == IntPtr.Zero) return new string[0];
        try
        {
            int length = 0;
            if (SCardListReaders(context, null, null, ref length) != 0 || length <= 0) return new string[0];
            char[] buffer = new char[length];
            if (SCardListReaders(context, null, buffer, ref length) != 0) return new string[0];
            return new string(buffer, 0, length).Split(new char[] { '\0' }, StringSplitOptions.RemoveEmptyEntries);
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
    $null = [Pcsc]::Readers()
    Write-Host "OK"
    exit 0
}

# 同じ PC で2つ動かない（確認用の -Show は別に動かせる）
if (-not $Show) {
    $mutex = New-Object System.Threading.Mutex($false, "DigitalBulletinBoardNfcReader")
    if (-not $mutex.WaitOne(0)) { exit 0 }
}

$configPath = Join-Path $here "nfc-reader.txt"
function Read-Server {
    (Get-Content -LiteralPath $configPath -Encoding UTF8 -TotalCount 1).Trim().TrimEnd("/")
}
if (-not (Test-Path -LiteralPath $configPath)) {
    Write-Log "nfc-reader.txt がありません。カード読み取りの設定.bat を実行してください"
    exit 1
}
$server = Read-Server
$configTime = (Get-Item -LiteralPath $configPath).LastWriteTimeUtc
Write-Log "開始しました（送り先 $server）"

# 内蔵の IC カードリーダーがある PC でも RC-S300 のカードを拾えるよう、つながっているリーダーを毎回すべて見る
$known = ""
$last = $null
while ($true) {
    # 設定.bat をやり直して送り先が変わったら、Windows を再起動しなくても次から新しい送り先へ送る
    try {
        $t = (Get-Item -LiteralPath $configPath).LastWriteTimeUtc
        if ($t -ne $configTime) {
            $new = Read-Server
            $configTime = $t
            if ($new -and $new -ne $server) {
                $server = $new
                Write-Log "送り先を変えました（$server）"
            }
        }
    } catch { }  # 書き換えの途中で読めなかったときは、次の回に読み直す
    $readers = @([Pcsc]::Readers())
    $names = $readers -join " / "
    if ($names -ne $known) {
        if ($names) { Write-Log "リーダー: $names" } else { Write-Log "リーダーが見つかりません（つながるまで待ちます）" }
        $known = $names
    }
    if ($readers.Count -eq 0) { $last = $null; Start-Sleep -Seconds 5; continue }
    $id = $null
    foreach ($r in $readers) {
        $got = [Pcsc]::ReadId($r)
        if ($got -and $got -ne "NO-READER") { $id = $got; break }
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
