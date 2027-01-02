/**
 * \file
 * \brief What the MCP endpoint needs from the printer.
 *
 * The implementation talks to marlin, therefore it lives in its own file and
 * is replaced in tests.
 */
#pragma once

#include "mcp_request.h"

namespace nhttp::mcp {

/// Outcome of an action. The text is shown to the model, must be static.
struct ActionResult {
    bool ok;
    const char *text;
};

/// Space for one line of a report.
static constexpr size_t report_line_len = 160;

/**
 * \brief Produces one line of the report of a reading tool.
 *
 * The line includes the newline. It is empty if it makes no sense right now
 * (eg. the progress if nothing is being printed).
 *
 * \return false if there's no such line, ie. the report is complete.
 */
bool report_line(Tool tool, size_t index, char *buffer, size_t buffer_len);

ActionResult pause_print();
ActionResult resume_print();
ActionResult stop_print();
ActionResult cool_down();
ActionResult start_calibration(Calibration calibration);

} // namespace nhttp::mcp
