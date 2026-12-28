@echo off
REM TankerWatch live data check for Windows: same Python/venv setup as run.bat, then checks every data feed.
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
    echo Python 3.13 was not found on PATH. Install it from https://www.python.org/downloads/ and tick "Add to PATH".
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo [TankerWatch] creating virtual environment...
    python -m venv .venv
    if errorlevel 1 (
        echo Failed to create the virtual environment.
        pause
        exit /b 1
    )
)

set "PY=.venv\Scripts\python.exe"

echo [TankerWatch] installing / updating dependencies...
"%PY%" -m pip install --upgrade pip >nul
"%PY%" -m pip install -q -r requirements.txt
if errorlevel 1 (
    echo Dependency installation failed. Check your internet connection and try again.
    pause
    exit /b 1
)

echo.
"%PY%" tools\livecheck.py %*
set "RC=%ERRORLEVEL%"
echo.
pause
endlocal & exit /b %RC%
