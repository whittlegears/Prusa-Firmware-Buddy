"""G-code over the printer's USB serial port.

Some commands answer with no "ok", some with two, and a calibration can run for
an hour. So every command is followed by `M118 <token>`: the printer echoes the
token once the command is really done, which marks the end of the answer.
"""

import itertools
import re
import threading
import time

import serial
from serial.tools import list_ports

from asyncfab.errors import NotConfigured, InstrumentBusy, InstrumentError

PRUSA_VID = 0x2C99
CORE_ONE_PID = 31  # include/common/printer_model_data.hpp
MAX_LINE = 95  # MAX_CMD_SIZE - 1

_TOKEN = re.compile(r"mcp-[0-9a-f]{8}")
_OK = re.compile(r"(ok)+")


def find_core_one_ports() -> list:
    return [
        p for p in list_ports.comports()
        if p.vid == PRUSA_VID and p.pid == CORE_ONE_PID
    ]


def open_serial(device: str):
    return serial.Serial(device,
                         115200,
                         timeout=0.2,
                         write_timeout=5,
                         exclusive=True)


class SerialLink:
    # The firmware reports "busy" every 2 s while it works. Longer silence
    # means the token was lost, for example because the queue was flushed.
    silence_before_retry = 8.0
    resync_timeout = 3.0

    def __init__(self, device: str | None = None, opener=open_serial):
        self.device = device
        self._opener = opener
        self._port = None
        self._open_lock = threading.Lock()
        self._lock = threading.Lock()
        self._buffer = b""
        self._pending: tuple[str, str] | None = None  # (token, command)
        self._ids = itertools.count(int(time.time()) & 0xFFFFFFF)
        self.last_busy = ""

    def find_device(self) -> str:
        if self.device:
            return self.device
        ports = find_core_one_ports()
        if not ports:
            raise NotConfigured(
                "No CORE One found on USB. Connect the printer to this "
                "computer with a USB cable, or set PRUSA_SERIAL_PORT.")
        if len(ports) > 1:
            names = ", ".join(p.device for p in ports)
            raise NotConfigured(f"Several CORE Ones are connected ({names}). "
                                "Pick one with PRUSA_SERIAL_PORT.")
        return ports[0].device

    def usb_serial_number(self) -> str | None:
        device = self.find_device()
        for port in list_ports.comports():
            if port.device == device:
                return port.serial_number
        return None

    def command(self, gcode: str, timeout: float = 10) -> list[str]:
        """Run one command to completion and return the lines it printed."""
        if "\n" in gcode or "\r" in gcode or len(gcode) > MAX_LINE:
            raise InstrumentError("Invalid G-code line.")
        if not self._lock.acquire(timeout=self.resync_timeout):
            raise InstrumentBusy(self._busy_message())
        try:
            port = self._ensure_open()
            self._resync(port)
            self._send(port, gcode)
            return self._read_answer(port, timeout)
        except (OSError, serial.SerialException) as e:
            self._drop()
            raise InstrumentError(f"The USB connection failed: {e}") from e
        finally:
            self._lock.release()

    def send_urgent(self, gcode: str) -> None:
        """Send a command the firmware handles on arrival, ahead of its queue.

        Deliberately ignores the lock: it has to work while a command runs.
        """
        try:
            self._ensure_open().write(f"\n{gcode}\n".encode())
        except (OSError, serial.SerialException) as e:
            raise InstrumentError(f"The USB connection failed: {e}") from e

    def close(self) -> None:
        self._drop()

    def _ensure_open(self):
        with self._open_lock:
            if self._port is None:
                device = self.find_device()
                try:
                    self._port = self._opener(device)
                except (OSError, serial.SerialException) as e:
                    raise InstrumentError(
                        f"Could not open {device}: {e}. Is another program "
                        "(OctoPrint, Pronterface, ...) using it?") from e
                self._buffer = b""
                # The printer may be busy with something from before we came.
                self._send(self._port, "")
            return self._port

    def _drop(self) -> None:
        with self._open_lock:
            port, self._port = self._port, None
            self._pending = None
            if port is not None:
                try:
                    port.close()
                except (OSError, serial.SerialException):
                    pass

    def _send(self, port, gcode: str) -> None:
        token = f"mcp-{next(self._ids) & 0xFFFFFFFF:08x}"
        self._pending = (token, gcode)
        self.last_busy = ""
        port.write(f"{gcode}\nM118 {token}\n".encode())

    def _resync(self, port) -> None:
        if self._pending is not None:
            self._read_answer(port, self.resync_timeout)

    def _busy_message(self) -> str:
        command = self._pending[1] if self._pending else ""
        what = f"still running {command}" if command else "busy"
        detail = f" ({self.last_busy})" if self.last_busy else ""
        return f"The printer is {what}{detail}. Check its screen."

    def _read_answer(self, port, timeout: float) -> list[str]:
        token = self._pending[0]
        lines: list[str] = []
        deadline = time.monotonic() + timeout
        last_heard = time.monotonic()
        retries = 5
        while time.monotonic() < deadline:
            data = port.read(port.in_waiting or 1)
            if not data:
                silent = time.monotonic() - last_heard
                if silent > self.silence_before_retry and retries:
                    port.write(f"M118 {token}\n".encode())
                    retries -= 1
                    last_heard = time.monotonic()
                continue
            last_heard = time.monotonic()
            *complete, self._buffer = (self._buffer + data).split(b"\n")
            for index, raw in enumerate(complete):
                line = raw.decode("utf-8", "replace").strip()
                if token in line:
                    self._buffer = b"\n".join(
                        [*complete[index + 1:], self._buffer])
                    self._pending = None
                    return lines
                if "busy:" in line:
                    self.last_busy = line.split("busy:", 1)[1].strip()
                elif line and not _OK.fullmatch(line) and not _TOKEN.search(
                        line):
                    lines.append(line)
        raise InstrumentBusy(self._busy_message())
