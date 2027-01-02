"""Turn the firmware's serial answers into plain data."""

import math
import re

_TEMPERATURE = re.compile(
    r"([A-Z]*@?):\s*(-?\d+(?:\.\d+)?)(?:/(-?\d+(?:\.\d+)?))?")
_HEATERS = {"T": "nozzle", "B": "bed", "X": "heatbreak", "A": "board"}
_POWERS = {"@": "nozzle", "B@": "bed", "HBR@": "heatbreak"}


def number(text: str) -> float | None:
    value = float(text)
    return value if math.isfinite(value) else None


def temperatures(lines: list[str]) -> dict:
    """M105. Despite its name, C@ carries the chamber temperature."""
    result: dict = {}
    power: dict = {}
    for line in lines:
        if "T:" not in line:
            continue
        for key, actual, target in _TEMPERATURE.findall(line):
            if key in _HEATERS:
                entry = {"actual_c": number(actual)}
                if target and key != "A":
                    entry["target_c"] = number(target)
                result[_HEATERS[key]] = entry
            elif key == "C@":
                result["chamber"] = {"actual_c": number(actual)}
            elif key in _POWERS:
                power[_POWERS[key]] = int(float(actual))
    if power:
        result["heater_output_raw"] = power
    return result


def fans(lines: list[str]) -> dict:
    """M123."""
    text = " ".join(lines)
    result = {}
    for name, key in (("heatbreak", "E0"), ("print", "PRN1")):
        rpm = re.search(rf"\b{key}:(\d+)", text)
        pwm = re.search(rf"\b{key}@:(\d+)", text)
        if rpm and pwm:
            result[name] = {"rpm": int(rpm[1]), "pwm": int(pwm[1])}
    return result


def endstops(lines: list[str]) -> dict:
    """M119."""
    matches = (re.fullmatch(r"(\w+): (\w+)", line) for line in lines)
    return {m[1]: m[2] for m in matches if m}


def position(lines: list[str]) -> dict:
    """M114."""
    for line in lines:
        head = line.split("Count")[0]
        found = re.findall(r"\b([XYZE]):(-?\d+(?:\.\d+)?)", head)
        if len(found) == 4:
            return {axis.lower(): float(value) for axis, value in found}
    return {}


def nozzle(lines: list[str]) -> dict:
    """M862.1 Q."""
    m = re.search(r"P(\d+\.\d+) A(\d) F(\d)", " ".join(lines))
    return {
        "diameter_mm": float(m[1]),
        "hardened": m[2] == "1",
        "high_flow": m[3] == "1"
    } if m else {}


def key_values(lines: list[str]) -> dict:
    """M865."""
    return dict(line.split(":", 1) for line in lines if ":" in line)


def driver_status(lines: list[str]) -> dict:
    """DRV_STATUS of the TMC2130 stepper drivers, read with M920."""
    m = re.search(r"0x([0-9a-f]+)", " ".join(lines))
    if not m:
        return {}
    value = int(m[1], 16)
    bit = lambda n: bool(value >> n & 1)  # noqa: E731
    return {
        "raw": f"0x{value:08x}",
        "over_temperature": bit(25),
        "over_temperature_warning": bit(26),
        "short_to_ground": bit(27) or bit(28),
        # Only meaningful while the motor turns slowly.
        "open_load_hint": bit(29) or bit(30),
        "standstill": bit(31),
        "current_scale": value >> 16 & 0x1F,
    }


def mesh(lines: list[str]) -> list[list[float | None]]:
    """`M420 V T1`. The firmware prints the back row first; we return the
    front row first, so mesh[0][0] is the front left corner."""
    rows = []
    for line in lines:
        cells = line.split("\t")
        if len(cells) < 3:
            continue
        try:
            rows.append(
                [None if c.strip() == "NAN" else float(c) for c in cells])
        except ValueError:
            continue
    if len({len(row) for row in rows}) > 1:
        return []
    return rows[::-1]


def mesh_summary(rows: list[list[float | None]]) -> dict:
    points = [v for row in rows for v in row if v is not None]
    if not points:
        return {"valid": False}

    def mean(values):
        known = [v for v in values if v is not None]
        return round(sum(known) / len(known), 3) if known else None

    third_y, third_x = max(1, len(rows) // 3), max(1, len(rows[0]) // 3)
    return {
        "valid": len(points) == len(rows) * len(rows[0]),
        "min_mm": min(points),
        "max_mm": max(points),
        "range_mm": round(max(points) - min(points), 3),
        "mean_mm": mean(points),
        "front_mean_mm": mean(v for r in rows[:third_y] for v in r),
        "back_mean_mm": mean(v for r in rows[-third_y:] for v in r),
        "left_mean_mm": mean(v for r in rows for v in r[:third_x]),
        "right_mean_mm": mean(v for r in rows for v in r[-third_x:]),
    }
