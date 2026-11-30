""" UI Interface module """

import math
import tkinter.font as tkfont
from collections import deque
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from typing import Any

import customtkinter as ctk

from .config import (
    CLOCK_FORMAT, CONSOLE_CHARS, CONSOLE_HISTORY, CONSOLE_LINES, CONSOLE_PROMPT,
    CYCLE_SIZE, C_ACCENT, C_ACCENT_DIM, C_BG, C_BORDER, C_CARD, C_CARD_ALT,
    C_DAY, C_MOON, C_MUTED, C_NIGHT, C_SIDEBAR, C_TEXT, GAP, MONO_FONTS,
    RING_W, R_CARD, R_HERO, R_TILE, SANS_FONTS, TEL_REFRESH_MS,
    TEL_SLOW_EVERY, WINDOW_H, WINDOW_W, )
from .datamanager import DataManager

# CONSTANTS #
NAV = (("home", "◎"), ("telemetry", "≡"), ("console", ">_"), ("settings", "⚙"))
TILES = (("TARGET TEMP", "target_temp", "°C"), ("TARGET pH", "target_ph", ""))
READINGS = (("Current temperature", "temp", "°C"), ("Current pH", "ph", ""), ("Current turbidity", "turbidity", "%"))
AERATION_ITEMS = (("Day", "aeration_day", "%"), ("Night", "aeration_night", "%"))
LIGHT_ITEMS = (("Top Light", "light_top", "%"), ("Side Light", "light_side", "%"), ("Bottom Light", "light_bottom", "%"))

MACHINE_STATES: dict[int, str] = {}
TREND_ROWS = (("day", "day_ago"), ("week", "week_ago"))
TREND_COLS = (
    ("Temperature", "temp", "°", 1, False),
    ("pH", "ph", "", 2, False),
    ("Grow", "turbidity_percent", "%", 0, True), )
CHARTS = (
    ("temp", "Temperature", "°C", C_DAY, 1, 1.0),
    ("ph", "pH", "", C_NIGHT, 2, 0.4),
    ("turbidity_percent", "Growth (turbidity)", "%", C_ACCENT, 1, 5.0), )
CHART_SPANS = {"D": ("day", 86400), "W": ("week", 604800), "M": ("month", 2592000)}
CHART_H = 150
REACTOR_W, REACTOR_H = 112, 148

# EXTERNAL HELPERS #
def card(parent: Any, radius: int = R_CARD, fg: str = C_CARD) -> ctk.CTkFrame:
    """ Rounded panel with a thin border """
    return ctk.CTkFrame(parent, corner_radius=radius, fg_color=fg, border_width=1, border_color=C_BORDER)

