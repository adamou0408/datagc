"""specs/features/H-001-reclaim.feature 的 14 個情境（第一版只產報告，D-012），一個情境一個測試。"""
import copy

import anyio
import pytest
from mcp import Client
from mcp.types import Implementation

from datagc.config import Config
from datagc.core import Service
from datagc.server import build_server
from fakes import GB, FakeWindowsSource


def test_R4_ex1_folder_outside_allowed_scope_is_rejected(service):
    out = service.scan("/etc")
    assert out["result"] == "rejected"
    assert "list_id" not in out
    assert "/etc 不在允許範圍" in out["message"]
    assert "/data" in out["message"] and "/var/log" in out["message"]


def test_R5_ex1_file_unread_and_unwritten_for_400_days_is_listed(service, source):
    source.add("/data/a.bin", size=10, read_days_ago=400, written_days_ago=400)
    out = service.scan("/data")
    assert out["result"] == "candidates_found"
    assert [i["path"] for i in out["items"]] == ["/data/a.bin"]


def test_R1_ex1_lists_numbered_candidates_without_deleting(service, source):
    for n in range(4):
        source.add(f"/var/log/old{n}.log", size=50 * GB, read_days_ago=500, written_days_ago=600)
    before = copy.deepcopy(source.files)
    out = service.scan("/var/log")
    assert out["result"] == "candidates_found"
    # 介面契約的欄位；第一版不保存報告，沒有 list_id（D-012）
    assert set(out) == {"result", "folder", "files_examined", "items", "total_bytes", "skipped",
                        "undeterminable", "message"}
    assert [i["number"] for i in out["items"]] == [1, 2, 3, 4]
    for item in out["items"]:
        assert set(item) == {"number", "path", "size_bytes", "last_read", "last_written"}
    assert out["total_bytes"] == 200 * GB
    assert source.files == before  # 所有檔案都還在、內容（大小、時間）沒變


def test_R5_ex2_old_file_read_last_month_is_not_listed(service, source):
    source.add("/data/b.bin", read_days_ago=30, written_days_ago=3 * 365)
    source.add("/data/a.bin")
    out = service.scan("/data")
    assert "/data/b.bin" not in [i["path"] for i in out["items"]]


def test_R5_ex4_log_written_daily_but_never_read_is_not_listed(service, source):
    source.add("/var/log/app.log", read_days_ago=3 * 365, written_days_ago=1)
    out = service.scan("/var/log")
    assert "/var/log/app.log" not in [i["path"] for i in out["items"]]


def test_R1_ex2_nothing_to_reclaim_reports_folder_and_files_examined(service, source):
    for n in range(1200):
        source.add(f"/data/f{n:04}.bin", read_days_ago=n % 365, written_days_ago=500)
    out = service.scan("/data")
    assert out["result"] == "nothing_to_reclaim"
    assert out["items"] == [] and out["total_bytes"] == 0
    assert out["folder"] == "/data" and out["files_examined"] == 1200
    assert "沒有可回收的檔案" in out["message"]
    assert "/data" in out["message"] and "1,200" in out["message"]


def test_R1_ex3_unreadable_subfolder_is_skipped_and_scan_continues(service, source):
    source.add("/data/hr/salary.xlsx")
    source.unreadable_dirs.add("/data/hr")
    source.add("/data/archive/old.tar", size=7)
    out = service.scan("/data")
    assert [i["path"] for i in out["items"]] == ["/data/archive/old.tar"]
    assert {"path": "/data/hr", "reason": "no_permission"} in out["skipped"]
    assert "/data/hr 沒有權限，已跳過" in out["message"]


def test_R4_ex2_symlink_pointing_outside_scope_is_not_followed(service, source):
    source.symlinks["/data/link"] = "/etc"
    source.add("/etc/passwd")
    source.add("/data/a.bin")
    out = service.scan("/data")
    paths = [i["path"] for i in out["items"]]
    assert paths == ["/data/a.bin"]
    assert not any(p.startswith("/etc") or p.startswith("/data/link") for p in paths)
    assert {"path": "/data/link", "reason": "symlink_not_followed"} in out["skipped"]


def test_R5_ex3_disk_not_recording_read_time_is_undeterminable(service, source):
    source.noatime_dirs.add("/data")
    source.add("/data/a.bin")
    source.add("/data/deep/b.bin")
    out = service.scan("/data")
    assert out["items"] == []
    assert out["undeterminable"] == [{"path": "/data", "reason": "read_time_not_recorded"}]
    assert "/data 無法判斷多久沒被讀取" in out["message"]


# ---- R3：跨 AI 平台。用兩個不同名稱的 MCP 客戶端，透過真正的 MCP 協定呼叫工具。


async def _call(service, client_name, tool, args):
    info = Implementation(name=client_name, version="1.0")
    async with Client(build_server(service), client_info=info, raise_exceptions=True) as client:
        result = await client.call_tool(tool, args)
        assert not result.is_error, result
        return result.structured_content


def call(service, client_name, tool, args):
    return anyio.run(_call, service, client_name, tool, args)


