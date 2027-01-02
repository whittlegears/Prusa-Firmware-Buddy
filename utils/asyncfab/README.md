# asyncfab

Lets an AI model watch and calibrate workshop machines over MCP. It works with
any MCP client and with local models, and is built like
[asyncroscopy](https://github.com/pycroscopy/asyncroscopy): one Tango device
per machine, abstract classes per kind of machine, digital twins, YAML configs,
and an MCP server that turns the Tango commands into tools.

| Machine | Class | Connection |
|---|---|---|
| Prusa CORE One | `CoreOne` | PrusaLink (network) and USB |
| ARTME 3D filament extruder MK3, MK3S, MK3.9 | `ArtmeMK3` | USB |
| Simulated printer and extruder | `PrinterDigitalTwin`, `FilamentExtruderDigitalTwin` | none |

**Not yet tried on real machines.** The drivers were written from the firmware
sources and tested against simulated firmware. Stay next to the machine, with
the power switch in reach, for the first run of anything that moves or heats.

## Try it without hardware

```bash
cd utils/asyncfab
uv sync
uv run startup_scripts/run_servers.py --yaml configs/digital_twins.yaml
uv run startup_scripts/run_mcp.py    # second terminal
uv run startup_scripts/run_llm.py    # third terminal, chat with a local model
```

`configs/local_llm.yaml` expects Ollama. Any other server with an
OpenAI-compatible chat API works too (LM Studio, llama.cpp, vLLM, hosted
models), if the model supports tool calls. The chat asks you before every
action that is more than reading.

## Use your machines

Edit `configs/core_one_and_artme.yaml` and start `run_servers.py` with it.

- **CORE One:** set `prusalink_host`, and put the password from Settings >
  Network > PrusaLink into the `PRUSA_PASSWORD` environment variable. Connect
  USB as well for component readings and calibrations.
- **ARTME:** set `serial_port`. **Start the servers before you start
  extruding.** Opening the port can restart the extruder's controller, as on
  most Arduino boards. While the servers run, the port stays open.

## Connect another MCP client

With `run_mcp.py` running, the address is `http://127.0.0.1:8010/mcp`. For
Claude Code: `claude mcp add --transport http asyncfab http://127.0.0.1:8010/mcp`.
asyncroscopy's agent can use it too: add the address to `mcp_urls`.

Clients that start servers themselves can run
`uv run --directory /path/to/utils/asyncfab startup_scripts/run_mcp.py --stdio`.

There is no login, so the server only listens on this computer by default.

## What the model can do

All machines: read the state, run calibrations, cool down, emergency stop.

- **Printer:** temperatures, fans, endstops, motor drivers, nozzle, filament,
  bed mesh, files; pause, resume and stop a job; status light and beep. The
  CORE One can also stream door, filament sensor, voltage and current readings.
- **CORE One calibrations:** homing, Z alignment, bed mesh, input shaper, phase
  stepping, fans, gearbox, door sensor, belts, cold pull.
- **Filament extruder:** temperature, speeds, diameter, length and time left;
  `measure_diameter` checks a running extrusion against your tolerance.
- **ARTME calibration:** heater PID tuning.

Left out on purpose: free G-code, moving or heating to chosen values, starting
prints, deleting files, firmware updates and changing stored settings. The
ARTME's motors, speeds and target diameter can only be set at the machine,
because its firmware offers no serial commands for them.

## Safety rules

- Nothing moves or heats unless the machine reports that it is idle. On the
  CORE One this needs PrusaLink, and USB and network must report the same
  serial number.
- Calibrations that move or heat need `confirm_ready` first. It counts for one
  attempt at one calibration. The model is told to ask you, but the server
  cannot check that it did, so do not leave a model unattended.
- `blocked_functions` in `configs/mcp.yaml` removes tools altogether.
- The ARTME firmware has no emergency stop command, so `emergency_stop`
  restarts its controller through the USB port. Do not rely on software to stop
  a machine: use the power switch.

## Add a machine

Subclass `PRINTER` or `FILAMENT_EXTRUDER`, fill in the `_` methods, and name the
class in a config. The tools stay the same for every vendor. For a new kind of
machine, subclass `Instrument` and add its commands with `@instrument_command`;
names starting with `get_`, `list_` or `measure_` are treated as read-only.

## Tests

```bash
uv run --extra test pytest
```
