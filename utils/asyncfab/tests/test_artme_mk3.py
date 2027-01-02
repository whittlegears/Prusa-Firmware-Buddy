import pytest

from conftest import World


@pytest.fixture
def extruder(machine):
    return machine("artme")


def test_reads_telemetry(extruder):
    World.artme.rpm = 7.0
    World.artme.target = 190.0
    state = extruder("get_state")
    assert state["state"] == "extruding"
    assert state["diameter_mm"] == 1.74
    assert state["length_m"] == 1.23
    assert state["run_seconds"] == 61 and state["remaining_seconds"] == 3600
    assert state["winder_percent"] == 40
    diameter = extruder("measure_diameter", 2.0)
    assert diameter["mean_mm"] == 1.74
    assert diameter["within_tolerance_percent"] == 100


def test_running_extruder_is_left_alone(extruder):
    World.artme.rpm = 7.0
    extruder("confirm_ready", "heater_pid")
    assert "running" in extruder.error("start_calibration", "heater_pid")
    assert "running" in extruder.error("cool_down")
    assert set(World.artme.received) == {"M700"}


def test_heater_tuning(extruder):
    assert "Ask the user" in extruder.error("start_calibration", "heater_pid")
    extruder("confirm_ready", "heater_pid")
    extruder("start_calibration", "heater_pid")
    result = extruder.finish()["result"]
    assert (result["kp"], result["ki"], result["kd"]) == (60.1, 1.7, 520.0)
    assert World.artme.received[-2:] == ["M303 E0 S190 C5", "M104 S0"]
    assert extruder("get_state")["state"] == "idle"  # answers stay in step


def test_heater_tuning_failure(extruder):
    World.artme.tuning_result = ["PID Autotune failed! timeout"]
    extruder("confirm_ready", "heater_pid")
    extruder("start_calibration", "heater_pid")
    status = extruder.finish()
    assert status["state"] == "failed" and "timeout" in status["error"]
    assert World.artme.received[-1] == "M104 S0"


def test_emergency_stop_restarts_a_board_that_does_not_listen(extruder):
    World.artme.silent = True
    extruder("emergency_stop")
    assert World.artme_port.resets == 1
    assert World.artme.received == []


def test_other_machines_are_rejected(extruder):
    World.artme.__class__.__call__, original = (
        lambda self, line: ["FIRMWARE_NAME:Marlin 2.1", "ok"]
    ), World.artme.__class__.__call__
    try:
        with pytest.raises(Exception, match="not an ARTME"):
            extruder.proxy.command_inout("Connect")
    finally:
        World.artme.__class__.__call__ = original
