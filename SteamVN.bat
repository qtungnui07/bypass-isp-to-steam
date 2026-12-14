@echo off
rem ==================================================
rem  SteamVN App - double-click de mo app
rem  Chay qua SteamVN.exe (tim duoc trong Task Manager).
rem ==================================================
setlocal
set "APP=%~dp0"
set "SVN=%APP%SteamVN.exe"
if exist "%SVN%" (
    start "" "%SVN%" "%APP%app.py"
) else (
    start "" pythonw.exe "%APP%app.py"
)
rem Neu app da chay thi lan chi mo them cua so GUI.
endlocal
