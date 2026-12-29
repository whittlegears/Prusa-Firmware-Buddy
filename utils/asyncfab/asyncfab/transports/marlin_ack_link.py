"""G-code over USB serial for older Marlin forks that only answer "ok".

These boards (Arduino Mega and similar) restart when the port is opened, which
would end a running job. So the port is opened only by `open()`, never behind
the caller's back, and then kept open.
"""

import re
import threading
import time

import serial

from asyncfab.errors import InstrumentBusy, InstrumentError

PLAIN_OK = r"ok"


def open_serial(device: str, baudrate: int):
    return serial.Serial(device,
                         baudrate,
                         timeout=0.2,
                         write_timeout=5,
                         exclusive=True)


class AckLink:
    boot_seconds = 5.0
    resync_timeout = 3.0

    def __init__(self, device: str, baudrate: int, opener=open_serial):
        self.device = device
        self.baudrate = baudrate
        self._opener = opener
        self._port = None
        self._lock = threading.Lock()
        self._resets = 0
        self._ready_at = 0.0
        self._buffer = b""
        # What still has to arrive before the next command may be sent.
        self._pending: str | None = None

    def open(self) -> None:
        try:
            self._port = self._opener(self.device, self.baudrate)
        except (OSError, serial.SerialException) as e:
            raise InstrumentError(f"Could not open {self.device}: {e}") from e
        self._after_reset()

    def close(self) -> None:
        port, self._port = self._port, None
        if port is not None:
            try:
                port.close()
            except (OSError, serial.SerialException):
                pass

    def command(self,
                gcode: str,
                done: str = PLAIN_OK,
                timeout: float = 10) -> list[str]:
        """Run one command. `done` is a regex for the whole last line of its
        answer, which is included in the returned lines."""
        if not self._lock.acquire(timeout=self.resync_timeout):
            raise InstrumentBusy("The machine is still working on an earlier "
                                 "command.")
        try:
            if self._port is None:
                raise InstrumentError(
                    "Not connected to the machine. Reconnect on purpose, "
                    "because that restarts its controller.")
            port, resets = self._port, self._resets
            while (wait := self._ready_at - time.monotonic()) > 0:
                time.sleep(wait)
            if self._pending is not None:
                self._read_until(port, self._pending, self.resync_timeout,
                                 resets)
            self._pending = done
            port.write(f"{gcode}\n".encode())
            return self._read_until(port, done, timeout, resets)
        except (OSError, serial.SerialException) as e:
            self.close()
            raise InstrumentError(f"The USB connection failed: {e}") from e
        finally:
            self._lock.release()

    def reset_controller(self) -> None:
        """Restart the board through DTR, as the Arduino uploader does.

        Works even while the firmware is not listening. Ignores the lock.
        """
        port = self._port
        if port is None:
            raise InstrumentError("Not connected to the machine.")
        try:
            port.dtr = False
            time.sleep(0.1)
            port.dtr = True
        except (OSError, serial.SerialException) as e:
            raise InstrumentError(f"The USB connection failed: {e}") from e
        self._after_reset()

    def _after_reset(self) -> None:
        self._ready_at = time.monotonic() + self.boot_seconds
        self._pending = None
        self._buffer = b""
        self._resets += 1

    def _read_until(self, port, done: str, timeout: float,
                    resets: int) -> list[str]:
        lines: list[str] = []
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            data = port.read(port.in_waiting or 1)
            if resets != self._resets:
                raise InstrumentError("The controller was restarted.")
            *complete, self._buffer = (self._buffer + data).split(b"\n")
            for index, raw in enumerate(complete):
                line = raw.decode("utf-8", "replace").strip()
                if line:
                    lines.append(line)
                if re.fullmatch(done, line):
                    self._buffer = b"\n".join(
                        [*complete[index + 1:], self._buffer])
                    self._pending = None
                    return lines
        raise InstrumentBusy(
            "The machine does not answer. It may be busy, or stopped by an "
            "alarm. Check its screen.")
