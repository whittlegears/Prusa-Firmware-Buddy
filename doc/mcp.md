# MCP endpoint (Core One)

The PrusaLink web server answers [MCP](https://modelcontextprotocol.io) requests at
`http://<printer's IP>/mcp`, so an MCP client can read the printer's state and run a few safe
actions with no other computer in between.

PrusaLink must be enabled. Clients authenticate with the PrusaLink password in the `X-Api-Key`
header:

```bash
claude mcp add --transport http core-one http://PRINTER_IP/mcp --header "X-Api-Key: PASSWORD"
```

The connection is not encrypted. Use it on a trusted network only and never expose it to the
internet.

## Tools

| Tool | Notes |
|---|---|
| `printer_get_state`, `printer_get_temperatures`, `printer_get_sensors`, `printer_get_info`, `printer_get_calibration_status` | Reading only |
| `printer_pause_print`, `printer_resume_print` | |
| `printer_stop_print` | Needs `confirmed: true` |
| `printer_cool_down` | Refused during a print |
| `printer_start_calibration` | Needs `confirmed: true` and an idle printer |

Calibrations: `homing` and `fans` start right away. `input_shaper`, `phase_stepping`, `belt_tuning`,
`door_sensor` and `cold_pull` are guided on the printer's screen. The tool only starts them; the
result is read by `printer_get_calibration_status`.

`confirmed` is a statement of the client. The printer can't verify that a person was really asked.

On purpose, there is no tool for sending G-code, setting temperatures, moving axes or starting
prints. There is no emergency stop either: use the power switch.

## Implementation

* `lib/WUI/link_content/mcp_api.cpp`: routing and authentication.
* `lib/WUI/nhttp/mcp_request.cpp`: streaming parser of requests. Keeps only the values it needs.
* `lib/WUI/nhttp/mcp_command.cpp`: the protocol, list of tools and responses.
* `lib/WUI/nhttp/mcp_printer_marlin.cpp`: the only part that talks to the printer.

It is the stateless form of the streamable HTTP transport: each POST gets one JSON response. There
are no sessions, event streams or batches. Enabled by `HAS_MCP_SERVER` in `ProjectOptions.cmake`.
