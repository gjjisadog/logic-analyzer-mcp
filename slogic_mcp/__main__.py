from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .analysis.link import CHECKSUMS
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


def _add_decode_commands(sub):
    def command(name, description):
        parser = sub.add_parser(f"decode-{name}", help=description, description=description)
        parser.add_argument("path", help="Path to a local .sr session. Channels are numbered from zero.")
        return parser

    uart = command("uart", "Decode UART 8N1")
    uart.add_argument("--channel", dest="rx_channel", type=int, required=True)
    uart.add_argument("--baud-rate", type=int, required=True)

    i2c = command("i2c", "Decode I2C with 7-bit addresses")
    i2c.add_argument("--scl", dest="scl_channel", type=int, required=True)
    i2c.add_argument("--sda", dest="sda_channel", type=int, required=True)

    spi = command("spi", "Decode 8-bit MSB-first SPI with optional active-low CS")
    spi.add_argument("--clk", dest="clk_channel", type=int, required=True)
    spi.add_argument("--mosi", dest="mosi_channel", type=int, required=True)
    spi.add_argument("--miso", dest="miso_channel", type=int)
    spi.add_argument("--cs", dest="cs_channel", type=int)
    spi.add_argument("--mode", type=int, choices=range(4), required=True, help="SPI mode (CPOL/CPHA)")

    for parser in (uart, i2c, spi):
        parser.add_argument("--max-packets", type=int, default=100, help="Maximum reported packet rows")
        parser.add_argument("--max-samples", type=int, help="Analyze this many samples from the start (default: all)")

    can = command("can", "Decode CAN from the digital RX signal using sigrok-cli")
    can.add_argument("--channel", type=int, required=True)
    can.add_argument("--bitrate", type=int, required=True, help="Nominal bitrate in bits/s")
    can.add_argument("--data-bitrate", type=int, help="CAN FD data phase bitrate in bits/s")

    onewire = command("1wire", "Decode the 1-Wire link layer using sigrok-cli")
    onewire.add_argument("--channel", type=int, required=True)
    onewire.add_argument("--overdrive", action="store_true", help="Start decoding in overdrive mode")
    for parser in (can, onewire):
        parser.add_argument("--max-annotations", type=int, default=100, help="Maximum reported annotations")

    link = command("link", "Check the trailing CRC of fixed-length UART 8N1 frames")
    link.add_argument("--channel", dest="rx_channel", type=int, required=True)
    link.add_argument("--baud-rate", type=int, required=True)
    link.add_argument("--frame-bytes", type=int, required=True, help="Frame length including the CRC")
    link.add_argument("--min-idle-bits", type=int, required=True, help="Minimum idle bit periods between frames")
    link.add_argument("--crc", choices=CHECKSUMS, required=True)
    link.add_argument("--crc-byte-order", choices=("little", "big"), required=True, help="On-wire CRC byte order")
    link.add_argument("--max-frames", type=int, default=50, help="Maximum reported frame rows")


def _decode(args):
    from .server import logic_decode, logic_decode_external, logic_decode_link, logic_decoders, logic_import_sr

    options = vars(args).copy()
    protocol = options.pop("action").removeprefix("decode-")
    capture = logic_import_sr(options.pop("path"))
    if not capture["success"]:
        return capture
    capture_id = capture["capture_id"]
    if protocol == "link":
        return logic_decode_link(capture_id, **options)
    if protocol == "can":
        if args.bitrate <= 0 or (args.data_bitrate is not None and args.data_bitrate <= 0):
            return LogicError("INVALID_CONFIG", "CAN bitrates must be positive").payload
        info = logic_decoders("can")
        if not info["success"]:
            return info
        bitrate_key = "nominal_bitrate" if "nominal_bitrate" in info["options"] else "bitrate"
        can_options = {bitrate_key: args.bitrate}
        if args.data_bitrate is not None:
            can_options["fast_bitrate"] = args.data_bitrate
        return logic_decode_external(capture_id, "can", {"can_rx": args.channel}, can_options, args.max_annotations)
    if protocol == "1wire":
        return logic_decode_external(capture_id, "onewire_link", {"owr": args.channel},
                                     {"overdrive": "yes" if args.overdrive else "no"}, args.max_annotations)
    if protocol == "spi":
        options["cpol"], options["cpha"] = divmod(options.pop("mode"), 2)
    return logic_decode(capture_id, protocol, **options)


def main():
    parser = argparse.ArgumentParser(description="Sipeed / ALIENTEK logic analyzer MCP server (stdio by default)")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="action")
    sub.add_parser("status", help="Print live device status as JSON")
    sub.add_parser("capabilities", help="Print offline capabilities as JSON")
    _add_decode_commands(sub)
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
    elif args.action and args.action.startswith("decode-"):
        result = _decode(args)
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
