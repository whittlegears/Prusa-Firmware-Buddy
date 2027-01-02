#include "mcp_printer.h"

#include <buddy/door_sensor.hpp>
#include <common/feature/chamber/chamber.hpp>
#include <common/feature/xbuddy_extension/xbuddy_extension.hpp>
#include <common/printer_model.hpp>
#include <common/sensor_data.hpp>
#include <config_store/store_instance.hpp>
#include <filament_sensors_handler.hpp>
#include <marlin_client.hpp>
#include <marlin_vars.hpp>
#include <state/printer_state.hpp>
#include <version/version.hpp>

#include <cinttypes>
#include <cstdio>

#include <option/has_coldpull.h>
#include <option/has_door_sensor.h>
#include <option/has_door_sensor_calibration.h>
#include <option/has_input_shaper_calibration.h>
#include <option/has_manual_belt_tuning.h>
#include <option/has_mcp_server.h>
#include <option/has_phase_stepping_calibration.h>
#include <option/has_selftest.h>

static_assert(HAS_MCP_SERVER());
// The list of calibrations offered to the clients is fixed.
static_assert(HAS_COLDPULL() && HAS_DOOR_SENSOR() && HAS_DOOR_SENSOR_CALIBRATION() && HAS_INPUT_SHAPER_CALIBRATION() && HAS_MANUAL_BELT_TUNING() && HAS_PHASE_STEPPING_CALIBRATION() && HAS_SELFTEST());

using marlin_client::GcodeTryResult;
using printer_state::DeviceState;

namespace nhttp::mcp {

namespace {

    /// The printer does nothing at all and no dialog is waiting for an answer.
    bool can_start_calibration() {
        return printer_state::get_state(false) == DeviceState::Idle && !marlin_vars().is_processing && marlin_vars().gqueue == 0;
    }

    const char *to_str(TestResult result) {
        switch (result) {
        case TestResult_Passed:
            return "passed";
        case TestResult_Failed:
            return "FAILED";
        case TestResult_Skipped:
            return "skipped";
        case TestResult_Unknown:
            break;
        }
        return "not done";
    }

    const char *to_str(buddy::DoorSensor::State state) {
        switch (state) {
        case buddy::DoorSensor::State::door_open:
            return "open";
        case buddy::DoorSensor::State::door_closed:
            return "closed";
        case buddy::DoorSensor::State::sensor_detached:
            break;
        }
        return "sensor not connected";
    }

    const char *filament_state() {
        const IFSensor *sensor = FSensors_instance().sensor(LogicalFilamentSensor::extruder);
        switch (sensor ? sensor->get_state() : FilamentSensorState::Disabled) {
        case FilamentSensorState::HasFilament:
            return "filament present";
        case FilamentSensorState::NoFilament:
            return "no filament";
        case FilamentSensorState::NotCalibrated:
            return "not calibrated";
        case FilamentSensorState::NotConnected:
            return "not connected";
        case FilamentSensorState::NotInitialized:
            return "not initialized";
        case FilamentSensorState::Disabled:
            break;
        }
        return "disabled";
    }

    // Each of these prints a line and returns true, or returns false if there's no such line.
    // Lines that make no sense at the moment leave the buffer empty.

    bool state_line(size_t index, char *out, size_t size) {
        auto &vars = marlin_vars();
        switch (index) {
        case 0:
            snprintf(out, size, "state: %s\n", printer_state::to_str(printer_state::get_state(false)));
            return true;
        case 1:
            if (const auto state = printer_state::get_state_with_dialog(false); state.has_code()) {
                snprintf(out, size, "error or question code: %05" PRIu32 " (details are on the printer's screen)\n", state.code_num());
            }
            return true;
        case 2:
            if (printer_state::has_job()) {
                char name[report_line_len - 16];
                vars.media_LFN.copy_to(name, sizeof name);
                snprintf(out, size, "file: %s\n", name);
            }
            return true;
        case 3:
            if (printer_state::has_job()) {
                snprintf(out, size, "job id: %u, progress: %u %%, printing for: %" PRIu32 " s\n", vars.job_id.get(), vars.sd_percent_done.get(), vars.print_duration.get());
            }
            return true;
        case 4:
            if (const uint32_t remaining = vars.time_to_end; printer_state::has_job() && remaining != marlin_server::TIME_TO_END_INVALID) {
                snprintf(out, size, "time remaining: %" PRIu32 " s\n", remaining);
            }
            return true;
        case 5:
            snprintf(out, size, "can start a calibration now: %s\n", can_start_calibration() ? "yes" : "no");
            return true;
        }
        return false;
    }

