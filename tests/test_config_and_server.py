"""設定檔與 stdio MCP server。"""
import os
import sys
from pathlib import Path

import anyio
import pytest
from mcp import Client, StdioServerParameters

from datagc.config import Config, ConfigError, load_config
from datagc.paths import POSIX

SRC = str(Path(__file__).resolve().parents[1] / "src")


def test_missing_config_file_means_empty_scope(tmp_path):
    assert load_config(tmp_path / "none.toml").allowed_folders == ()
    assert load_config(None).allowed_folders == ()


def test_config_loads_allowed_folders(tmp_path):
    # Linux 路徑規則（POSIX）；Windows 路徑規則的設定檔在 test_windows.py
    # 舊設定檔的 state_dir（清單保存位置，D-012 已取消）與其他不認得的鍵一樣忽略，不影響啟動
    p = tmp_path / "datagc.toml"
    p.write_text('allowed_folders = ["/data/", "/var/log"]\nstate_dir = "/srv/datagc"\n')
    assert load_config(p, rules=POSIX) == Config(allowed_folders=("/data", "/var/log"))


@pytest.mark.parametrize("body", ['allowed_folders = "/data"', 'allowed_folders = ["data"]'])
def test_invalid_config_fails_loudly(tmp_path, body):
    p = tmp_path / "datagc.toml"
    p.write_text(body)
    with pytest.raises(ConfigError):
        load_config(p, rules=POSIX)


def test_stdio_server_exposes_only_scan_and_cannot_delete(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    victim = data / "a.bin"
    victim.write_bytes(b"keep me")
    cfg = tmp_path / "datagc.toml"
    # TOML 單引號是字面字串：Windows 路徑的反斜線（C:\Users\...）不會被當成跳脫字元
    cfg.write_text(f"allowed_folders = ['{data}']\n", encoding="utf-8")
    params = StdioServerParameters(command=sys.executable, args=["-m", "datagc.server", "--config", str(cfg)],
                                   env={**os.environ, "PYTHONPATH": SRC})

    async def run():
        async with Client(params) as client:
            names = sorted(t.name for t in (await client.list_tools()).tools)
            scanned = (await client.call_tool("scan", {"folder": str(data)})).structured_content
            rejected = (await client.call_tool("scan", {"folder": "/etc"})).structured_content
            delete = await client.call_tool("reclaim", {"items": [1]})
            return names, scanned, rejected, delete

    names, scanned, rejected, delete = anyio.run(run)
    assert names == ["scan"]
    assert scanned["folder"] == str(data) and scanned["files_examined"] == 1 and "list_id" not in scanned
    assert rejected["result"] == "rejected"
    assert delete.is_error
    assert victim.read_bytes() == b"keep me"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["data", "datagc.toml"]  # 沒有留下清單或紀錄檔
