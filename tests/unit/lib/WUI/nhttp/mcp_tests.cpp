#include <nhttp/handler.h>
#include <nhttp/mcp_command.h>
#include "json_parser.h"

#include <catch2/catch.hpp>

#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

using namespace nhttp::mcp;
using nhttp::handler::ConnectionState;
using nhttp::handler::Continue;
using nhttp::handler::SendJson;
using nhttp::handler::StatusPage;
using nhttp::handler::Step;
using std::get_if;
using std::string;
using std::string_view;
using std::vector;

namespace {

// Actions that reached the printer.
vector<string> history;
constexpr size_t report_lines = 30;

} // namespace

// The real ones talk to marlin.
namespace nhttp::mcp {

bool report_line(Tool, size_t index, char *buffer, size_t buffer_len) {
    buffer[0] = '\0';
    if (index == 1) {
        return true; // Left out
    }
    snprintf(buffer, buffer_len, "line %zu \"quoted\" back\\slash, and something to make it a bit longer\n", index);
    return index < report_lines;
}

ActionResult pause_print() {
    history.push_back("pause");
    return { true, "Pausing" };
}

ActionResult resume_print() {
    history.push_back("resume");
    return { false, "Not paused" };
}

ActionResult stop_print() {
    history.push_back("stop");
    return { true, "Stopping" };
}

ActionResult cool_down() {
    history.push_back("cool");
    return { true, "Cooling" };
}

ActionResult start_calibration(Calibration calibration) {
    history.push_back("calibrate " + std::to_string(static_cast<int>(calibration)));
    return { true, "Started" };
}

} // namespace nhttp::mcp

namespace {

constexpr const char *accepted = "202";

// Runs the request, returns the body of the response (or accepted).
string run(string_view data, size_t input_chunk = 10000, size_t output_size = 1024) {
    history.clear();
    McpCommand command(data.size(), false);
    Step step = { 0, 0, Continue() };
    while (!data.empty()) {
        REQUIRE(get_if<Continue>(&step.next) != nullptr);
        REQUIRE(command.want_read());
        command.step(data.substr(0, input_chunk), false, nullptr, 0, step);
        REQUIRE(step.read == std::min(data.size(), input_chunk));
        REQUIRE(step.written == 0);
        data.remove_prefix(step.read);
    }

    auto *state = get_if<ConnectionState>(&step.next);
    REQUIRE(state != nullptr);
    if (get_if<StatusPage>(state) != nullptr) {
        std::vector<uint8_t> buffer(1024);
        Step page_step = { 0, 0, Continue() };
        get_if<StatusPage>(state)->step("", false, buffer.data(), buffer.size(), page_step);
        REQUIRE(string(buffer.begin(), buffer.end()).starts_with("HTTP/1.1 202 "));
        return accepted;
    }

    auto *send = get_if<SendJson<ReplyRenderer>>(state);
    REQUIRE(send != nullptr);
    SendJson<ReplyRenderer> sender = std::move(*send);
    string result;
    while (sender.want_write()) {
        std::vector<uint8_t> buffer(output_size);
        Step out = { 0, 0, Continue() };
        sender.step("", false, buffer.data(), buffer.size(), out);
        // Aborted or stuck
        REQUIRE(out.written > 0);
        result.append(reinterpret_cast<char *>(buffer.data()), out.written);
    }
    REQUIRE(result.starts_with("HTTP/1.1 200 OK"));
    REQUIRE(result.find("Content-Type: application/json\r\n") != string::npos);
    string body = result.substr(result.find("\r\n\r\n") + 4);

    // Is it JSON?
    string copy = body;
    jsmn_parser parser;
    vector<jsmntok_t> tokens(1000);
    jsmn_init(&parser);
    INFO(body);
    REQUIRE(jsmn_parse(&parser, copy.data(), copy.size(), tokens.data(), tokens.size()) > 0);
    REQUIRE(tokens[0].end == static_cast<int>(copy.size()));
    return body;
}

bool contains(const string &haystack, const string &needle) {
    INFO(haystack);
    CHECK(haystack.find(needle) != string::npos);
    return haystack.find(needle) != string::npos;
}

string call(const string &tool, const string &arguments = "{}") {
    return run(R"({"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":")" + tool + R"(","arguments":)" + arguments + "}}");
}

constexpr const char *initialize = R"({"jsonrpc":"2.0","id":0,"method":"initialize","params":{"protocolVersion":"2025-11-25",
    "capabilities":{"roots":{"listChanged":true},"elicitation":{}},"clientInfo":{"name":"printer_stop_print","version":"1.0","arguments":{"confirmed":true}}}})";

} // namespace

