#!/usr/bin/env python3
"""Start the MCP server. Start run_servers.py first."""

import argparse
import json
import sys
from pathlib import Path

import yaml

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR))

from asyncfab.mcp import mcp_server  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yaml",
                        type=Path,
                        default=PROJECT_DIR / "configs" / "mcp.yaml")
    parser.add_argument("--stdio",
                        action="store_true",
                        help="Talk over stdin/stdout, for clients that start "
                        "the server themselves")
    args = parser.parse_args()
    config = yaml.safe_load(args.yaml.read_text(encoding="utf-8"))
    if args.stdio:
        config["mcp"]["transport"] = "stdio"
    mcp_server.main(["--config-json", json.dumps(config)])


if __name__ == "__main__":
    main()
