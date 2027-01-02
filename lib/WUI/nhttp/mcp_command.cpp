#include "mcp_command.h"
#include "handler.h"

#include <segmented_json_macros.h>
#include <version/version.hpp>

#include <algorithm>
#include <cstring>

using http::Status;
using nhttp::handler::Continue;
using nhttp::handler::SendJson;
using nhttp::handler::StatusPage;
using nhttp::handler::Step;

namespace nhttp::mcp {

namespace {

// Each piece must fit into a single packet (TCP_MSS), therefore the longer definitions are split.
#define READS   R"("annotations":{"readOnlyHint":true,"openWorldHint":false})"
#define ACTS    R"("annotations":{"readOnlyHint":false,"destructiveHint":true,"openWorldHint":false})"
#define NO_ARGS R"("inputSchema":{"type":"object","properties":{}},)"
    constexpr std::string_view tool_definitions[] = {
        R"({"name":"printer_get_state","description":"State of the printer, the running job and its progress, and whether a calibration can start.",)" NO_ARGS READS "}",
        R"(,{"name":"printer_get_temperatures","description":"Current and target temperatures of the nozzle, bed and chamber, and temperatures of the electronics.",)" NO_ARGS READS "}",
        R"(,{"name":"printer_get_sensors","description":"Fans, door, filament sensor, tool position, print speed, voltage and currents.",)" NO_ARGS READS "}",
        R"(,{"name":"printer_get_info","description":"Model, firmware version and nozzle of the printer.",)" NO_ARGS READS "}",
        R"(,{"name":"printer_get_calibration_status","description":"Stored result of each calibration and self-test. Use it to find out how a calibration ended.",)" NO_ARGS READS "}",
        R"(,{"name":"printer_pause_print","description":"Pause the running print.",)" NO_ARGS ACTS "}",
        R"(,{"name":"printer_resume_print","description":"Resume the paused print.",)" NO_ARGS ACTS "}",
        R"(,{"name":"printer_stop_print","description":"Stop the print for good. It can't be resumed. Ask the user first.",)",
        R"("inputSchema":{"type":"object","properties":{"confirmed":{"type":"boolean","description":"true only if the user agreed to stop this print"}},"required":["confirmed"]},)" ACTS "}",
        R"(,{"name":"printer_cool_down","description":"Turn off the nozzle and bed heaters. Does not work during a print.",)" NO_ARGS ACTS "}",
        R"(,{"name":"printer_start_calibration","description":"Start a calibration. The printer moves and may heat up. Someone must be at the printer, with the print sheet on and empty. )",
        R"(homing and fans start right away, the others are guided on the printer's screen. This only starts it, it does not wait for the result.",)",
        R"("inputSchema":{"type":"object","properties":{"calibration":{"type":"string","enum":["homing","input_shaper","phase_stepping","belt_tuning","fans","door_sensor","cold_pull"]},)",
        R"("confirmed":{"type":"boolean","description":"true only if the user agreed to this calibration and is at the printer"}},"required":["calibration","confirmed"]},)" ACTS "}",
    };
#undef READS
#undef ACTS
#undef NO_ARGS

    constexpr size_t tool_piece_count = std::size(tool_definitions);
    static_assert(std::ranges::all_of(tool_definitions, [](std::string_view piece) { return piece.size() < 450; }));

    constexpr int16_t parse_error = -32700;
    constexpr int16_t invalid_request = -32600;
    constexpr int16_t method_not_found = -32601;
    constexpr int16_t invalid_params = -32602;

    void set_error(Reply &reply, int16_t code, const char *text) {
        reply.kind = Reply::Kind::error;
        reply.error_code = code;
        reply.text = text;
    }

    ActionResult call_action(const Request &request) {
        switch (request.tool) {
        case Tool::pause_print:
            return pause_print();
        case Tool::resume_print:
            return resume_print();
        case Tool::stop_print:
            if (!request.confirmed) {
                return { false, "Nothing was done. Ask the user whether to stop the print, then call this again with confirmed set to true." };
            }
            return stop_print();
        case Tool::cool_down:
            return cool_down();
        case Tool::start_calibration:
            if (request.calibration == Calibration::unknown) {
                return { false, "Nothing was done. There is no such calibration." };
            }
            if (!request.confirmed) {
                return { false, "Nothing was done. Ask the user whether they are at the printer and agree to this calibration, then call this again with confirmed set to true." };
            }
            return start_calibration(request.calibration);
        default:
            return { false, "Nothing was done." };
        }
    }

    void call_tool(const Request &request, Reply &reply) {
        switch (request.tool) {
        case Tool::unknown:
            set_error(reply, invalid_params, "Unknown tool");
            return;
        case Tool::get_state:
        case Tool::get_temperatures:
        case Tool::get_sensors:
        case Tool::get_info:
        case Tool::get_calibration_status:
            reply.kind = Reply::Kind::report;
            reply.tool = request.tool;
            return;
        default: {
            const ActionResult result = call_action(request);
            reply.kind = Reply::Kind::action;
            reply.is_error = !result.ok;
            reply.text = result.text;
            return;
        }
        }
    }

} // namespace

