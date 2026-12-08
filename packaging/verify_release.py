"""Verify the actual extracted/installed executable; no device is required."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import zipfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


def run(*args):
    return subprocess.run([str(arg) for arg in args], capture_output=True, text=True,
                          encoding="utf-8", check=True, timeout=60)


async def verify_stdio(executable: Path, data: Path):
    # Ignore the checkout and any externally configured native CLI.
    env = {k: v for k, v in os.environ.items() if k not in ("SLOGIC_CLI", "PYTHONPATH", "PYTHONHOME")}
    env["SLOGIC_DATA_DIR"] = str(data)
    async with stdio_client(StdioServerParameters(command=str(executable), args=[], env=env)) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            assert len(tools.tools) == 22, tools
            async def call(name, args=None):
                response = await session.call_tool(name, args or {})
                assert not response.is_error, response
                return json.loads(response.content[0].text)
            caps = await call("logic_capabilities")
            assert {p["model"] for p in caps["profiles"]} == {
                "SLogic16U3", "ATK-DL16", "ATK-DL16 Plus", "DSLogic U2Pro16"}
            data.mkdir(parents=True, exist_ok=True)
            fixture = data / "offline pulse.sr"
            with zipfile.ZipFile(fixture, "w") as archive:
                archive.writestr("version", "2")
                archive.writestr("metadata", "[global]\nsigrok version=0.5.2\n[device 1]\ncapturefile=logic-1\n"
                                 "total probes=1\nunitsize=1\nsamplerate=1 MHz\nprobe1=PWM\n")
                archive.writestr("logic-1-1", (bytes(10) + bytes([1]) * 10) * 20)
            replay = await call("logic_import_sr", {"path": str(fixture)})
            cid = replay["capture_id"]
            view = await call("logic_view_waveform", {"capture_id": cid, "markers": [
                {"label": "PWM 高电平", "start_sample": 10, "end_sample": 19}]})
            assert Path(view["waveform_path"]).is_file() and Path(view["setup_path"]).is_file()
            assert view["launch_status"] == "not_requested"
            survey = await call("logic_channel_activity", {"capture_id": cid})
            assert survey["channels"][0]["clock_hz"] == 50_000
            assert (await call("logic_uart_baud_candidates", {"capture_id": cid}))["success"]
            link = await call("logic_decode_link", {"capture_id": cid, "rx_channel": 0, "baud_rate": 100_000,
                              "frame_bytes": 8, "min_idle_bits": 4, "crc": "crc16-modbus",
                              "crc_byte_order": "little"})
            assert link["success"] and link["crc_checked_count"] == 0
            checked = await call("logic_assert", {"capture_id": cid, "freq_min_hz": 49999, "freq_max_hz": 50001})
            assert checked["passed"] and checked["evidence_source"] == "IMPORTED_SR", checked
            exported = await call("logic_export_sr", {"capture_id": cid})
            assert Path(exported["path"]).is_file()
            assert (await call("logic_capture_status", {"capture_id": cid}))["state"] == "complete"
            status = await call("logic_status")
            assert status["success"], status
            if not status["connected"]:
                failure = await call("logic_capture", {"duration_ms": 1})
                assert failure["error_code"] == "DEVICE_NOT_FOUND", failure
            invalid = await call("logic_capture", {"channels": [15], "sample_rate_hz": 800_000_000})
            assert invalid["error_code"] == "BANDWIDTH_EXCEEDED", invalid


def verify_installed(executable: Path, configs: Path, data: Path):
    manifest = json.loads((executable.parent / "manifest.json").read_text())
    assert run(executable, "--version").stdout.strip() == manifest["version"]
    entry = tomllib.loads((configs / "codex.toml").read_text(encoding="utf-8"))["mcp_servers"]["slogic16u3"]
    assert Path(entry["command"]).resolve() == executable.resolve() and entry["args"] == [], entry
    native = Path(entry["env"]["SLOGIC_CLI"])
    assert native.is_file()
    for name in ("DSLogicU2Pro16.bin", "DSLogicU2Pro16.fw", "license.txt"):
        assert (native.parent / "dslogic-res" / name).stat().st_size > 0
    for client in ("claude", "cursor"):
        entry = json.loads((configs / f"{client}.json").read_text(encoding="utf-8"))["mcpServers"]["slogic16u3"]
        assert Path(entry["command"]).resolve() == executable.resolve() and entry["args"] == []
    dsh = json.loads((configs / "dsh.cordis.yml").read_text(encoding="utf-8"))[0]["insert"][0]["config"]
    assert Path(dsh["command"]).resolve() == executable.resolve() and dsh["args"] == []
    asyncio.run(asyncio.wait_for(verify_stdio(executable, data), timeout=60))
    cli = subprocess.run([str(executable), "decode-uart", str(data / "offline pulse.sr"), "--channel", "0",
                          "--baud-rate", "100000", "--max-packets", "1"], capture_output=True, text=True,
                         encoding="utf-8", check=True, timeout=15,
                         env={**os.environ, "SLOGIC_DATA_DIR": str(data)})
    report = json.loads(cli.stdout)
    assert report["success"] and report["protocol"] == "uart" and report["evidence_source"] == "IMPORTED_SR"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--installer", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="slogic-install-test-") as temporary:
        root = Path(temporary)
        extracted = root / "extracted package"
        extracted.mkdir()
        if args.archive.suffix == ".zip":
            with zipfile.ZipFile(args.archive) as archive:
                archive.extractall(extracted)
        else:
            with tarfile.open(args.archive) as archive:
                archive.extractall(extracted, filter="data")
        bundle, = extracted.iterdir()
        installed = root / "installed MCP Ω"
        if sys.platform == "win32":
            run("powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", bundle / "install.ps1",
                "-InstallDir", installed)
        else:
            run("sh", bundle / "install.sh", installed)
        name = "slogic-mcp.exe" if sys.platform == "win32" else "slogic-mcp"
        verify_installed(installed / name, installed / "configs", root / "data")
        if args.installer:
            target = root / "setup installed MCP Ω"
            result = run(args.installer.resolve(), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", f"/DIR={target}")
            verify_installed(target / name, target / "configs", root / "setup-data")
        print("Verified: offline installation, relocated Unicode path, bundled native CLI, four client configs and 22 MCP tools")


if __name__ == "__main__":
    main()