    bool temperatures_line(size_t index, char *out, size_t size) {
        auto &vars = marlin_vars();
        auto &hotend = vars.active_hotend();
        switch (index) {
        case 0:
            snprintf(out, size, "nozzle: %.1f C, target %.1f C\n", static_cast<double>(hotend.temp_nozzle), static_cast<double>(hotend.target_nozzle));
            return true;
        case 1:
            snprintf(out, size, "bed: %.1f C, target %.1f C\n", static_cast<double>(vars.temp_bed), static_cast<double>(vars.target_bed));
            return true;
        case 2:
            snprintf(out, size, "heatbreak: %.1f C\n", static_cast<double>(hotend.temp_heatbreak));
            return true;
        case 3:
            if (const auto temp = buddy::chamber().current_temperature(); temp.has_value()) {
                snprintf(out, size, "chamber: %.1f C\n", static_cast<double>(*temp));
            }
            return true;
        case 4:
            if (const auto temp = buddy::chamber().target_temperature(); temp.has_value()) {
                snprintf(out, size, "chamber target: %.1f C\n", static_cast<double>(*temp));
            }
            return true;
        case 5:
            snprintf(out, size, "main board: %.1f C, processor: %.1f C\n", static_cast<double>(sensor_data().boardTemp.load()), static_cast<double>(sensor_data().MCUTemp.load()));
            return true;
        }
        return false;
    }

    bool sensors_line(size_t index, char *out, size_t size) {
        auto &vars = marlin_vars();
        auto &hotend = vars.active_hotend();
        switch (index) {
        case 0:
            snprintf(out, size, "print fan: %u rpm (power %u of 255)\n", hotend.print_fan_rpm.get(), vars.print_fan_speed.get());
            return true;
        case 1:
            snprintf(out, size, "heatbreak fan: %u rpm\n", hotend.heatbreak_fan_rpm.get());
            return true;
        case 2: {
            const auto fans = buddy::xbuddy_extension().get_fan12_state();
            snprintf(out, size, "chamber fans: %u rpm, %u rpm\n", fans.fan1rpm, fans.fan2rpm);
            return true;
        }
        case 3:
            snprintf(out, size, "door: %s\n", to_str(buddy::door_sensor().state()));
            return true;
        case 4:
            snprintf(out, size, "filament sensor: %s\n", filament_state());
            return true;
        case 5:
            snprintf(out, size, "position: X %.2f, Y %.2f, Z %.2f mm\n", static_cast<double>(vars.logical_pos[0]), static_cast<double>(vars.logical_pos[1]), static_cast<double>(vars.logical_pos[2]));
            return true;
        case 6:
            snprintf(out, size, "print speed: %u %%, flow: %u %%\n", vars.print_speed.get(), hotend.flow_factor.get());
            return true;
        case 7:
            snprintf(out, size, "input: %.1f V, %.2f A; nozzle heater: %.1f V, %.2f A\n", static_cast<double>(sensor_data().inputVoltage.load()), static_cast<double>(sensor_data().inputCurrent.load()), static_cast<double>(sensor_data().heaterVoltage.load()), static_cast<double>(sensor_data().heaterCurrent.load()));
            return true;
        case 8:
            snprintf(out, size, "USB drive: %s\n", vars.media_inserted ? "inserted" : "none");
            return true;
        }
        return false;
    }

    bool info_line(size_t index, char *out, size_t size) {
        switch (index) {
        case 0:
            snprintf(out, size, "model: Prusa %s\n", PrinterModelInfo::current().id_str);
            return true;
        case 1:
            snprintf(out, size, "firmware: %s\n", version::project_version_full);
            return true;
        case 2:
            snprintf(out, size, "nozzle: %.2f mm%s%s\n", static_cast<double>(config_store().get_nozzle_diameter(0)), config_store().nozzle_is_hardened.get()[0] ? ", hardened" : "", config_store().nozzle_is_high_flow.get()[0] ? ", high flow" : "");
            return true;
        }
        return false;
    }

