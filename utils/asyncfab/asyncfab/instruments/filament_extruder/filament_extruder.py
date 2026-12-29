"""FILAMENT_EXTRUDER: what clients can rely on for any filament maker.

States: idle, heating, ready (hot, not extruding), extruding, unknown.
"""

import statistics
import time
from abc import abstractmethod

import tango.server

from asyncfab.errors import InstrumentError
from asyncfab.instruments.instrument import Instrument, instrument_command


def classify(telemetry: dict) -> str:
    if telemetry["extruder_rpm"] > 0:
        return "extruding"
    target = telemetry["target_temperature_c"]
    if target <= 0:
        return "idle"
    return "heating" if telemetry["temperature_c"] < target - 3 else "ready"


class FILAMENT_EXTRUDER(Instrument):

    target_diameter_mm = tango.server.device_property(
        dtype=float,
        default_value=1.75,
        doc="Filament diameter you are making.",
    )
    tolerance_mm = tango.server.device_property(
        dtype=float,
        default_value=0.05,
        doc="Largest acceptable deviation from the target diameter.",
    )

    def read_instrument_type(self) -> str:
        return "FILAMENT_EXTRUDER"

    @abstractmethod
    def _get_telemetry(self) -> dict:
        """Keys: temperature_c, target_temperature_c, extruder_rpm,
        puller_mm_per_s, winder_percent, diameter_mm, diameter_average_mm,
        diameter_min_mm, diameter_max_mm, length_m, run_seconds,
        remaining_seconds."""

    def _get_state(self) -> dict:
        telemetry = self._get_telemetry()
        return {"state": classify(telemetry), **telemetry}

    def _require_idle(self) -> None:
        if self._get_telemetry()["extruder_rpm"] > 0:
            raise InstrumentError("The extruder is running. Stop it at the "
                                  "machine first.")

    @instrument_command(dtype_in=float,
                        doc_in="seconds: How long to measure, 2 to 20")
    def measure_diameter(self, seconds: float) -> dict:
        """Measure the filament diameter over some seconds and check it against
        the target. Use it to judge and tune a running extrusion."""
        samples = []
        deadline = time.monotonic() + min(max(seconds, 2), 20)
        while True:
            telemetry = self._get_telemetry()
            samples.append(telemetry["diameter_mm"])
            if time.monotonic() + 0.5 > deadline:
                break
            time.sleep(0.5)
        target, tolerance = self.target_diameter_mm, self.tolerance_mm
        good = [abs(s - target) <= tolerance + 1e-9 for s in samples]
        return {
            "state": classify(telemetry),
            "samples": len(samples),
            "mean_mm": round(statistics.fmean(samples), 3),
            "min_mm": min(samples),
            "max_mm": max(samples),
            "standard_deviation_mm": round(statistics.pstdev(samples), 4),
            "target_mm": target,
            "tolerance_mm": tolerance,
            "within_tolerance_percent": round(100 * sum(good) / len(good)),
        }
