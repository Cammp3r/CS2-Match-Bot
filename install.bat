@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo Не получилось. Установи Python 3.11+ с python.org ^(галочка "Add python.exe to PATH"^).
)
pause
