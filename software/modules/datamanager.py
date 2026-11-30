""" Data manager module """

import json
from pathlib import Path
from queue import Queue
import sqlite3
import time
from typing import Any

from .config import *


class DataManager:
    """ Data manager class """

    def __init__(self,
                 system_queue: Queue,
                 ui_queue: Queue) -> None:
        """ Initializes data manager """
        self.system_queue = system_queue
        self.ui_queue = ui_queue
        self._ensure_storage()

    def _ensure_storage(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB_FILE)
        try:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS telemetry (
                    timestamp INTEGER PRIMARY KEY,
                    temp REAL NOT NULL,
                    ph REAL NOT NULL,
                    turbidity_percent REAL NOT NULL,
                    water_level_ok INTEGER NOT NULL,
                    uptime_sec INTEGER NOT NULL,
                    state_code INTEGER NOT NULL
                )
                """
            )
            conn.commit()
        finally:
            conn.close()

    def _get_field(self, telemetry: Any, name: str, default: Any = 0) -> Any:
        if isinstance(telemetry, dict):
            return telemetry.get(name, default)
        return getattr(telemetry, name, default)

    def _settings_path(self) -> Path:
        return Path(SETTINGS_FILE)

    def _load_settings_dict(self) -> dict[str, Any]:
        """ Loads settings dict """
        path = self._settings_path()
        if not path.exists():
            return {}
        try:
            with path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception as e:
            self.system_queue.put(
                ("WRITE_LOG", f"[APP] (DATA MANAGER | ERROR) Failed to read settings file {path}: {e}")
            )
            return {}

    def get_available_presets(self) -> list[str]:
        """ Returns all available presets """
        if not PRESETS_DIR.exists() or not PRESETS_DIR.is_dir():
            return []

        presets: list[str] = []
        for entry in PRESETS_DIR.iterdir():
            if entry.is_file() and entry.suffix.lower() == ".json":
                presets.append(entry.stem)

        return sorted(presets)

    def load_settings(self, culture: str) -> dict[str, Any] | None:
        """ Loads culture preset and saves to settings """
        preset_path = Path(DATA_DIR) / f"{culture}.json"
        if not preset_path.exists():
            self.system_queue.put(
                ("WRITE_LOG", f"[APP] (DATA MANAGER | ERROR) Preset file not found: {preset_path}")
            )
            return None

        try:
            with preset_path.open("r", encoding="utf-8") as f:
                preset = json.load(f)
            if not isinstance(preset, dict):
                raise ValueError("Preset root must be a JSON object")
        except Exception as e:
            self.system_queue.put(
                ("WRITE_LOG", f"[APP] (DATA MANAGER | ERROR) Failed to load preset {preset_path}: {e}")
            )
            return None

        current = self._load_settings_dict()
        cur_sys = current.get("system") if isinstance(current.get("system"), dict) else {}
        cur_env = current.get("environment") if isinstance(current.get("environment"), dict) else {}
        cur_pwm = current.get("pwm") if isinstance(current.get("pwm"), dict) else {}
        cur_day = current.get("daycycle") if isinstance(current.get("daycycle"), dict) else {}

        p_sys = preset.get("system") if isinstance(preset.get("system"), dict) else {}
        p_env = preset.get("environment") if isinstance(preset.get("environment"), dict) else {}
        p_pwm = preset.get("pwm") if isinstance(preset.get("pwm"), dict) else {}
        p_day = preset.get("daycycle") if isinstance(preset.get("daycycle"), dict) else {}

        volume_ml = p_sys.get("volume_ml", p_env.get("volume_ml", cur_sys.get("volume_ml", current.get("volume_ml", 8000))))
        harvest_amount_ml = p_sys.get(
            "harvest_amount_ml",
            p_env.get("harvest_amount_ml", cur_sys.get("harvest_amount_ml", current.get("harvest_amount_ml", 2000))),
        )

        aeration_day = p_pwm.get(
            "aeration_force_day_pct",
            p_pwm.get("aeration_force_pct", cur_pwm.get("aeration_force_day_pct", 80)),
        )
        aeration_night = p_pwm.get(
            "aeration_force_night_pct",
            p_day.get("aeration_force_night_pct", cur_pwm.get("aeration_force_night_pct", 40)),
        )

        merged: dict[str, Any] = {
            "system": {
                "volume_ml": volume_ml,
                "harvest_amount_ml": harvest_amount_ml,
            },
            "culture_name": preset.get("culture_name", culture),
            "double_period_s": preset.get("double_period_s", current.get("double_period_s", 86400)),
            "environment": {
                "target_temp_c": p_env.get("target_temp_c", cur_env.get("target_temp_c", 32.0)),
                "target_ph": p_env.get("target_ph", cur_env.get("target_ph", 9.5)),
                "solution_heat_cap": p_env.get("solution_heat_cap", cur_env.get("solution_heat_cap", 4.1)),
            },
            "pwm": {
                "aeration_force_day_pct": aeration_day,
                "aeration_force_night_pct": aeration_night,
                "heater_max_force_pct": p_pwm.get("heater_max_force_pct", cur_pwm.get("heater_max_force_pct", 100)),
                "lb_brightness_pct": p_pwm.get("lb_brightness_pct", cur_pwm.get("lb_brightness_pct", 70)),
                "ls_brightness_pct": p_pwm.get("ls_brightness_pct", cur_pwm.get("ls_brightness_pct", 70)),
                "lu_brightness_pct": p_pwm.get("lu_brightness_pct", cur_pwm.get("lu_brightness_pct", 80)),
            },
            "daycycle": {
                "hours_active": p_day.get("hours_active", cur_day.get("hours_active", 16)),
                "light_fade_sec": p_day.get("light_fade_sec", cur_day.get("light_fade_sec", 30)),
                "heater_fade_sec": p_day.get("heater_fade_sec", cur_day.get("heater_fade_sec", 15)),
            },
        }

        out_path = self._settings_path()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with out_path.open("w", encoding="utf-8") as f:
                json.dump(merged, f, indent=2, ensure_ascii=False)
        except Exception as e:
            self.system_queue.put(
                ("WRITE_LOG", f"[APP] (DATA MANAGER | ERROR) Failed to write settings file {out_path}: {e}")
            )
            return None

        self.send_settings()
        return merged

    def get_settings(self, key: str, default: Any = "-") -> Any:
        """ Returns setting value by key """
        settings = self._load_settings_dict()
        return settings.get(key, default)

    def read_setting(self, *keys: str, default: Any = "--") -> Any:
        """ Read setting by path or flat key """
        for key in keys:
            if "." in key:
                parts = key.split(".")
                cur: Any = self.get_settings(parts[0], None)
                if isinstance(cur, dict):
                    for part in parts[1:]:
                        if isinstance(cur, dict) and part in cur:
                            cur = cur[part]
                        else:
                            cur = None
                            break
                    if cur is not None:
                        return cur
            val = self.get_settings(key, None)
            if val is not None:
                return val
        return default

    def format_settings_packet(self, raw_settings: dict[str, Any] | None = None) -> dict[str, int | float]:
        """ Formats settings dict for SettingsPacket """
        src = self._load_settings_dict() if raw_settings is None else raw_settings

        sections = [
            src.get("system") if isinstance(src.get("system"), dict) else {},
            src.get("environment") if isinstance(src.get("environment"), dict) else {},
            src.get("pwm") if isinstance(src.get("pwm"), dict) else {},
            src.get("daycycle") if isinstance(src.get("daycycle"), dict) else {},
            src,
        ]

        def pick(names: tuple[str, ...], fallback: Any) -> Any:
            for name in names:
                for sec in sections:
                    if name in sec and sec[name] is not None:
                        return sec[name]
            return fallback

        def clamp_int(val: Any, lo: int, hi: int, fallback: int = 0) -> int:
            try:
                num = int(round(float(val)))
            except (TypeError, ValueError):
                num = fallback
            return max(lo, min(hi, num))

        def clamp_float(val: Any, lo: float, hi: float, fallback: float = 0.0) -> float:
            try:
                num = float(val)
            except (TypeError, ValueError):
                num = fallback
            return max(lo, min(hi, num))

        target_temp = clamp_float(
            pick(("target_temp", "target_temp_c"), 25.0),
            -50.0,
            150.0,
            25.0,
        )
        target_ph = clamp_float(
            pick(("target_ph",), 7.5),
            0.0,
            14.0,
            7.5,
        )
        volume_ml = clamp_int(pick(("volume_ml",), 8000), 0, 65535, 8000)
        solution_heat_cap = clamp_float(
            pick(("solution_heat_cap",), 4.1),
            0.0,
            20.0,
            4.1,
        )
        harvest_amount_ml = clamp_int(pick(("harvest_amount_ml",), 2000), 0, 65535, 2000)

        aeration_force = clamp_int(
            pick(("aeration_force", "aeration_force_day_pct", "aeration_force_pct", "aeration_day"), 80),
            0,
            100,
            80,
        )
        heater_max_force = clamp_int(
            pick(("heater_max_force", "heater_max_force_pct"), 100),
            0,
            100,
            100,
        )
        lb_brightness = clamp_int(
            pick(("lb_brightness", "lb_brightness_pct", "light_bottom"), 70),
            0,
            100,
            70,
        )
        ls_brightness = clamp_int(
            pick(("ls_brightness", "ls_brightness_pct", "light_side"), 70),
            0,
            100,
            70,
        )
        lu_brightness = clamp_int(
            pick(("lu_brightness", "lu_brightness_pct", "light_top"), 80),
            0,
            100,
            80,
        )

        hours_active = clamp_int(pick(("hours_active",), 16), 0, 24, 16)
        light_fade_sec = clamp_int(pick(("light_fade_sec",), 30), 0, 255, 30)
        heater_fade_sec = clamp_int(pick(("heater_fade_sec",), 15), 0, 255, 15)
        aeration_force_n = clamp_int(
            pick(("aeration_force_n", "aeration_force_night_pct", "aeration_night"), 40),
            0,
            65535,
            40,
        )

        return {
            "target_temp": round(target_temp, 3),
            "target_ph": round(target_ph, 3),
            "volume_ml": volume_ml,
            "solution_heat_cap": round(solution_heat_cap, 3),
            "harvest_amount_ml": harvest_amount_ml,
            "aeration_force": aeration_force,
            "heater_max_force": heater_max_force,
            "lb_brightness": lb_brightness,
            "ls_brightness": ls_brightness,
            "lu_brightness": lu_brightness,
            "hours_active": hours_active,
            "light_fade_sec": light_fade_sec,
            "heater_fade_sec": heater_fade_sec,
            "aeration_force_n": aeration_force_n,
        }

    def send_settings(self) -> dict[str, int | float]:
        """ Reads settings and formats packet """
        raw = self._load_settings_dict()
        packet = self.format_settings_packet(raw)
        self.system_queue.put(("UPDATE_SETTINGS", packet))
        return packet

    def write_log(self, log: str) -> None:
        """ Writes log """
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        ts_str = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())
        line = f"[{ts_str}] {log.rstrip()}\n"
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line)
        print(log)

    def save_telemetry(self, telemetry: Any) -> None:
        """ Saves incoming telemetry data """
        self._ensure_storage()
        ts = int(time.time())

        temp = round(float(self._get_field(telemetry, "temp", 0.0)), 2)
        ph = round(float(self._get_field(telemetry, "ph", 0.0)), 2)
        turbidity_percent = round(
            float(self._get_field(telemetry, "turbidity_ntu", self._get_field(telemetry, "turbidity_percent", 0.0))),
            2,
        )
        water_level_ok = 1 if bool(self._get_field(telemetry, "water_level_ok", False)) else 0
        uptime_sec = int(float(self._get_field(telemetry, "uptime_sec", 0)))
        state_code = int(float(self._get_field(telemetry, "state_code", 0)))

        conn = sqlite3.connect(DB_FILE)
        try:
            with conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO telemetry (
                        timestamp,
                        temp,
                        ph,
                        turbidity_percent,
                        water_level_ok,
                        uptime_sec,
                        state_code
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ts,
                        temp,
                        ph,
                        turbidity_percent,
                        water_level_ok,
                        uptime_sec,
                        state_code,
                    ),
                )
        finally:
            conn.close()

    def get_telemetry(self, metric_type: str, time_range: str = "now"):
        """ Returns telemetry by type and time:
        now (one), week_ago (one), month_ago (one), last_week (list), last_month (list)
        """
        if metric_type not in ALLOWED_TELEMETRY_COLUMNS:
            self.system_queue.put(
                ("WRITE_LOG", f"[APP] (DATA MANAGER | ERROR) Unknown telemetry type: {metric_type}")
            )
            return None

        self._ensure_storage()
        now_ts = int(time.time())
        week_ago_ts = now_ts - 7 * SECONDS_DAY
        month_ago_ts = now_ts - 30 * SECONDS_DAY

        conn = sqlite3.connect(DB_FILE)
        try:
            cur = conn.cursor()

            match time_range:
                case "now":
                    target_ts = now_ts

                case "week_ago":
                    target_ts = week_ago_ts

                case "month_ago":
                    target_ts = month_ago_ts

                case "last_week":
                    rows = cur.execute(
                        f"SELECT {metric_type} FROM telemetry WHERE timestamp >= ? ORDER BY timestamp ASC",
                        (week_ago_ts,),
                    ).fetchall()
                    return [r[0] for r in rows]

                case "last_month":
                    rows = cur.execute(
                        f"SELECT {metric_type} FROM telemetry WHERE timestamp >= ? ORDER BY timestamp ASC",
                        (month_ago_ts,),
                    ).fetchall()
                    return [r[0] for r in rows]

                case _:
                    self.system_queue.put(
                        ("WRITE_LOG", f"[APP] (DATA MANAGER | ERROR) Unknown telemetry time range: {time_range}")
                    )
                    return None

            row = cur.execute(
                f"SELECT {metric_type} FROM telemetry ORDER BY ABS(timestamp - ?) ASC LIMIT 1",
                (target_ts,),
            ).fetchone()
            return row[0] if row is not None else None
        finally:
            conn.close()

    def purge_database(self) -> None:
        """ Purges all data from the database """
        self._ensure_storage()
        conn = sqlite3.connect(DB_FILE)
        try:
            with conn:
                conn.execute("DELETE FROM telemetry")
            self.system_queue.put(
                ("WRITE_LOG", "[APP] (DATA MANAGER | INFO) Telemetry database purged")
            )
        except Exception as e:
            self.system_queue.put(
                ("WRITE_LOG", f"[APP] (DATA MANAGER | ERROR) Failed to purge database: {e}")
            )
        finally:
            conn.close()

    def get_wifi(self) -> int:
        """ Returns wi-fi level signal (0..3) """
        mode = OS.strip().lower()
        if mode not in ("windows", "linux"):
            import platform
            sys_name = platform.system().lower()
            mode = "windows" if "win" in sys_name else "linux"

        def pct_to_level(pct: float) -> int:
            if pct <= 0:
                return 0
            if pct < 34:
                return 1
            if pct < 67:
                return 2
            return 3

        try:
            if mode == "windows":
                import re
                import subprocess

                proc = subprocess.run(
                    ["netsh", "wlan", "show", "interfaces"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=2,
                )
                if proc.returncode != 0 or not proc.stdout:
                    return 0

                for line in proc.stdout.splitlines():
                    if "signal" in line.lower() or "сигнал" in line.lower():
                        m = re.search(r"(\d+)\s*%", line)
                        if m:
                            return pct_to_level(float(m.group(1)))
                return 0

            # Linux
            wireless_path = Path("/proc/net/wireless")
            if wireless_path.exists():
                content = wireless_path.read_text(encoding="utf-8", errors="replace")
                for line in content.splitlines()[2:]:
                    parts = line.split()
                    if len(parts) >= 3:
                        raw_link = parts[2].rstrip(".")
                        val = float(raw_link)
                        if val <= 0:
                            return 0
                        pct = val if val > 70 else (val / 70.0) * 100.0
                        return pct_to_level(min(100.0, pct))

            import subprocess

            proc = subprocess.run(
                ["nmcli", "-t", "-f", "IN-USE,SIGNAL", "dev", "wifi"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2,
            )
            if proc.returncode == 0 and proc.stdout:
                for line in proc.stdout.splitlines():
                    if line.startswith("*:"):
                        sig_str = line.split(":", 1)[1].strip()
                        if sig_str.isdigit():
                            return pct_to_level(float(sig_str))

            return 0
        except Exception:
            return 0
