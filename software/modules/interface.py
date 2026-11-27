""" UI Interface module """

import math
import tkinter.font as tkfont
from collections import deque
from datetime import datetime
from pathlib import Path
from queue import Empty, Queue
from typing import Any

import customtkinter as ctk

from .config import *
from .datamanager import DataManager

STORAGE_REFRESH_MS = 2000   # how often the UI re-reads the latest values from the DB

# Static captions
NAV = (("home", "◎"), ("telemetry", "≡"), ("console", ">_"), ("settings", "⚙"))
TILES = (("TARGET TEMP", "target_temp", "°C"), ("TARGET pH", "target_ph", ""))
READINGS = (("Current temperature", "temp", "°C"), ("Current pH", "ph", ""), ("Water level", "water_level", ""))
STATS = (
    (("Aeration (day)", "aeration_day", "%"), ("Aeration (night)", "aeration_night", "%")),
    (("Top Light", "light_top", "%"), ("Side Light", "light_side", "%"), ("Bottom Light", "light_bottom", "%")),
)
TELEMETRY_METRICS = ("temp", "ph", "turbidity_percent", "water_level_ok", "uptime_sec", "state_code")
TELEMETRY_RANGES = ("now", "week_ago", "month_ago", "last_week", "last_month")


def card(parent: Any, radius: int = R_CARD, fg: str = C_CARD) -> ctk.CTkFrame:
    """ Rounded panel with a thin border """
    return ctk.CTkFrame(parent, corner_radius=radius, fg_color=fg, border_width=1, border_color=C_BORDER)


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
        self._page = "home"
        self._pages = {
            "home": self.homePage,
            "telemetry": self.telemetryPage,
            "console": self.consolePage,
            "settings": self.settingsPage,
        }

        # Sidebar + content area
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

    # === HELPERS === #
    def _initial_state(self) -> dict[str, Any]:
        """ Initial UI state """
        return {
            "greeting": "",
            "well_being": "--",
            "days_until_harvest": "--",
            "culture_name": "",
            "target_temp": "--",
            "target_ph": "--",
            "temp": "--",
            "ph": "--",
            "water_level": "N/A",
            "aeration_day": "--",
            "aeration_night": "--",
            "light_top": "--",
            "light_side": "--",
            "light_bottom": "--",
            "clock": "--:--  --.--.----",
            "wifi_level": 0,
            "day_fraction": 0.5,
            "cycle_pos": 0.0,
        }

    def _fmt_log(self, log_type: str, msg: str) -> str:
        """ Format log line strictly as [APP] (UI | <type>) <log> """
        return f"[APP] (UI | {log_type}) {msg}"

    def _resolve_log_path(self) -> Path | None:
        """ Resolve log file path from DataManager or config defaults """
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
        """ Load existing log lines from the log file into console history at startup """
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
            self.log_lines.append(self._fmt_log("ERROR", f"Failed to read log file {path}: {e}"))

    def _read_metric(self, metric: str) -> Any:
        """ Read latest telemetry metric via DataManager and log debug info """
        try:
            val = self.data_manager.get_telemetry(metric, "now")
            self.data_manager.write_log(self._fmt_log("DEBUG", f"DB read {metric} (now) -> {val!r}"))
            return val
        except Exception as e:
            self.data_manager.write_log(self._fmt_log("ERROR", f"DB read {metric} (now) failed: {e}"))
            raise

    def _sync_from_storage(self) -> None:
        """ Load data into self.data """
        updates: dict[str, Any] = {}

        temp_val = self._read_metric("temp")
        if temp_val is not None:
            updates["temp"] = f"{float(temp_val):.1f}"

        ph_val = self._read_metric("ph")
        if ph_val is not None:
            updates["ph"] = f"{float(ph_val):.1f}"

        wl_val = self._read_metric("water_level_ok")
        if wl_val is not None:
            updates["water_level"] = "OK" if bool(wl_val) else "LOW"

        if updates:
            self.update_data(updates)

    def _storage_tick(self) -> None:
        """ Periodic DB refresh """
        try:
            self._sync_from_storage()
        except Exception as e:
            self.data_manager.write_log(self._fmt_log("ERROR", f"Storage sync error: {e}"))
        finally:
            self.after(STORAGE_REFRESH_MS, self._storage_tick)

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
                size: int = 15) -> None:
        """ One 'caption ........ value unit' """
        line = ctk.CTkFrame(parent, fg_color="transparent")
        line.grid(row=row, column=col, sticky="ew", padx=18)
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

                        # Unknown command #
                        case _:
                            self.data_manager.write_log(self._fmt_log("WARN", f"Unknown command: {command}"))

                except ValueError:
                    self.data_manager.write_log(
                        self._fmt_log("ERROR", f"Wrong command structure (CMD, PAYLOAD): {item}")
                    )

                except Exception as e:
                    self.data_manager.write_log(self._fmt_log("ERROR", f"System thread error: {e}"))

                finally:
                    self.gui_command_buffer.task_done()

            clock = datetime.now().strftime(CLOCK_FORMAT)
            if clock != self.data["clock"]:
                self.update_data({"clock": clock})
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
        formatted = self._fmt_log(log_type, text)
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
            sx, sy = at(day / 2, r * 0.5)                      # sun
            ring.create_oval(sx - 4, sy - 4, sx + 4, sy + 4, fill=C_DAY, outline="")
            for k in range(8):
                a = math.radians(45 * k)
                ring.create_line(sx + 7 * math.cos(a), sy + 7 * math.sin(a),
                                 sx + 10 * math.cos(a), sy + 10 * math.sin(a),
                                 fill=C_DAY, width=2, capstyle="round")
            mx, my = at(day + (1 - day) / 2, r * 0.5)          # moon (disc minus a card-colored disc)
            ring.create_oval(mx - 7, my - 7, mx + 7, my + 7, fill=C_MOON, outline="")
            ring.create_oval(mx - 3, my - 8, mx + 9, my + 4, fill=C_CARD, outline="")
            px, py = at(pos, r)                                # current time marker
            ring.create_oval(px - 7, py - 7, px + 7, py + 7, fill=C_TEXT, outline=C_CARD, width=2)

    # === PAGES === #
    def homePage(self, parent: ctk.CTkFrame) -> None:
        """ Home dashboard page """
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(0, weight=9, uniform="home")
        parent.grid_rowconfigure(1, weight=10, uniform="home")

        # --- hero card ---
        hero = card(parent, R_HERO)
        hero.grid(row=0, column=0, sticky="nsew", pady=(0, GAP))
        hero.grid_columnconfigure(0, weight=11, uniform="hero")
        hero.grid_columnconfigure(1, weight=9, uniform="hero")
        hero.grid_rowconfigure(0, weight=1)

        left = ctk.CTkFrame(hero, fg_color="transparent")
        left.grid(row=0, column=0, sticky="w", padx=(24, 8))
        self._lbl(left, key="greeting", size=17, style="bold").pack(anchor="w")
        self._lbl(left, "Culture well-being", size=12, color=C_MUTED).pack(anchor="w", pady=(10, 0))
        self._lbl(left, key="well_being", size=38, style="bold", color=C_ACCENT).pack(anchor="w")
        days = ctk.CTkFrame(left, fg_color="transparent")
        days.pack(anchor="w")
        self._lbl(days, "Days until harvest", size=14, color=C_MUTED).pack(side="left")
        self._lbl(days, key="days_until_harvest", size=14, style="bold").pack(side="left", padx=(6, 2))
        self._lbl(days, "d.", size=14, color=C_MUTED).pack(side="left")
        self._lbl(left, key="culture_name", size=12, style="italic", color=C_ACCENT,
                  fg_color=C_CARD_ALT, corner_radius=12, pady=3).pack(anchor="w", pady=(12, 0))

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

        # --- bottom ---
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
        b_right.grid_rowconfigure(1, weight=1)
        ctk.CTkButton(
            b_right, text="Change culture", width=170, height=34, corner_radius=17,
            font=self._font(13, "bold"), text_color=C_ACCENT, fg_color="transparent",
            hover_color=C_CARD_ALT, border_width=1, border_color=C_ACCENT,
            command=lambda: self.system_queue.put(("ui_event", {"event": "change_culture"})),
        ).grid(row=0, column=0, sticky="e", pady=(0, GAP))

        matrix = card(b_right)
        matrix.grid(row=1, column=0, sticky="nsew")
        matrix.grid_columnconfigure((0, 2), weight=1, uniform="stats")
        matrix.grid_rowconfigure((0, 1, 2), weight=1, uniform="stats_rows")
        ctk.CTkFrame(matrix, width=1, fg_color=C_BORDER).grid(row=0, column=1, rowspan=3, sticky="ns", pady=14)
        for col, items in zip((0, 2), STATS):
            for row, (caption, key, unit) in enumerate(items):
                self._metric(matrix, row, col, caption, key, unit)

        self._draw_canvases()

    def telemetryPage(self, parent: ctk.CTkFrame) -> None:
        """ Elaborated telemetry page placeholder """
        parent.grid_columnconfigure(0, weight=1)
        parent.grid_rowconfigure(0, weight=1)

        panel = card(parent)
        panel.grid(row=0, column=0, sticky="nsew")
        panel.grid_columnconfigure(0, weight=1)
        panel.grid_rowconfigure(2, weight=1)

        self._lbl(panel, "Telemetry", size=18, style="bold").grid(
            row=0, column=0, sticky="w", padx=20, pady=(18, 4)
        )
        self._lbl(
            panel,
            "Telemetry charts and historical range view are in progress.",
            size=13, color=C_MUTED,
        ).grid(row=1, column=0, sticky="w", padx=20, pady=(0, 14))

        placeholder = card(panel, R_TILE, C_CARD_ALT)
        placeholder.grid(row=2, column=0, sticky="nsew", padx=20, pady=(0, 20))
        placeholder.grid_columnconfigure(0, weight=1)
        placeholder.grid_rowconfigure(0, weight=1)

        metrics_preview = ", ".join(TELEMETRY_METRICS)
        ranges_preview = ", ".join(TELEMETRY_RANGES)
        self._lbl(
            placeholder,
            f"Placeholder — metrics: {metrics_preview}\nranges: {ranges_preview}",
            size=12, mono=True, color=C_MUTED, justify="center",
        ).grid(row=0, column=0, padx=16, pady=16)

    def settingsPage(self, parent: ctk.CTkFrame) -> None:
        """ Settings page dispatching changes to system_queue """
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
            if cur_val not in ("", "--"):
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

    def consolePage(self, parent: ctk.CTkFrame) -> None:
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