    bool calibration_line(size_t index, char *out, size_t size) {
        const auto line = [&](const char *name, TestResult result) {
            snprintf(out, size, "%s: %s\n", name, to_str(result));
            return true;
        };
        const auto result = config_store().selftest_result.get();
        const auto &tool = result.tools[0];
        switch (index) {
        case 0:
            return line("X axis", result.xaxis);
        case 1:
            return line("Y axis", result.yaxis);
        case 2:
            return line("Z axis", result.zaxis);
        case 3:
            return line("Z alignment", result.zalign);
        case 4:
            return line("bed heater", result.bed);
        case 5:
            return line("nozzle heater", tool.nozzle);
        case 6:
            return line("print fan", tool.printFan);
        case 7:
            return line("heatbreak fan", tool.heatBreakFan);
        case 8:
            return line("load cell", tool.loadcell);
        case 9:
            return line("filament sensor", tool.fsensor);
        case 10:
            return line("input shaper", config_store().selftest_result_input_shaper_calibration.get());
        case 11:
            return line("phase stepping", config_store().selftest_result_phase_stepping.get());
        case 12:
            return line("door sensor", config_store().selftest_result_door_sensor.get());
        case 13:
            snprintf(out, size, "homing, belt tuning and cold pull store no result; ask the user what the screen showed\n");
            return true;
        }
        return false;
    }

    const char *gcode_for(Calibration calibration) {
        switch (calibration) {
        case Calibration::homing:
            return "G28";
        case Calibration::input_shaper:
            return "M1959";
        case Calibration::phase_stepping:
            return "M1977";
        case Calibration::belt_tuning:
            return "M961";
        case Calibration::fans:
            return "M1978";
        case Calibration::door_sensor:
            return "M1980";
        case Calibration::cold_pull:
            return "M1702";
        case Calibration::unknown:
            break;
        }
        return nullptr;
    }

} // namespace

bool report_line(Tool tool, size_t index, char *buffer, size_t buffer_len) {
    buffer[0] = '\0';
    switch (tool) {
    case Tool::get_state:
        return state_line(index, buffer, buffer_len);
    case Tool::get_temperatures:
        return temperatures_line(index, buffer, buffer_len);
    case Tool::get_sensors:
        return sensors_line(index, buffer, buffer_len);
    case Tool::get_info:
        return info_line(index, buffer, buffer_len);
    case Tool::get_calibration_status:
        return calibration_line(index, buffer, buffer_len);
    default:
        return false;
    }
}

ActionResult pause_print() {
    if (printer_state::get_state(false) != DeviceState::Printing) {
        return { false, "Nothing was done. The printer is not printing." };
    }
    marlin_client::print_pause();
    return { true, "Pausing. Read the state to see when it is paused." };
}

ActionResult resume_print() {
    if (printer_state::get_state(false) != DeviceState::Paused) {
        return { false, "Nothing was done. The print is not paused." };
    }
    marlin_client::print_resume();
    return { true, "Resuming. Read the state to see when it prints again." };
}

ActionResult stop_print() {
    // Attention also covers dialogs that have nothing to do with a print.
    if (!printer_state::has_job()) {
        return { false, "Nothing was done. There is no print to stop." };
    }
    marlin_client::print_abort();
    return { true, "Stopping the print. Read the state to see when it has stopped." };
}

ActionResult cool_down() {
    switch (printer_state::get_state(false)) {
    case DeviceState::Idle:
    case DeviceState::Ready:
    case DeviceState::Finished:
    case DeviceState::Stopped:
        break;
    default:
        return { false, "Nothing was done. The printer is busy. Stop the print first, or finish what the printer's screen asks for." };
    }
    if (marlin_vars().is_processing) {
        return { false, "Nothing was done. The printer is busy." };
    }
    const bool nozzle = marlin_client::gcode_try("M104 S0") == GcodeTryResult::Submitted;
    const bool bed = marlin_client::gcode_try("M140 S0") == GcodeTryResult::Submitted;
    if (!nozzle || !bed) {
        return { false, "The printer did not accept all of it. Read the temperatures, the heaters may still be on." };
    }
    return { true, "Turning the heaters off. Parts stay hot for a while. Read the temperatures to check that the targets are 0." };
}

ActionResult start_calibration(Calibration calibration) {
    const char *gcode = gcode_for(calibration);
    if (gcode == nullptr) {
        return { false, "Nothing was done. There is no such calibration." };
    }
    if (!can_start_calibration()) {
        return { false, "Nothing was done. The printer is not idle, or its screen is waiting for an answer." };
    }
    if (marlin_client::gcode_try(gcode) != GcodeTryResult::Submitted) {
        return { false, "Nothing was done. The printer is busy, try again later." };
    }
    return { true, "Started, not finished. The user has to follow the printer's screen. Once the state is IDLE again, read the calibration status." };
}

} // namespace nhttp::mcp
