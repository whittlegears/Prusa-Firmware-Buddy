"""A simulated filament extruder, to try clients without hardware."""

import math
import time

import tango.server

from asyncfab.instruments.filament_extruder.filament_extruder import (
    FILAMENT_EXTRUDER)
from asyncfab.instruments.instrument import Calibration
from asyncfab.instruments.operations import Cancelled, Operation


class FilamentExtruderDigitalTwin(FILAMENT_EXTRUDER):

    calibration_seconds = tango.server.device_property(dtype=float,
                                                       default_value=10.0)

    def _init_device_attributes(self) -> None:
        self._started = time.monotonic()
        self._running = True

    def _connect(self) -> None:
        pass

    def _disconnect(self) -> None:
        pass

    def _get_telemetry(self) -> dict:
        seconds = time.monotonic() - self._started
        on = self._running
        return {
            "simulated": True,
            "temperature_c": 190.0 if on else 25.0,
            "target_temperature_c": 190.0 if on else 0.0,
            "extruder_rpm": 7.0 if on else 0.0,
            "puller_mm_per_s": 12.0 if on else 0.0,
            "winder_percent": 40 if on else 0,
            "diameter_mm": round(1.75 + 0.03 * math.sin(seconds), 2),
            "diameter_average_mm": 1.75,
            "diameter_min_mm": 1.72,
            "diameter_max_mm": 1.78,
            "length_m": round(0.012 * seconds, 2),
            "run_seconds": round(seconds),
            "remaining_seconds": 3600,
        }

    def _cool_down(self) -> None:
        self._running = False

    def _emergency_stop(self) -> str:
        self._running = False
        return "Simulated emergency stop."

    def _calibrations(self) -> dict[str, Calibration]:
        return {
            "heater_pid":
            Calibration("Tune the heater control.",
                        "The motor switch is off and someone is there.",
                        self._simulate)
        }

    def _simulate(self, operation: Operation) -> dict:
        operation.begin_step("tuning")
        if operation.cancel_requested.wait(self.calibration_seconds):
            raise Cancelled
        return {"kp": 61.27, "ki": 1.78, "kd": 524.51}


if __name__ == "__main__":
    FilamentExtruderDigitalTwin.run_server()
