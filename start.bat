@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "LOG=%CD%\setup.log"
echo JobFinder Setup/Start > "%LOG%"
where py >nul 2>&1
if not errorlevel 1 (set "PY=py -3") else (set "PY=python")
%PY% -c "import sys;raise SystemExit(0 if sys.version_info >= (3,10) else 1)" >>"%LOG%" 2>&1
if errorlevel 1 goto :python_error
if not exist venv\Scripts\python.exe %PY% -m venv venv >>"%LOG%" 2>&1
if errorlevel 1 goto :failed
for /f %%H in ('certutil -hashfile requirements.txt SHA256 ^| findstr /R /V "hash CertUtil"') do set "HASH=%%H"
set "VPY=%CD%\venv\Scripts\python.exe"
set "OLDHASH="
if exist venv\.requirements.sha256 set /p OLDHASH=<venv\.requirements.sha256
if /I not "%HASH%"=="%OLDHASH%" (
 "%VPY%" -m pip install -r requirements.txt >>"%LOG%" 2>&1
 if errorlevel 1 goto :failed
 >venv\.requirements.sha256 echo %HASH%
)
"%VPY%" -c "from playwright.sync_api import sync_playwright" >nul 2>&1
if errorlevel 1 (
 "%VPY%" -m playwright install chromium >>"%LOG%" 2>&1
 if errorlevel 1 goto :failed
)
if not exist .env (
 copy .env.example .env >>"%LOG%" 2>&1
 if errorlevel 1 goto :failed
 powershell -NoProfile -Command "Add-Type -AssemblyName PresentationFramework;[System.Windows.MessageBox]::Show('Eine neue .env wurde erstellt. Optionale API-Schlüssel kannst du später eintragen.','JobFinder')" >>"%LOG%" 2>&1
)
powershell -NoProfile -Command "if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) { exit 1 } else { exit 0 }"
if errorlevel 1 (echo Port 8000 ist belegt.>>"%LOG%" & goto :failed)
start "JobFinder Server" /b "%VPY%" -m uvicorn backend:app --host 127.0.0.1 --port 8000 >>"%LOG%" 2>&1
for /L %%I in (1,1,60) do (
 powershell -NoProfile -Command "try { (Invoke-WebRequest -UseBasicParsing http://127.0.0.1:8000 -TimeoutSec 1).StatusCode | Out-Null; exit 0 } catch { exit 1 }" >nul 2>&1
 if not errorlevel 1 (start "" http://127.0.0.1:8000 & goto :serve)
 timeout /t 1 /nobreak >nul
)
echo Server wurde nicht erreichbar.>>"%LOG%"
goto :failed
:serve
echo JobFinder läuft. Dieses Fenster schließen, um den Server zu stoppen.
pause >nul
exit /b 0
:python_error
set "MSG=Python 3.10 oder neuer wird benötigt. Installiere es von https://www.python.org/downloads/"
goto :popup
:failed
set "MSG=JobFinder Setup/Start fehlgeschlagen. Details in %LOG%"
:popup
echo %MSG%>>"%LOG%"
powershell -NoProfile -Command "Add-Type -AssemblyName PresentationFramework;[System.Windows.MessageBox]::Show('%MSG%','JobFinder Fehler',[System.Windows.MessageBoxButton]::OK,[System.Windows.MessageBoxImage]::Error)" >>"%LOG%" 2>&1
echo %MSG%
echo Logdatei: %LOG%
pause
exit /b 1
