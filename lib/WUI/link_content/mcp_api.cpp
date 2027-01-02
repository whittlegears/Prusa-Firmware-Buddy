#include "mcp_api.h"
#include "../nhttp/mcp_command.h"

namespace nhttp::link_content {

using http::Method;
using http::Status;
using namespace handler;

namespace {
    // We don't store the body, this is only against being kept busy for no reason.
    constexpr size_t max_body = 64 * 1024;
} // namespace

Selector::Accepted McpApi::accept(const RequestParser &parser, Step &out) const {
    if (parser.uri() != "/mcp") {
        return Accepted::NextSelector;
    }

    if (!parser.check_auth(out)) {
        return Accepted::Accepted;
    }

    if (parser.method != Method::Post) {
        // Includes GET, which would ask for a stream of server initiated messages.
        out.next = StatusPage(Status::MethodNotAllowed, parser);
    } else if (!parser.content_length.has_value()) {
        out.next = StatusPage(Status::LengthRequired, StatusPage::CloseHandling::ErrorClose, parser.accepts_json);
    } else if (*parser.content_length == 0) {
        out.next = StatusPage(Status::BadRequest, parser, "Empty request");
    } else if (*parser.content_length > max_body) {
        out.next = StatusPage(Status::PayloadTooLarge, StatusPage::CloseHandling::ErrorClose, parser.accepts_json);
    } else {
        out.next = mcp::McpCommand(*parser.content_length, parser.can_keep_alive());
    }
    return Accepted::Accepted;
}

const McpApi mcp_api;

} // namespace nhttp::link_content
