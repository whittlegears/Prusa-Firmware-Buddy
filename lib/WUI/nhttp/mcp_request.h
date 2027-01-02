/**
 * \file
 * \brief Streaming reader of MCP (Model Context Protocol) requests.
 *
 * MCP clients put arbitrary metadata into their requests, so the size of a
 * request has no useful limit. Instead of storing the body, this looks at it
 * byte by byte and keeps only the few values we care about.
 */
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <string_view>

namespace nhttp::mcp {

enum class Method : uint8_t {
    /// There was no (string) method at all.
    missing,
    unknown,
    initialize,
    ping,
    tools_list,
    tools_call,
};

enum class Tool : uint8_t {
    unknown,
    get_state,
    get_temperatures,
    get_sensors,
    get_info,
    get_calibration_status,
    pause_print,
    resume_print,
    stop_print,
    cool_down,
    start_calibration,
};

enum class Calibration : uint8_t {
    unknown,
    homing,
    input_shaper,
    phase_stepping,
    belt_tuning,
    fans,
    door_sensor,
    cold_pull,
};

class Request {
public:
    /// Longest string or literal we need to understand (an UUID used as the id has 36).
    static constexpr size_t max_text_len = 48;

    void feed(std::string_view data);

    /// The input so far is one complete and well formed JSON object.
    bool is_valid() const { return state == State::done; }

    Method method = Method::missing;
    Tool tool = Tool::unknown;
    Calibration calibration = Calibration::unknown;
    /// Only ever true if the client sent a literal `true`.
    bool confirmed = false;
    /// There was an id, but not one we can send back.
    bool id_unusable = false;
    /// Index into protocol_versions.
    uint8_t protocol_version = 0;

    /// The id, as raw JSON (including quotes). Empty if there was none.
    std::array<char, max_text_len + 3> id {};
    bool has_id() const { return id[0] != '\0'; }

    /// Supported versions. The first one is offered to clients asking for something else.
    static constexpr std::array<const char *, 3> protocol_versions { "2025-06-18", "2025-11-25", "2025-03-26" };

private:
    enum class State : uint8_t {
        value,
        first_value_or_end,
        literal,
        string,
        string_escape,
        string_unicode,
        after_value,
        first_key_or_end,
        key,
        colon,
        done,
        error,
    };

    enum class Field : uint8_t {
        other,
        id,
        method,
        params,
        name,
        protocol_version,
        arguments,
        calibration,
        confirmed,
    };

    static constexpr uint8_t max_depth = 32;

    State state = State::value;
    Field field = Field::other;
    bool string_is_key = false;
    bool text_overflow = false;
    uint8_t text_len = 0;
    uint8_t unicode_left = 0;
    uint8_t depth = 0;
    /// How many of the open containers are on the path root -> params -> arguments.
    uint8_t path_depth = 0;
    /// Bit n is set if the container at depth n + 1 is an object (and not an array).
    uint32_t objects = 0;
    std::array<char, max_text_len> text;

    void feed(char c);
    void start_value(char c);
    void open(bool object);
    void close(bool object);
    void value_done();
    void text_push(char c);
    void key_done();
    void string_done();
    bool literal_done();
    bool on_path() const { return depth == path_depth; }
    std::string_view text_view() const { return { text.data(), text_len }; }
};

} // namespace nhttp::mcp
