@echo off
rem Tat toan bo SteamVN: tra proxy he thong ve nhu cu roi kill cac proxy local.
setlocal EnableDelayedExpansion
set "APP=%~dp0"

rem 1) Tat proxy he thong (neu co) - phai dien ra TRUOC khi kill proxy
powershell -NoProfile -ExecutionPolicy Bypass -File "%APP%setproxy.ps1" -Mode off

rem 1b) Go dang ky tu-don-proxy luc dang nhap Windows (bat lai app se dang ky lai)
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Run" /v "SteamVN proxy cleanup" /f >nul 2>&1

rem 2) Kill app GUI (app.pid) va proxy headless (proxy.pid)
for %%F in ("%APP%app.pid" "%APP%proxy.pid") do (
    if exist "%%~F" (
        set /p PID=<"%%~F"
        taskkill /PID !PID! /F >nul 2>&1
        del "%%~F" >nul 2>&1
        echo Da tat %%~nxF
    )
)
echo Xong! He thong da ve trang thai binh thuong.
pause
