import json
import sys
import threading
import tkinter as tk
import zlib
from pathlib import Path
from tkinter import colorchooser, messagebox
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

import pystray
from PIL import Image, ImageDraw, ImageFont


APP_DIRECTORY = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
CONFIG_PATH = APP_DIRECTORY / "moonraker_temp_monitor.json"
UI_BG = "#292c30"
UI_PANEL = "#363a40"
UI_PANEL_LIGHT = "#444950"
UI_BUTTON = "#4a4f56"
UI_BUTTON_HOVER = "#5b616a"
UI_TEXT = "#e7e9ec"
UI_MUTED = "#b9bec5"
DEFAULT_CONFIG = {
    "address": "",
    "window_color": "#202020",
    "window_opacity": 100,
    "widget_size": 100,
    "text_color": "#f2f2f2",
    "text_opacity": 100,
    "tray_enabled": {},
    "desktop_widget_enabled": {},
    "desktop_widget_pinned": {},
    "desktop_widget_positions": {},
}
DISPLAY_NAMES = {
    "extruder": "Голова 0",
    "heater_bed": "Стол",
    "tmc2240 stepper_x": "Драйвер X",
    "tmc2240 stepper_y": "Драйвер Y",
    "temperature_sensor cavity": "Температура камеры",
    "extruder1": "Голова 1",
    "extruder2": "Голова 2",
    "extruder3": "Голова 3",
    "extruder4": "Голова 4",
}
TRAY_NAMES = {
    "extruder": "Г0",
    "extruder1": "Г1",
    "extruder2": "Г2",
    "extruder3": "Г3",
    "extruder4": "Г4",
    "heater_bed": "СТ",
    "tmc2240 stepper_x": "X",
    "tmc2240 stepper_y": "Y",
    "temperature_sensor cavity": "КМ",
    "print_progress": "%",
    "print_layer": "СЛ",
    "print_remaining": "ОСТ",
    "print_elapsed": "ВР",
}


def load_config():
    try:
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        config = {}
    if not isinstance(config, dict):
        config = {}
    result = DEFAULT_CONFIG.copy()
    result.update({key: value for key, value in config.items() if key in result})
    if not isinstance(result["tray_enabled"], dict):
        result["tray_enabled"] = {}
    else:
        result["tray_enabled"] = {
            str(name): bool(enabled)
            for name, enabled in result["tray_enabled"].items()
        }
    if not isinstance(result["desktop_widget_enabled"], dict):
        result["desktop_widget_enabled"] = {}
    else:
        result["desktop_widget_enabled"] = {
            str(name): bool(enabled)
            for name, enabled in result["desktop_widget_enabled"].items()
        }
    if not isinstance(result["desktop_widget_pinned"], dict):
        result["desktop_widget_pinned"] = {}
    else:
        result["desktop_widget_pinned"] = {
            str(name): bool(pinned)
            for name, pinned in result["desktop_widget_pinned"].items()
        }
    positions = result["desktop_widget_positions"]
    result["desktop_widget_positions"] = {}
    if isinstance(positions, dict):
        for name, position in positions.items():
            if not isinstance(position, dict):
                continue
            try:
                result["desktop_widget_positions"][str(name)] = {
                    "x": int(position["x"]),
                    "y": int(position["y"]),
                }
            except (KeyError, TypeError, ValueError):
                continue
    for key in ("window_opacity", "text_opacity"):
        try:
            result[key] = max(0, min(100, int(result[key])))
        except (TypeError, ValueError):
            result[key] = DEFAULT_CONFIG[key]
    try:
        result["widget_size"] = max(50, min(200, int(result["widget_size"])))
    except (TypeError, ValueError):
        result["widget_size"] = DEFAULT_CONFIG["widget_size"]
    return result


def normalize_base_url(address):
    address = address.strip()
    if not address:
        return ""
    if not address.startswith(("http://", "https://")):
        address = "http://" + address
    try:
        parsed = urlparse(address)
        if not parsed.hostname:
            return ""
        port = parsed.port or 7125
    except ValueError:
        return ""
    return f"http://{parsed.hostname}:{port}".rstrip("/")


def get_json(url, timeout=3):
    request = Request(url, headers={"Accept": "application/json"})
    with urlopen(request, timeout=timeout) as response:
        if response.status != 200:
            raise HTTPError(url, response.status, "HTTP error", response.headers, None)
        return json.loads(response.read().decode("utf-8"))


def blend_color(foreground, background, opacity, window_opacity=100):
    window_opacity = max(0, min(100, int(window_opacity)))
    opacity = max(0, min(100, int(opacity)))
    opacity = min(100, round(opacity * 100 / max(1, window_opacity))) / 100
    foreground = foreground.lstrip("#")
    background = background.lstrip("#")
    channels = [
        round(int(foreground[index:index + 2], 16) * opacity
              + int(background[index:index + 2], 16) * (1 - opacity))
        for index in (0, 2, 4)
    ]
    return "#" + "".join(f"{channel:02x}" for channel in channels)


def tray_short_name(name):
    return TRAY_NAMES.get(name, DISPLAY_NAMES.get(name, name)[:4].upper())


def format_duration(seconds):
    if seconds is None:
        return "—"
    seconds = max(0, int(float(seconds)))
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}ч {minutes:02d}м"
    if minutes:
        return f"{minutes}м {seconds:02d}с"
    return f"{seconds}с"


def build_print_metrics(status_objects):
    print_stats = status_objects.get("print_stats", {})
    display_status = status_objects.get("display_status", {})
    virtual_sdcard = status_objects.get("virtual_sdcard", {})
    if not isinstance(print_stats, dict):
        print_stats = {}
    if not isinstance(display_status, dict):
        display_status = {}
    if not isinstance(virtual_sdcard, dict):
        virtual_sdcard = {}

    state = str(print_stats.get("state", "")).lower()
    is_active = state in ("printing", "paused") or virtual_sdcard.get("is_active", False)
    if not is_active:
        return {}

    raw_progress = (
        virtual_sdcard.get("progress")
        if virtual_sdcard.get("is_active") and virtual_sdcard.get("progress") is not None
        else display_status.get("progress")
    )
    try:
        progress = max(0.0, min(1.0, float(raw_progress)))
    except (TypeError, ValueError):
        progress = None

    def numeric(value):
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    elapsed_active = numeric(print_stats.get("print_duration"))
    elapsed_total = numeric(print_stats.get("total_duration"))
    remaining = None
    if progress is not None and progress > 0 and elapsed_active is not None:
        remaining = elapsed_active * (1 - progress) / progress

    info = print_stats.get("info", {})
    if not isinstance(info, dict):
        info = {}
    try:
        current_layer = int(info["current_layer"])
        total_layer = int(info["total_layer"])
        layer_text = f"{current_layer}/{total_layer}"
    except (KeyError, TypeError, ValueError):
        layer_text = "—/—"

    return {
        "print_progress": (
            "Прогресс печати",
            "—" if progress is None else f"{progress * 100:.1f}%",
        ),
        "print_layer": ("Текущий слой", layer_text),
        "print_remaining": ("Осталось времени", format_duration(remaining)),
        "print_elapsed": (
            "Время печати",
            format_duration(elapsed_total if elapsed_total is not None else elapsed_active),
        ),
    }


