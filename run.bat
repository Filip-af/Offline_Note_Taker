@echo off
cd /d "%~dp0"
python main.py
if errorlevel 1 (
    echo.
    echo ERROR: App crashed. Run setup.bat if this is your first time.
    pause
)
