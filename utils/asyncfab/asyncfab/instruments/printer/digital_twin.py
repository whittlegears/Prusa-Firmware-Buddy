"""A simulated printer, to try clients and models without hardware."""

import math

import tango.server

from asyncfab.errors import InstrumentError
from asyncfab.instruments.instrument import Calibration
from asyncfab.instruments.operations import Cancelled, Operation
from asyncfab.instruments.printer.core_one_parsers import mesh_summary
from asyncfab.instruments.printer.printer import PRINTER


class PrinterDigitalTwin(PRINTER):

    calibration_seconds = tango.server.device_property(dtype=float,
                                                       default_value=10.0)

    def _init_device_attributes(self) -> None:
        self._state = "printing"
        self._mesh: list[list[float]] = []
        self._light = [0, 0, 0]

    def _connect(self) -> None:
        pass

    def _disconnect(self) -> None:
        pass

    def _get_state(self) -> dict:
        return {"state": self._state, "simulated": True}

    def _require_idle(self) -> None:
        if self._state != "idle":
            raise InstrumentError(f"The printer is not idle ({self._state}).")

    def _get_temperatures(self) -> dict:
        nozzle, bed = (215.0, 60.0) if self._state == "printing" else (0.0,
                                                                       0.0)
        return {
            "nozzle": {
                "actual_c": nozzle or 25.0,
                "target_c": nozzle
            },
            "bed": {
                "actual_c": bed or 25.0,
                "target_c": bed
            }
        }

    def _get_components(self) -> dict:
        rpm = 4000 if self._state == "printing" else 0
        return {
            "fans": {
                "print": {
                    "rpm": rpm
                }
            },
            "nozzle": {
                "diameter_mm": 0.4
            },
            "light": self._light
        }

    def _get_bed_mesh(self) -> dict:
        return {**mesh_summary(self._mesh), "heights_mm": self._mesh}

    def _get_job(self) -> dict | None:
        if self._state == "idle":
            return None
        return {"id": 1, "progress": 42.0, "file": {"name": "benchy.bgcode"}}

    def _list_files(self, folder: str) -> dict:
        return {"files": [{"name": "benchy.bgcode", "type": "PRINT_FILE"}]}

    def _job_command(self, job_id: int, action: str) -> None:
        before, after = {
            "pause": (("printing", ), "paused"),
            "resume": (("paused", ), "printing"),
            "stop": (("printing", "paused"), "idle"),
        }[action]
        if job_id != 1 or self._state not in before:
            raise InstrumentError("The printer refused: not possible in its "
                                  "current state.")
        self._state = after

    def _set_light(self, red: int, green: int, blue: int) -> None:
        self._light = [red, green, blue]

    def _identify(self) -> None:
        pass

    def _cool_down(self) -> None:
        pass

    def _emergency_stop(self) -> str:
        self._state = "error"
        return "Simulated emergency stop."

    def _calibrations(self) -> dict[str, Calibration]:
        clear = "The bed is empty and the door is closed."
        return {
            "home":
            Calibration("Home all axes.", clear, self._simulate),
            "bed_mesh":
            Calibration("Probe how even the bed is.", clear,
                        self._simulate_mesh),
        }

    def _simulate(self, operation: Operation) -> None:
        operation.begin_step("moving")
        if operation.cancel_requested.wait(self.calibration_seconds):
            raise Cancelled

    def _simulate_mesh(self, operation: Operation) -> dict:
        self._simulate(operation)
        self._mesh = [[
            round(0.05 * math.sin(x / 2) + 0.01 * y, 3) for x in range(7)
        ] for y in range(7)]
        return mesh_summary(self._mesh)


if __name__ == "__main__":
    PrinterDigitalTwin.run_server()
