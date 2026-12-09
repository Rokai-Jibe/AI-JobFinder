@echo off
rem Uninstall helper for JobFinder / Docker Desktop on Windows. Double-click it. Nothing is removed without your confirmation.
setlocal
cd /d "%~dp0"
where powershell >nul 2>nul
if errorlevel 1 (
  echo Windows PowerShell was not found on this PC.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0jf.ps1" uninstall
set "RC=%errorlevel%"
echo.
echo Press any key to close this window.
pause >nul
exit /b %RC%
