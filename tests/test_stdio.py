import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from slogic_mcp.__main__ import client_config


def test_config_formats():
    try:
        import tomllib
    except ModuleNotFoundError:
        import tomli as tomllib
    config = tomllib.loads(client_config("codex"))["mcp_servers"]["slogic16u3"]
    assert config["command"] == sys.executable
    assert config["args"] == ["-m", "slogic_mcp"]
    for client in ("claude", "cursor"):
        assert json.loads(client_config(client))["mcpServers"]["slogic16u3"]["command"] == sys.executable
    dsh = json.loads(client_config("dsh"))[0]["insert"][0]
    assert dsh["name"] == "@deepseek-ai/dsh-mcp-client"
    assert dsh["config"]["serverName"] == "slogic16u3"
    assert dsh["config"]["toolCallTimeoutMs"] == 330_000


def test_stdio_end_to_end(fake_backend):
    async def run():
        params = StdioServerParameters(command=sys.executable, args=["-m", "slogic_mcp"],
            env={**os.environ, "TEST_WAIT": "1", "SLOGIC_CLI": str(fake_backend.cli), "SLOGIC_DATA_DIR": str(fake_backend.data_dir)})
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                assert len(tools) == 22
                assert "CH0..CH3" in tools["logic_capture"].description
                async def call(name, args=None):
                    result = await session.call_tool(name, args or {})
                    assert not result.is_error, result
                    return json.loads(result.content[0].text)
                assert (await call("logic_status"))["connected"]
                cap = await call("logic_capture", {"channels": [0, 1], "sample_rate_hz": 5_000_000, "duration_ms": 1})
                assert cap["success"]
                measured = await call("logic_measure_pwm", {"capture_id": cap["capture_id"]})
                assert measured["measurement"]["valid"]
                result = await call("logic_assert", {"capture_id": cap["capture_id"], "freq_min_hz": 49000})
                assert result["passed"]
                sr = await call("logic_export_sr", {"capture_id": cap["capture_id"]})
                replay = await call("logic_import_sr", {"path": sr["path"]})
                wave = {"capture_id": replay["capture_id"]}
                view = await call("logic_view_waveform", {**wave, "markers": [{"label": "edge", "start_sample": 1}]})
                assert Path(view["setup_path"]).is_file() and view["launch_status"] == "not_requested"
                survey = await call("logic_channel_activity", wave)
                assert survey["channels"][0]["clock_like"]
                assert (await call("logic_uart_baud_candidates", wave))["success"]
                link = await call("logic_decode_link", {**wave, "rx_channel": 0, "baud_rate": 500_000,
                                  "frame_bytes": 8, "min_idle_bits": 4, "crc": "crc16-modbus",
                                  "crc_byte_order": "little"})
                assert link["success"] and link["crc_checked_count"] == 0
                query = {**wave, "protocol": "spi", "fields": {"mosi": "0x00"}}
                assert (await call("logic_search_events", query))["success"]
                assert "verdict" in await call("logic_assert_events", {**query, "min_count": 1})
                comparison = await call("logic_compare_captures", {"reference_id": cap["capture_id"],
                                        "actual_id": replay["capture_id"], "protocol": "spi"})
                assert comparison["verdict"] == "match"
                checked = await call("logic_assert", {"capture_id": replay["capture_id"], "freq_min_hz": 49000})
                assert checked["passed"] and checked["evidence_source"] == "IMPORTED_SR"
                assert (await call("logic_capture_status", {"capture_id": cap["capture_id"]}))["state"] == "complete"
                job = await call("logic_capture", {"background": True})
                job_id = {"capture_id": job["capture_id"]}
                assert (await call("logic_capture_status", job_id))["state"] == "running"
                assert (await call("logic_capture_cancel", job_id))["state"] == "cancelling"
                while (await call("logic_capture_status", job_id))["state"] == "cancelling":
                    await asyncio.sleep(.025)
                assert (await call("logic_capture_status", job_id))["state"] == "cancelled"
                bad = await call("logic_capture", {"channels": [15], "sample_rate_hz": 800_000_000})
                assert bad["error_code"] == "BANDWIDTH_EXCEEDED"
    asyncio.run(asyncio.wait_for(run(), timeout=30))


def test_native_cli_invalid_config():
    cli = Path(__file__).resolve().parents[1] / "build" / ("slogic-cli.exe" if os.name == "nt" else "slogic-cli")
    assert cli.is_file(), "Build the native CLI before running the full test suite"
    for args in (["--channels", "2"], ["--threshold", "nan"], ["--samples", "-1"],
                 ["--sample-rate", "1234"], ["--timeout-ms", "0"]):
        result = subprocess.run([str(cli), "capture", "--out", "unused.raw", *args],
                                capture_output=True, text=True, timeout=15)
        assert result.returncode != 0
        assert result.stdout, f"{result.args!r} exited with {result.returncode:#x}: {result.stderr}"
        assert json.loads(result.stdout)["error_code"] == "INVALID_CONFIG"
    for command, args, error in (
        ("atk-capture", ["--threshold", "5.1"], "INVALID_CONFIG"),
        ("dslogic-capture", ["--channels", "257", "--sample-rate", "1000000000"], "BANDWIDTH_EXCEEDED"),
    ):
        result = subprocess.run([str(cli), command, "--out", ".", *args],
                                capture_output=True, text=True, timeout=15)
        assert result.returncode != 0 and json.loads(result.stdout)["error_code"] == error
