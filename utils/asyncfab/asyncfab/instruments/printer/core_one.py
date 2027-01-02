"""Prusa CORE One (firmware 6.x).

PrusaLink over the network knows the job and the true state. G-code over USB
reaches the components and calibrations. Reading works with either one alone;
anything that acts needs both, because over USB alone a paused print looks the
same as an idle printer.
"""

import os
import socket
import time

import tango.server

from asyncfab.errors import InstrumentBusy, InstrumentError, NotConfigured
from asyncfab.instruments.instrument import Calibration, instrument_command
from asyncfab.instruments.operations import Operation
from asyncfab.instruments.printer import core_one_parsers as parsers
from asyncfab.instruments.printer.printer import PRINTER
from asyncfab.transports import metrics
from asyncfab.transports.marlin_token_link import SerialLink
from asyncfab.transports.prusalink import IDLE_STATES, PrusaLink

_STATES = {
    "PRINTING": "printing",
    "PAUSED": "paused",
    "ATTENTION": "attention",
    "ERROR": "error",
    "BUSY": "busy",
    **{
        state: "idle"
        for state in IDLE_STATES
    }
}

_BED_CLEAR = ("The bed is empty, nothing is in the way of the print head, and "
              "the door is closed.")

# These run as wizards on the printer's screen, which asks before each step.
_WIZARDS = {
    "input_shaper": ("M1959", "Measure vibrations. Needs Prusa's "
                     "accelerometer accessory."),
    "phase_stepping": ("M1977", "Quieten the X and Y motors. Needs Prusa's "
                       "accelerometer accessory."),
    "fan_test": ("M1978", "Test the fans."),
    "gearbox_alignment": ("M1979", "Align the extruder gearbox."),
    "door_sensor": ("M1980", "Calibrate the door sensor."),
    "belt_tuning": ("M961", "Tune the belts by hand."),
    "cold_pull": ("M1702", "Clean the nozzle with a cold pull."),
}

_MOTIONS = {
    "home": ("G28", "Home all axes."),
    "precise_homing": ("G28 XY C", "Recalibrate the X and Y home position."),
    "z_alignment": ("G162 Z", "Level the bed's Z motors at the end of their "
                    "travel."),
    "park": ("G27", "Park the print head."),
}

_MESH_NOZZLE_C = 170  # what Prusa's own start G-code probes with


