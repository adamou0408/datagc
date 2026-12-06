"""MCP 工具層：只有 scan（唯讀，stdio）。只呼叫 Service，不直接碰作業系統。沒有刪除工具（D-012）。"""
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from typing import Any

from mcp.server.mcpserver import MCPServer

from .config import load_config
from .core import Service
from .storage import LocalFolderSource, StorageSource, WindowsFolderSource


def build_server(service: Service) -> MCPServer:
    server = MCPServer("datagc", instructions=(
        "找出佔空間的舊檔，只產報告。scan 回傳有編號的報告；datagc 不刪除、不移動、不修改任何檔案，"
        "要不要刪由使用者自己手動處理。"))

    @server.tool()
    def scan(folder: str) -> dict[str, Any]:
        """掃描允許範圍內的資料夾，列出一年沒被讀取也沒被寫入的檔案。唯讀，不刪除、不移動、不修改任何檔案。
        回傳有編號的候選 items。"""
        return service.scan(folder)

    return server


def make_local_source(platform: str = sys.platform) -> StorageSource:
    """依平台選本機資料夾實作：Windows 看 DisableLastAccess；其他看 /proc/mounts。"""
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
    service = Service(config=config, source=make_local_source(), clock=_now)
    build_server(service).run("stdio")


if __name__ == "__main__":
    main()
