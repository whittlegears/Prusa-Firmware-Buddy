"""Base class of every machine, whoever made it.

The public Tango commands live here and in the abstract PRINTER and
FILAMENT_EXTRUDER classes. A vendor's subclass only fills in the `_` hooks, so
clients (and the MCP server) never see vendor-specific calls for common tasks.
"""

import functools
import json
import threading
import time
from abc import ABCMeta, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

import tango
import tango.server

from asyncfab.errors import InstrumentError
from asyncfab.instruments.operations import Operation, OperationManager

CONFIRMATION_SECONDS = 600


class CombinedMeta(tango.server.DeviceMeta, ABCMeta):
    """Combines Tango DeviceMeta and ABCMeta to allow abstract methods in Devices."""


@dataclass(frozen=True)
class Calibration:
    description: str
    # What the person at the machine has to make sure of first. Empty when the
    # machine itself guides and asks the person.
    requires: str
    run: Callable[[Operation], dict | None]


def instrument_command(dtype_in=None, doc_in: str = ""):
    """A Tango command returning JSON, described by its docstring.

    `doc_in` has the form "name: description". Tango shows clients only the
    in/out descriptions, so the docstring is passed on as the latter.
    """

    def decorate(method):

        @functools.wraps(method)
        def call(self, *args):
            try:
                return json.dumps(method(self, *args))
            except InstrumentError as e:
                tango.Except.throw_exception(
                    type(e).__name__, str(e),
                    f"{type(self).__name__}.{method.__name__}")

        # Tango would otherwise read the wrapped method's own annotations.
        call.__annotations__ = {}
        del call.__wrapped__
        return tango.server.command(call,
                                    dtype_in=dtype_in,
                                    doc_in=doc_in,
                                    dtype_out=str,
                                    doc_out=" ".join(method.__doc__.split()))

    return decorate