class CoreOne(PRINTER):

    prusalink_host = tango.server.device_property(
        dtype=str,
        default_value="",
        doc="IP address or hostname of the printer.",
    )
    password_env = tango.server.device_property(
        dtype=str,
        default_value="PRUSA_PASSWORD",
        doc="Environment variable that holds the PrusaLink password.",
    )
    serial_port = tango.server.device_property(
        dtype=str,
        default_value="",
        doc="USB serial port. Empty finds a single connected CORE One.",
    )
    metrics_port = tango.server.device_property(
        dtype=int,
        default_value=8514,
        doc="UDP port on this computer for the printer's sensor stream.",
    )
    mesh_bed_temperature_c = tango.server.device_property(
        dtype=int,
        default_value=60,
        doc="Bed temperature while probing the bed mesh, 0 to 100.",
    )

    # ------------------------------------------------------------------
    # Connection
    # ------------------------------------------------------------------
    def _init_device_attributes(self) -> None:
        self._web = self._make_web()
        self._usb = self._make_usb()

    def _make_web(self) -> PrusaLink:
        return PrusaLink(self.prusalink_host,
                         os.environ.get(self.password_env))

    def _make_usb(self) -> SerialLink:
        return SerialLink(self.serial_port or None)

    def _connect(self) -> None:
        errors = []
        for probe in (self._web.info, lambda: self._usb.command("M115")):
            try:
                probe()
                return
            except InstrumentError as e:
                errors.append(str(e))
        raise InstrumentError(" ".join(errors))

    def _disconnect(self) -> None:
        self._usb.close()

    # ------------------------------------------------------------------
    # Safety
    # ------------------------------------------------------------------
    def _usb_reports_print(self) -> bool:
        return any("SD printing byte" in line
                   for line in self._usb.command("M27"))

    def _require_not_printing(self) -> None:
        if self._usb_reports_print():
            raise InstrumentError("Not possible during a print.")

    def _require_idle(self) -> None:
        if not self._web.configured:
            raise NotConfigured(
                "This needs PrusaLink as well as USB: only PrusaLink can tell "
                "an idle printer from a paused print. Set prusalink_host and "
                f"{self.password_env}.")
        state = self._web.state()
        if state not in IDLE_STATES:
            raise InstrumentError(f"The printer is not idle ({state}).")
        web_serial = self._web.info().get("serial")
        usb_serial = self._usb.usb_serial_number()
        if not web_serial or web_serial != usb_serial:
            raise InstrumentError(
                "Could not confirm that the USB cable and the PrusaLink "
                f"address belong to the same printer (USB: {usb_serial}, "
                f"PrusaLink: {web_serial}).")
        self._require_not_printing()

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------
    def _get_state(self) -> dict:
        if not self._web.configured:
            return {
                "state":
                "printing" if self._usb_reports_print() else "unknown",
                "note":
                "PrusaLink is not configured, and USB alone cannot tell "
                "idle from paused.",
            }
        status = self._web.status()
        native = status.get("printer", {}).get("state", "UNKNOWN")
        return {
            "state": _STATES.get(native, "unknown"),
            "machine_state": native,
            **status
        }

    def _get_temperatures(self) -> dict:
        try:
            return parsers.temperatures(self._usb.command("M105"))
        except NotConfigured:
            printer = self._web.status().get("printer", {})
            return {
                name: {
                    "actual_c": printer.get(f"temp_{name}"),
                    "target_c": printer.get(f"target_{name}")
                }
                for name in ("nozzle", "bed")
            }

    def _get_components(self) -> dict:
        run = self._usb.command
        return {
            "firmware": run("M115"),
            "fans": parsers.fans(run("M123")),
            "endstops": parsers.endstops(run("M119")),
            "nozzle": parsers.nozzle(run("M862.1 Q")),
            "loaded_filament": parsers.key_values(run("M865 I0")),
            "motor_drivers": {
                axis: parsers.driver_status(run(f"M920 {axis} drv_status"))
                for axis in "XYZE"
            },
            "input_shaper": run("M593"),
            "pressure_advance": run("M572"),
            "stealth_mode": run("M9141"),
        }

    def _get_bed_mesh(self) -> dict:
        self._require_not_printing()  # reading it waits for all planned moves
        rows = parsers.mesh(self._usb.command("M420 V T1", timeout=20))
        return {
            **parsers.mesh_summary(rows), "layout":
            "heights_mm[0][0] is front left",
            "heights_mm": rows
        }

    def _get_job(self) -> dict | None:
        return self._web.job()

    def _list_files(self, folder: str) -> dict:
        listing = self._web.files(folder)
        return {
            "files": [{
                "name": child.get("display_name") or child.get("name"),
                "path_name": child.get("name"),
                "type": child.get("type"),
            } for child in listing.get("children", [])]
        }

    # ------------------------------------------------------------------
    # Acting
    # ------------------------------------------------------------------
    def _job_command(self, job_id: int, action: str) -> None:
        self._web.job_command(job_id, action)

    def _set_light(self, red: int, green: int, blue: int) -> None:
        self._usb.command(f"M150 A0 R{red} G{green} B{blue}")

    def _identify(self) -> None:
        self._usb.command("M300 S1000 P400")

    def _cool_down(self) -> None:
        for gcode in ("M104 S0", "M140 S0", "M141 S0"):
            self._usb.command(gcode)

    def _emergency_stop(self) -> str:
        self._usb.send_urgent("M112")
        return ("Sent the emergency stop. The printer shows an error screen "
                "and must be restarted.")

    # ------------------------------------------------------------------
    # Calibration
    # ------------------------------------------------------------------
    def _calibrations(self) -> dict[str, Calibration]:
        result = {
            "bed_mesh":
            Calibration(
                f"Heat the bed to {self.mesh_bed_temperature_c} C and probe "
                "how even it is.", _BED_CLEAR + " The nozzle tip is clean.",
                self._run_bed_mesh)
        }
        for name, (gcode, description) in _MOTIONS.items():
            result[name] = Calibration(
                description,
                _BED_CLEAR,
                lambda op, g=gcode, d=description: self._run_motion(op, g, d))
        for name, (gcode, description) in _WIZARDS.items():
            result[name] = Calibration(
                description,
                "",
                lambda op, g=gcode, d=description: self._run_wizard(op, g, d))
        return result

    def _run_wizard(self, operation: Operation, gcode: str, what: str) -> dict:
        operation.begin_step(f"{what} Follow the printer's screen.")
        self._fail_on_error(self._usb.command(gcode, timeout=3 * 3600))
        # The firmware answers the same whether it passed or was cancelled.
        operation.final_state = "ended"
        return {
            "outcome":
            "The wizard has closed. Whether it passed, failed or was "
            "cancelled is only shown on the printer's screen: ask the user."
        }

    def _run_motion(self, operation: Operation, gcode: str, what: str) -> None:
        operation.begin_step(what)
        try:
            self._fail_on_error(self._usb.command(gcode, timeout=600))
        finally:
            self._wait_until_released()

    def _run_bed_mesh(self, operation: Operation) -> dict:
        bed = self.mesh_bed_temperature_c
        if not 0 <= bed <= 100:
            raise InstrumentError("mesh_bed_temperature_c must be 0 to 100.")
        operation.begin_step("heating")
        try:
            self._usb.command(f"M140 S{bed}")
            for step, gcode, timeout in (
                ("heating the nozzle", f"M109 R{_MESH_NOZZLE_C}", 900),
                ("homing", "G28", 600),
                ("heating the bed", f"M190 S{bed}", 1800),
                ("probing the bed", "G29", 1800),
            ):
                operation.begin_step(step)
                self._fail_on_error(self._usb.command(gcode, timeout))
            operation.begin_step("reading the result")
            rows = parsers.mesh(self._usb.command("M420 V T1", timeout=20))
            summary = parsers.mesh_summary(rows)
            if not summary["valid"]:
                raise InstrumentError("The probing did not produce a complete "
                                      "mesh. Check the printer's screen.")
            return summary
        finally:
            try:
                self._cool_down()
                self._usb.command("G27", timeout=120)
                self._wait_until_released()
            except InstrumentError as e:
                operation.warning = ("Could not confirm that the heaters are "
                                     f"off, check the printer: {e}")

    @staticmethod
    def _fail_on_error(lines: list[str]) -> None:
        for line in lines:
            if line.startswith("Error:"):
                raise InstrumentError(f"The printer reported: {line}")

    def _wait_until_released(self) -> None:
        """The firmware counts motion over USB as a print until ~5 s after it."""
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                if self._web.state() in IDLE_STATES:
                    return
            except InstrumentError:
                pass
            time.sleep(1)

    def _cancel(self) -> str:
        self._usb.send_urgent("M108")
        return ("Heating stops now, a movement finishes first. A wizard has "
                "to be cancelled on the printer's screen.")

    # ------------------------------------------------------------------
    # Sensors that G-code cannot read
    # ------------------------------------------------------------------
    @instrument_command()
    def enable_sensor_stream(self) -> dict:
        """Ask the printer to send its sensor readings to this computer. The
        user must accept on the printer's screen. Needed once."""
        self._require_idle()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            try:
                # Sends nothing; finds our address on the printer's network.
                probe.connect((self._web.hostname, 9))
            except OSError as e:
                raise InstrumentError(f"No route to the printer: {e}") from e
            address = probe.getsockname()[0]
        for name in metrics.COMPONENT_METRICS:
            self._usb.command(f"M331 {name}")
        try:
            self._usb.command(f"M334 {address} {self.metrics_port}",
                              timeout=20)
        except InstrumentBusy:
            return {
                "waiting": "Ask the user to accept on the printer's screen."
            }
        return {"sending_to": f"{address}:{self.metrics_port}"}

    @instrument_command(dtype_in=float,
                        doc_in="seconds: How long to listen, 1 to 20")
    def get_sensor_stream(self, seconds: float) -> dict:
        """Get door, filament sensor, voltage, current, chamber and board
        readings. Needs enable_sensor_stream to have been accepted once."""
        if not self._web.configured:
            raise NotConfigured("Set prusalink_host first.")
        try:
            address = socket.gethostbyname(self._web.hostname)
        except OSError as e:
            raise InstrumentError(f"Unknown printer address: {e}") from e
        with metrics.MetricsReceiver(self.metrics_port, address) as receiver:
            points = receiver.collect(min(max(seconds, 1), 20))
        if not points:
            raise InstrumentError(
                "Nothing arrived. Call enable_sensor_stream, and check that "
                f"the firewall allows UDP port {self.metrics_port}.")
        return {
            "readings": metrics.summarize(points,
                                          set(metrics.COMPONENT_METRICS)),
            "meaning": metrics.COMPONENT_METRICS
        }


if __name__ == "__main__":
    CoreOne.run_server()