TEST_CASE("MCP initialize") {
    const string reply = run(initialize);
    contains(reply, R"({"jsonrpc":"2.0","id":0,"result":{"protocolVersion":"2025-11-25")");
    contains(reply, R"("capabilities":{"tools":{}})");
    REQUIRE(run(initialize, 1) == reply);
}

TEST_CASE("MCP initialize with unknown version") {
    contains(run(R"({"id":"a","method":"initialize","params":{"protocolVersion":"1999-01-01"}})"), R"("protocolVersion":"2025-06-18")");
}

TEST_CASE("MCP ids") {
    contains(run(R"({"id":"6f9619ff-8b86-d011-b42d-00cf4fc964ff","method":"ping"})"), R"("id":"6f9619ff-8b86-d011-b42d-00cf4fc964ff","result":{})");
    contains(run(R"({"id":"q\"\u00e1\\","method":"ping"})"), R"("id":"q\"\u00e1\\","result":{})");
    contains(run(R"({"method":"ping","id":-12})"), R"("id":-12,"result":{})");
    // Nested one is not ours
    contains(run(R"({"params":{"id":5,"_meta":{"id":6}},"method":"ping","id":7})"), R"("id":7,)");

    for (const char *id : { "1.5", "null", "true", "{}", "[1]", "01", R"("aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")" }) {
        contains(run(string(R"({"method":"tools/call","params":{"name":"printer_pause_print"},"id":)") + id + "}"), R"("id":null,"error":{"code":-32600)");
        REQUIRE(history.empty());
    }
}

TEST_CASE("MCP notifications") {
    REQUIRE(run(R"({"jsonrpc":"2.0","method":"notifications/initialized"})") == accepted);
    REQUIRE(run(R"({"method":"tools/call","params":{"name":"printer_pause_print"}})") == accepted);
    REQUIRE(history.empty());
}

TEST_CASE("MCP protocol errors") {
    contains(run(R"({"id":1,"method":"resources/list"})"), R"("id":1,"error":{"code":-32601)");
    contains(run(R"({"id":1})"), R"("error":{"code":-32600)");
    contains(run(R"({"id":1,"method":"tools/call","params":{"name":"printer_explode"}})"), R"("error":{"code":-32602)");
}

TEST_CASE("MCP malformed requests do nothing") {
    const string prefix = R"("id":1,"method":"tools/call","params":{"name":"printer_pause_print"})";
    for (const string &body : vector<string> {
             "{" + prefix, "{" + prefix + "}}", "{" + prefix + ",}", "{" + prefix + "]", "[{" + prefix + "}]", "{" + prefix + "} x",
             "{" + prefix + R"(,"a":tru})", "{" + prefix + R"(,"a":"\x"})", "{" + prefix + R"(,"a":"\u12g4"})", "{" + prefix + ",\"a\":\"\n\"}",
             "{" + prefix + R"(,"a" 1})", "{" + prefix + R"(,1:1})", "{" + prefix + R"(,"a":[1,]})", "{" + prefix + R"(,"a":)" + string(40, '[') + string(40, ']') + "}",
             "\"x\"", "1", "x", " " }) {
        contains(run(body), R"("id":null,"error":{"code":-32700)");
        REQUIRE(history.empty());
    }
}

