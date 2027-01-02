import pytest

from conftest import World


@pytest.fixture
def printer(machine):
    return machine("core_one")


def test_reads_components(printer):
    assert printer.proxy.instrument_type == "PRINTER"
    assert printer("get_state")["state"] == "idle"
    temperatures = printer("get_temperatures")
    assert temperatures["nozzle"] == {"actual_c": 25.1, "target_c": 0.0}
    assert temperatures["chamber"] == {"actual_c": 27.5}
    components = printer("get_components")
    assert components["fans"]["heatbreak"] == {"rpm": 7000, "pwm": 255}
    assert components["nozzle"]["hardened"] is True
    driver = components["motor_drivers"]["X"]
    assert driver["standstill"] and driver["over_temperature"]


def test_mesh_calibration(printer):
    printer("confirm_ready", "bed_mesh")
    printer("start_calibration", "bed_mesh")
    status = printer.finish()
    assert status["state"] == "succeeded", status
    assert status["result"]["range_mm"] == 0.4
    # The firmware prints the back row first.
    assert status["result"]["front_mean_mm"] < status["result"]["back_mean_mm"]
    motion = [g for g in World.core_one.received if g not in ("M27", )]
    assert motion == [
        "M140 S60", "M109 R170", "G28", "M190 S60", "G29", "M420 V T1",
        "M104 S0", "M140 S0", "M141 S0", "G27"
    ]


def test_failed_mesh_still_turns_heaters_off(printer):
    World.core_one.answers["G28"] = ["Error:Homing failed", "ok"]
    printer("confirm_ready", "bed_mesh")
    printer("start_calibration", "bed_mesh")
    status = printer.finish()
    assert status["state"] == "failed" and "Homing failed" in status["error"]
    assert "G29" not in World.core_one.received
    assert {"M104 S0", "M140 S0"} <= set(World.core_one.received)


@pytest.mark.parametrize("state", ["PRINTING", "PAUSED", "ATTENTION", "BUSY"])
def test_nothing_moves_unless_idle(printer, state):
    World.core_one.web_state = state
    printer("confirm_ready", "home")
    assert state in printer.error("start_calibration", "home")
    assert state in printer.error("cool_down")
    assert World.core_one.received == []


def test_refuses_when_usb_and_network_are_different_printers(printer):
    World.core_one.web_serial = "ANOTHER"
    printer("confirm_ready", "home")
    assert "same printer" in printer.error("start_calibration", "home")
    assert World.core_one.received == []


def test_motion_needs_a_fresh_confirmation(printer):
    assert "Ask the user" in printer.error("start_calibration", "home")
    printer("confirm_ready", "home")
    printer("start_calibration", "home")
    assert printer.finish()["state"] == "succeeded"
    assert "Ask the user" in printer.error("start_calibration", "home")
    assert World.core_one.received.count("G28") == 1


def test_confirmation_covers_one_calibration_and_one_attempt(printer):
    printer("confirm_ready", "home")
    assert "Ask the user" in printer.error("start_calibration", "bed_mesh")
    assert "Ask the user" in printer.error("start_calibration", "home")
    World.core_one.web_state = "PRINTING"
    printer("confirm_ready", "home")
    printer.error("start_calibration", "home")
    World.core_one.web_state = "IDLE"
    assert "Ask the user" in printer.error("start_calibration", "home")
    assert "G28" not in World.core_one.received


def test_wizard_is_confirmed_on_the_printer(printer):
    result = printer("start_calibration", "input_shaper")
    assert result["state"] == "ended"  # cancelling it looks the same to us
    assert "screen" in result["result"]["outcome"]
    assert "M1959" in World.core_one.received


def test_jobs_and_emergency(printer):
    printer("pause_job", 7)
    assert ("PUT", "/api/v1/job/7/pause") in World.core_one.requests
    printer("emergency_stop")
    assert "M112" in World.core_one.received


def test_folder_cannot_escape_the_storage(printer):
    assert ".." in printer.error("list_files", "../secrets")


def test_incomplete_mesh_is_a_failure(printer):
    World.core_one.answers["M420 V T1"] = ["0.10\tNAN\t0.30"] * 3 + ["ok"]
    printer("confirm_ready", "bed_mesh")
    printer("start_calibration", "bed_mesh")
    status = printer.finish()
    assert status["state"] == "failed" and "complete" in status["error"]
    assert "M104 S0" in World.core_one.received
