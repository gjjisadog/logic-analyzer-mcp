from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .analysis.link import DEFAULT_BAUD_RATE, DEFAULT_IDLE_BITS
from .backend import Backend, LogicError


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
    parser = argparse.ArgumentParser(description="Sipeed / ALIENTEK logic analyzer MCP server (stdio by default)")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="action")
    sub.add_parser("status", help="Print live device status as JSON")
    sub.add_parser("capabilities", help="Print offline capabilities as JSON")
    link = sub.add_parser("decode-link", help="Decode Hybrid30K UART frames and CRC32 from a local .sr session")
    link.add_argument("path", help="Path to the .sr session")
    link.add_argument("--channel", type=int, default=0, help="Zero-based physical channel")
    link.add_argument("--baud-rate", type=int, default=DEFAULT_BAUD_RATE, help="UART baud rate (default 25000000)")
    link.add_argument("--min-idle-bits", type=int, default=DEFAULT_IDLE_BITS, help="Idle bits between frames (default 4)")
    link.add_argument("--max-frames", type=int, default=50, help="Maximum reported frame rows")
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
        from .server import logic_capabilities
        print(json.dumps(logic_capabilities(), indent=2))
    elif args.action == "decode-link":
        from .server import logic_decode_link, logic_import_sr
        result = logic_import_sr(args.path)
        if result["success"]:
            result = logic_decode_link(result["capture_id"], args.channel, args.baud_rate,
                                       args.min_idle_bits, max_frames=args.max_frames)
        print(json.dumps(result, indent=2))
        if not result["success"]:
            raise SystemExit(1)
    elif args.action == "status":
        try:
            print(json.dumps(Backend().status(), indent=2))
        except LogicError as exc:
            print(json.dumps(exc.payload, indent=2))
            raise SystemExit(1)
    else:
        from .server import backend, server
        try:
            server.run(transport="stdio")
        finally:
            backend.stop_jobs()


if __name__ == "__main__":
    main()
