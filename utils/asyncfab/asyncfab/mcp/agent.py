"""A small agent for any model behind an OpenAI-compatible chat API.

Ollama, llama.cpp, LM Studio, vLLM and most hosted vendors offer that API, so
this needs no vendor's SDK and nothing has to leave your computer.
"""

import json
from collections.abc import Callable
from typing import Any

import httpx
from fastmcp import Client
from fastmcp.exceptions import ToolError

SYSTEM_PROMPT = (
    "You help run workshop machines through tools. Read the state before you "
    "act. Report only what the tools return. Never call a confirm_ready tool "
    "unless the user has said that the requirements are met. If a tool "
    "refuses, explain why and do not look for a way around it.")


class Agent:

    def __init__(self,
                 base_url: str,
                 model: str,
                 tools: Client,
                 approve: Callable[[str, dict], bool],
                 api_key: str | None = None,
                 max_steps: int = 10,
                 transport: httpx.AsyncBaseTransport | None = None):
        """`approve(tool, arguments)` is asked before any tool that acts."""
        self.model = model
        self.max_steps = max_steps
        self._tools = tools
        self._approve = approve
        self._http = httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
            timeout=600,  # local models can be slow
            transport=transport)
        self.messages: list[dict[str, Any]] = [{
            "role": "system",
            "content": SYSTEM_PROMPT
        }]

    async def query(self, prompt: str) -> str:
        tools = {t.name: t for t in await self._tools.list_tools()}
        schema = [{
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description or "",
                "parameters": t.input_schema
            }
        } for t in tools.values()]
        self.messages.append({"role": "user", "content": prompt})
        for _ in range(self.max_steps):
            response = await self._http.post("chat/completions",
                                             json={
                                                 "model": self.model,
                                                 "messages": self.messages,
                                                 "tools": schema,
                                                 "temperature": 0
                                             })
            response.raise_for_status()
            message = response.json()["choices"][0]["message"]
            self.messages.append(message)
            calls = message.get("tool_calls") or []
            if not calls:
                return message.get("content") or ""
            for call in calls:
                self.messages.append({
                    "role":
                    "tool",
                    "tool_call_id":
                    call.get("id", ""),
                    "content":
                    await self._call(tools, call["function"])
                })
        return f"Stopped after {self.max_steps} steps without an answer."

    async def _call(self, tools: dict, function: dict) -> str:
        name = function["name"]
        if name not in tools:
            return f"Error: there is no tool '{name}'."
        try:
            arguments = json.loads(function.get("arguments") or "{}")
        except ValueError:
            return "Error: the arguments are not valid JSON."
        if not isinstance(arguments, dict):
            return "Error: the arguments must be a JSON object."
        hints = tools[name].annotations
        if not (hints and hints.read_only_hint) and not self._approve(
                name, arguments):
            return "The user declined this action."
        try:
            result = await self._tools.call_tool(name, arguments)
        except ToolError as e:
            return f"Error: {e}"
        return "\n".join(c.text for c in result.content if c.type == "text")
