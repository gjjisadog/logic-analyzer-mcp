from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .backend import Backend, LogicError, capabilities


def client_config(client: str) -> str:
    backend = Backend()
    env = {"SLOGIC_DATA_DIR": str(backend.data_dir)}
    try:
        env["SLOGIC_CLI"] = str(backend.find_cli())
    except LogicError:
        pass
    server_args = [] if getattr(sys, "frozen", False) else ["-m", "slogic_mcp"]
    entry = {"command": sys.executable, "args": server_args, "env": env}
    if client == "codex":
        return ("[mcp_servers.slogic16u3]\ncommand = " + json.dumps(sys.executable, ensure_ascii=False) +
                '\nargs = ' + json.dumps(server_args) + '\ntool_timeout_sec = 330\n' +
                "[mcp_servers.slogic16u3.env]\n" +
                "\n".join(f"{key} = {json.dumps(value, ensure_ascii=False)}" for key, value in env.items()) + "\n")
    if client == "dsh":
        # JSON is valid YAML; keep this config-only operation free of profile writes.
        return json.dumps([{"insert": [{"id": "mcp-slogic16u3", "name": "@deepseek-ai/dsh-mcp-client",
                                        "config": {"serverName": "slogic16u3", "transport": "stdio",
                                                   "toolCallTimeoutMs": 330_000,
                                                   **entry}}]}], indent=2)
    return json.dumps({"mcpServers": {"slogic16u3": entry}}, indent=2)


def main():
    parser = argparse.ArgumentParser(description="SLogic16U3 MCP server (stdio by default)")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="action")
    sub.add_parser("status", help="Print live device status as JSON")
    sub.add_parser("capabilities", help="Print offline capabilities as JSON")
    config = sub.add_parser("config", help="Print client configuration without changing profiles")
    config.add_argument("--client", choices=("codex", "claude", "cursor", "dsh"), default="codex")
    config.add_argument("--output", type=Path, help="Save UTF-8 configuration to this file")
    args = parser.parse_args()
    if args.action == "config":
        content = client_config(args.client)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(content + "\n", encoding="utf-8")
        else:
            print(content)
    elif args.action == "capabilities":
        print(json.dumps(capabilities(), indent=2))
    elif args.action == "status":
        try:
            print(json.dumps(Backend().status(), indent=2))
        except LogicError as exc:
            print(json.dumps(exc.payload, indent=2))
            raise SystemExit(1)
    else:
        from .server import server
        server.run(transport="stdio")


if __name__ == "__main__":
    main()
