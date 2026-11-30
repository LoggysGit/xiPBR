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
        """ Loads flat settings dict """
        path = self._settings_path()
        if not path.exists():
            return {}
        try:
            with path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception as e:
            self.system_queue.put(
                f"[APP] (DATA MANAGER | ERROR) Failed to read settings file {path}: {e}"
            )
            return {}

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

    def format_settings_packet(self, raw_settings: dict[str, Any] | None = None) -> dict[str, int]:
        """ Formats settings dict for sending """
        src = self._load_settings_dict() if raw_settings is None else raw_settings

        def pick(names: tuple[str, ...], fallback: Any) -> Any:
            for name in names:
                if name in src and src[name] is not None:
                    return src[name]
            return fallback

        target_temp_c = float(pick(("target_temp_100", "target_temp_c", "target_temp"), 0.0))
        if "target_temp_100" in src and src["target_temp_100"] is not None:
            target_temp_100 = int(float(src["target_temp_100"]))
        else:
            target_temp_100 = int(round(target_temp_c * 100))

        if "target_ph_10" in src and src["target_ph_10"] is not None:
            target_ph_10 = int(float(src["target_ph_10"]))
        else:
            target_ph_10 = int(round(float(pick(("target_ph",), 0.0)) * 10))

        volume_ml = int(float(pick(("volume_ml",), 0)))
        solution_heat_cap = float(pick(("solution_heat_cap",), 4.1))
        harvest_amount_ml = int(float(pick(("harvest_amount_ml",), 0)))

        aeration_force = int(float(pick(("aeration_force", "aeration_force_pct", "aeration_day"), 0)))
        heater_max_force = int(float(pick(("heater_max_force", "heater_max_force_pct"), 0)))
        lb_brightness = int(float(pick(("lb_brightness", "lb_brightness_pct", "light_bottom"), 0)))
        ls_brightness = int(float(pick(("ls_brightness", "ls_brightness_pct", "light_side"), 0)))
        lu_brightness = int(float(pick(("lu_brightness", "lu_brightness_pct", "light_top"), 0)))

        hours_active = int(float(pick(("hours_active",), 0)))
        light_fade_sec = int(float(pick(("light_fade_sec",), 0)))
        heater_fade_sec = int(float(pick(("heater_fade_sec",), 0)))
        aeration_force_n = int(float(pick(("aeration_force_n", "aeration_force_night_pct", "aeration_night"), 0)))

        heat_cap_val = (
            int(round(solution_heat_cap * 100))
            if isinstance(solution_heat_cap, float) and not solution_heat_cap.is_integer()
            else int(solution_heat_cap)
        )

        return {
            "target_temp_100": max(0, min(65535, target_temp_100)),
            "target_ph_10": max(0, min(255, target_ph_10)),
            "volume_ml": max(0, min(65535, volume_ml)),
            "solution_heat_cap": max(0, min(65535, heat_cap_val)),
            "harvest_amount_ml": max(0, min(65535, harvest_amount_ml)),
            "aeration_force": max(0, min(100, aeration_force)),
            "heater_max_force": max(0, min(100, heater_max_force)),
            "lb_brightness": max(0, min(100, lb_brightness)),
            "ls_brightness": max(0, min(100, ls_brightness)),
            "lu_brightness": max(0, min(100, lu_brightness)),
            "hours_active": max(0, min(24, hours_active)),
            "light_fade_sec": max(0, min(255, light_fade_sec)),
            "heater_fade_sec": max(0, min(255, heater_fade_sec)),
            "aeration_force_n": max(0, min(65535, aeration_force_n)),
        }

    def send_settings(self) -> dict[str, int]:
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

        temp = round(int(self._get_field(telemetry, "temp_in_100", 0)) / 100.0, 2)
        ph = round(int(self._get_field(telemetry, "ph_10", 0)) / 10.0, 1)
        turbidity_percent = round(int(self._get_field(telemetry, "turbidity_ntu_100", 0)) / 100.0, 2)
        water_level_ok = 1 if bool(self._get_field(telemetry, "water_level_ok", False)) else 0
        uptime_sec = int(self._get_field(telemetry, "uptime_sec", 0))
        state_code = int(self._get_field(telemetry, "state_code", 0))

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
            self.system_queue.put("WRITE_LOG",
                (f"[APP] (DATA MANAGER | ERROR) Unknown telemetry type: {metric_type}")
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
                    self.system_queue.put("WRITE_LOG",
                        (f"[APP] (DATA MANAGER | ERROR) Unknown telemetry time range: {time_range}")
                    )
                    return None

            row = cur.execute(
                f"SELECT {metric_type} FROM telemetry ORDER BY ABS(timestamp - ?) ASC LIMIT 1",
                (target_ts,),
            ).fetchone()
            return row[0] if row is not None else None
        finally:
            conn.close()

    def get_wifi(self) -> int:
        """ Returns wi-fi level signal """
