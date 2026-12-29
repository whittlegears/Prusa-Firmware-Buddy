#!/usr/bin/env python3
"""Chat with the machines through a local model. Start run_mcp.py first."""

import argparse
import asyncio
import os
import sys
from pathlib import Path

import httpx
import yaml
from fastmcp import Client

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

from asyncfab.mcp.agent import Agent  # noqa: E402


def approve(tool: str, arguments: dict) -> bool:
    answer = input(f"The model wants to run {tool} {arguments or ''}. "
                   "Allow? [y/N] ")
    return answer.strip().lower() in ("y", "yes")


async def chat(config: dict) -> None:
    async with Client(config["mcp_url"]) as tools:
        agent = Agent(config["base_url"],
                      config["model"],
                      tools,
                      approve,
                      api_key=os.environ.get(config.get("api_key_env") or ""),
                      max_steps=int(config.get("max_steps", 10)))
        print("Ask something, or press Ctrl+D to quit.")
        while True:
            try:
                prompt = input("> ")
            except EOFError:
                return
            try:
                print(await agent.query(prompt))
            except httpx.HTTPError as e:
                print(f"The model did not answer: {e!r}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yaml",
                        type=Path,
                        default=PROJECT_DIR / "configs" / "local_llm.yaml")
    config = yaml.safe_load(parser.parse_args().yaml.read_text("utf-8"))
    try:
        asyncio.run(chat(config["agent"]))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
