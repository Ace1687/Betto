@echo off
rem Opens Betto and gets out of the way.
rem
rem Betto starts Ollama itself now if it isn't running, and reports its own
rem errors in a window, so this no longer needs to stay open to do either.
rem It uses pythonw, which is Python without a console window.

cd /d "%~dp0"

if exist ".venv\Scripts\pythonw.exe" (
    set "PY=.venv\Scripts\pythonw.exe"
) else (
    set "PY=pythonw"
)

where %PY% >nul 2>&1
if errorlevel 1 if not exist "%PY%" (
    echo Python was not found. Install it from python.org and tick
    echo "Add python.exe to PATH", then run:  pip install -r requirements.txt
    pause
    exit /b 1
)

start "" %PY% app.py
