"""MCP 工具層：scan、reclaim（stdio）。只呼叫 Service，不直接碰作業系統。"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from typing import Any

from mcp.server.mcpserver import MCPServer

from .config import load_config
from .core import Service
from .lists import ListStore
from .storage import LocalFolderSource, StorageSource, WindowsFolderSource


def build_server(service: Service) -> MCPServer:
    server = MCPServer("datagc", instructions=(
        "找出並回收儲存空間。先用 scan 取得有編號的清單，使用者確認後再用 reclaim 指名刪除。"))

    @server.tool()
    def scan(folder: str) -> dict[str, Any]:
        """掃描允許範圍內的資料夾，列出一年沒被讀取也沒被寫入的檔案。不刪除任何檔案。
        回傳清單編號 list_id 與有編號的候選 items。"""
        return service.scan(folder)

    @server.tool()
    def reclaim(list_id: str, items: list[int]) -> dict[str, Any]:
        """刪除某份清單（scan 回傳的 list_id）中被指名的項目編號，例：[1, 2]。
        刪前逐項重新檢查；掃描後被改過的項目會跳過。"""
        return service.reclaim(list_id, items)

    return server


def make_local_source(platform: str = sys.platform) -> StorageSource:
    """依平台選本機資料夾實作：Windows 看 DisableLastAccess、用控制代碼刪除；其他看 /proc/mounts。"""
    if platform == "win32":
        return WindowsFolderSource()
    return LocalFolderSource()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="datagc", description="datagc MCP server（stdio）")
    parser.add_argument("--config", default=os.environ.get("DATAGC_CONFIG"),
                        help="TOML 設定檔路徑（預設讀環境變數 DATAGC_CONFIG）")
    args = parser.parse_args(argv)
    config = load_config(args.config)
    service = Service(config=config, source=make_local_source(),
                      store=ListStore(config.state_dir, _now), clock=_now)
    build_server(service).run("stdio")


if __name__ == "__main__":
    main()
