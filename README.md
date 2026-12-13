# Moontracker
MoonTracker is a program that displays your 3D printer's parameters via a widget or in the system tray.
For this to work, your printer—running the Klipper firmware—must have the Moonraker API enabled.


## Run

1. Install Python with Tkinter enabled.
2. Run `run_moonraker_temperature_monitor.bat`.
3. In Settings, enter the Moonraker server URL, for example `http://192.168.1.10:7125`.

The app stores its address and preferences in `moonraker_temp_monitor.json` beside the application. This machine-specific file is intentionally excluded from Git.

## Included executable

`MoonrakerTempMonitor.exe` is a standalone Windows build. Start it directly and configure the Moonraker URL in Settings.

## Build from source

Install the requirements and PyInstaller, then run:

```powershell
python -m pip install -r requirements.txt
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --windowed --name MoonrakerTempMonitor --collect-all pystray --collect-all PIL moonraker_temp_monitor.py
```

The Moonraker project is distributed under GNU GPL-3.0. This application uses the Moonraker API and does not include Moonraker source code; API use alone does not determine this application's license. See the [Moonraker repository](https://github.com/Arksine/moonraker) for its source and license terms.
