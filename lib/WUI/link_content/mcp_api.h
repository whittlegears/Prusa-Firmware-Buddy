#pragma once

#include "../nhttp/handler.h"

namespace nhttp::link_content {

/// The MCP (Model Context Protocol) endpoint, at /mcp.
class McpApi final : public handler::Selector {
public:
    virtual Accepted accept(const handler::RequestParser &parser, handler::Step &out) const override;
};

extern const McpApi mcp_api;

} // namespace nhttp::link_content
