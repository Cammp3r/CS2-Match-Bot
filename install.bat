@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo Installation failed. Install Python 3.11+ from python.org and tick "Add python.exe to PATH".
)
pause
