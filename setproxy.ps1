# Bat/tat proxy he thong (WinINET) cho che do Steam Client.
# Chi sua HKCU cua user hien tai, khong can quyen admin.
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('on', 'off')]
    [string]$Mode
)

$reg = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'

if ($Mode -eq 'on') {
    Set-ItemProperty -Path $reg -Name ProxyServer -Value '127.0.0.1:8327'
    Set-ItemProperty -Path $reg -Name ProxyOverride -Value 'localhost;127.0.0.1;<local>'
    Set-ItemProperty -Path $reg -Name ProxyEnable -Value 1
} else {
    Set-ItemProperty -Path $reg -Name ProxyEnable -Value 0
}

# Bao cac app biet cau hinh proxy da thay doi (Chromium/CEF doc lai ngay)
$sig = '[DllImport("wininet.dll", SetLastError=true)] public static extern bool InternetSetOption(IntPtr h, int o, IntPtr b, int l);'
$t = Add-Type -MemberDefinition $sig -Name WinINETNotify -PassThru
[void]$t::InternetSetOption([IntPtr]::Zero, 95, [IntPtr]::Zero, 0)   # SETTINGS_CHANGED
[void]$t::InternetSetOption([IntPtr]::Zero, 11, [IntPtr]::Zero, 0)  # REFRESH

Write-Host ("Proxy he thong: " + $Mode)
