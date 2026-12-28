@echo off
REM TankerWatch launcher for Windows: creates a venv, installs deps, seeds config, starts the app.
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
"%PY%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo Dependency installation failed. Check your internet connection and try again.
    pause
    exit /b 1
)

if not exist "config.yaml" (
    echo [TankerWatch] creating config.yaml from config.example.yaml
    copy /y "config.example.yaml" "config.yaml" >nul
)

echo [TankerWatch] starting...
"%PY%" app.py %*
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo TankerWatch exited with code %RC%.
    pause
)
endlocal & exit /b %RC%
