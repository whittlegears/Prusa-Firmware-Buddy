#include "mcp_request.h"

#include <cstring>

using std::string_view;

namespace nhttp::mcp {

namespace {

    template <class T>
    struct Name {
        string_view name;
        T value;
    };

    template <class T, size_t n>
    T lookup(const Name<T> (&names)[n], string_view name, T fallback) {
        for (const auto &item : names) {
            if (item.name == name) {
                return item.value;
            }
        }
        return fallback;
    }

    constexpr Name<Method> methods[] = {
        { "initialize", Method::initialize },
        { "ping", Method::ping },
        { "tools/list", Method::tools_list },
        { "tools/call", Method::tools_call },
    };

    constexpr Name<Tool> tools[] = {
        { "printer_get_state", Tool::get_state },
        { "printer_get_temperatures", Tool::get_temperatures },
        { "printer_get_sensors", Tool::get_sensors },
        { "printer_get_info", Tool::get_info },
        { "printer_get_calibration_status", Tool::get_calibration_status },
        { "printer_pause_print", Tool::pause_print },
        { "printer_resume_print", Tool::resume_print },
        { "printer_stop_print", Tool::stop_print },
        { "printer_cool_down", Tool::cool_down },
        { "printer_start_calibration", Tool::start_calibration },
    };

    constexpr Name<Calibration> calibrations[] = {
        { "homing", Calibration::homing },
        { "input_shaper", Calibration::input_shaper },
        { "phase_stepping", Calibration::phase_stepping },
        { "belt_tuning", Calibration::belt_tuning },
        { "fans", Calibration::fans },
        { "door_sensor", Calibration::door_sensor },
        { "cold_pull", Calibration::cold_pull },
    };

    bool is_space(char c) {
        return c == ' ' || c == '\t' || c == '\r' || c == '\n';
    }

    bool is_digit(char c) {
        return c >= '0' && c <= '9';
    }

    bool is_hex(char c) {
        return is_digit(c) || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');
    }

    bool is_literal_char(char c) {
        return is_digit(c) || (c >= 'a' && c <= 'z') || c == 'E' || c == '+' || c == '-' || c == '.';
    }

