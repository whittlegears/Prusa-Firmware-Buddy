import json
import re

import httpx
import pytest
import tango
from fastmcp import Client
from fastmcp.exceptions import ToolError

from asyncfab.mcp import mcp_server
from asyncfab.mcp.agent import Agent


@pytest.fixture
def server(tango_context, monkeypatch, machine):
    machine("printer")
    names = [
        "asyncfab/printer/default", "asyncfab/filament_extruder/default",
        "dserver/x/y"
    ]

    class Database:

        def __init__(self, host, port):
            pass

        def get_device_exported(self, _):
            return type("Exported", (), {"value_string": names})

    monkeypatch.setattr(tango, "Database", Database)
    monkeypatch.setattr(
        tango, "DeviceProxy",
        lambda address: tango_context.get_device("/".join(
            address.split("/")[-3:])))
    server = mcp_server.MCPServer(
        "test", "localhost", 1, [], {
            "*": ["Init", "State", "Status", "Connect", "Disconnect"],
            "PrinterDigitalTwin": ["identify"]
        })
    server.setup()
    return server


async def test_tools(server):
    async with Client(server.mcp) as client:
        tools = {t.name: t for t in await client.list_tools()}
        # What the strictest model APIs accept.
        assert all(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", n) for n in tools)
        assert "printer_identify" not in tools
        assert "printer_connect" not in {n.lower() for n in tools}
        assert tools["printer_get_state"].annotations.read_only_hint
        assert not tools["printer_confirm_ready"].annotations.read_only_hint
        assert tools["printer_stop_job"].input_schema["properties"]["job_id"][
            "type"] == "integer"
        result = await client.call_tool("list_instruments", {})
        types = {i["type"] for i in json.loads(result.content[0].text)}
        assert types == {"PRINTER", "FILAMENT_EXTRUDER"}
        with pytest.raises(ToolError, match="no calibration 'dance'"):
            await client.call_tool("printer_start_calibration",
                                   {"name": "dance"})


def scripted_model(*calls):
    """A chat API that makes these tool calls, then repeats the last answer."""
    steps = iter(calls)

    def respond(request):
        assert request.url.path == "/v1/chat/completions"
        messages = json.loads(request.content)["messages"]
        call = next(steps, None)
        message = {"role": "assistant", "content": messages[-1]["content"]}
        if call:
            function = {"name": call[0], "arguments": call[1]}
            message = {
                "role":
                "assistant",
                "content":
                None,
                "tool_calls": [{
                    "id": "1",
                    "type": "function",
                    "function": function
                }]
            }
        return httpx.Response(200, json={"choices": [{"message": message}]})

    return httpx.MockTransport(respond)


async def ask(server, approve, *calls):
    async with Client(server.mcp) as client:
        agent = Agent("http://localhost:11434/v1/",
                      "any",
                      client,
                      approve,
                      transport=scripted_model(*calls))
        return await agent.query("go")


async def test_agent_reads_without_asking(server):

    def approve(*_):
        pytest.fail("asked for a read-only tool")

    answer = await ask(server, approve, ("printer_get_state", "{}"))
    assert "simulated" in answer


async def test_agent_acts_only_when_approved(server):
    call = ("filament_extruder_cool_down", "{}")
    asked = []
    answer = await ask(server, lambda *a: asked.append(a), call)
    assert answer == "The user declined this action."
    assert asked == [("filament_extruder_cool_down", {})]


async def test_agent_survives_bad_calls(server):
    for call in (("nothing", "{}"), ("printer_get_state", "{oops"),
                 ("printer_get_state", "[]")):
        assert (await ask(server, None, call)).startswith("Error:")
