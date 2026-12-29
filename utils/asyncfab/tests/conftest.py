"""Runs the real device classes in one Tango test server, against simulated
firmware in place of the USB ports and PrusaLink."""

import json
import threading
import time

import httpx
import pytest
import tango
from tango.test_context import MultiDeviceTestContext

from asyncfab.instruments.filament_extruder.artme_mk3 import ArtmeMK3
from asyncfab.instruments.filament_extruder.digital_twin import (
    FilamentExtruderDigitalTwin)
from asyncfab.instruments.printer.core_one import CoreOne
from asyncfab.instruments.printer.digital_twin import PrinterDigitalTwin
from asyncfab.transports.marlin_ack_link import AckLink
from asyncfab.transports.marlin_token_link import SerialLink
from asyncfab.transports.prusalink import PrusaLink


class FakePort:
    """A serial port whose other end is `firmware(line) -> answer lines`."""

    def __init__(self, firmware):
        self._firmware = firmware
        self._out = b""
        self._lock = threading.Lock()
        self._dtr = True
        self.resets = 0

    @property
    def dtr(self):
        return self._dtr

    @dtr.setter
    def dtr(self, value):
        self.resets += value and not self._dtr
        self._dtr = value

    @property
    def in_waiting(self):
        return len(self._out)

    def write(self, data: bytes):
        for line in data.decode().split("\n"):
            if line:
                answer = "".join(f"{a}\n" for a in self._firmware(line))
                with self._lock:
                    self._out += answer.encode()

    def read(self, size):
        if not self._out:
            time.sleep(0.02)
        with self._lock:
            data, self._out = self._out[:size], self._out[size:]
        return data

    def close(self):
        pass


class CoreOneFirmware:
    MESH = ["0.10\t0.20\t0.30", "0.00\t0.10\t0.20", "-0.10\t0.00\t0.10"]
    ANSWERS = {
        "M27": ["Not SD printing", "ok"],
        "M105": [
            "ok T:25.10/0.00 B:24.00/0.00 X:26.00/36.00 A:35.00/0.00 "
            "@:0 B@:0 C@:27.50 HBR@:0"
        ],
        "M123": ["E0:7000 RPM PRN1:0 RPM E0@:255 PRN1@:0", "ok"],
        "M119": ["Reporting endstop status", "x_min: open", "ok"],
        "M862.1 Q": ["  M862.1 T0 P0.40 A1 F0", "ok"],
        "M420 V T1":
        MESH + ["ok"],
        **{
            f"M920 {axis} drv_status": ["ok", "0x82000000", "ok"]
            for axis in "XYZE"
        },
    }

    def __init__(self):
        self.received = []
        self.answers = dict(self.ANSWERS)
        self.web_state = "IDLE"
        self.web_serial = "CZPX123"
        self.requests = []

    def __call__(self, line):
        if line.startswith("M118 "):
            return [line[5:], "ok"]
        self.received.append(line)
        return self.answers.get(line, ["ok"])

    def http(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.url.path))
        if request.headers["X-Api-Key"] != "secret":
            return httpx.Response(401)
        if request.url.path == "/api/v1/status":
            return httpx.Response(200,
                                  json={"printer": {
                                      "state": self.web_state
                                  }})
        if request.url.path == "/api/v1/info":
            return httpx.Response(200, json={"serial": self.web_serial})
        return httpx.Response(204)


class ArtmeFirmware:
    """Answers as MK3_main.cpp does, including its missing and doubled oks."""

    def __init__(self):
        self.received = []
        self.rpm = 0.0
        self.target = 0.0
        self.silent = False
        self.tuning_result = [
            " Classic PID ", " Kp: 60.10", " Ki: 1.70", " Kd: 520.00",
            "PID Autotune finished! Put the last Kp, Ki and Kd constants "
            "from above into Configuration.h"
        ]

    def __call__(self, line):
        self.received.append(line)
        if self.silent:
            return []
        if line == "M115":
            return ["FIRMWARE_NAME:Mackerel V1; Marlin mashup", "ok"]
        if line == "M700":
            return [
                f"ok D:61000 /3600000 L:1234.5 Fil:1.74 Avg:1.75 Mn:1.70 "
                f"Mx:1.80 E:{self.rpm:.2f} P:12.00 W:102 "
                f"T0:189.5 /{self.target:.1f}"
            ]
        if line.startswith("M303"):
            return ["PID Autotune start", "ok T:150.00 @:127"
                    ] + self.tuning_result + ["ok"]
        if line.startswith("M104 S"):
            self.target = float(line[6:])
        return ["ok"]


class World:
    """The simulated machines of the current test."""
    core_one: CoreOneFirmware
    artme: ArtmeFirmware
    artme_port: FakePort


class SimulatedCoreOne(CoreOne):

    def _make_usb(self):
        link = SerialLink(
            "sim",
            opener=lambda _: FakePort(lambda line: World.core_one(line)))
        link.resync_timeout = 0.3
        link.usb_serial_number = lambda: "CZPX123"
        return link

    def _make_web(self):
        return PrusaLink("printer.test",
                         "secret",
                         transport=httpx.MockTransport(
                             lambda request: World.core_one.http(request)))


class SimulatedArtme(ArtmeMK3):

    def _make_usb(self):

        def opener(*_):
            World.artme_port = FakePort(lambda line: World.artme(line))
            return World.artme_port

        link = AckLink("sim", 250000, opener=opener)
        link.boot_seconds = 0.05
        link.resync_timeout = 0.3
        return link


@pytest.fixture(scope="session")
def tango_context():
    World.core_one, World.artme = CoreOneFirmware(), ArtmeFirmware()
    twin = {"calibration_seconds": 0.3}
    devices = [(SimulatedCoreOne, "core_one", {}),
               (SimulatedArtme, "artme", {
                   "serial_port": "sim"
               }), (PrinterDigitalTwin, "printer", twin),
               (FilamentExtruderDigitalTwin, "filament_extruder", twin)]
    with MultiDeviceTestContext([{
            "class":
            cls,
            "devices": [{
                "name": f"asyncfab/{family}/default",
                "properties": properties
            }]
    } for cls, family, properties in devices],
                                process=False) as context:
        yield context


class Machine:
    """Calls commands the way the MCP server does: JSON in, readable errors."""

    def __init__(self, proxy):
        self.proxy = proxy
        proxy.set_timeout_millis(20_000)

    def __call__(self, command, *args):
        return json.loads(self.proxy.command_inout(command, *args))

    def error(self, command, *args) -> str:
        with pytest.raises(tango.DevFailed) as failure:
            self(command, *args)
        return failure.value.args[0].desc

    def finish(self) -> dict:
        deadline = time.monotonic() + 10
        while (status := self("get_operation_status"))["state"] == "running":
            assert time.monotonic() < deadline, status
            time.sleep(0.05)
        return status


@pytest.fixture
def machine(tango_context):

    def get(family):
        World.core_one, World.artme = CoreOneFirmware(), ArtmeFirmware()
        proxy = tango_context.get_device(f"asyncfab/{family}/default")
        proxy.command_inout("Connect")
        World.core_one.received.clear()
        World.artme.received.clear()
        return Machine(proxy)

    return get