json::JsonResult ReplyRenderer::renderState(size_t resume_point, json::JsonOutput &output, Reply &reply) const {
    // Needs to happen before JSON_START, so it is there when resuming in the middle of the loop.
    char line[report_line_len];
    bool has_line = reply.kind == Reply::Kind::report && report_line(reply.tool, reply.index, line, sizeof line);

    // Keep the indentation of the JSON in here!
    // clang-format off
    JSON_START;
    JSON_CUSTOM("{\"jsonrpc\":\"2.0\",\"id\":%s,", reply.id[0] != '\0' ? reply.id.data() : "null");
    if (reply.kind == Reply::Kind::initialize) {
        JSON_FIELD_OBJ("result");
            JSON_FIELD_STR("protocolVersion", Request::protocol_versions[reply.protocol_version]) JSON_COMMA;
            JSON_CONTROL("\"capabilities\":{\"tools\":{}},");
            JSON_FIELD_OBJ("serverInfo");
                JSON_FIELD_STR("name", "prusa-printer") JSON_COMMA;
                JSON_FIELD_STR("version", version::project_version_full);
            JSON_OBJ_END JSON_COMMA;
            JSON_FIELD_STR("instructions", "This is a real 3D printer. Read its state before acting. Ask the user before anything that moves, heats or stops it.");
        JSON_OBJ_END;
    } else if (reply.kind == Reply::Kind::ping) {
        JSON_CONTROL("\"result\":{}");
    } else if (reply.kind == Reply::Kind::tools_list) {
        JSON_CONTROL("\"result\":{\"tools\":[");
        while (reply.index < tool_piece_count) {
            JSON_CUSTOM("%s", tool_definitions[reply.index].data());
            reply.index++;
        }
        JSON_CONTROL("]}");
    } else if (reply.kind == Reply::Kind::report) {
        JSON_CONTROL("\"result\":{\"content\":[{\"type\":\"text\",\"text\":\"");
        while (has_line) {
            JSON_OUT(__COUNTER__, true, output_str_chunk, line, strlen(line));
            reply.index++;
            has_line = report_line(reply.tool, reply.index, line, sizeof line);
        }
        JSON_CONTROL("\"}],\"isError\":false}");
    } else if (reply.kind == Reply::Kind::action) {
        JSON_CONTROL("\"result\":{\"content\":[{\"type\":\"text\",");
        JSON_FIELD_STR("text", reply.text);
        JSON_CONTROL("}],");
        JSON_FIELD_BOOL("isError", reply.is_error);
        JSON_OBJ_END;
    } else {
        JSON_FIELD_OBJ("error");
            JSON_FIELD_INT("code", reply.error_code) JSON_COMMA;
            JSON_FIELD_STR("message", reply.text);
        JSON_OBJ_END;
    }
    JSON_OBJ_END;
    JSON_END;
    // clang-format on
}

void McpCommand::step(std::string_view input, bool terminated_by_client, uint8_t *, size_t, Step &out) {
    const size_t to_read = std::min(input.size(), rest);
    request.feed(input.substr(0, to_read));
    rest -= to_read;

    if (rest > 0) {
        if (terminated_by_client) {
            out = Step { to_read, 0, StatusPage(Status::BadRequest, StatusPage::CloseHandling::ErrorClose, true, std::nullopt, "Truncated request") };
        } else {
            out = Step { to_read, 0, Continue() };
        }
        return;
    }

    process(out);
    out.read = to_read;
    out.written = 0;
}

void McpCommand::process(Step &out) {
    Reply reply { .kind = Reply::Kind::error };
    if (!request.id_unusable) {
        reply.id = request.id;
    }

    if (!request.is_valid()) {
        // Whatever we have seen may be incomplete, including the id.
        reply.id = {};
        set_error(reply, parse_error, "Parse error");
    } else if (request.id_unusable) {
        set_error(reply, invalid_request, "The id must be an integer or a short string");
    } else if (!request.has_id()) {
        // Notifications get no reply. And no action either, the client would not learn about it.
        out.next = StatusPage(Status::Accepted, can_keep_alive ? StatusPage::CloseHandling::KeepAlive : StatusPage::CloseHandling::Close, true);
        return;
    } else {
        switch (request.method) {
        case Method::missing:
            set_error(reply, invalid_request, "Missing method");
            break;
        case Method::unknown:
            set_error(reply, method_not_found, "Method not found");
            break;
        case Method::initialize:
            reply.kind = Reply::Kind::initialize;
            reply.protocol_version = request.protocol_version;
            break;
        case Method::ping:
            reply.kind = Reply::Kind::ping;
            break;
        case Method::tools_list:
            reply.kind = Reply::Kind::tools_list;
            break;
        case Method::tools_call:
            call_tool(request, reply);
            break;
        }
    }

    out.next = SendJson(ReplyRenderer(reply), can_keep_alive);
}

} // namespace nhttp::mcp