def test_R3_ex1_scan_from_different_mcp_clients_gives_same_list(service, source):
    for p in ["/data/z.bin", "/data/a/b.bin", "/data/m.bin"]:
        source.add(p)
    source.add("/data/new.bin", read_days_ago=1)
    from_claude = call(service, "claude-ai", "scan", {"folder": "/data"})
    from_other = call(service, "other-mcp-client", "scan", {"folder": "/data"})
    assert from_claude["items"] == from_other["items"]
    assert [i["path"] for i in from_claude["items"]] == ["/data/a/b.bin", "/data/m.bin", "/data/z.bin"]


# ---- R4-例3、例4：Windows（假的 Windows 儲存來源：Windows 路徑規則＋DisableLastAccess）


@pytest.fixture
def windows(clock):
    def make(disable_last_access=2):
        source = FakeWindowsSource(disable_last_access=disable_last_access)
        config = Config(allowed_folders=("D:\\",))
        return Service(config=config, source=source, clock=clock), source
    return make


def test_R4_ex3_windows_d_drive_scan(windows):
    service, source = windows(disable_last_access=2)  # 這台電腦記錄上次存取時間
    source.add("D:\\old\\a.iso", size=4 * GB, read_days_ago=400, written_days_ago=400)
    source.add("D:\\new\\b.iso", read_days_ago=3)
    out = service.scan("D:\\")
    assert out["result"] == "candidates_found"
    assert [i["path"] for i in out["items"]] == ["D:\\old\\a.iso"]
    assert out["total_bytes"] == 4 * GB and "4.0GB" in out["message"]
    assert "D:\\old\\a.iso" in source.files  # 仍然存在


def test_R4_ex3_windows_scan_accepts_lowercase_and_forward_slashes(windows):
    service, source = windows()
    source.add("D:\\old\\a.iso")
    out = service.scan("d:/old/")
    assert out["result"] == "candidates_found" and out["folder"] == "d:\\old"
    assert [i["path"] for i in out["items"]] == ["D:\\old\\a.iso"]


@pytest.mark.parametrize("value", [1, 3])
def test_R4_ex3_windows_not_recording_last_access_is_undeterminable(windows, value):
    service, source = windows(disable_last_access=value)
    source.add("D:\\old\\a.iso")
    out = service.scan("D:\\")
    assert out["items"] == []
    assert out["undeterminable"] == [{"path": "D:\\", "reason": "read_time_not_recorded"}]


def test_R4_ex3_windows_other_drive_is_rejected(windows):
    service, _ = windows()
    out = service.scan("C:\\Windows")
    assert out["result"] == "rejected" and "D:\\" in out["message"]


def test_R4_ex4_windows_junction_pointing_outside_is_not_followed(windows):
    service, source = windows()
    source.symlinks["D:\\link"] = "C:\\Windows"  # 目錄連接
    source.add("C:\\Windows\\notepad.exe")
    source.add("D:\\old\\a.iso")
    out = service.scan("D:\\")
    paths = [i["path"] for i in out["items"]]
    assert paths == ["D:\\old\\a.iso"]
    assert not any(p.lower().startswith(("c:\\windows", "d:\\link")) for p in paths)
    assert {"path": "D:\\link", "reason": "symlink_not_followed"} in out["skipped"]


# ---- R6：只產報告，沒有刪除工具（D-012）。用真的 MCP 客戶端透過 MCP 協定列工具、呼叫工具。


async def _list_tools(service):
    async with Client(build_server(service), client_info=Implementation(name="claude-ai", version="1.0"),
                      raise_exceptions=True) as client:
        return (await client.list_tools()).tools


def test_R6_ex1_only_scan_tool_is_listed(service):
    tools = anyio.run(_list_tools, service)
    assert [t.name for t in tools] == ["scan"]
    assert set(tools[0].input_schema["properties"]) == {"folder"}  # 只有「要掃描的資料夾」，沒有清單或刪除參數


async def _try_tool(service, tool, args):
    async with Client(build_server(service), client_info=Implementation(name="claude-ai", version="1.0")) as client:
        return await client.call_tool(tool, args)


def test_R6_ex2_asking_to_delete_has_no_way_to_delete(service, source):
    source.add("/data/a.bin", size=GB)
    report = call(service, "claude-ai", "scan", {"folder": "/data"})
    assert report["items"][0]["number"] == 1 and report["items"][0]["path"] == "/data/a.bin"
    before = copy.deepcopy(source.files)
    # 「把報告第 1 項刪掉」：AI 平台找不到任何能刪除、移動或修改檔案的工具
    for tool, args in [("reclaim", {"items": [1]}), ("delete", {"path": "/data/a.bin"}),
                       ("move", {"path": "/data/a.bin"})]:
        result = anyio.run(_try_tool, service, tool, args)
        assert result.is_error and "Unknown tool" in result.content[0].text
    assert not any(hasattr(service, name) for name in ("reclaim", "delete", "store"))
    assert not any(hasattr(source, name) for name in ("delete", "probe"))
    assert source.files == before and "/data/a.bin" in source.files
