@echo off
title Betto
cd /d "%~dp0"

rem Start Ollama if it isn't already serving. Harmless if it is — the second
rem instance just fails to bind the port and exits.
tasklist /fi "imagename eq ollama.exe" | find /i "ollama.exe" >nul 2>&1
if errorlevel 1 (
    echo Starting Ollama...
    start "" /min "%LOCALAPPDATA%\Programs\Ollama\ollama.exe" serve
    timeout /t 2 /nobreak >nul
)

rem Prefer the project venv if one exists, otherwise the system Python.
if exist ".venv\Scripts\python.exe" (
    set "PY=.venv\Scripts\python.exe"
) else (
    set "PY=python"
)

echo Opening Betto...
%PY% app.py

if errorlevel 1 (
    echo.
    echo Betto exited with an error. The message above says why.
    pause
)
