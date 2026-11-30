@echo off
setlocal
pushd "%~dp0"
if /i "%~1"=="--check" (
 powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_server.ps1" -Check
) else (
 powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_server.ps1"
)
set "result=%errorlevel%"
popd
exit /b %result%
