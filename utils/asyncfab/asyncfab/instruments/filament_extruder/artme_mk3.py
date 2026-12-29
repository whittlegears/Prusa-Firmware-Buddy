"""ARTME 3D Desktop Filament Extruder MK3, MK3S and MK3.9.

Its firmware is a fork of Marlin-Mackerel:
https://github.com/ARTME3D/Desktop-Filament-Extruder-MK3
Speeds, target diameter and starting the motors can only be set at the machine.
M106/M107 exist, but the main loop overwrites the winder speed right away.
"""

import re

import tango.server

from asyncfab.errors import InstrumentError, NotConfigured
from asyncfab.instruments.filament_extruder.filament_extruder import (
    FILAMENT_EXTRUDER)
from asyncfab.instruments.instrument import Calibration
from asyncfab.instruments.operations import Operation
from asyncfab.transports.marlin_ack_link import AckLink

_N = r"(-?\d+(?:\.\d+)?)"
_TELEMETRY = re.compile(
    rf"ok D:{_N} /{_N} L:{_N} Fil:{_N} Avg:{_N} Mn:{_N} Mx:{_N} "
    rf"E:{_N} P:{_N} W:{_N} T0:{_N} /{_N}")


def parse_telemetry(line: str) -> dict:
    """Decode the answer to M700."""
    match = _TELEMETRY.fullmatch(line)
    if not match:
        raise InstrumentError(f"Unexpected answer to M700: {line}")
    (duration, remaining, length, diameter, average, low, high, rpm, puller,
     winder, actual, target) = map(float, match.groups())
    return {
        "temperature_c": actual,
        "target_temperature_c": target,
        "extruder_rpm": rpm,
        "puller_mm_per_s": puller,
        "winder_percent": round(winder / 255 * 100),
        "diameter_mm": diameter,
        "diameter_average_mm": average,
        "diameter_min_mm": low,
        "diameter_max_mm": high,
        "length_m": round(length / 1000, 2),
        "run_seconds": round(duration / 1000),
        "remaining_seconds": round(remaining / 1000),
    }


def parse_autotune(lines: list[str]) -> dict:
    gains = {}
    for line in lines:
        if "failed" in line:
            raise InstrumentError(line)
        match = re.fullmatch(rf"K([pid]): {_N}", line)
        if match:
            gains[f"k{match[1]}"] = float(match[2])
    return gains


class ArtmeMK3(FILAMENT_EXTRUDER):

    serial_port = tango.server.device_property(
        dtype=str,
        default_value="",
        doc="USB serial port, e.g. /dev/ttyUSB0 or COM5. Never guessed, "
        "because opening the port of another machine could restart it.",
    )
    baudrate = tango.server.device_property(dtype=int, default_value=250000)
    autotune_temperature_c = tango.server.device_property(
        dtype=int,
        default_value=190,
        doc="Temperature for heater_pid, 150 to 240. Use your usual one.",
    )

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------
    def _init_device_attributes(self) -> None:
        self._usb = self._make_usb()

    def _make_usb(self) -> AckLink:
        return AckLink(self.serial_port, self.baudrate)

    def _connect(self) -> None:
        if not self.serial_port:
            raise NotConfigured("Set serial_port to the extruder's USB port.")
        self._usb.open()
        try:
            report = " ".join(self._usb.command("M115"))
            if "Mackerel" not in report:
                raise InstrumentError(f"{self.serial_port} is not an ARTME "
                                      f"extruder. It answered: {report}")
        except InstrumentError:
            self._usb.close()
            raise

    def _disconnect(self) -> None:
        self._usb.close()

    # ------------------------------------------------------------------
    # Reading and acting
    # ------------------------------------------------------------------
    def _get_telemetry(self) -> dict:
        self._operations.require_none_running()  # autotune blocks the firmware
        return parse_telemetry(self._usb.command("M700", done=r"ok D:.*")[-1])

    def _cool_down(self) -> None:
        self._usb.command("M104 S0")

    def _emergency_stop(self) -> str:
        # The firmware does not know M112, and does not listen while it tunes.
        self._usb.reset_controller()
        return ("Restarted the controller, which turns heater and motors off. "
                "Check the machine, and use the power switch if in doubt.")

    # ------------------------------------------------------------------
    # Calibration
    # ------------------------------------------------------------------
    def _calibrations(self) -> dict[str, Calibration]:
        return {
            "heater_pid":
            Calibration(
                "Tune the heater control at "
                f"{self.autotune_temperature_c} C. Takes up to 20 minutes. "
                "Only emergency_stop can interrupt it.",
                "The motor switch is off, the heater may get hot, and someone "
                "stays at the machine.", self._run_autotune)
        }

    def _run_autotune(self, operation: Operation) -> dict:
        target = self.autotune_temperature_c
        if not 150 <= target <= 240:
            raise InstrumentError("autotune_temperature_c must be 150 to 240.")
        operation.begin_step(f"tuning at {target} C")
        # Progress lines start with "ok T:"; a plain "ok" marks the end.
        lines = self._usb.command(f"M303 E0 S{target} C5", timeout=30 * 60)
        self._usb.command("M104 S0")
        return {
            **parse_autotune(lines), "note":
            "In use until the machine restarts. To keep them, choose Control "
            "> Save Settings on the machine."
        }

    def _cancel(self) -> str:
        return ("The firmware cannot interrupt the tuning. Use emergency_stop "
                "if it must end now.")


if __name__ == "__main__":
    ArtmeMK3.run_server()
