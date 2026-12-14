# Moontracker
MoonTracker is a program that displays your 3D printer's parameters via a widget or in the system tray.
For this to work, your printer running the Klipper firmware must have the Moonraker API enabled.
## The program was created using AI 

# Head features
1. Support for multi-head 3d printers
2. Displaying information about the current print: print time, layer, and print percentage.
3. Display of printer driver temperatures (useful for Snapmaker U1 owners)
4.  Display of temperatures for the nozzles, the print bed, and the printer interior


## Interface features:
1. Smooth expanding/collapsing effect
2. Widgets snap to one another, stay within the screen boundaries, and can be anchored to any part of the screen
3. Triple-clicking the widget opens the program.


<img width="1038" height="770" alt="image" src="https://github.com/user-attachments/assets/c81e3155-7ec2-4b60-8ff2-34b37e4c0d9d" />

<img width="545" height="758" alt="image" src="https://github.com/user-attachments/assets/6398245b-2ee3-4c3c-9e0a-6c3426aa8ffd" />


<img width="196" height="44" alt="image" src="https://github.com/user-attachments/assets/365f355e-cf56-4e36-b3ce-fd04ebdf6ded" />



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
Or it’s better to use Auto-py-to-exe it has an gui
```powershell or git bash
python -m pip install auto-py-to-exe
python -m auto_py_to_exe
```
The Moonraker project is distributed under GNU GPL-3.0. This application uses the Moonraker API and does not include Moonraker source code; API use alone does not determine this application's license. See the [Moonraker repository](https://github.com/Arksine/moonraker) for its source and license terms.