TEST_CASE("MCP list of tools") {
    const string request = R"({"id":1,"method":"tools/list","params":{"cursor":null}})";
    const string reply = run(request);
    for (const char *name : { "printer_get_state", "printer_get_temperatures", "printer_get_sensors", "printer_get_info", "printer_get_calibration_status", "printer_pause_print", "printer_resume_print", "printer_stop_print", "printer_cool_down", "printer_start_calibration" }) {
        contains(reply, string(R"({"name":")") + name + R"(","description":")");
    }
    // The split into packets must not change anything
    REQUIRE(run(request, 1, 536) == reply);
}

TEST_CASE("MCP report") {
    const string reply = call("printer_get_state");
    contains(reply, R"({"content":[{"type":"text","text":"line 0 \"quoted\" back\\slash, and something to make it a bit longer\nline 2 )");
    contains(reply, "line 29 ");
    contains(reply, R"("}],"isError":false}})");
    for (size_t size = 300; size < 400; size++) {
        REQUIRE(run(R"({"id":1,"method":"tools/call","params":{"name":"printer_get_state"}})", 7, size) == reply);
    }
    REQUIRE(history.empty());
}

TEST_CASE("MCP simple actions") {
    contains(call("printer_pause_print"), R"("text":"Pausing"}],"isError":false)");
    REQUIRE(history == vector<string> { "pause" });
    contains(call("printer_resume_print"), R"("text":"Not paused"}],"isError":true)");
    REQUIRE(history == vector<string> { "resume" });
    call("printer_cool_down");
    REQUIRE(history == vector<string> { "cool" });
}

TEST_CASE("MCP confirmation") {
    for (const char *arguments : { "{}", R"({"confirmed":false})", R"({"confirmed":"true"})", R"({"confirmed":1})", R"({"confirmed":true,"confirmed":false})", R"({"x":{"confirmed":true}})", R"([{"confirmed":true}])", "null" }) {
        contains(call("printer_stop_print", arguments), R"("isError":true)");
        REQUIRE(history.empty());
    }
    // In places where it doesn't belong
    contains(run(R"({"id":1,"confirmed":true,"method":"tools/call","params":{"confirmed":true,"_meta":{"arguments":{"confirmed":true}},"name":"printer_stop_print"}})"), R"("isError":true)");
    REQUIRE(history.empty());

    contains(call("printer_stop_print", R"({"other":[{}],"confirmed":true})"), R"("isError":false)");
    REQUIRE(history == vector<string> { "stop" });
}

TEST_CASE("MCP calibrations") {
    for (const char *arguments : { R"({"calibration":"homing"})", R"({"confirmed":true})", R"({"calibration":"G28","confirmed":true})", R"({"calibration":["homing"],"confirmed":true})" }) {
        contains(call("printer_start_calibration", arguments), R"("isError":true)");
        REQUIRE(history.empty());
    }
    const std::pair<const char *, Calibration> all[] = {
        { "homing", Calibration::homing },
        { "input_shaper", Calibration::input_shaper },
        { "phase_stepping", Calibration::phase_stepping },
        { "belt_tuning", Calibration::belt_tuning },
        { "fans", Calibration::fans },
        { "door_sensor", Calibration::door_sensor },
        { "cold_pull", Calibration::cold_pull },
    };
    for (const auto &[name, calibration] : all) {
        contains(call("printer_start_calibration", string(R"({"confirmed":true,"calibration":")") + name + "\"}"), R"("isError":false)");
        REQUIRE(history == vector<string> { "calibrate " + std::to_string(static_cast<int>(calibration)) });
    }
}

TEST_CASE("MCP truncated body") {
    McpCommand command(1000, true);
    Step step = { 0, 0, Continue() };
    command.step("{", true, nullptr, 0, step);
    auto *state = get_if<ConnectionState>(&step.next);
    REQUIRE(state != nullptr);
    REQUIRE(get_if<StatusPage>(state) != nullptr);
}