class TemperatureMonitor(tk.Tk):
    def __init__(self):
        super().__init__()
        self.config_data = load_config()
        self.title("Moonraker Temperature Monitor")
        self.geometry("520x420")
        self.minsize(360, 240)
        self.overrideredirect(True)
        self.attributes("-alpha", 1.0)
        self.stop_requested = threading.Event()
        self.worker = None
        self.settings_view = None
        self.settings_title_bar = None
        self.settings_title_label = None
        self.settings_canvas = None
        self.settings_body_window = None
        self.test_view = None
        self.test_title_bar = None
        self.test_title_label = None
        self.test_version_label = None
        self.test_description_label = None
        self.view_animation_id = None
        self.current_view = "main"
        self.settings_visible = False
        self.row_widgets = {}
        self.latest_temperatures = {}
        self.latest_widget_metrics = {}
        self.tray_vars = {}
        self.tray_icons = {}
        self.tray_options_frame = None
        self.tray_option_widgets = {}
        self.tray_empty_label = None
        self.desktop_widgets = {}
        self.desktop_widget_vars = {}
        self.desktop_option_widgets = {}
        self.desktop_pin_vars = {}
        self.desktop_options_frame = None
        self.desktop_empty_label = None
        self.pending_save_id = None
        self.window_action = None
        self.window_action_start = None
        self.window_edge_size = 8

        self.address_var = tk.StringVar(value=self.config_data["address"])
        self.window_color_var = tk.StringVar(value=self.config_data["window_color"])
        self.window_opacity_var = tk.IntVar(value=self.config_data["window_opacity"])
        self.widget_size_var = tk.IntVar(value=self.config_data["widget_size"])
        self.applied_widget_size = self.widget_size_var.get()
        self.text_color_var = tk.StringVar(value=self.config_data["text_color"])
        self.text_opacity_var = tk.IntVar(value=self.config_data["text_opacity"])
        self.status_var = tk.StringVar(value="Подключение...")
        for variable in (
            self.address_var, self.window_color_var, self.window_opacity_var,
            self.widget_size_var, self.text_color_var, self.text_opacity_var,
        ):
            variable.trace_add("write", self.settings_changed)

        self.view_container = tk.Frame(self, bg=UI_BG)
        self.view_container.pack(fill="both", expand=True)
        self.main_view = tk.Frame(self.view_container, bg=UI_BG)
        self.main_view.place(x=0, y=0, relwidth=1, relheight=1)
        self.top_frame = tk.Frame(self.main_view, padx=10, pady=8)
        self.top_frame.pack(fill="x")
        self.title_label = tk.Label(
            self.top_frame, text="Температуры принтера", font=("Segoe UI", 12, "bold")
        )
        self.title_label.pack(side="left")
        self.settings_button = tk.Button(
            self.top_frame, text="⚙", width=3, command=self.open_settings
        )
        self.settings_button.pack(side="right")
        self.close_button = tk.Button(
            self.top_frame, text="×", width=3, command=self.on_close
        )
        self.close_button.pack(side="right", padx=(0, 6))
        self.minimize_button = tk.Button(
            self.top_frame, text="⌄", width=3, command=self.minimize_to_tray
        )
        self.minimize_button.pack(side="right", padx=(0, 6))

        self.header_frame = tk.Frame(self.main_view, padx=10)
        self.header_frame.pack(fill="x", pady=(0, 5))
        self.header_labels = []
        for column, title in enumerate(("Показатель", "Текущее значение", "Цель")):
            self.header_frame.grid_columnconfigure(column, weight=(3 if column == 0 else 2))
            label = tk.Label(
                self.header_frame, text=title, font=("Segoe UI", 9, "bold"), anchor="w"
            )
            label.grid(row=0, column=column, sticky="ew", padx=(0, 6))
            self.header_labels.append(label)

        self.list_frame = tk.Frame(self.main_view)
        self.list_frame.pack(fill="both", expand=True, padx=10)
        self.canvas = tk.Canvas(self.list_frame, highlightthickness=0, borderwidth=0)
        self.data_frame = tk.Frame(self.canvas)
        self.data_window = self.canvas.create_window((0, 0), window=self.data_frame, anchor="nw")
        self.canvas.bind("<MouseWheel>", self.scroll_rows)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.data_frame.bind("<Configure>", self.update_scroll_region)
        self.canvas.bind("<Configure>", self.resize_data_frame)

        self.status_label = tk.Label(self.main_view, textvariable=self.status_var, anchor="w", padx=10, pady=7)
        self.status_label.pack(fill="x")
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.bind("<Escape>", lambda _event: self.close_settings())
        self.bind_all("<Motion>", self.update_window_cursor, add="+")
        self.bind_all("<ButtonPress-1>", self.begin_window_action, add="+")
        self.bind_all("<B1-Motion>", self.perform_window_action, add="+")
        self.bind_all("<ButtonRelease-1>", self.end_window_action, add="+")
        self.bind_all("<MouseWheel>", self.scroll_settings, add="+")
        self.apply_appearance()
        self.start_worker()

    def settings_changed(self, *_):
        self.apply_appearance()
        if self.pending_save_id:
            self.after_cancel(self.pending_save_id)
        self.pending_save_id = self.after(500, self.save_config)

    def save_config(self):
        self.pending_save_id = None
        self.config_data = {
            "address": self.address_var.get().strip(),
            "window_color": self.window_color_var.get(),
            "window_opacity": self.window_opacity_var.get(),
            "widget_size": self.widget_size_var.get(),
            "text_color": self.text_color_var.get(),
            "text_opacity": self.text_opacity_var.get(),
            "tray_enabled": self.preferences_with_vars(
                "tray_enabled", self.tray_vars
            ),
            "desktop_widget_enabled": self.preferences_with_vars(
                "desktop_widget_enabled", self.desktop_widget_vars
            ),
            "desktop_widget_pinned": self.preferences_with_vars(
                "desktop_widget_pinned", self.desktop_pin_vars
            ),
            "desktop_widget_positions": self.get_widget_positions(),
        }
        CONFIG_PATH.write_text(
            json.dumps(self.config_data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def preferences_with_vars(self, key, variables):
        preferences = dict(self.config_data.get(key, {}))
        preferences.update(
            {name: variable.get() for name, variable in variables.items()}
        )
        return preferences

    def apply_appearance(self, *_):
        widget_size = self.widget_size_var.get()
        widget_size_changed = widget_size != self.applied_widget_size
        widget_background = self.window_color_var.get()
        widget_text = blend_color(
            self.text_color_var.get(), widget_background, self.text_opacity_var.get(),
            self.window_opacity_var.get(),
        )
        self.configure(bg=UI_BG)
        self.top_frame.configure(bg=UI_PANEL)
        self.header_frame.configure(bg=UI_PANEL_LIGHT)
        self.list_frame.configure(bg=UI_BG)
        self.data_frame.configure(bg=UI_BG)
        self.canvas.configure(bg=UI_BG)
        self.title_label.configure(bg=UI_PANEL, fg=UI_TEXT)
        self.status_label.configure(bg=UI_PANEL, fg=UI_MUTED)
        for row in self.row_widgets.values():
            for label in row:
                label.configure(bg=UI_BG, fg=UI_TEXT)
        for label in self.header_labels:
            label.configure(bg=UI_PANEL_LIGHT, fg=UI_TEXT)
        self.style_icon_button(self.settings_button)
        self.style_icon_button(self.close_button)
        self.style_icon_button(self.minimize_button)
        for state in self.desktop_widgets.values():
            window = state["window"]
            if window.winfo_exists():
                window.configure(bg=widget_background)
                state["header"].configure(bg=widget_background)
                window.attributes("-alpha", self.window_opacity_var.get() / 100)
                state["name_label"].configure(bg=widget_background, fg=widget_text)
                state["temperature_label"].configure(bg=widget_background, fg=widget_text)
                state["pin_button"].configure(
                    bg=widget_background, fg=widget_text,
                    activebackground=widget_background, activeforeground=widget_text,
                )
                self.apply_desktop_widget_size(state)
        if widget_size_changed:
            self.update_idletasks()
            self.prevent_desktop_widget_overlap()
            self.applied_widget_size = widget_size
        self.style_settings_window()

    @staticmethod
    def style_icon_button(button, background=UI_BUTTON):
        button.configure(
            bg=background,
            fg=UI_TEXT,
            activebackground=UI_BUTTON_HOVER,
            activeforeground=UI_TEXT,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            cursor="hand2",
            font=("Segoe UI Symbol", 13),
        )

    def window_edge(self, x, y):
        width, height = self.winfo_width(), self.winfo_height()
        edge = self.window_edge_size
        horizontal = "w" if x < edge else "e" if x >= width - edge else ""
        vertical = "n" if y < edge else "s" if y >= height - edge else ""
        return vertical + horizontal

    def update_window_cursor(self, event):
        if event.widget.winfo_toplevel() is not self or self.window_action:
            return
        x = event.x_root - self.winfo_rootx()
        y = event.y_root - self.winfo_rooty()
        edge = self.window_edge(x, y)
        cursor = {
            "nw": "size_nw_se", "se": "size_nw_se",
            "ne": "size_ne_sw", "sw": "size_ne_sw",
            "w": "size_we", "e": "size_we",
            "n": "size_ns", "s": "size_ns",
        }.get(edge, "arrow")
        self.configure(cursor=cursor)

    def begin_window_action(self, event):
        if event.widget.winfo_toplevel() is not self:
            return
        x = event.x_root - self.winfo_rootx()
        y = event.y_root - self.winfo_rooty()
        edge = self.window_edge(x, y)
        draggable_title = event.widget in (
            self.top_frame, self.title_label,
            self.settings_title_bar, self.settings_title_label,
            self.test_title_bar, self.test_title_label,
        )
        if draggable_title:
            self.window_action = "move"
            self.window_action_start = (
                event.x_root, event.y_root, self.winfo_x(), self.winfo_y(),
            )
        elif edge:
            self.window_action = "resize"
            self.window_action_start = (
                event.x_root, event.y_root, self.winfo_x(), self.winfo_y(),
                self.winfo_width(), self.winfo_height(), edge,
            )

    def perform_window_action(self, event):
        if not self.window_action or not self.window_action_start:
            return
        start = self.window_action_start
        dx, dy = event.x_root - start[0], event.y_root - start[1]
        if self.window_action == "move":
            self.geometry(f"+{start[2] + dx}+{start[3] + dy}")
            return

        _, _, x, y, width, height, edge = start
        new_x, new_y, new_width, new_height = x, y, width, height
        if "e" in edge:
            new_width = max(self.minsize()[0], width + dx)
        if "s" in edge:
            new_height = max(self.minsize()[1], height + dy)
        if "w" in edge:
            new_width = max(self.minsize()[0], width - dx)
            new_x = x + width - new_width
        if "n" in edge:
            new_height = max(self.minsize()[1], height - dy)
            new_y = y + height - new_height
        self.geometry(f"{new_width}x{new_height}+{new_x}+{new_y}")

    def end_window_action(self, _event):
        self.window_action = None
        self.window_action_start = None

    def open_settings(self):
        if self.view_animation_id:
            return
        if self.settings_view and self.settings_view.winfo_exists():
            if self.settings_visible:
                self.close_settings()
                return
        else:
            self.create_settings_view()
        self.switch_view("settings")

    def create_settings_view(self):
        window = tk.Frame(self.view_container, bg=UI_BG)
        self.settings_view = window
        title_bar = tk.Frame(window, padx=14, pady=9, bg=UI_PANEL)
        self.settings_title_bar = title_bar
        title_bar.pack(fill="x")
        self.settings_title_label = tk.Label(
            title_bar, text="Настройки", font=("Segoe UI", 11, "bold")
        )
        self.settings_title_label.pack(side="left")
        close_button = tk.Button(
            title_bar, text="←", width=3, command=self.close_settings
        )
        close_button.pack(side="right")

        self.settings_canvas = tk.Canvas(
            window, bg=UI_BG, highlightthickness=0, borderwidth=0
        )
        self.settings_canvas.pack(fill="both", expand=True)
        body = tk.Frame(self.settings_canvas, padx=14, pady=12, bg=UI_BG)
        self.settings_body_window = self.settings_canvas.create_window(
            (0, 0), window=body, anchor="nw"
        )
        body.bind("<Configure>", self.update_settings_scroll_region)
        self.settings_canvas.bind("<Configure>", self.resize_settings_content)

        tk.Label(body, text="Адрес Moonraker (IP или URL):").grid(
            row=0, column=0, columnspan=2, sticky="w"
        )
        self.address_entry = tk.Entry(body, textvariable=self.address_var, width=38)
        self.address_entry.grid(row=1, column=0, sticky="ew", pady=(3, 10))
        self.connect_button = tk.Button(
            body, text="↻", width=3, command=self.connect_from_settings
        )
        self.connect_button.grid(
            row=1, column=1, padx=(8, 0), sticky="ew", pady=(3, 10)
        )

        tk.Label(body, text="Цвет фона виджетов:").grid(row=2, column=0, sticky="w")
        self.window_color_button = tk.Button(
            body, text="◩", width=3, command=self.choose_window_color
        )
        self.window_color_button.grid(row=2, column=1, sticky="e")
        self.window_opacity_scale = tk.Scale(
            body, from_=10, to=100, orient="horizontal",
            variable=self.window_opacity_var, command=self.apply_appearance,
            label="Прозрачность виджетов (%)",
        )
        self.window_opacity_scale.grid(row=3, column=0, columnspan=2, sticky="ew")

        tk.Label(body, text="Цвет текста виджетов:").grid(
            row=4, column=0, sticky="w", pady=(4, 0)
        )
        self.text_color_button = tk.Button(
            body, text="A", width=3, command=self.choose_text_color
        )
        self.text_color_button.grid(row=4, column=1, sticky="e", pady=(4, 0))
        self.text_opacity_scale = tk.Scale(
            body, from_=0, to=100, orient="horizontal",
            variable=self.text_opacity_var, command=self.apply_appearance,
            label="Прозрачность текста виджетов (%)",
        )
        self.text_opacity_scale.grid(row=5, column=0, columnspan=2, sticky="ew")

        self.widget_size_scale = tk.Scale(
            body, from_=50, to=200, orient="horizontal",
            variable=self.widget_size_var,
            label="Размер виджетов рабочего стола (%)",
        )
        self.widget_size_scale.grid(
            row=6, column=0, columnspan=2, sticky="ew"
        )

        tk.Label(body, text="Закреплять значки в трее (каждый отдельно):").grid(
            row=7, column=0, columnspan=2, sticky="w", pady=(8, 2)
        )
        self.tray_options_frame = tk.Frame(body)
        self.tray_options_frame.grid(row=8, column=0, columnspan=2, sticky="ew")
        self.refresh_tray_options()

        tk.Label(body, text="Виджеты рабочего стола (каждый отдельно):").grid(
            row=9, column=0, columnspan=2, sticky="w", pady=(8, 2)
        )
        self.desktop_options_frame = tk.Frame(body)
        self.desktop_options_frame.grid(row=10, column=0, columnspan=2, sticky="ew")
        self.refresh_desktop_options()

        self.info_button = tk.Button(
            body, text="i", width=4, command=self.open_test_menu
        )
        self.info_button.grid(
            row=11, column=0, columnspan=2, pady=(9, 0)
        )
        body.columnconfigure(0, weight=1)
        self.style_settings_window()
        window.place(x=0, y=0, relwidth=1, relheight=1)
        window.lower()

    def create_test_view(self):
        window = tk.Frame(self.view_container, bg=UI_BG)
        self.test_view = window
        title_bar = tk.Frame(window, padx=14, pady=9, bg=UI_PANEL)
        self.test_title_bar = title_bar
        title_bar.pack(fill="x")
        self.test_title_label = tk.Label(
            title_bar, text="О программе", font=("Segoe UI", 11, "bold"),
            bg=UI_PANEL, fg=UI_TEXT,
        )
        self.test_title_label.pack(side="left")
        back_button = tk.Button(
            title_bar, text="←", width=3, command=self.show_settings_view
        )
        self.style_icon_button(back_button)
        back_button.pack(side="right")
        self.test_version_label = tk.Label(
            window, text="Moontracker v 0.35",
            font=("Segoe UI", 33, "bold"),
            bg=UI_BG, fg=UI_TEXT,
        )
        self.test_version_label.pack(fill="x", padx=12, pady=(22, 18))
        self.test_description_label = tk.Label(
            window,
            text=(
                "Эта программа создана с помощью искусственного интеллекта "
                "и предназначена для подключения к Moonraker API. Она не "
                "заявляет прав на Moonraker или иные чужие произведения и "
                "материалы. Исходный проект Moonraker распространяется по "
                "лицензии GNU General Public License версии 3.0 (GPL-3.0), "
                "которая разрешает использовать, копировать, изменять и "
                "распространять его код при соблюдении условий лицензии. "
                "Само подключение к API не означает, что эта программа "
                "является частью Moonraker или автоматически подпадает "
                "под GPL-3.0."
            ),
            font=("Segoe UI", 11),
            justify="left",
            anchor="nw",
            bg=UI_BG,
            fg=UI_TEXT,
        )
        self.test_description_label.pack(
            fill="x", padx=20, pady=(0, 20)
        )
        window.bind("<Configure>", self.resize_test_description)
        window.place(x=0, y=0, relwidth=1, relheight=1)
        window.lower()

    def resize_test_description(self, event):
        if (
            event.widget is self.test_view
            and self.test_version_label
            and self.test_version_label.winfo_exists()
            and self.test_description_label
            and self.test_description_label.winfo_exists()
        ):
            self.test_version_label.configure(
                wraplength=max(200, event.width - 24)
            )
            self.test_description_label.configure(
                wraplength=max(200, event.width - 40)
            )

    def open_test_menu(self):
        if self.view_animation_id:
            return
        if not self.test_view or not self.test_view.winfo_exists():
            self.create_test_view()
        self.switch_view("test")

    def show_settings_view(self):
        if not self.view_animation_id:
            self.switch_view("settings")

    def switch_view(self, destination, step=0):
        views = {
            "main": self.main_view,
            "settings": self.settings_view,
            "test": self.test_view,
        }
        target_view = views.get(destination)
        if not target_view or not target_view.winfo_exists():
            self.view_animation_id = None
            return
        fade_out_steps = 6
        fade_in_steps = 8
        total_steps = fade_out_steps + fade_in_steps

        if step <= fade_out_steps:
            self.attributes("-alpha", 1 - step / fade_out_steps)
            if step == fade_out_steps:
                target_view.tkraise()
        else:
            fade_in_progress = (step - fade_out_steps) / fade_in_steps
            self.attributes("-alpha", fade_in_progress)

        if step < total_steps:
            self.view_animation_id = self.after(
                15,
                lambda: self.switch_view(destination, step + 1),
            )
            return

        self.attributes("-alpha", 1.0)
        self.view_animation_id = None
        self.current_view = destination
        self.settings_visible = destination in ("settings", "test")
        if destination == "settings":
            self.address_entry.focus_set()

    def update_settings_scroll_region(self, _event=None):
        if self.settings_canvas and self.settings_canvas.winfo_exists():
            self.settings_canvas.configure(
                scrollregion=self.settings_canvas.bbox("all")
            )

    def resize_settings_content(self, event):
        if self.settings_canvas and self.settings_canvas.winfo_exists():
            self.settings_canvas.itemconfigure(
                self.settings_body_window, width=event.width
            )

    def scroll_settings(self, event):
        canvas = self.settings_canvas
        if (
            self.settings_view and self.settings_view.winfo_exists()
            and self.current_view == "settings"
            and canvas and canvas.winfo_exists()
            and event.widget.winfo_toplevel() is self
        ):
            canvas.yview_scroll(int(-event.delta / 120), "units")

    def style_settings_window(self):
        window = self.settings_view
        if not window or not window.winfo_exists():
            return
        window.configure(bg=UI_BG)
        for widget in window.winfo_children():
            self.style_settings_widget(widget)

    def style_settings_widget(self, widget):
        widget_class = widget.winfo_class()
        try:
            if widget_class == "Frame":
                widget.configure(bg=UI_PANEL)
            elif widget_class == "Label":
                widget.configure(bg=widget.master.cget("bg"), fg=UI_TEXT)
            elif widget_class == "Button":
                self.style_icon_button(widget)
            elif widget_class == "Entry":
                widget.configure(
                    bg=UI_PANEL_LIGHT, fg=UI_TEXT, insertbackground=UI_TEXT,
                    relief="flat", borderwidth=0, highlightthickness=1,
                    highlightbackground=UI_PANEL_LIGHT, highlightcolor=UI_MUTED,
                )
            elif widget_class == "Scale":
                widget.configure(
                    bg=UI_BG, fg=UI_TEXT, troughcolor=UI_PANEL_LIGHT,
                    activebackground=UI_MUTED, highlightthickness=0,
                    relief="flat", borderwidth=0,
                )
            elif widget_class == "Checkbutton":
                widget.configure(
                    bg=UI_PANEL, fg=UI_TEXT, activebackground=UI_PANEL,
                    activeforeground=UI_TEXT, selectcolor=UI_PANEL_LIGHT,
                    relief="flat", borderwidth=0, highlightthickness=0,
                )
            else:
                widget.configure(bg=UI_BG)
        except tk.TclError:
            pass
        for child in widget.winfo_children():
            self.style_settings_widget(child)

    def choose_color(self, variable, title):
        color = colorchooser.askcolor(
            color=variable.get(), title=title, parent=self
        )[1]
        if color:
            variable.set(color)
            self.apply_appearance()
            self.style_settings_window()

    def choose_window_color(self):
        self.choose_color(self.window_color_var, "Цвет фона виджетов")

    def choose_text_color(self):
        self.choose_color(self.text_color_var, "Цвет текста виджетов")

    def connect_from_settings(self):
        address = normalize_base_url(self.address_var.get())
        if not address:
            messagebox.showerror("Ошибка", "Введите корректный IP-адрес или URL.", parent=self)
            return
        self.address_var.set(address)
        self.save_config()
        self.status_var.set(f"Подключение к {address}...")
        self.start_worker()
        self.close_settings()

    def close_settings(self):
        window = self.settings_view
        if (
            not window or not window.winfo_exists()
            or not self.settings_visible or self.view_animation_id
        ):
            return
        self.save_config()
        self.switch_view("main")

    def update_scroll_region(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def scroll_rows(self, event):
        self.canvas.yview_scroll(int(-event.delta / 120), "units")

    def resize_data_frame(self, event):
        self.canvas.itemconfigure(self.data_window, width=event.width)

    def start_worker(self):
        address = normalize_base_url(self.address_var.get())
        if not address:
            self.status_var.set("Введите корректный IP-адрес или URL в настройках")
            return
        self.address_var.set(address)
        self.save_config()
        if self.worker and self.worker.is_alive():
            self.stop_requested.set()
            self.worker.join(timeout=0.2)
        self.stop_requested.clear()
        self.worker = threading.Thread(
            target=self.poll_temperatures, args=(address,), daemon=True
        )
        self.worker.start()

    def poll_temperatures(self, base_url):
        try:
            listed = get_json(base_url + "/printer/objects/list")
            objects = listed.get("result", {}).get("objects", [])
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            self.after(0, self.status_var.set, f"Ошибка подключения: {exc}")
            self.after(0, self.refresh_rows, {})
            return

        temperature_objects = [
            name for name in objects
            if name.startswith(("extruder", "heater_bed", "heater_generic",
                                "temperature_sensor", "temperature_fan", "tmc2240"))
            and name != "extruder_offset_calibration"
        ]
        query_fields = {
            name: "temperature,target" for name in temperature_objects
        }
        if "print_stats" in objects:
            query_fields["print_stats"] = "print_duration,total_duration,state,info"
        if "display_status" in objects:
            query_fields["display_status"] = "progress"
        if "virtual_sdcard" in objects:
            query_fields["virtual_sdcard"] = "progress,is_active"
        while not self.stop_requested.is_set():
            try:
                params = "&".join(
                    f"{quote(name, safe='')}={fields}"
                    for name, fields in query_fields.items()
                )
                url = base_url + "/printer/objects/query"
                if params:
                    url += "?" + params
                result = get_json(url)
                status_objects = result.get("result", {}).get("status", {})
                self.after(0, self.refresh_rows, status_objects)
                self.after(0, self.status_var.set, f"Подключено: {base_url}")
            except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
                self.after(0, self.status_var.set, f"Ошибка обновления: {exc}")
            self.stop_requested.wait(2)

    def refresh_rows(self, status_objects):
        rows = {}
        temperatures = {}
        widget_metrics = {}
        for name in sorted(status_objects):
            data = status_objects[name]
            if isinstance(data, dict) and "temperature" in data:
                temperature = data["temperature"]
                label = DISPLAY_NAMES.get(name, name)
                value = (
                    "—" if temperature is None
                    else f"{float(temperature):.1f} °C"
                )
                target = data.get("target")
                target_value = (
                    "—" if target is None else f"{float(target):.1f} °C"
                )
                rows[name] = (label, value, target_value)
                temperatures[name] = temperature
                widget_metrics[name] = (label, value)

        for name, (label, value) in build_print_metrics(status_objects).items():
            rows[name] = (label, value, "—")
            widget_metrics[name] = (label, value)

        for name in set(self.row_widgets) - set(rows):
            for widget in self.row_widgets.pop(name):
                widget.destroy()

        text = UI_TEXT
        self.latest_temperatures = temperatures
        self.latest_widget_metrics = widget_metrics
        for row_index, (name, values) in enumerate(rows.items()):
            if name not in self.row_widgets:
                labels = []
                for column, value in enumerate(values):
                    label = tk.Label(self.data_frame, anchor="w", padx=2, pady=3)
                    label.grid(row=row_index, column=column, sticky="ew", padx=(0, 6))
                    labels.append(label)
                self.row_widgets[name] = labels
            for label, value in zip(self.row_widgets[name], values):
                label.configure(text=value, bg=UI_BG, fg=text)
                label.grid_configure(row=row_index)
        for column in range(3):
            self.data_frame.grid_columnconfigure(column, weight=(3 if column == 0 else 2))
        self.update_scroll_region()
        self.refresh_tray_options()
        self.refresh_desktop_options()
        self.update_tray_icons()
        self.update_desktop_widgets()

    def refresh_tray_options(self):
        frame = self.tray_options_frame
        if not frame or not frame.winfo_exists():
            return
        names = sorted(self.latest_temperatures)
        if not names:
            if self.tray_empty_label is None or not self.tray_empty_label.winfo_exists():
                self.tray_empty_label = tk.Label(
                    frame, text="Датчики появятся после подключения."
                )
                self.tray_empty_label.pack(anchor="w")
            return
        if self.tray_empty_label and self.tray_empty_label.winfo_exists():
            self.tray_empty_label.destroy()
        self.tray_empty_label = None

        for name in list(self.tray_option_widgets):
            if name not in names:
                self.tray_option_widgets.pop(name).destroy()
        for name in names:
            variable = self.tray_vars.get(name)
            if variable is None:
                saved = self.config_data.get("tray_enabled", {})
                variable = tk.BooleanVar(
                    master=self, value=saved.get(name, True)
                )
                self.tray_vars[name] = variable
            checkbox = self.tray_option_widgets.get(name)
            if checkbox is None or not checkbox.winfo_exists():
                label = DISPLAY_NAMES.get(name, name)
                checkbox = tk.Checkbutton(
                    frame,
                    text=f"{tray_short_name(name)} — {label}",
                    variable=variable,
                    command=lambda sensor=name: self.tray_setting_changed(sensor),
                    anchor="w",
                )
                self.tray_option_widgets[name] = checkbox
                checkbox.pack(anchor="w", fill="x")
        self.style_settings_window()

    def tray_setting_changed(self, _name):
        self.config_data["tray_enabled"] = {
            name: variable.get() for name, variable in self.tray_vars.items()
        }
        self.save_config()
        self.update_tray_icons()

    def refresh_desktop_options(self):
        frame = self.desktop_options_frame
        if not frame or not frame.winfo_exists():
            return
        names = sorted(self.latest_widget_metrics)
        if not names:
            if self.desktop_empty_label is None or not self.desktop_empty_label.winfo_exists():
                self.desktop_empty_label = tk.Label(
                    frame, text="Показатели появятся после подключения."
                )
                self.desktop_empty_label.pack(anchor="w")
            return
        if self.desktop_empty_label and self.desktop_empty_label.winfo_exists():
            self.desktop_empty_label.destroy()
        self.desktop_empty_label = None

        for name in list(self.desktop_option_widgets):
            if name not in names:
                self.desktop_option_widgets.pop(name)["row"].destroy()
        for name in names:
            variable = self.desktop_widget_vars.get(name)
            if variable is None:
                saved = self.config_data.get("desktop_widget_enabled", {})
                variable = tk.BooleanVar(master=self, value=saved.get(name, True))
                self.desktop_widget_vars[name] = variable
            pinned = self.desktop_pin_vars.get(name)
            if pinned is None:
                saved = self.config_data.get("desktop_widget_pinned", {})
                pinned = tk.BooleanVar(master=self, value=saved.get(name, True))
                self.desktop_pin_vars[name] = pinned
            widgets = self.desktop_option_widgets.get(name)
            if widgets is None or not widgets["row"].winfo_exists():
                row = tk.Frame(frame)
                label = self.latest_widget_metrics[name][0]
                checkbox = tk.Checkbutton(
                    row,
                    text=f"{tray_short_name(name)} — {label}",
                    variable=variable,
                    command=lambda sensor=name: self.desktop_widget_setting_changed(sensor),
                    anchor="w",
                )
                checkbox.pack(side="left", anchor="w", fill="x", expand=True)
                pin_checkbox = tk.Checkbutton(
                    row,
                    text="Закрепить позицию",
                    variable=pinned,
                    command=lambda sensor=name: self.desktop_widget_pin_changed(sensor),
                )
                pin_checkbox.pack(side="right", anchor="e")
                row.pack(anchor="w", fill="x")
                self.desktop_option_widgets[name] = {
                    "row": row, "enabled": checkbox, "pinned": pin_checkbox,
                }
        self.style_settings_window()

    def desktop_widget_setting_changed(self, _name):
        self.config_data["desktop_widget_enabled"] = {
            name: variable.get()
            for name, variable in self.desktop_widget_vars.items()
        }
        self.save_config()
        self.update_desktop_widgets()

    def desktop_widget_pin_changed(self, _name):
        self.config_data["desktop_widget_pinned"] = {
            name: variable.get()
            for name, variable in self.desktop_pin_vars.items()
        }
        self.save_config()
        self.update_desktop_widgets()

    def get_widget_positions(self):
        positions = dict(self.config_data.get("desktop_widget_positions", {}))
        for name, state in self.desktop_widgets.items():
            window = state["window"]
            if window.winfo_exists():
                window.update_idletasks()
                positions[name] = {"x": window.winfo_x(), "y": window.winfo_y()}
        return positions

    def create_desktop_widget(self, name, label, value):
        window = tk.Toplevel(self)
        window.overrideredirect(True)
        window.attributes("-topmost", True)
        window.configure(bg=self.window_color_var.get())
        window.attributes("-alpha", self.window_opacity_var.get() / 100)

        text = blend_color(
            self.text_color_var.get(),
            self.window_color_var.get(),
            self.text_opacity_var.get(),
            self.window_opacity_var.get(),
        )
        header = tk.Frame(window, bg=self.window_color_var.get())
        header.pack(fill="x")
        name_label = tk.Label(
            header,
            text=label,
            bg=self.window_color_var.get(),
            fg=text,
            font=("Segoe UI", 9),
            anchor="w",
        )
        name_label.pack(side="left", fill="x", expand=True, padx=(8, 0), pady=(4, 0))
        pin_button = tk.Button(
            header,
            text=self.widget_pin_button_text(name),
            command=lambda sensor=name: self.toggle_widget_pin(sensor),
            bg=self.window_color_var.get(),
            fg=text,
            activebackground=self.window_color_var.get(),
            activeforeground=text,
            relief="flat",
            borderwidth=0,
            padx=6,
            font=("Segoe UI Emoji", 10),
        )
        pin_button.pack(side="right", padx=(0, 5), pady=(2, 0))
        temperature_label = tk.Label(
            window,
            text=value,
            bg=self.window_color_var.get(),
            fg=text,
            font=("Segoe UI", 18, "bold"),
        )
        temperature_label.pack(fill="both", expand=True, padx=8, pady=(0, 5))

        saved = self.config_data.get("desktop_widget_positions", {}).get(name)
        if saved:
            x, y = saved["x"], saved["y"]
        else:
            x = 24
            y = 80 + sorted(self.latest_widget_metrics).index(name) * 74
        scale = self.widget_size_var.get() / 100
        window.geometry(f"{round(210 * scale)}x{round(68 * scale)}+{x}+{y}")
        state = {
            "window": window,
            "header": header,
            "name_label": name_label,
            "temperature_label": temperature_label,
            "pin_button": pin_button,
            "drag_start": None,
        }
        window.update_idletasks()
        self.apply_desktop_widget_size(state)
        self.desktop_widgets[name] = state
        for widget in (window, header, name_label, temperature_label):
            widget.bind(
                "<ButtonPress-1>",
                lambda event, sensor=name: self.begin_widget_drag(sensor, event),
            )
            widget.bind(
                "<B1-Motion>",
                lambda event, sensor=name: self.move_widget_drag(sensor, event),
            )
            widget.bind(
                "<ButtonRelease-1>",
                lambda _event, sensor=name: self.finish_widget_drag(sensor),
            )

    def apply_desktop_widget_size(self, state):
        scale = self.widget_size_var.get() / 100
        state["window"].geometry(
            f"{round(210 * scale)}x{round(68 * scale)}"
            f"+{state['window'].winfo_x()}+{state['window'].winfo_y()}"
        )
        state["name_label"].configure(
            font=("Segoe UI", max(6, round(9 * scale))),
        )
        state["pin_button"].configure(
            font=("Segoe UI Emoji", max(6, round(10 * scale))),
            padx=max(2, round(6 * scale)),
        )
        state["temperature_label"].configure(
            font=("Segoe UI", max(9, round(18 * scale)), "bold")
        )
        state["name_label"].pack_configure(
            padx=(max(2, round(8 * scale)), 0),
            pady=(max(1, round(4 * scale)), 0),
        )
        state["pin_button"].pack_configure(
            padx=(0, max(2, round(5 * scale))),
            pady=(max(1, round(2 * scale)), 0),
        )
        state["temperature_label"].pack_configure(
            padx=max(2, round(8 * scale)),
            pady=(0, max(2, round(5 * scale))),
        )

    def prevent_desktop_widget_overlap(self):
        placed = []
        screen_left, screen_top, screen_right, screen_bottom = (
            self.desktop_screen_bounds()
        )
        active_widgets = [
            state["window"]
            for state in self.desktop_widgets.values()
            if state["window"].winfo_exists()
        ]
        for state in self.desktop_widgets.values():
            window = state["window"]
            if not window.winfo_exists():
                continue
            window.update_idletasks()
            original_x, original_y = window.winfo_x(), window.winfo_y()
            width, height = window.winfo_width(), window.winfo_height()
            x, y = self.constrain_widget_to_screen(
                original_x, original_y, width, height
            )

            def collides(candidate_x, candidate_y):
                outside_screen = (
                    candidate_x < screen_left
                    or candidate_y < screen_top
                    or candidate_x + width > screen_right
                    or candidate_y + height > screen_bottom
                )
                return outside_screen or any(
                    candidate_x < other_x + other_width
                    and candidate_x + width > other_x
                    and candidate_y < other_y + other_height
                    and candidate_y + height > other_y
                    for other_x, other_y, other_width, other_height in placed
                )

            moved = (x, y) != (original_x, original_y)
            if collides(x, y):
                candidates = []
                moved = False
                for distance in range(1, len(active_widgets) * 2 + 2):
                    candidates.extend((
                        (x + distance * (width + 8), y),
                        (x - distance * (width + 8), y),
                        (x, y + distance * (height + 8)),
                        (x, y - distance * (height + 8)),
                    ))
                    free = [
                        (candidate_x, candidate_y)
                        for candidate_x, candidate_y in candidates[-4:]
                        if not collides(candidate_x, candidate_y)
                    ]
                    if free:
                        x, y = min(
                            free,
                            key=lambda position: (
                                position[0] - window.winfo_x()
                            ) ** 2 + (
                                position[1] - window.winfo_y()
                            ) ** 2,
                        )
                        moved = True
                        break
                if not moved:
                    for candidate_y in range(
                        screen_top, screen_bottom - height + 1, height + 8
                    ):
                        found = False
                        for candidate_x in range(
                            screen_left, screen_right - width + 1, width + 8
                        ):
                            if not collides(candidate_x, candidate_y):
                                x, y = candidate_x, candidate_y
                                found = True
                                break
                        if found:
                            moved = True
                            break
                    if not found:
                        x, y = self.constrain_widget_to_screen(
                            original_x, original_y, width, height
                        )
            if moved or collides(x, y):
                window.geometry(f"{width}x{height}+{x}+{y}")
                window.update_idletasks()

            placed.append((x, y, width, height))

    def desktop_screen_bounds(self):
        left, top = self.winfo_vrootx(), self.winfo_vrooty()
        width, height = self.winfo_vrootwidth(), self.winfo_vrootheight()
        if width <= 0 or height <= 0:
            left = top = 0
            width, height = self.winfo_screenwidth(), self.winfo_screenheight()
        return left, top, left + width, top + height

    def constrain_widget_to_screen(self, x, y, width, height):
        left, top, right, bottom = self.desktop_screen_bounds()
        if width >= right - left:
            x = left
        else:
            x = min(max(x, left), right - width)
            if x - left <= 8:
                x = left
            elif right - (x + width) <= 8:
                x = right - width
        if height >= bottom - top:
            y = top
        else:
            y = min(max(y, top), bottom - height)
            if y - top <= 8:
                y = top
            elif bottom - (y + height) <= 8:
                y = bottom - height
        return x, y

    def is_widget_pinned(self, name):
        variable = self.desktop_pin_vars.get(name)
        if variable is not None:
            return variable.get()
        return self.config_data.get("desktop_widget_pinned", {}).get(name, True)

    def widget_pin_button_text(self, name):
        return "🔒" if self.is_widget_pinned(name) else "🔓"

    def toggle_widget_pin(self, name):
        variable = self.desktop_pin_vars.get(name)
        if variable is None:
            variable = tk.BooleanVar(master=self, value=self.is_widget_pinned(name))
            self.desktop_pin_vars[name] = variable
        variable.set(not variable.get())
        self.config_data["desktop_widget_pinned"] = self.preferences_with_vars(
            "desktop_widget_pinned", self.desktop_pin_vars
        )
        self.save_config()
        self.update_desktop_widgets()

    def begin_widget_drag(self, name, event):
        if self.is_widget_pinned(name):
            return
        state = self.desktop_widgets.get(name)
        if state:
            state["drag_start"] = (
                event.x_root, event.y_root,
                state["window"].winfo_x(), state["window"].winfo_y(),
            )

    def move_widget_drag(self, name, event):
        if self.is_widget_pinned(name):
            return
        state = self.desktop_widgets.get(name)
        if not state or not state["drag_start"]:
            return
        start = state["drag_start"]
        x = start[2] + event.x_root - start[0]
        y = start[3] + event.y_root - start[1]
        window = state["window"]
        width, height = window.winfo_width(), window.winfo_height()
        x, y = self.constrain_widget_to_screen(x, y, width, height)
        x, y = self.snap_widget_position(name, x, y, width, height)
        x, y = self.resolve_widget_overlap(name, x, y, width, height)
        window.geometry(f"+{x}+{y}")

    def resolve_widget_overlap(self, name, x, y, width, height):
        screen_left, screen_top, screen_right, screen_bottom = (
            self.desktop_screen_bounds()
        )
        others = []
        for other_name, state in self.desktop_widgets.items():
            if other_name == name:
                continue
            window = state["window"]
            if not window.winfo_exists():
                continue
            window.update_idletasks()
            others.append((
                window.winfo_x(), window.winfo_y(),
                window.winfo_width(), window.winfo_height(),
            ))

        def collides(candidate_x, candidate_y):
            outside_screen = (
                candidate_x < screen_left
                or candidate_y < screen_top
                or candidate_x + width > screen_right
                or candidate_y + height > screen_bottom
            )
            return outside_screen or any(
                candidate_x < other_x + other_width
                and candidate_x + width > other_x
                and candidate_y < other_y + other_height
                and candidate_y + height > other_y
                for other_x, other_y, other_width, other_height in others
            )

        if not collides(x, y):
            return x, y

        candidates = []
        for other_x, other_y, other_width, other_height in others:
            candidates.extend((
                (other_x - width, y),
                (other_x + other_width, y),
                (x, other_y - height),
                (x, other_y + other_height),
            ))
        for distance in range(1, len(others) * 2 + 3):
            candidates.extend((
                (x + distance * (width + 8), y),
                (x - distance * (width + 8), y),
                (x, y + distance * (height + 8)),
                (x, y - distance * (height + 8)),
            ))
            free = [
                position for position in candidates
                if not collides(*position)
            ]
            if free:
                return min(
                    free,
                    key=lambda position: (
                        (position[0] - x) ** 2 + (position[1] - y) ** 2
                    ),
                )

        for candidate_y in range(
            screen_top, screen_bottom - height + 1, height + 8
        ):
            for candidate_x in range(
                screen_left, screen_right - width + 1, width + 8
            ):
                if not collides(candidate_x, candidate_y):
                    return candidate_x, candidate_y

        return self.constrain_widget_to_screen(x, y, width, height)

    def snap_widget_position(self, name, x, y, width, height):
        threshold = 8
        closest_x = (threshold + 1, x, None)
        closest_y = (threshold + 1, y, None)
        closest_overlap = None

        for other_name, other in self.desktop_widgets.items():
            if other_name == name:
                continue
            window = other["window"]
            if not window.winfo_exists():
                continue
            window.update_idletasks()
            other_x, other_y = window.winfo_x(), window.winfo_y()
            other_width, other_height = window.winfo_width(), window.winfo_height()

            overlaps = (
                x < other_x + other_width
                and x + width > other_x
                and y < other_y + other_height
                and y + height > other_y
            )
            if overlaps:
                edge_targets = (
                    ("x", other_x - width),
                    ("x", other_x + other_width),
                    ("y", other_y - height),
                    ("y", other_y + other_height),
                )
                for axis, target in edge_targets:
                    distance = abs(target - (x if axis == "x" else y))
                    if closest_overlap is None or distance < closest_overlap[0]:
                        closest_overlap = (
                            distance, axis, target,
                            (other_x, other_y, other_width, other_height),
                        )

            vertical_overlap = (
                y < other_y + other_height + threshold
                and y + height > other_y - threshold
            )
            if vertical_overlap:
                for candidate in (other_x - width, other_x + other_width):
                    distance = abs(candidate - x)
                    if distance <= threshold and distance < closest_x[0]:
                        closest_x = (distance, candidate, (other_x, other_y, other_width, other_height))

            horizontal_overlap = (
                x < other_x + other_width + threshold
                and x + width > other_x - threshold
            )
            if horizontal_overlap:
                for candidate in (other_y - height, other_y + other_height):
                    distance = abs(candidate - y)
                    if distance <= threshold and distance < closest_y[0]:
                        closest_y = (distance, candidate, (other_x, other_y, other_width, other_height))

        if closest_overlap:
            _, axis, target, anchor = closest_overlap
            other_x, other_y, other_width, other_height = anchor
            if axis == "x":
                x = target
                alignments = (
                    other_y,
                    other_y + other_height - height,
                    other_y + (other_height - height) // 2,
                )
                alignment = min(alignments, key=lambda value: abs(value - y))
                if abs(alignment - y) <= threshold:
                    y = alignment
            else:
                y = target
                alignments = (
                    other_x,
                    other_x + other_width - width,
                    other_x + (other_width - width) // 2,
                )
                alignment = min(alignments, key=lambda value: abs(value - x))
                if abs(alignment - x) <= threshold:
                    x = alignment
            return x, y

        snapped_x, snapped_y = closest_x[1], closest_y[1]
        if closest_x[2]:
            other_x, other_y, other_width, other_height = closest_x[2]
            alignments = (
                other_y,
                other_y + other_height - height,
                other_y + (other_height - height) // 2,
            )
            alignment = min(alignments, key=lambda target: abs(target - y))
            if abs(alignment - y) <= threshold:
                snapped_y = alignment
        if closest_y[2]:
            other_x, other_y, other_width, other_height = closest_y[2]
            alignments = (
                other_x,
                other_x + other_width - width,
                other_x + (other_width - width) // 2,
            )
            alignment = min(alignments, key=lambda target: abs(target - x))
            if abs(alignment - x) <= threshold:
                snapped_x = alignment

        return snapped_x, snapped_y

    def finish_widget_drag(self, _name):
        self.save_config()

    def update_desktop_widgets(self):
        saved_enabled = self.config_data.get("desktop_widget_enabled", {})
        enabled = {
            name: variable.get()
            for name, variable in self.desktop_widget_vars.items()
        }
        for name in list(self.desktop_widgets):
            if (
                name not in self.latest_widget_metrics
                or not enabled.get(name, saved_enabled.get(name, True))
            ):
                state = self.desktop_widgets.pop(name)
                window = state["window"]
                if window.winfo_exists():
                    window.destroy()

        for name, (label, value) in self.latest_widget_metrics.items():
            if not enabled.get(name, saved_enabled.get(name, True)):
                continue
            state = self.desktop_widgets.get(name)
            if state is None:
                self.create_desktop_widget(name, label, value)
            else:
                state["window"].attributes("-topmost", True)
                state["name_label"].configure(text=label)
                state["pin_button"].configure(
                    text=self.widget_pin_button_text(name)
                )
                state["temperature_label"].configure(
                    text=value
                )

    def make_tray_image(self, name, temperature):
        colors = (
            "#26734d", "#246c9c", "#8d5b22", "#7d3f8c",
            "#9a3e3e", "#3b7180", "#6a7130", "#594b8d",
        )
        color = colors[zlib.crc32(name.encode("utf-8")) % len(colors)]
        image = Image.new("RGBA", (96, 96), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((3, 3, 93, 93), radius=18, fill=color)
        try:
            value = "—" if temperature is None else str(round(float(temperature)))
            font_size = 64 if len(value) <= 2 else 50 if len(value) == 3 else 40
            value_font = ImageFont.truetype("arialbd.ttf", font_size)
        except OSError:
            value = "—" if temperature is None else str(round(float(temperature)))
            value_font = ImageFont.load_default()
        draw.text(
            (48, 48), value, fill="#ffffff", font=value_font,
            anchor="mm", stroke_width=1, stroke_fill="#111111",
        )
        return image, value

    def tray_tooltip(self, name, temperature):
        label = DISPLAY_NAMES.get(name, name)
        value = "—" if temperature is None else f"{float(temperature):.1f}°C"
        return f"{tray_short_name(name)}: {value} ({label})"[:127]

    def update_tray_icons(self):
        enabled = {
            name: variable.get() for name, variable in self.tray_vars.items()
        }
        for name in list(self.tray_icons):
            if not enabled.get(name, self.config_data.get("tray_enabled", {}).get(name, True)):
                self.tray_icons.pop(name)["icon"].stop()

        for name, temperature in self.latest_temperatures.items():
            if not enabled.get(name, self.config_data.get("tray_enabled", {}).get(name, True)):
                continue
            image, icon_value = self.make_tray_image(name, temperature)
            tooltip = self.tray_tooltip(name, temperature)
            state = self.tray_icons.get(name)
            if state is not None:
                if state["title"] != tooltip:
                    state["icon"].title = tooltip
                    state["title"] = tooltip
                if state["value"] != icon_value:
                    state["icon"].icon = image
                    state["value"] = icon_value
                continue

            menu = pystray.Menu(
                pystray.MenuItem(
                    "Открыть монитор",
                    lambda _icon, _item: self.after(0, self.restore_window),
                    default=True,
                ),
                pystray.MenuItem(
                    "Выход",
                    lambda _icon, _item: self.after(0, self.on_close),
                ),
            )
            icon_id = f"moonraker-{zlib.crc32(name.encode('utf-8')):08x}"
            icon = pystray.Icon(icon_id, image, tooltip, menu)
            self.tray_icons[name] = {
                "icon": icon, "title": tooltip, "value": icon_value,
            }
            icon.run_detached()

    def minimize_to_tray(self):
        self.update_tray_icons()
        if not self.tray_icons:
            self.status_var.set("Включите хотя бы один датчик в настройках трея.")
            return
        self.withdraw()

    def restore_window(self):
        self.deiconify()
        self.lift()
        self.focus_force()

    def on_close(self):
        self.stop_requested.set()
        for state in list(self.tray_icons.values()):
            state["icon"].stop()
        self.tray_icons.clear()
        if self.pending_save_id:
            self.after_cancel(self.pending_save_id)
            self.pending_save_id = None
        try:
            self.save_config()
        finally:
            self.destroy()


if __name__ == "__main__":
    app = TemperatureMonitor()
    app.mainloop()
