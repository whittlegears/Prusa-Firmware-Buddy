/**
 * \file
 * \brief Handler for MCP (Model Context Protocol) requests.
 *
 * Implements the "streamable HTTP" transport in its simplest form: every
 * request is a POST and is answered by a single JSON document. There are no
 * sessions and no server initiated messages.
 */
#pragma once

#include "mcp_printer.h"
#include "mcp_request.h"
#include "status_page.h"

#include <segmented_json.h>

namespace nhttp::mcp {

struct Reply {
    enum class Kind : uint8_t {
        initialize,
        ping,
        tools_list,
        /// Result of a reading tool, generated while sending.
        report,
        /// Result of an action, or its refusal.
        action,
        error,
    };

    Kind kind;
    Tool tool = Tool::unknown;
    uint8_t protocol_version = 0;
    /// Position in tools_list or report.
    uint8_t index = 0;
    int16_t error_code = 0;
    bool is_error = false;
    const char *text = nullptr;
    decltype(Request::id) id {};
};

class ReplyRenderer final : public json::JsonRenderer<Reply> {
public:
    ReplyRenderer(Reply reply)
        : JsonRenderer(reply) {}
    virtual json::JsonResult renderState(size_t resume_point, json::JsonOutput &output, Reply &reply) const override;
};

class McpCommand {
private:
    Request request;
    size_t rest;
    bool can_keep_alive;

    void process(handler::Step &out);

public:
    McpCommand(size_t content_length, bool can_keep_alive)
        : rest(content_length)
        , can_keep_alive(can_keep_alive) {}
    bool want_read() const { return true; }
    bool want_write() const { return false; }
    void step(std::string_view input, bool terminated_by_client, uint8_t *output, size_t output_size, handler::Step &out);
};

} // namespace nhttp::mcp
