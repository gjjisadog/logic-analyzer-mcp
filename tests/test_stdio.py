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
            env={**os.environ, "SLOGIC_CLI": str(fake_backend.cli), "SLOGIC_DATA_DIR": str(fake_backend.data_dir)})
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = {tool.name: tool for tool in (await session.list_tools()).tools}
                assert len(tools) == 9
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
        assert json.loads(result.stdout)["error_code"] == "INVALID_CONFIG"
