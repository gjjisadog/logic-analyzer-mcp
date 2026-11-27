import json
import subprocess
import sys

from slogic_mcp.__main__ import client_config


def test_frozen_client_commands(monkeypatch, tmp_path):
    executable = str(tmp_path / "安装 directory" / "slogic-mcp.exe")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", executable)
    try:
        import tomllib
    except ModuleNotFoundError:
        import tomli as tomllib
    codex = tomllib.loads(client_config("codex"))["mcp_servers"]["slogic16u3"]
    assert codex["command"] == executable and codex["args"] == []
    for client in ("claude", "cursor"):
        entry = json.loads(client_config(client))["mcpServers"]["slogic16u3"]
        assert entry["command"] == executable and entry["args"] == []
    entry = json.loads(client_config("dsh"))[0]["insert"][0]["config"]
    assert entry["command"] == executable and entry["args"] == []


def test_config_file_is_utf8(tmp_path):
    path = tmp_path / "配置目录" / "codex.toml"
    subprocess.run([sys.executable, "-m", "slogic_mcp", "config", "--client", "codex", "--output", str(path)], check=True)
    assert path.read_text(encoding="utf-8") == client_config("codex") + "\n"
