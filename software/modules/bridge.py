""" STM32 <-> Host Bridge module """

import json
from queue import Queue
import threading
from typing import Any

import serial
from serial import SerialException

from .config import *


def _crc16_ccitt(data: bytes) -> int:
    """ Computes CRC16-CCITT (poly 0x1021, init 0xFFFF) """
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


class Bridge:
    """ USB/UART Bridge class """

    def __init__(
        self,
        system_queue: Queue,
        ui_queue: Queue,
        os_mode: str = OS,
        port: str | None = STM_PORT,
        baudrate: int = BAUDRATE,
    ) -> None:
        """ Initializes USB/UART bridge """
        self.system_queue = system_queue
        self.ui_queue = ui_queue
        self.baudrate = baudrate

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._serial: serial.Serial | None = None
        self._io_lock = threading.Lock()

        self.os_mode = os_mode
        self.port = port

    def _emit_log(self, level: str, text: str) -> None:
        self.system_queue.put(("WRITE_LOG", f"[APP] (BRIDGE | {level}) {text}"))

    def set_os_mode(self, mode: str = OS, port: str | None = STM_PORT) -> None:
        """ Switches platform mode """
        normalized = mode.strip().lower()
        if normalized not in ("windows", "linux"):
            self._emit_log("WARN", f"Unknown OS mode '{mode}', keeping '{self.os_mode or 'linux'}'")
            if not self.os_mode:
                normalized = "linux"
            else:
                return

        self.os_mode = normalized
        if port:
            self.port = port
        else:
            self.port = (
                getattr(globals(), "WIN_SERIAL_PORT", "COM3")
                if normalized == "windows"
                else getattr(globals(), "LINUX_SERIAL_PORT", "/dev/ttyACM0")
            )

        self._close_serial()
        self._emit_log("INFO", f"Mode set to '{self.os_mode}' (port: {self.port}, baud: {self.baudrate})")

    def _close_serial(self) -> None:
        with self._io_lock:
            if self._serial is not None:
                try:
                    if self._serial.is_open:
                        self._serial.close()
                except SerialException:
                    pass
                finally:
                    self._serial = None

    def _open_serial(self) -> bool:
        with self._io_lock:
            if self._serial is not None and self._serial.is_open:
                return True
            try:
                self._serial = serial.Serial(
                    port=self.port,
                    baudrate=self.baudrate,
                    timeout=0.2,
                )
                return True
            except SerialException as exc:
                self._emit_log("WARN", f"Cannot open {self.port} ({self.os_mode}): {exc}")
                self._serial = None
                return False

    def start(self) -> None:
        """ Starts listener thread """
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self.listen, name="BridgeListener", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """ Stops listener loop and closes serial port """
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._close_serial()

    def listen(self) -> None:
        """ Listener loop """
        while not self._stop_event.is_set():
            if not self._open_serial():
                self._stop_event.wait(1.0)
                continue

            try:
                with self._io_lock:
                    raw_line = self._serial.readline() if self._serial is not None else b""
                if raw_line:
                    # TODO
                    pass

            except SerialException as exc:
                self._emit_log("ERROR", f"Serial read error on {self.port}: {exc}")
                self._close_serial()
                self._stop_event.wait(0.5)

        self._close_serial()

    def _normalize_settings(self, settings: Any) -> dict[str, Any]:
        if isinstance(settings, dict):
            return settings
        if isinstance(settings, str):
            parsed = json.loads(settings)
            if isinstance(parsed, dict):
                return parsed
        fields = (
            "target_temp",
            "target_ph",
            "volume_ml",
            "solution_heat_cap",
            "harvest_amount_ml",
            "aeration_force",
            "heater_max_force",
            "lb_brightness",
            "ls_brightness",
            "lu_brightness",
            "hours_active",
            "light_fade_sec",
            "heater_fade_sec",
            "aeration_force_n",
        )
        out: dict[str, Any] = {}
        for name in fields:
            if hasattr(settings, name):
                out[name] = getattr(settings, name)
        return out

    def send_settings(self, settings: Any) -> bool:
        """ Sends settings with CRC16 to a COM-port """
        self._emit_log("INFO", "Settings update requested. Sending via USB...")

        try:
            payload_dict = self._normalize_settings(settings)
            payload_bytes = json.dumps(
                payload_dict,
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
            crc = _crc16_ccitt(payload_bytes)

            envelope = {
                "type": "settings",
                "payload": payload_dict,
                "crc": crc,
            }
            frame = (
                json.dumps(envelope, ensure_ascii=False, separators=(",", ":")) + "\n"
            ).encode("utf-8")
        except Exception as exc:
            self._emit_log("ERROR", f"Failed to build settings packet: {exc}")
            return False

        if not self._open_serial():
            self._emit_log("WARN", f"Cannot send settings: port {self.port} is not available")
            return False

        try:
            with self._io_lock:
                if self._serial is None or not self._serial.is_open:
                    return False
                written = self._serial.write(frame)
                self._serial.flush()

            if written != len(frame):
                self._emit_log("WARN", f"Partial write ({written}/{len(frame)} bytes) on {self.port}")
                return False

            self._emit_log("INFO", f"Settings sent ({len(frame)} bytes, CRC=0x{crc:04X})")
            return True
        except SerialException as exc:
            self._emit_log("ERROR", f"Serial write error on {self.port}: {exc}")
            self._close_serial()
            return False