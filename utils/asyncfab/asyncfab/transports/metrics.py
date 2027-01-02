"""Receive the metrics the printer streams over UDP (see doc/metrics.md)."""

import re
import socket
import time

from asyncfab.errors import InstrumentError

# Useful on a CORE One, and slow enough not to load the printer.
COMPONENT_METRICS = {
    "door_sensor": "Door sensor, raw reading",
    "fsensor": "Extruder filament sensor: st=state, f=reading, "
    "r=reference without filament, ri=reference with filament",
    "side_fsensor": "Side filament sensor, same fields as fsensor",
    "fan": "Print and heatbreak fans: state, pwm and measured speed in %",
    "xbe_fan": "Chamber fans 1 and 2, filtration fan 3: pwm and rpm",
    "chamber_temp": "Chamber temperature, C",
    "chamber_ttemp": "Chamber target temperature, C",
    "temp_noz": "Nozzle temperature, C",
    "temp_hbr": "Heatbreak temperature, C",
    "temp_bed": "Bed temperature, C",
    "temp_brd": "Mainboard temperature, C",
    "temp_mcu": "Processor temperature, C",
    "nozzle_pwm": "Nozzle heater output",
    "bed_pwm": "Bed heater output",
    "volt_bed": "Input voltage, V",
    "volt_nozz": "Nozzle heater voltage, V",
    "curr_nozz": "Nozzle heater current, A",
    "curr_inp": "Input current, A",
    "oc_nozz": "Nozzle overcurrent fault",
    "oc_inp": "Input overcurrent fault",
    "cpu_usage": "Processor load, %",
}

_DATAGRAM = re.compile(r"<\d+>1 - \S+ buddy - - - \S+ (.*)", re.DOTALL)
_POINT = re.compile(r"(\w+)((?:,[^ ,=]+=[^ ,]*)*) (.+) -?\d+")
_FIELD = re.compile(r'(\w+)=("(?:[^"\\]|\\.)*"|[^,]*)')


def _value(text: str):
    if text.startswith('"'):
        return re.sub(r"\\(.)", r"\1", text[1:-1])
    if text == "T":
        return True
    try:
        return int(text[:-1]) if text.endswith("i") else float(text)
    except ValueError:
        return text


def parse_datagram(data: bytes) -> list[tuple[str, dict, dict]]:
    """Return (metric, tags, fields) for every point in the datagram."""
    match = _DATAGRAM.fullmatch(data.decode("utf-8", "replace"))
    points = []
    for line in match[1].split("\n") if match else []:
        point = _POINT.fullmatch(line.strip())
        if point:
            tags = dict(t.split("=", 1) for t in point[2].split(",") if t)
            fields = {k: _value(v) for k, v in _FIELD.findall(point[3])}
            points.append((point[1], tags, fields))
    return points


def summarize(points, wanted: set[str]) -> dict:
    """Latest, lowest and highest value of every field seen."""
    result: dict = {}
    for name, tags, fields in points:
        if name not in wanted:
            continue
        label = ",".join(f"{k}={v}" for k, v in tags.items())
        key = f"{name}[{label}]" if label else name
        for field, value in fields.items():
            entry = result.setdefault(key, {}).setdefault(field, {})
            entry["latest"] = value
            if isinstance(value, (int, float)) and value is not True:
                entry["min"] = min(value, entry.get("min", value))
                entry["max"] = max(value, entry.get("max", value))
    return result


class MetricsReceiver:
    """Collect points sent by one printer. Use as a context manager."""

    def __init__(self, port: int, printer_ip: str):
        self.port = port
        self.printer_ip = printer_ip

    def __enter__(self):
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self._socket.bind(("0.0.0.0", self.port))
        except OSError as e:
            self._socket.close()
            raise InstrumentError(
                f"Could not listen on UDP port {self.port}: {e}") from e
        return self

    def __exit__(self, *_):
        self._socket.close()

    def collect(self, seconds: float) -> list[tuple[str, dict, dict]]:
        points = []
        deadline = time.monotonic() + seconds
        while (left := deadline - time.monotonic()) > 0:
            self._socket.settimeout(left)
            try:
                data, (sender, _) = self._socket.recvfrom(4096)
            except TimeoutError:
                break
            if sender == self.printer_ip:
                points += parse_datagram(data)
        return points