    bool is_integer(string_view text) {
        if (!text.empty() && text.front() == '-') {
            text.remove_prefix(1);
        }
        if (text.empty() || (text.size() > 1 && text.front() == '0')) {
            return false;
        }
        for (char c : text) {
            if (!is_digit(c)) {
                return false;
            }
        }
        return true;
    }

} // namespace

void Request::feed(string_view data) {
    for (char c : data) {
        feed(c);
    }
}

void Request::feed(char c) {
    switch (state) {
    case State::error:
        return;
    case State::string:
        if (c == '"') {
            if (string_is_key) {
                key_done();
            } else {
                string_done();
            }
        } else if (static_cast<uint8_t>(c) < 0x20) {
            state = State::error;
        } else {
            text_push(c);
            if (c == '\\') {
                state = State::string_escape;
            }
        }
        return;
    case State::string_escape:
        if (c == 'u') {
            unicode_left = 4;
            state = State::string_unicode;
        } else if (c != '\0' && strchr("\"\\/bfnrt", c) != nullptr) {
            state = State::string;
        } else {
            state = State::error;
            return;
        }
        text_push(c);
        return;
    case State::string_unicode:
        if (!is_hex(c)) {
            state = State::error;
            return;
        }
        text_push(c);
        if (--unicode_left == 0) {
            state = State::string;
        }
        return;
    case State::literal:
        if (is_literal_char(c)) {
            text_push(c);
            return;
        }
        if (!literal_done()) {
            state = State::error;
            return;
        }
        // This character is already behind the literal and still needs handling.
        break;
    default:
        break;
    }

    if (is_space(c)) {
        return;
    }

    switch (state) {
    case State::first_value_or_end:
        if (c == ']') {
            close(false);
            return;
        }
        [[fallthrough]];
    case State::value:
        start_value(c);
        return;
    case State::first_key_or_end:
        if (c == '}') {
            close(true);
            return;
        }
        [[fallthrough]];
    case State::key:
        if (c == '"') {
            string_is_key = true;
            text_len = 0;
            text_overflow = false;
            state = State::string;
        } else {
            state = State::error;
        }
        return;
    case State::colon:
        state = c == ':' ? State::value : State::error;
        return;
    case State::after_value:
        if (c == ',') {
            const bool in_object = objects & (1ul << (depth - 1));
            state = in_object ? State::key : State::value;
        } else if (c == '}' || c == ']') {
            close(c == '}');
        } else {
            state = State::error;
        }
        return;
    default:
        // Including garbage after the end.
        state = State::error;
        return;
    }
}

void Request::start_value(char c) {
    if (c == '{' || c == '[') {
        open(c == '{');
    } else if (depth == 0) {
        // The request itself must be an object.
        state = State::error;
    } else if (c == '"') {
        string_is_key = false;
        text_len = 0;
        text_overflow = false;
        state = State::string;
    } else if (is_literal_char(c)) {
        text_len = 0;
        text_overflow = false;
        text_push(c);
        state = State::literal;
    } else {
        state = State::error;
    }
}

void Request::open(bool object) {
    if (depth == max_depth || (depth == 0 && !object)) {
        // Note: an array at the top would be a batch, which the current MCP versions do not have.
        state = State::error;
        return;
    }
    const bool enters_path = object && on_path() && (depth == 0 || (depth == 1 && field == Field::params) || (depth == 2 && field == Field::arguments));
    if (!enters_path && depth == 1 && on_path() && field == Field::id) {
        id_unusable = true;
    }
    const uint32_t bit = 1ul << depth;
    objects = object ? (objects | bit) : (objects & ~bit);
    depth++;
    if (enters_path) {
        path_depth = depth;
    }
    field = Field::other;
    state = object ? State::first_key_or_end : State::first_value_or_end;
}

void Request::close(bool object) {
    const bool is_object = objects & (1ul << (depth - 1));
    if (is_object != object) {
        state = State::error;
        return;
    }
    if (on_path()) {
        path_depth--;
    }
    depth--;
    value_done();
}

void Request::value_done() {
    field = Field::other;
    state = depth == 0 ? State::done : State::after_value;
}

void Request::text_push(char c) {
    if (text_len < text.size()) {
        text[text_len++] = c;
    } else {
        text_overflow = true;
    }
}

void Request::key_done() {
    static constexpr Name<Field> root_fields[] = {
        { "id", Field::id },
        { "method", Field::method },
        { "params", Field::params },
    };
    static constexpr Name<Field> params_fields[] = {
        { "name", Field::name },
        { "protocolVersion", Field::protocol_version },
        { "arguments", Field::arguments },
    };
    static constexpr Name<Field> arguments_fields[] = {
        { "calibration", Field::calibration },
        { "confirmed", Field::confirmed },
    };

    field = Field::other;
    state = State::colon;
    if (!on_path() || text_overflow) {
        return;
    }
    switch (depth) {
    case 1:
        field = lookup(root_fields, text_view(), Field::other);
        break;
    case 2:
        field = lookup(params_fields, text_view(), Field::other);
        break;
    case 3:
        field = lookup(arguments_fields, text_view(), Field::other);
        break;
    }
}

void Request::string_done() {
    // Too long means it can't be anything we know.
    const string_view value = text_overflow ? string_view {} : text_view();
    switch (field) {
    case Field::id:
        if (text_overflow) {
            id_unusable = true;
        } else {
            id[0] = '"';
            memcpy(id.data() + 1, value.data(), value.size());
            id[value.size() + 1] = '"';
            id[value.size() + 2] = '\0';
        }
        break;
    case Field::method:
        method = lookup(methods, value, Method::unknown);
        break;
    case Field::name:
        tool = lookup(tools, value, Tool::unknown);
        break;
    case Field::protocol_version:
        for (size_t i = 0; i < protocol_versions.size(); i++) {
            if (value == protocol_versions[i]) {
                protocol_version = i;
            }
        }
        break;
    case Field::calibration:
        calibration = lookup(calibrations, value, Calibration::unknown);
        break;
    case Field::confirmed:
        confirmed = false;
        break;
    default:
        break;
    }
    value_done();
}

bool Request::literal_done() {
    const string_view value = text_view();
    const bool is_number = is_digit(value.front()) || value.front() == '-';
    if (!is_number && value != "true" && value != "false" && value != "null") {
        return false;
    }
    if (field == Field::id) {
        if (is_integer(value) && !text_overflow) {
            memcpy(id.data(), value.data(), value.size());
            id[value.size()] = '\0';
        } else {
            id_unusable = true;
        }
    } else if (field == Field::confirmed) {
        confirmed = value == "true";
    }
    value_done();
    return true;
}

} // namespace nhttp::mcp
