@echo off
cd /d "%~dp0"
python -c "import pystray; from PIL import Image, ImageDraw" >nul 2>&1
if errorlevel 1 (
    python -m pip install --user -r requirements.txt
    if errorlevel 1 (
        echo Could not install required tray icon packages.
        pause
        exit /b 1
    )
)
python moonraker_temp_monitor.py
if errorlevel 1 pause
