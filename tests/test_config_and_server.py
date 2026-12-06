"""設定檔與 stdio MCP server。"""
import os
import sys
from pathlib import Path

import anyio
import pytest
from mcp import Client, StdioServerParameters

from datagc.config import ConfigError, load_config

SRC = str(Path(__file__).resolve().parents[1] / "src")


def test_missing_config_file_means_empty_scope(tmp_path):
    assert load_config(tmp_path / "none.toml").allowed_folders == ()
    assert load_config(None).allowed_folders == ()


def test_config_loads_allowed_folders_and_state_dir(tmp_path):
    p = tmp_path / "datagc.toml"
    p.write_text('allowed_folders = ["/data/", "/var/log"]\nstate_dir = "/srv/datagc"\n')
    c = load_config(p)
    assert c.allowed_folders == ("/data", "/var/log") and c.state_dir == Path("/srv/datagc")


@pytest.mark.parametrize("body", ['allowed_folders = "/data"', 'allowed_folders = ["data"]',
                                  'allowed_folders = ["/data"]\nstate_dir = 3'])
def test_invalid_config_fails_loudly(tmp_path, body):
    p = tmp_path / "datagc.toml"
    p.write_text(body)
    with pytest.raises(ConfigError):
        load_config(p)


def test_stdio_server_exposes_scan_and_reclaim(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    cfg = tmp_path / "datagc.toml"
    cfg.write_text(f'allowed_folders = ["{data}"]\nstate_dir = "{tmp_path / "state"}"\n')
    params = StdioServerParameters(command=sys.executable, args=["-m", "datagc.server", "--config", str(cfg)],
                                   env={**os.environ, "PYTHONPATH": SRC})

    async def run():
        async with Client(params) as client:
            names = sorted(t.name for t in (await client.list_tools()).tools)
            scanned = (await client.call_tool("scan", {"folder": str(data)})).structured_content
            rejected = (await client.call_tool("scan", {"folder": "/etc"})).structured_content
            return names, scanned, rejected

    names, scanned, rejected = anyio.run(run)
    assert names == ["reclaim", "scan"]
    assert scanned["result"] == "nothing_to_reclaim" and scanned["list_id"]
    assert rejected["result"] == "rejected"
