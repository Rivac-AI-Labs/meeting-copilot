@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    echo First run: setting up, this takes a few minutes...
    py -3.12 -m venv .venv || python -m venv .venv
)
fc /b requirements.txt .venv\installed.txt >nul 2>&1 || (
    .venv\Scripts\python.exe -m pip install -q -r requirements.txt || (pause & exit /b 1)
    copy /y requirements.txt .venv\installed.txt >nul
)
.venv\Scripts\python.exe app.py %*
pause