class Instrument(tango.server.Device, metaclass=CombinedMeta):

    instrument_type = tango.server.attribute(
        label="Instrument Type",
        dtype=str,
        access=tango.AttrWriteType.READ,
        # Late lookup, or Tango would bind the abstract method below.
        fget=lambda self: self.read_instrument_type(),
        doc="Kind of machine, for example 'PRINTER' or 'FILAMENT_EXTRUDER'.",
    )

    def init_device(self) -> None:
        super().init_device()
        # Tango normally runs one command per device at a time, which would
        # keep an emergency stop waiting. The transports do their own locking.
        tango.Util.instance().set_serial_model(tango.SerialModel.NO_SYNC)
        self._operations = OperationManager()
        self._confirmation_lock = threading.Lock()
        self._confirmation = ("", 0.0)  # (calibration, valid until)
        self.set_state(tango.DevState.INIT)
        self._init_device_attributes()
        self._try_connect()

    def delete_device(self) -> None:
        self._disconnect()

    def _try_connect(self) -> str | None:
        """Connect; a failure leaves the device in FAULT but running."""
        try:
            self._connect()
        except InstrumentError as e:
            self.set_state(tango.DevState.FAULT)
            self.set_status(str(e))
            self.error_stream(str(e))
            return str(e)
        self.set_state(tango.DevState.ON)
        self.set_status("Connected")
        return None

    # ------------------------------------------------------------------
    # Hooks for the subclasses
    # ------------------------------------------------------------------
    @abstractmethod
    def read_instrument_type(self) -> str:
        pass

    @abstractmethod
    def _init_device_attributes(self) -> None:
        """Create the transports and cached values. Must not raise."""

    @abstractmethod
    def _connect(self) -> None:
        """Open the connection, or raise InstrumentError."""

    @abstractmethod
    def _disconnect(self) -> None:
        pass

    @abstractmethod
    def _get_state(self) -> dict:
        """Must contain "state"."""

    @abstractmethod
    def _require_idle(self) -> None:
        """Raise InstrumentError unless the machine is known to be idle."""

    @abstractmethod
    def _calibrations(self) -> dict[str, Calibration]:
        pass

    @abstractmethod
    def _cool_down(self) -> None:
        pass

    @abstractmethod
    def _emergency_stop(self) -> str:
        """Stop at once, whatever else is running. Return what happened."""

    def _cancel(self) -> str:
        """Interrupt the running step if the machine can. Return a hint."""
        return "The current step finishes first, then the calibration ends."

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------
    @tango.server.command
    def Connect(self) -> None:
        """(Re)connect to the machine, for example after a fault."""
        self._operations.require_none_running()
        self._disconnect()
        error = self._try_connect()
        if error:
            tango.Except.throw_exception("InstrumentError", error, "Connect")

    @tango.server.command
    def Disconnect(self) -> None:
        """Disconnect from the machine."""
        self._operations.require_none_running()
        self._disconnect()
        self.set_state(tango.DevState.OFF)
        self.set_status("Disconnected")

    @instrument_command()
    def get_state(self) -> dict:
        """Get what the machine is doing right now. Start here."""
        return self._get_state()

    @instrument_command()
    def list_calibrations(self) -> list:
        """List the calibrations and tests this machine offers, and what each
        one needs before it may start."""
        return [{
            "name": name,
            "description": c.description,
            "requires": c.requires or "Nothing. The machine's own screen "
            "guides the user.",
            "needs_confirm_ready": bool(c.requires),
        } for name, c in self._calibrations().items()]

    @instrument_command(dtype_in=str,
                        doc_in="name: Calibration the user agreed to")
    def confirm_ready(self, name: str) -> dict:
        """Record that the user is at the machine and has met everything this
        calibration requires. Only call this after the user told you so in
        their own words. Counts for one attempt within 10 minutes."""
        self._find_calibration(name)
        with self._confirmation_lock:
            self._confirmation = (name,
                                  time.monotonic() + CONFIRMATION_SECONDS)
        return {"confirmed": name}

    def _find_calibration(self, name: str) -> Calibration:
        calibrations = self._calibrations()
        if name not in calibrations:
            raise InstrumentError(f"There is no calibration '{name}'. "
                                  f"Choose from: {', '.join(calibrations)}.")
        return calibrations[name]

    def _take_confirmation(self, name: str) -> bool:
        """Every attempt uses the confirmation up, also a refused one: by the
        next attempt the machine may no longer be as the user saw it."""
        with self._confirmation_lock:
            confirmed, valid_until = self._confirmation
            self._confirmation = ("", 0.0)
        return confirmed == name and time.monotonic() < valid_until

    @instrument_command(dtype_in=str,
                        doc_in="name: Calibration name from list_calibrations")
    def start_calibration(self, name: str) -> dict:
        """Start one calibration in the background. It can move and heat the
        machine. Afterwards, follow it with get_operation_status."""
        calibration = self._find_calibration(name)
        confirmed = self._take_confirmation(name)

        def check() -> None:
            self._require_idle()
            if calibration.requires and not confirmed:
                raise InstrumentError(
                    "Not started. Ask the user to make sure of this: "
                    f"{calibration.requires} Once they agree, call "
                    "confirm_ready, then start_calibration again.")

        hint = "Call get_operation_status to follow it."
        if not calibration.requires:
            hint = "The user must follow the machine's screen. " + hint
        operation = self._operations.start(name, hint, check, calibration.run)
        operation.done.wait(1)  # so an immediate failure is reported here
        return operation.describe()

    @instrument_command()
    def get_operation_status(self) -> dict:
        """Get the progress or result of the latest calibration."""
        operation = self._operations.current
        return operation.describe() if operation else {"state": "none"}

    @instrument_command()
    def cancel_operation(self) -> dict:
        """Cancel the running calibration."""
        operation = self._operations.current
        if operation is None or operation.done.is_set():
            return {"state": "none", "note": "Nothing is running."}
        operation.cancel_requested.set()
        return {"state": "cancelling", "note": self._cancel()}

    @instrument_command()
    def cool_down(self) -> dict:
        """Turn all heaters off. Refused while the machine is working."""
        self._operations.require_none_running()
        self._require_idle()
        self._cool_down()
        return {"heaters": "off"}

    @instrument_command()
    def emergency_stop(self) -> dict:
        """EMERGENCY ONLY: cut heaters and motors at once. Ruins the current
        job. The power switch is faster and more reliable if someone is near."""
        operation = self._operations.current
        if operation:
            operation.cancel_requested.set()
        return {"stopped": self._emergency_stop()}
