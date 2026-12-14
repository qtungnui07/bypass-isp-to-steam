@echo off
rem ==================================================
rem  SteamVN - CHE DO STEAM CLIENT
rem  Bat proxy he thong de tab Store/Community ben
rem  trong Steam client tai duoc. Login/tai game/choi
rem  game van OK truoc do - che do nay chi sua phan web.
rem  Khi het xai: chay Stop.bat de tra lai nhu cu.
rem ==================================================
setlocal
set "APP=%~dp0"

rem 1) Dam bao proxy local dang chay
set "SVN=%APP%SteamVN.exe"
if exist "%SVN%" (
    start "" "%SVN%" "%APP%steam_proxy.py"
) else (
    start "" pythonw.exe "%APP%steam_proxy.py"
)

rem 2) Bat proxy he thong (127.0.0.1:8327, chi user hien tai)
powershell -NoProfile -ExecutionPolicy Bypass -File "%APP%setproxy.ps1" -Mode on

rem 3) Neu Steam chua chay thi khoi dong
set "STEAMEXE=C:\Program Files (x86)\Steam\steam.exe"
tasklist /fi "imagename eq steam.exe" 2>nul | find /i "steam.exe" >nul
if errorlevel 1 (
    if exist "%STEAMEXE%" start "" "%STEAMEXE%"
) else (
    echo  LUU Y: Steam dang chay tu truoc - neu tab Store khong tai
    echo  duoc thi thoat Steam roi chay lai file nay (restart de no
    echo  doc lai cau hinh proxy).
    echo.
)

echo.
echo  Da bat proxy he thong cho Steam client.
echo  Mo tab Store (hoac Community) trong Steam - neu trang chua
echo  tu tai lai thi nhan F5 / mo lai tab.
echo.
echo  LUU Y: Khi dang bat, cac trinh duyet khac cung di qua proxy
echo  local (van vao mang binh thuong). Het xai thi chay Stop.bat.
echo.
pause