# CLASS #
class App(ctk.CTk):
    """ UI App """

    def __init__(self, system_queue: Queue, ui_queue: Queue, data_manager: DataManager | None = None):
        """ Class init """
        ctk.set_appearance_mode("dark")
        super().__init__()

        self.system_queue, self.ui_queue = system_queue, ui_queue
        self.gui_command_buffer: Queue[Any] = Queue()
        self.data_manager = data_manager if data_manager is not None else DataManager(system_queue, ui_queue)

        self.title("xiPBR ControlApp")
        self.geometry(f"{WINDOW_W}x{WINDOW_H}")
        self.minsize(WINDOW_W, WINDOW_H)
        self.configure(fg_color=C_BG)

        installed = set(tkfont.families())
        self._sans = next((f for f in SANS_FONTS if f in installed), SANS_FONTS[-1])
        self._mono = next((f for f in MONO_FONTS if f in installed), MONO_FONTS[-1])

        self.data: dict[str, Any] = self._initial_state()
        self.refs: dict[str, Any] = {}
        self.log_lines: deque[str] = deque(maxlen=CONSOLE_HISTORY)
        self.samples: dict[str, deque[tuple[float, float]]] = {}
        self.chart_range = {metric: "D" for metric, *_ in CHARTS}
        self.chart_cache: dict[str, list[tuple[float, float]]] = {}
        self._warned: set[str] = set()
        self._tel_job = None
        self._page = "home"
        self._pages = {
            "home": self.home_page,
            "telemetry": self.telemetry_page,
            "console": self.console_page,
            "settings": self.settings_page,
        }

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        sidebar = ctk.CTkFrame(self, width=64, corner_radius=0, fg_color=C_SIDEBAR)
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_propagate(False)
        sidebar.grid_columnconfigure(0, weight=1)
        sidebar.grid_rowconfigure(3, weight=1)
        self._nav: dict[str, ctk.CTkButton] = {}
        for i, (page, icon) in enumerate(NAV):
            btn = ctk.CTkButton(
                sidebar, text=icon, width=44, height=44, corner_radius=12, font=self._font(18, "bold"),
                fg_color="transparent", hover_color=C_CARD, text_color=C_MUTED,
                command=lambda p=page: self.router(p),
            )
            btn.grid(row=4 if page == "settings" else i, column=0,
                     pady=(14 if i == 0 else 4, 14 if page == "settings" else 4))
            self._nav[page] = btn

        self.content = ctk.CTkFrame(self, fg_color="transparent")
        self.content.grid(row=0, column=1, sticky="nsew", padx=(GAP, 12), pady=12)
        self.content.grid_columnconfigure(0, weight=1)
        self.content.grid_rowconfigure(0, weight=1)

        self._load_log_file()
        self._sync_from_storage()
        self._storage_tick()
        self.router("home")
        self._poll_commands()

    def _initial_state(self) -> dict[str, Any]:
        """ Initial UI state """
        return {
            "greeting": "Hello, User!",
            "well_being": "--",
            "days_until_harvest": "--d --h",
            "culture_name": "",
            "target_temp": "--",
            "target_ph": "--",
            "temp": "--",
            "ph": "--",
            "turbidity": "--",
            "updated_temp": "Updated: --",
            "updated_ph": "Updated: --",
            "updated_turbidity": "Updated: --",
            "harvest_status": "GROWING",
            "water_level": "N/A",
            "aeration_day": "--",
            "aeration_night": "--",
            "light_top": "--",
            "light_side": "--",
            "light_bottom": "--",
            "clock": "--:--  --.--.----",
            "wifi_level": 0,
            "day_fraction": 0.5,
            "cycle_pos": self._current_day_pos(),
        }

    def _current_day_pos(self) -> float:
        """ Current time of day normalized """
        now = datetime.now()
        seconds_since_midnight = now.hour * 3600 + now.minute * 60 + now.second
        return (seconds_since_midnight / 86400.0) % 1.0

    def _read_wifi_level(self) -> int:
        """ Reads Wi-Fi signal level """
        try:
            level = self.data_manager.get_wifi()
            if level is None:
                return 0
            return max(0, min(3, int(level)))
        except Exception as e:
            self._warn_once(f"get_wifi() unavailable: {e}")
            return 0

    def _format_log(self, log_type: str, msg: str) -> str:
        """ Format log line: [APP] (UI | <type>) <log> """
        return f"[APP] (UI | {log_type}) {msg}"

    def _resolve_log_path(self) -> Path | None:
        """ Resolve log file path """
        for attr in ("log_path", "log_file", "logs_path", "log_filepath"):
            val = getattr(self.data_manager, attr, None)
            if val:
                return Path(val)
        for const in ("LOG_FILE", "LOG_PATH", "LOGS_FILE"):
            val = globals().get(const)
            if val:
                return Path(val)
        default_path = Path("data/logs.log")
        return default_path if default_path.exists() else None

    def _load_log_file(self) -> None:
        """ Load existing log lines """
        path = self._resolve_log_path()
        if path is None or not path.exists():
            return
        try:
            with path.open("r", encoding="utf-8", errors="replace") as f:
                for raw_line in f:
                    line = raw_line.rstrip("\r\n")
                    if line:
                        self.log_lines.append(line)
        except Exception as e:
            self.log_lines.append(self._format_log("ERROR", f"Failed to read log file {path}: {e}"))

    def _read_metric(self, metric: str) -> Any:
        """ Read latest telemetry metric """
        try:
            val = self.data_manager.get_telemetry(metric, "now")
            return val
        except Exception as e:
            raise

    def _sync_from_storage(self) -> None:
        """ Load data into self.data from database, Wi-Fi & flat settings """
        updates: dict[str, Any] = {
            "wifi_level": self._read_wifi_level(),
            "cycle_pos": self._current_day_pos(),
        }

        for metric, key in (("temp", "temp"), ("ph", "ph"), ("turbidity_percent", "turbidity")):
            value = self._read_metric(metric)
            if value is not None:
                updates[key] = f"{float(value):.1f}"

        water_level = self._read_metric("water_level_ok")
        if water_level is not None:
            updates["water_level"] = "OK" if bool(water_level) else "LOW"

        updates["culture_name"] = self.data_manager.read_setting("culture_name", default="--")

        target_temp = self.data_manager.read_setting("environment.target_temp_c", "target_temp_c", "target_temp", default="--")
        if target_temp != "--" and target_temp is not None:
            try:
                updates["target_temp"] = f"{float(target_temp):.1f}"
            except ValueError:
                updates["target_temp"] = str(target_temp)
        else:
            target_temp_100 = self.data_manager.read_setting("target_temp_100", default=None)
            updates["target_temp"] = f"{float(target_temp_100)/100:.1f}" if target_temp_100 is not None else "--"

        target_ph = self.data_manager.read_setting("environment.target_ph", "target_ph", default="--")
        if target_ph != "--" and target_ph is not None:
            try:
                updates["target_ph"] = f"{float(target_ph):.1f}"
            except ValueError:
                updates["target_ph"] = str(target_ph)
        else:
            target_ph_10 = self.data_manager.read_setting("target_ph_10", default=None)
            updates["target_ph"] = f"{float(target_ph_10)/10:.1f}" if target_ph_10 is not None else "--"

        days_until = self.data_manager.read_setting("days_until_harvest", default="--d --h")
        if days_until is not None:
            updates["days_until_harvest"] = str(days_until)

        hours_active = self.data_manager.read_setting("daycycle.hours_active", "hours_active", default=None)
        if hours_active is not None and hours_active != "-":
            try:
                updates["day_fraction"] = max(0.05, min(0.95, float(hours_active) / 24.0))
            except ValueError:
                pass

        aeration_day = self.data_manager.read_setting("pwm.aeration_force_pct", "aeration_force", "aeration_force_pct", "aeration_day", default="--")
        updates["aeration_day"] = str(aeration_day)

        aeration_night = self.data_manager.read_setting("daycycle.aeration_force_night_pct", "aeration_force_n", "aeration_force_night_pct", "aeration_night", default="--")
        updates["aeration_night"] = str(aeration_night)

        light_top = self.data_manager.read_setting("pwm.lu_brightness_pct", "lu_brightness", "lu_brightness_pct", "light_top", default="--")
        updates["light_top"] = str(light_top)

        light_side = self.data_manager.read_setting("pwm.ls_brightness_pct", "ls_brightness", "ls_brightness_pct", "light_side", default="--")
        updates["light_side"] = str(light_side)

        light_bottom = self.data_manager.read_setting("pwm.lb_brightness_pct", "lb_brightness", "lb_brightness_pct", "light_bottom", default="--")
        updates["light_bottom"] = str(light_bottom)

        self.update_data(updates)

    def _storage_tick(self) -> None:
        """ DB refresh """
        try:
            self._sync_from_storage()
        except Exception as e:
            self.data_manager.write_log(self._format_log("ERROR", f"Storage sync error: {e}"))
        finally:
            self.after(TEL_REFRESH_MS, self._storage_tick)

    def _font(self, size: int, style: str = "normal", mono: bool = False) -> tuple[str, int, str]:
        return (self._mono if mono else self._sans, size, style)

    def _lbl(self, parent: Any, text: str = "", key: str | None = None, size: int = 14,
             style: str = "normal", color: str = C_TEXT, mono: bool = False, **kw: Any) -> ctk.CTkLabel:
        """ Label factory """
        if key:
            text = str(self.data.get(key, ""))
        label = ctk.CTkLabel(parent, text=text, height=0, font=self._font(size, style, mono),
                             text_color=color, **kw)
        if key:
            self.refs[key] = label
        return label

    def _metric(self, parent: Any, row: int, col: int, caption: str, key: str, unit: str,
                size: int = 15, padx: int = 18) -> None:
        """ One 'caption ........ value unit' """
        line = ctk.CTkFrame(parent, fg_color="transparent")
        line.grid(row=row, column=col, sticky="ew", padx=padx)
        line.grid_columnconfigure(0, weight=1)
        self._lbl(line, caption, size=size, color=C_MUTED).grid(row=0, column=0, sticky="sw")
        self._lbl(line, key=key, size=size, style="bold").grid(row=0, column=1, sticky="se")
        self._lbl(line, unit, size=size - 2, color=C_MUTED, width=34, anchor="w").grid(
            row=0, column=2, sticky="sw", padx=(3, 0))

    def _tail(self) -> str:
        """ Last CONSOLE_LINES log lines """
        lines = list(self.log_lines)[-CONSOLE_LINES:]
        return "\n".join(s if len(s) <= CONSOLE_CHARS else s[:CONSOLE_CHARS - 1] + "…" for s in lines)

    # === ROUTER & DATA === #
    def router(self, page_name: str | None = None) -> None:
        """ Pages router """
        page = page_name or self._page
        if page not in self._pages:
            return
        self._page = page
        self.refs.clear()
        for widget in self.content.winfo_children():
            widget.destroy()
        for key, btn in self._nav.items():
            on = key == page
            btn.configure(fg_color=C_CARD_ALT if on else "transparent",
                          text_color=C_ACCENT if on else C_MUTED,
                          border_width=int(on), border_color=C_ACCENT_DIM)
        frame = ctk.CTkFrame(self.content, fg_color="transparent")
        frame.grid(row=0, column=0, sticky="nsew")
        self._pages[page](frame)

    # === DATA & EVENTS === #
    def _poll_commands(self) -> None:
        """ Process GUI commands """
        try:
            while True:
                try:
                    item = self.gui_command_buffer.get_nowait()
                except Empty:
                    break

                try:
                    command, payload = item
                    match command:

                        case _:
                            self.data_manager.write_log(self._format_log("WARN", f"Unknown command: {command}"))

                except ValueError:
                    self.data_manager.write_log(
                        self._format_log("ERROR", f"Wrong command structure (CMD, PAYLOAD): {item}")
                    )

                except Exception as e:
                    self.data_manager.write_log(self._format_log("ERROR", f"System thread error: {e}"))

                finally:
                    self.gui_command_buffer.task_done()

            clock = datetime.now().strftime(CLOCK_FORMAT)
            day_pos = self._current_day_pos()
            if clock != self.data["clock"] or abs(day_pos - float(self.data["cycle_pos"])) > 1e-4:
                self.update_data({"clock": clock, "cycle_pos": day_pos})
        finally:
            self.after(150, self._poll_commands)

    def update_data(self, new: dict[str, Any]) -> None:
        """ Merges new values into self.data and refreshes UI """
        self.data.update(new)

        for key, value in new.items():
            if key in self.refs:
                self.refs[key].configure(text=str(value))

        if new.keys() & {"wifi_level", "day_fraction", "cycle_pos"}:
            self._draw_canvases()

    def log(self, text: str, log_type: str = "INFO") -> None:
        """ Append a line to log file and console history """
        formatted = self._format_log(log_type, text)
        self.data_manager.write_log(formatted)
        line = f"[{datetime.now():%H:%M:%S}] {formatted}"
        self.log_lines.append(line)

        if (preview := self.refs.get("console_preview")) is not None:
            preview.configure(text=self._tail())

        if (box := self.refs.get("console_box")) is not None:
            box.configure(state="normal")
            box.insert("end", line + "\n")
            box.see("end")
            box.configure(state="disabled")

    # === DRAWING === #
    def _draw_canvases(self) -> None:
        """ Redraw the Wi-Fi icon and the day/night ring """
        wifi, ring = self.refs.get("wifi_canvas"), self.refs.get("cycle_canvas")
        if wifi is not None:
            wifi.delete("all")
            level = int(self.data["wifi_level"])
            for i, r in enumerate((5, 9, 13), start=1):
                wifi.create_arc(13 - r, 16 - r, 13 + r, 16 + r, start=45, extent=90, style="arc",
                                outline=C_ACCENT if level >= i else C_BORDER, width=2)
            wifi.create_oval(11, 14, 15, 18, fill=C_ACCENT if level else C_BORDER, outline="")

        if ring is not None:
            c = CYCLE_SIZE / 2
            r = c - 14
            day = min(max(float(self.data["day_fraction"]), 0.05), 0.95)
            pos = float(self.data["cycle_pos"]) % 1.0

            def at(turn: float, radius: float) -> tuple[float, float]:
                a = math.tau * turn
                return c + radius * math.sin(a), c - radius * math.cos(a)

            ring.delete("all")
            box = (c - r, c - r, c + r, c + r)
            ring.create_arc(*box, start=90, extent=-360 * day, style="arc", outline=C_DAY, width=RING_W)
            ring.create_arc(*box, start=90 - 360 * day, extent=-360 * (1 - day), style="arc",
                            outline=C_NIGHT, width=RING_W)
            sx, sy = at(day / 2, r * 0.5)
            ring.create_oval(sx - 4, sy - 4, sx + 4, sy + 4, fill=C_DAY, outline="")
            for k in range(8):
                a = math.radians(45 * k)
                ring.create_line(sx + 7 * math.cos(a), sy + 7 * math.sin(a),
                                 sx + 10 * math.cos(a), sy + 10 * math.sin(a),
                                 fill=C_DAY, width=2, capstyle="round")
            mx, my = at(day + (1 - day) / 2, r * 0.5)
            ring.create_oval(mx - 7, my - 7, mx + 7, my + 7, fill=C_MOON, outline="")
            ring.create_oval(mx - 3, my - 8, mx + 9, my + 4, fill=C_CARD, outline="")
            px, py = at(pos, r)
            ring.create_oval(px - 7, py - 7, px + 7, py + 7, fill=C_TEXT, outline=C_CARD, width=2)

    # === PAGES === #
    def home_page(self, parent: ctk.CTkFrame) -> None:
        """ Home dashboard page """
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(0, weight=9, uniform="home")
        parent.grid_rowconfigure(1, weight=10, uniform="home")

        hero = card(parent, R_HERO)
        hero.grid(row=0, column=0, sticky="nsew", pady=(0, GAP))
        hero.grid_columnconfigure(0, weight=11, uniform="hero")
        hero.grid_columnconfigure(1, weight=9, uniform="hero")
        hero.grid_rowconfigure(0, weight=1)

        left = ctk.CTkFrame(hero, fg_color="transparent")
        left.grid(row=0, column=0, sticky="w", padx=(24, 8))
        self._lbl(left, key="greeting", size=17, style="bold").pack(anchor="w")

        wb_row = ctk.CTkFrame(left, fg_color="transparent")
        wb_row.pack(anchor="w", pady=(6, 4))
        self._lbl(wb_row, "Culture well-being", size=20, style="bold", color=C_TEXT).pack(side="left", anchor="s", pady=(0, 4))
        self._lbl(wb_row, key="well_being", size=34, style="bold", color=C_ACCENT).pack(side="left", padx=(10, 0))

        days = ctk.CTkFrame(left, fg_color="transparent")
        days.pack(anchor="w")
        self._lbl(days, "Days until harvest", size=14, color=C_MUTED).pack(side="left")
        self._lbl(days, key="days_until_harvest", size=14, style="bold").pack(side="left", padx=(6, 2))
        self._lbl(days, "d.", size=14, color=C_MUTED).pack(side="left")

        culture_box = ctk.CTkFrame(left, fg_color="transparent")
        culture_box.pack(anchor="w", pady=(12, 0))
        self._lbl(culture_box, key="culture_name", size=12, style="italic", color=C_ACCENT,
                  fg_color=C_CARD_ALT, corner_radius=12, pady=3).pack(side="left", padx=(0, 10))
        ctk.CTkButton(
            culture_box, text="Change Culture", width=104, height=22, corner_radius=11,
            font=self._font(10, "bold"), text_color=C_ACCENT, fg_color="transparent",
            hover_color=C_CARD_ALT, border_width=1, border_color=C_ACCENT_DIM,
            command=lambda: self.system_queue.put(("ui_event", {"event": "change_culture"})),
        ).pack(side="left")

        right = ctk.CTkFrame(hero, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 20), pady=14)
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)
        status = ctk.CTkFrame(right, fg_color="transparent")
        status.grid(row=0, column=0, sticky="e")
        self.refs["wifi_canvas"] = ctk.CTkCanvas(status, width=26, height=20, highlightthickness=0, bg=C_CARD)
        self.refs["wifi_canvas"].pack(side="left", padx=(0, 8))
        self._lbl(status, key="clock", size=13, mono=True).pack(side="left")

        body = ctk.CTkFrame(right, fg_color="transparent")
        body.grid(row=1, column=0, sticky="nsew", pady=(8, 0))
        body.grid_columnconfigure(0, weight=1)
        body.grid_rowconfigure(0, weight=1)
        tiles = ctk.CTkFrame(body, fg_color="transparent")
        tiles.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        tiles.grid_columnconfigure(0, weight=1)
        tiles.grid_rowconfigure((0, 1), weight=1, uniform="tiles")
        for i, (caption, key, unit) in enumerate(TILES):
            tile = card(tiles, R_TILE, C_CARD_ALT)
            tile.grid(row=i, column=0, sticky="nsew", pady=(0, 6) if i == 0 else 0)
            tile.grid_columnconfigure(0, weight=1)
            tile.grid_rowconfigure((0, 1), weight=1)
            self._lbl(tile, caption, size=10, color=C_MUTED).grid(row=0, column=0, sticky="sw", padx=14)
            value = ctk.CTkFrame(tile, fg_color="transparent")
            value.grid(row=1, column=0, sticky="nw", padx=14)
            self._lbl(value, key=key, size=22, style="bold").pack(side="left")
            if unit:
                self._lbl(value, unit, size=12, color=C_MUTED).pack(side="left", anchor="s", padx=(3, 0), pady=(0, 3))
        self.refs["cycle_canvas"] = ctk.CTkCanvas(body, width=CYCLE_SIZE, height=CYCLE_SIZE,
                                                  highlightthickness=0, bg=C_CARD)
        self.refs["cycle_canvas"].grid(row=0, column=1, sticky="e")

        bottom = ctk.CTkFrame(parent, fg_color="transparent")
        bottom.grid(row=1, column=0, sticky="nsew")
        bottom.grid_columnconfigure(0, weight=9, uniform="bottom")
        bottom.grid_columnconfigure(1, weight=11, uniform="bottom")
        bottom.grid_rowconfigure(0, weight=1)

        b_left = ctk.CTkFrame(bottom, fg_color="transparent")
        b_left.grid(row=0, column=0, sticky="nsew", padx=(0, GAP // 2))
        b_left.grid_columnconfigure(0, weight=1)
        b_left.grid_rowconfigure((0, 1), weight=1, uniform="left")

        readings = card(b_left)
        readings.grid(row=0, column=0, sticky="nsew", pady=(0, GAP // 2))
        readings.grid_columnconfigure(0, weight=1)
        for i, (caption, key, unit) in enumerate(READINGS):
            readings.grid_rowconfigure(2 * i, weight=1)
            self._metric(readings, 2 * i, 0, caption, key, unit)
            if i < len(READINGS) - 1:
                ctk.CTkFrame(readings, height=1, fg_color=C_BORDER).grid(
                    row=2 * i + 1, column=0, sticky="ew", padx=18)

        console = card(b_left, fg=C_SIDEBAR)
        console.grid(row=1, column=0, sticky="nsew", pady=(GAP // 2, 0))
        console.grid_columnconfigure(0, weight=1)
        console.grid_rowconfigure(0, weight=1)
        preview = self._lbl(console, self._tail(), size=11, mono=True, color=C_MUTED, anchor="sw", justify="left")
        preview.grid(row=0, column=0, sticky="nsew", padx=14, pady=(8, 0))
        self.refs["console_preview"] = preview
        prompt = self._lbl(console, CONSOLE_PROMPT, size=13, style="bold", mono=True, color=C_ACCENT)
        prompt.grid(row=1, column=0, sticky="w", padx=14, pady=(0, 8))
        for widget in (console, preview, prompt):
            widget.bind("<Button-1>", lambda _e: self.router("console"))

        b_right = ctk.CTkFrame(bottom, fg_color="transparent")
        b_right.grid(row=0, column=1, sticky="nsew", padx=(GAP // 2, 0))
        b_right.grid_columnconfigure(0, weight=1)
        b_right.grid_rowconfigure(0, weight=2, uniform="right_stack")
        b_right.grid_rowconfigure(1, weight=3, uniform="right_stack")

        aeration_card = card(b_right)
        aeration_card.grid(row=0, column=0, sticky="nsew", pady=(0, GAP // 2))
        aeration_card.grid_columnconfigure(0, weight=1)
        aeration_card.grid_rowconfigure((1, 2), weight=1, uniform="home_aer_rows")
        self._lbl(aeration_card, "AERATION", size=10, style="bold", color=C_MUTED).grid(
            row=0, column=0, sticky="w", padx=18, pady=(10, 2)
        )
        for idx, (caption, key, unit) in enumerate(AERATION_ITEMS, start=1):
            self._metric(aeration_card, idx, 0, caption, key, unit, size=14)

        lights_card = card(b_right)
        lights_card.grid(row=1, column=0, sticky="nsew", pady=(GAP // 2, 0))
        lights_card.grid_columnconfigure(0, weight=1)
        lights_card.grid_rowconfigure((1, 2, 3), weight=1, uniform="home_lgt_rows")
        self._lbl(lights_card, "LIGHTS", size=10, style="bold", color=C_MUTED).grid(
            row=0, column=0, sticky="w", padx=18, pady=(10, 2)
        )
        for idx, (caption, key, unit) in enumerate(LIGHT_ITEMS, start=1):
            self._metric(lights_card, idx, 0, caption, key, unit, size=14)

        self._draw_canvases()

    def telemetry_page(self, parent: ctk.CTkFrame) -> None:
        """ Telemetry page (Detailed info) """
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(0, weight=1)
        body = ctk.CTkScrollableFrame(parent, fg_color="transparent", scrollbar_button_color=C_BORDER,
                                      scrollbar_button_hover_color=C_ACCENT_DIM)
        body.grid(row=0, column=0, sticky="nsew")
        body.grid_columnconfigure(0, weight=1)
        self.refs["tel_root"] = body

        overview = ctk.CTkFrame(body, fg_color="transparent")
        overview.grid(row=0, column=0, sticky="ew", pady=(0, GAP))
        overview.grid_columnconfigure(0, weight=1)
        overview.grid_columnconfigure(1, weight=0)

        info = ctk.CTkFrame(overview, fg_color="transparent")
        info.grid(row=0, column=0, sticky="nsew", padx=(4, GAP))
        info.grid_columnconfigure(0, weight=1)

        heading = ctk.CTkFrame(info, fg_color="transparent")
        heading.grid(row=0, column=0, sticky="ew")
        self._lbl(heading, "CULTURE WELL-BEING", size=21, style="bold", color=C_TEXT).pack(side="left")
        self._lbl(heading, key="well_being", size=25, style="bold", color=C_ACCENT).pack(side="left", padx=(10, 2))
        self._lbl(heading, "%", size=15, color=C_MUTED).pack(side="left", anchor="s", pady=(0, 4))

        self._lbl(info, key="culture_name", size=13, style="italic", color=C_ACCENT).grid(
            row=1, column=0, sticky="w", pady=(0, 3))

        machine = ctk.CTkFrame(info, fg_color="transparent")
        machine.grid(row=2, column=0, sticky="w", pady=(0, 8))
        self._lbl(machine, "Machine state:", size=12, color=C_MUTED).pack(side="left")
        self._lbl(machine, key="machine_state", size=13, style="bold").pack(side="left", padx=(8, 0))

        chips = card(info, R_TILE, C_CARD_ALT)
        chips.grid(row=3, column=0, sticky="w")
        for i, (caption, key) in enumerate((("Water level", "water_level"), ("Mode", "mode"))):
            if i:
                ctk.CTkFrame(chips, width=1, height=20, fg_color=C_BORDER).pack(side="left", pady=5)
            item = ctk.CTkFrame(chips, fg_color="transparent")
            item.pack(side="left", padx=12, pady=6)
            self._lbl(item, f"{caption}:", size=12, color=C_MUTED).pack(side="left")
            self._lbl(item, key=key, size=13, style="bold").pack(side="left", padx=(5, 0))

        reactor = card(overview, R_CARD)
        reactor.grid(row=0, column=1, sticky="ne", padx=(0, 4))
        self.refs["reactor_canvas"] = ctk.CTkCanvas(
            reactor, width=REACTOR_W, height=REACTOR_H, highlightthickness=0, bg=C_CARD)
        self.refs["reactor_canvas"].grid(row=0, column=0, padx=10, pady=8)

        metrics = ctk.CTkFrame(body, fg_color="transparent")
        metrics.grid(row=1, column=0, sticky="ew", pady=(0, GAP))
        for col, weight in enumerate((5, 2, 4)):
            metrics.grid_columnconfigure(col, weight=weight, uniform="overview_metrics")
        metrics.grid_rowconfigure(0, weight=1)

        readings = card(metrics)
        readings.configure(height=132)
        readings.grid(row=0, column=0, sticky="nsew", padx=(0, GAP // 2))
        readings.grid_propagate(False)
        readings.grid_columnconfigure(0, weight=1)
        for i, (caption, key, unit) in enumerate(READINGS):
            readings.grid_rowconfigure(i * 2, weight=1)
            line = ctk.CTkFrame(readings, fg_color="transparent")
            line.grid(row=i * 2, column=0, sticky="ew", padx=18, pady=(2, 1))
            line.grid_columnconfigure(0, weight=1)
            labels = ctk.CTkFrame(line, fg_color="transparent")
            labels.grid(row=0, column=0, sticky="w")
            self._lbl(labels, caption, size=13, color=C_MUTED).pack(anchor="w")
            self._lbl(labels, key=f"updated_{key}", size=9, color=C_MUTED).pack(anchor="w")
            self._lbl(line, key=key, size=13, style="bold").grid(row=0, column=1, sticky="e")
            if unit:
                self._lbl(line, unit, size=11, color=C_MUTED, width=34, anchor="w").grid(
                    row=0, column=2, sticky="w", padx=(3, 0))
            if i < len(READINGS) - 1:
                ctk.CTkFrame(readings, height=1, fg_color=C_BORDER).grid(
                    row=i * 2 + 1, column=0, sticky="ew", padx=18, pady=1)

        aeration = card(metrics)
        aeration.configure(height=132)
        aeration.grid(row=0, column=1, sticky="nsew", padx=GAP // 2)
        aeration.grid_propagate(False)
        aeration.grid_columnconfigure(0, weight=1)
        aeration.grid_rowconfigure((1, 2), weight=1, uniform="tel_aer_rows")
        self._lbl(aeration, "AERATION", size=10, style="bold", color=C_MUTED).grid(
            row=0, column=0, sticky="w", padx=14, pady=(10, 2))
        for i, (caption, key) in enumerate((("Day", "aeration_day"), ("Night", "aeration_night")), start=1):
            self._metric(aeration, i, 0, caption, key, "%", size=13, padx=14)

        lights = card(metrics)
        lights.configure(height=132)
        lights.grid(row=0, column=2, sticky="nsew", padx=(GAP // 2, 0))
        lights.grid_propagate(False)
        lights.grid_columnconfigure(0, weight=1)
        lights.grid_rowconfigure((1, 2, 3), weight=1, uniform="tel_lgt_rows")
        self._lbl(lights, "LIGHTS", size=10, style="bold", color=C_MUTED).grid(
            row=0, column=0, sticky="w", padx=14, pady=(10, 2))
        for i, (caption, key) in enumerate((("Upper light", "light_top"),
                                            ("Side light", "light_side"),
                                            ("Bottom light", "light_bottom")), start=1):
            self._metric(lights, i, 0, caption, key, "%", size=13, padx=14)

        harvest_bar = card(body, R_HERO, C_CARD_ALT)
        harvest_bar.grid(row=2, column=0, sticky="ew", pady=(0, GAP))
        harvest_bar.grid_columnconfigure(0, weight=1)
        harvest_info = ctk.CTkFrame(harvest_bar, fg_color="transparent")
        harvest_info.grid(row=0, column=0, sticky="w", padx=18, pady=10)
        countdown = ctk.CTkFrame(harvest_info, fg_color="transparent")
        countdown.pack(anchor="w")
        self._lbl(countdown, "Time until harvest:", size=15, color=C_TEXT).pack(side="left")
        self._lbl(countdown, key="days_until_harvest", size=16, style="bold", color=C_ACCENT).pack(
            side="left", padx=(8, 0))
        self._lbl(harvest_info, key="harvest_status", size=12, style="bold", color=C_MUTED).pack(
            anchor="w", pady=(3, 0))

        harvest = ctk.CTkButton(
            harvest_bar, text="HARVEST", width=140, height=54, corner_radius=R_CARD,
            font=self._font(14, "bold"), text_color=C_ACCENT, fg_color=C_CARD,
            hover_color=C_BORDER, border_width=1, border_color=C_ACCENT_DIM)
        harvest.grid(row=0, column=1, sticky="e", padx=16, pady=8)
        pending: list[str] = []

        def reset() -> None:
            pending.clear()
            if harvest.winfo_exists():
                harvest.configure(text="HARVEST", text_color=C_ACCENT, border_color=C_ACCENT_DIM)

        def on_harvest() -> None:
            if not pending:
                harvest.configure(text="CONFIRM?", text_color=C_DAY, border_color=C_DAY)
                pending.append(self.after(3000, reset))
            else:
                self.after_cancel(pending[0])
                reset()
                self.log("Harvest requested")
                self.system_queue.put(("ui_event", {"event": "harvest"}))

        harvest.configure(command=on_harvest)

        trends = ctk.CTkFrame(body, fg_color="transparent")
        trends.grid(row=3, column=0, sticky="ew", pady=(0, GAP))
        trends.grid_columnconfigure((0, 1, 2), weight=1, uniform="trend")
        for r, (rng, _ref) in enumerate(TREND_ROWS):
            for c, (caption, metric, _unit, _dec, _rel) in enumerate(TREND_COLS):
                tile = card(trends, R_TILE, C_CARD_ALT)
                tile.grid(row=r, column=c, sticky="ew", pady=(0, GAP // 2) if r == 0 else 0,
                          padx=(0 if c == 0 else GAP // 2, 0 if c == 2 else GAP // 2))
                tile.grid_columnconfigure(1, weight=1)
                names = ctk.CTkFrame(tile, fg_color="transparent")
                names.grid(row=0, column=0, sticky="w", padx=(14, 8), pady=8)
                self._lbl(names, rng.upper(), size=9, color=C_MUTED).pack(anchor="w")
                self._lbl(names, caption, size=13, color=C_MUTED).pack(anchor="w")
                nums = ctk.CTkFrame(tile, fg_color="transparent")
                nums.grid(row=0, column=1, sticky="e", padx=(8, 14))
                self.refs[f"tv_{rng}_{metric}"] = self._lbl(nums, "--", size=22, style="bold")
                self.refs[f"tv_{rng}_{metric}"].pack(side="left")
                self.refs[f"ta_{rng}_{metric}"] = self._lbl(nums, "–", size=18, style="bold", color=C_MUTED)
                self.refs[f"ta_{rng}_{metric}"].pack(side="left", padx=(6, 0))

        for i, (metric, title, _unit, color, _dec, _span) in enumerate(CHARTS):
            self._chart_card(body, 4 + i, metric, title, color)

        if self._tel_job is not None:
            self.after_cancel(self._tel_job)
            self._tel_job = None
        self._tel_tick()

    def settings_page(self, parent: ctk.CTkFrame) -> None:
        """ Settings page """
        parent.grid_columnconfigure(0, weight=1)
        panel = card(parent)
        panel.grid(row=0, column=0, sticky="nsew")
        panel.grid_columnconfigure(1, weight=1)

        self._lbl(panel, "System Settings", size=18, style="bold").grid(
            row=0, column=0, columnspan=2, sticky="w", padx=20, pady=(18, 12)
        )

        fields = (
            ("Target temperature (°C)", "target_temp", 0.0, 60.0),
            ("Target pH", "target_ph", 0.0, 14.0),
            ("Aeration day (%)", "aeration_day", 0.0, 100.0),
            ("Aeration night (%)", "aeration_night", 0.0, 100.0),
        )
        entries: dict[str, ctk.CTkEntry] = {}
        bounds: dict[str, tuple[float, float]] = {}

        for idx, (label_text, key, min_v, max_v) in enumerate(fields, start=1):
            self._lbl(panel, label_text, size=14, color=C_MUTED).grid(
                row=idx, column=0, sticky="w", padx=20, pady=8
            )
            ent = ctk.CTkEntry(
                panel, height=34, corner_radius=R_TILE, font=self._font(13, mono=True),
                fg_color=C_CARD_ALT, border_color=C_BORDER, text_color=C_TEXT,
            )
            cur_val = self.data.get(key, "")
            if cur_val not in ("", "--", "-", None):
                ent.insert(0, str(cur_val))
            ent.grid(row=idx, column=1, sticky="ew", padx=20, pady=8)
            entries[key] = ent
            bounds[key] = (min_v, max_v)

        error_color = globals().get("C_ERROR", "#e05252")
        status_lbl = self._lbl(panel, "", size=12, color=error_color)
        status_lbl.grid(row=len(fields) + 1, column=0, columnspan=2, sticky="w", padx=20, pady=(4, 0))

        def apply_settings() -> None:
            payload: dict[str, float] = {}
            has_error = False

            for k, ent in entries.items():
                raw = ent.get().strip().replace(",", ".")
                if raw == "":
                    ent.configure(border_color=C_BORDER)
                    continue

                try:
                    val = float(raw)
                    min_v, max_v = bounds[k]
                    if not math.isfinite(val) or not (min_v <= val <= max_v):
                        raise ValueError("Out of range")
                except ValueError:
                    ent.configure(border_color=error_color)
                    has_error = True
                else:
                    ent.configure(border_color=C_BORDER)
                    payload[k] = val

            if has_error:
                status_lbl.configure(text="Check highlighted fields: enter valid numbers within range.")
                return

            status_lbl.configure(text="")
            if not payload:
                return

            self.update_data(payload)
            self.system_queue.put(("ui_event", {"event": "update_settings", "settings": payload}))
            self.log(f"Settings updated: {payload}")

        ctk.CTkButton(
            panel, text="Apply", width=140, height=36, corner_radius=14,
            font=self._font(13, "bold"), text_color=C_ACCENT, fg_color="transparent",
            hover_color=C_CARD_ALT, border_width=1, border_color=C_ACCENT,
            command=apply_settings,
        ).grid(row=len(fields) + 2, column=1, sticky="e", padx=20, pady=(10, 20))

    def console_page(self, parent: ctk.CTkFrame) -> None:
        """ Console page """
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(0, weight=1)
        box = ctk.CTkTextbox(parent, font=self._font(13, mono=True), fg_color=C_SIDEBAR, text_color=C_MUTED,
                             border_width=1, border_color=C_BORDER, corner_radius=R_CARD, wrap="word")
        box.grid(row=0, column=0, sticky="nsew")
        box.insert("1.0", "\n".join(self.log_lines) + "\n")
        box.see("end")
        box.configure(state="disabled")
        self.refs["console_box"] = box

    # === TELEMETRY PROCESSING === #
    def _warn_once(self, text: str, log_type: str = "WARN") -> None:
        """ Log a message only the first time """
        if text not in self._warned:
            self._warned.add(text)
            self.log(text, log_type)

    def _tel_read(self, metric: str, period: str = "now") -> float | None:
        """ Numeric telemetry value """
        try:
            value = self.data_manager.get_telemetry(metric, period)
            return None if value is None else float(value)
        except Exception as e:
            self._warn_once(f"Telemetry {metric}/{period} unavailable: {e}")
            return None

    def _series(self, metric: str, span: str, seconds: int) -> list[tuple[float, float]]:
        """ """
        now_ts = datetime.now().timestamp()
        cutoff = now_ts - seconds
        points_by_ts: dict[float, float] = {}

        try:
            history = self.data_manager.get_telemetry(metric, "last_week")
            if isinstance(history, list) and history:
                span_window = min(seconds, 7 * 86400)
                step = span_window / max(len(history), 1)
                start_ts = now_ts - span_window
                for idx, val in enumerate(history):
                    if val is None:
                        continue
                    ts = start_ts + idx * step
                    if ts >= cutoff:
                        points_by_ts[ts] = float(val)
        except Exception as e:
            self._warn_once(f"History read for {metric} failed: {e}", "ERROR")

        for ts, val in self.samples.get(metric, ()):
            if ts >= cutoff:
                points_by_ts[ts] = float(val)

        return sorted(points_by_ts.items(), key=lambda item: item[0])

    def _tel_tick(self, n: int = 0) -> None:
        """ Telemetry refresh loop """
        self._tel_job = None
        if self._page != "telemetry" or "tel_root" not in self.refs:
            return
        try:
            self._tel_update_live()
            if n % TEL_SLOW_EVERY == 0:
                self._tel_update_trends()
                for metric, *_ in CHARTS:
                    self._chart_load(metric)
        except Exception as e:
            self._warn_once(f"Telemetry refresh error: {e!r}", "ERROR")
        finally:
            self._tel_job = self.after(TEL_REFRESH_MS, lambda: self._tel_tick(n + 1))

    def _tel_update_live(self) -> None:
        """ Update all """
        state, uptime = self._tel_read("state_code"), self._tel_read("uptime_sec")
        pos, day = float(self.data["cycle_pos"]) % 1.0, float(self.data["day_fraction"])
        wifi_ok = int(self.data["wifi_level"]) > 0
        self.update_data({
            "machine_state": "--" if state is None else MACHINE_STATES.get(int(state), f"Code {int(state)}"),
            "state_code": "--" if state is None else str(int(state)),
            "uptime": "--" if uptime is None else self._format_uptime(uptime),
            "mode": "Day" if pos < day else "Night",
            "wifi_state": "OK" if wifi_ok else "OFF",
        })
        for key, ok in (("water_level", self.data["water_level"] == "OK"), ("wifi_state", wifi_ok)):
            if (lbl := self.refs.get(key)) is not None:
                lbl.configure(text_color=C_ACCENT if ok else C_DAY)

        now = datetime.now().timestamp()
        for metric, _title, unit, _color, dec, _span in CHARTS:
            if (value := self._tel_read(metric)) is None:
                continue
            self.samples.setdefault(metric, deque(maxlen=4000)).append((now, value))
            if (lbl := self.refs.get(f"cv_{metric}")) is not None:
                lbl.configure(text=f"{value:.{dec}f} {unit}".strip())
        self._draw_reactor()

    def _tel_update_trends(self) -> None:
        """ Day/week tiles """
        for rng, ref_period in TREND_ROWS:
            for _caption, metric, unit, dec, relative in TREND_COLS:
                now, ref = self._tel_read(metric), self._tel_read(metric, ref_period)
                if now is None or ref is None or (relative and ref == 0):
                    text, sign = "--", 0
                else:
                    delta = round((now - ref) / ref * 100 if relative else now - ref, dec)
                    text, sign = f"{abs(delta):.{dec}f}{unit}", (delta > 0) - (delta < 0)
                self.refs[f"tv_{rng}_{metric}"].configure(text=text)
                self.refs[f"ta_{rng}_{metric}"].configure(
                    text=("▲", "–", "▼")[1 - sign], text_color=C_ACCENT if sign else C_MUTED)

    # === DEVICE & CHARTS === #
    def _draw_reactor(self) -> None:
        """ Bioreactor schematic """
        cv = self.refs.get("reactor_canvas")
        if cv is None:
            return

        def glow(key: str) -> str:
            try:
                level = min(max(float(self.data[key]), 0.0), 100.0)
            except (TypeError, ValueError):
                level = 0.0
            return self._mix(C_BORDER, C_DAY, level / 100)

        ok = self.data["water_level"] == "OK"
        cv.delete("all")
        cv.create_rectangle(36, 18, 76, 130, outline=C_MUTED, width=2)
        cv.create_rectangle(38, 40 if ok else 92, 74, 128, fill=self._mix(C_CARD, C_ACCENT, 0.5), outline="")
        cv.create_rectangle(16, 6, 96, 14, fill=C_CARD_ALT, outline=C_BORDER)
        cv.create_rectangle(16, 134, 96, 142, fill=C_CARD_ALT, outline=C_BORDER)
        cv.create_line(22, 10, 90, 10, fill=glow("light_top"), width=3, capstyle="round")
        cv.create_line(22, 138, 90, 138, fill=glow("light_bottom"), width=3, capstyle="round")
        for x in (18, 94):
            cv.create_line(x, 24, x, 124, fill=glow("light_side"), width=4, capstyle="round")

    def _chart_card(self, parent: Any, row: int, metric: str, title: str, color: str) -> None:
        """ Titled chart card """
        box = card(parent)
        box.grid(row=row, column=0, sticky="ew", pady=(0, GAP))
        box.grid_columnconfigure(0, weight=1)
        head = ctk.CTkFrame(box, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=16, pady=(10, 0))
        head.grid_columnconfigure(0, weight=1)
        self._lbl(head, title, size=13, style="bold").grid(row=0, column=0, sticky="w")
        self.refs[f"cv_{metric}"] = self._lbl(head, "--", size=13, style="bold", color=color)
        self.refs[f"cv_{metric}"].grid(row=0, column=1, sticky="e")

        canvas = ctk.CTkCanvas(box, height=CHART_H, highlightthickness=0, bg=C_CARD)
        canvas.grid(row=1, column=0, sticky="ew", padx=(12, 4), pady=(4, 12))
        canvas.bind("<Configure>", lambda _e, m=metric: self._draw_chart(m))
        self.refs[f"chart_{metric}"] = canvas

        picker = ctk.CTkFrame(box, fg_color="transparent")
        picker.grid(row=0, column=1, rowspan=2, sticky="ns", padx=(0, 12), pady=10)
        for label in CHART_SPANS:
            btn = ctk.CTkButton(
                picker, text=label, width=30, height=28, corner_radius=8, font=self._font(12, "bold"),
                fg_color="transparent", hover_color=C_CARD_ALT, text_color=C_MUTED,
                border_width=1, border_color=C_BORDER,
                command=lambda m=metric, s=label: self._chart_select(m, s))
            btn.pack(pady=2)
            self.refs[f"rb_{metric}_{label}"] = btn
        self._chart_buttons(metric)

    def _chart_buttons(self, metric: str) -> None:
        """ Highlight the active button """
        active = self.chart_range.get(metric, "D")
        for label in CHART_SPANS:
            on = label == active
            self.refs[f"rb_{metric}_{label}"].configure(
                fg_color=C_CARD_ALT if on else "transparent", text_color=C_ACCENT if on else C_MUTED,
                border_color=C_ACCENT_DIM if on else C_BORDER)

    def _chart_select(self, metric: str, label: str) -> None:
        self.chart_range[metric] = label
        self._chart_buttons(metric)
        self._chart_load(metric)

    def _chart_load(self, metric: str) -> None:
        """ Fetch data and redraw """
        span, seconds = CHART_SPANS[self.chart_range.get(metric, "D")]
        self.chart_cache[metric] = self._series(metric, span, seconds)
        self._draw_chart(metric)

    def _draw_chart(self, metric: str) -> None:
        """ Chart itself """
        cv = self.refs.get(f"chart_{metric}")
        if cv is None:
            return
        cv.delete("all")
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 80 or h < 50:
            return
        _m, _t, _u, color, dec, min_span = next(c for c in CHARTS if c[0] == metric)
        label = self.chart_range.get(metric, "D")
        seconds = CHART_SPANS[label][1]
        now = datetime.now().timestamp()
        pts = [(t, v) for t, v in self.chart_cache.get(metric, []) if t >= now - seconds]
        left, right, top, bottom = 46, 10, 10, 22
        pw, ph = w - left - right, h - top - bottom

        if len(pts) < 2:
            cv.create_text(w / 2, h / 2, text="No data yet", fill=C_MUTED, font=self._font(12))
            return

        lo, hi = min(v for _, v in pts), max(v for _, v in pts)
        if hi - lo < min_span:
            mid = (hi + lo) / 2
            lo, hi = mid - min_span / 2, mid + min_span / 2
        pad = (hi - lo) * 0.08
        lo, hi = lo - pad, hi + pad

        def xy(t: float, v: float) -> tuple[float, float]:
            return left + pw * (t - (now - seconds)) / seconds, top + ph * (hi - v) / (hi - lo)

        for frac in (0, 0.5, 1):
            y = top + ph * frac
            cv.create_line(left, y, w - right, y, fill=C_BORDER)
            cv.create_text(left - 6, y, text=f"{hi - (hi - lo) * frac:.{dec}f}", anchor="e",
                           fill=C_MUTED, font=self._font(9, mono=True))
        fmt = "%H:%M" if label == "D" else "%d.%m"
        for t, anchor, x in ((now - seconds, "w", left), (now, "e", w - right)):
            cv.create_text(x, h - 8, text=datetime.fromtimestamp(t).strftime(fmt), anchor=anchor,
                           fill=C_MUTED, font=self._font(9, mono=True))

        step = max(1, len(pts) // (2 * pw))
        shown = pts[::step]
        if shown[-1] is not pts[-1]:
            shown.append(pts[-1])
        line = [c for t, v in shown for c in xy(t, v)]
        cv.create_polygon(*line, line[-2], top + ph, line[0], top + ph,
                          fill=self._mix(C_CARD, color, 0.16), outline="")
        cv.create_line(*line, fill=color, width=2, capstyle="round", joinstyle="round")
        ex, ey = line[-2], line[-1]
        cv.create_oval(ex - 4, ey - 4, ex + 4, ey + 4, fill=color, outline=C_CARD, width=2)

    # === MATH & PROCESSING === #
    def _mix(self, c1: str, c2: str, t: float) -> str:
        """ Blends two #RRGGBB colors """
        a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
        b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
        return "#" + "".join(f"{round(x + (y - x) * t):02X}" for x, y in zip(a, b))

    def _format_uptime(self, seconds: float) -> str:
        """ 93784 -> '1d 02:03', 7500 -> '02:05' """
        days, rest = divmod(int(seconds), 86400)
        hours, rest = divmod(rest, 3600)
        return f"{days}d {hours:02d}:{rest // 60:02d}" if days else f"{hours:02d}:{rest // 60:02d}"