"""MCP bridge: turns the commands of all running Tango devices into tools.

Knows nothing about specific machines or model vendors. A tool is named after
the device, e.g. `printer_get_state` for asyncfab/printer/default, using only
the characters every model API accepts.
"""

import argparse
import inspect
import json
import re
import sys
from collections.abc import Callable
from typing import Annotated, Any

import tango
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools import Tool
from mcp.types import ToolAnnotations
from pydantic import Field

# The slowest command takes about 25 s; many MCP clients give up after 60 s.
COMMAND_TIMEOUT_MILLIS = 30_000

_PYTHON_TYPES = {
    tango.CmdArgType.DevString: str,
    tango.CmdArgType.DevBoolean: bool,
    tango.CmdArgType.DevDouble: float,
    tango.CmdArgType.DevLong64: int,
    tango.CmdArgType.DevLong: int,
}


def tool_name(device: str, command: str) -> str:
    _, family, member = device.lower().split("/")
    parts = [family, command
             ] if member == "default" else [family, member, command]
    return re.sub(r"[^a-zA-Z0-9_]", "_", "_".join(parts))


def annotations(command: str) -> ToolAnnotations:
    """Commands are named so that clients can tell reading from acting."""
    reads = command.startswith(("get_", "list_", "measure_"))
    return ToolAnnotations(read_only_hint=reads,
                           destructive_hint=not reads,
                           open_world_hint=False)


def call_command(proxy: tango.DeviceProxy, command: str, *args) -> Any:
    try:
        result = proxy.command_inout(command, *args)
    except tango.DevFailed as e:
        raise ToolError(e.args[0].desc.strip()) from e
    try:
        return json.loads(result)
    except (TypeError, ValueError):
        return result


def make_function(proxy: tango.DeviceProxy, info) -> Callable:
    """Build a function whose signature describes the Tango command."""
    command = info.cmd_name
    if info.in_type == tango.CmdArgType.DevVoid:
        return lambda: call_command(proxy, command)
    # doc_in is "name: description", see instrument_command.
    match = re.match(r"(\w+): (.+)", info.in_type_desc or "", re.DOTALL)
    name, description = match.groups() if match else ("value", "")
    kind = Annotated[_PYTHON_TYPES[info.in_type],
                     Field(description=description)]

    def function(**kwargs):
        return call_command(proxy, command, kwargs[name])

    parameter = inspect.Parameter(name,
                                  inspect.Parameter.KEYWORD_ONLY,
                                  annotation=kind)
    function.__signature__ = inspect.Signature([parameter])
    function.__annotations__ = {name: kind}
    return function


class MCPServer:

    def __init__(self, name: str, tango_host: str, tango_port: int,
                 blocked_classes: list[str],
                 blocked_functions: dict[str, list[str]]):
        self.database = tango.Database(tango_host, tango_port)
        self.address = f"tango://{tango_host}:{tango_port}"
        self.blocked_classes = {c.lower() for c in blocked_classes}
        self.blocked_functions = blocked_functions
        self.mcp = FastMCP(
            name,
            instructions="Controls real workshop machines. Call "
            "list_instruments first. Never guess that a machine is clear or "
            "attended: ask the user.")
        self.instruments: dict[str, tango.DeviceProxy] = {}

    def _is_blocked(self, dev_class: str, command: str) -> bool:
        return any(command in self.blocked_functions.get(key, [])
                   for key in ("*", dev_class))

    def setup(self) -> None:
        for device in self.database.get_device_exported("*").value_string:
            if device.lower().startswith("dserver/"):
                continue
            proxy = tango.DeviceProxy(f"{self.address}/{device}")
            proxy.set_timeout_millis(COMMAND_TIMEOUT_MILLIS)
            try:
                dev_class = proxy.info().dev_class
                if dev_class.lower() in self.blocked_classes:
                    continue
                commands = proxy.command_list_query()
            except tango.DevFailed as e:
                print(f"Skipping {device}: {e.args[0].desc}", file=sys.stderr)
                continue
            self._register(device, proxy, dev_class, commands)
        self.mcp.add_tool(
            Tool.from_function(self.list_instruments,
                               annotations=annotations("list_instruments")))

    def _register(self, device: str, proxy: tango.DeviceProxy, dev_class: str,
                  commands) -> None:
        self.instruments[device] = proxy
        for info in commands:
            if self._is_blocked(dev_class, info.cmd_name):
                continue
            if (info.in_type != tango.CmdArgType.DevVoid
                    and info.in_type not in _PYTHON_TYPES):
                print(f"Skipping {device}/{info.cmd_name}: unsupported input",
                      file=sys.stderr)
                continue
            self.mcp.add_tool(
                Tool.from_function(make_function(proxy, info),
                                   name=tool_name(device, info.cmd_name),
                                   description=info.out_type_desc,
                                   annotations=annotations(info.cmd_name),
                                   output_schema=None))

    def list_instruments(self) -> list[dict]:
        """List the connected machines and the prefix of each one's tools."""
        result = []
        for device, proxy in self.instruments.items():
            entry = {"tools_start_with": tool_name(device, "")}
            try:
                entry["type"] = proxy.read_attribute("instrument_type").value
                entry["connection"] = proxy.status()
            except tango.DevFailed as e:
                entry["connection"] = f"Not running: {e.args[0].desc.strip()}"
            result.append(entry)
        return result


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config-json", required=True)
    config = json.loads(parser.parse_args(argv).config_json)
    mcp = config["mcp"]
    server = MCPServer(mcp["name"], config["tango"]["host"],
                       int(config["tango"]["port"]),
                       mcp.get("blocked_classes") or [],
                       mcp.get("blocked_functions") or {})
    server.setup()
    if mcp["transport"] == "stdio":
        server.mcp.run("stdio", show_banner=False)
    else:
        server.mcp.run(mcp["transport"],
                       show_banner=False,
                       host=mcp["http_host"],
                       port=int(mcp["http_port"]))


if __name__ == "__main__":
    main()
