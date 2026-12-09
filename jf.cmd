@echo off
rem JobFinder launcher for Windows. Double-click = guided start. In a terminal: jf.cmd help
rem It only starts jf.ps1 (same folder) with the "execution policy" check switched off for this one run.
setlocal
cd /d "%~dp0"
where powershell >nul 2>nul
if errorlevel 1 (
  echo Windows PowerShell was not found on this PC.
  pause
  exit /b 1
)
set "DBLCLICK="
echo %cmdcmdline% | find /i "%~nx0" >nul && set "DBLCLICK=1"
if "%~1"=="" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0jf.ps1" start
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0jf.ps1" %*
)
set "RC=%errorlevel%"
if defined DBLCLICK (
  echo.
  echo Press any key to close this window.
  pause >nul
)
exit /b %RC%
