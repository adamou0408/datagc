"""specs/features/H-001-reclaim.feature 的 16 個情境，一個情境一個測試。"""
from datetime import timedelta

import anyio
import pytest
from mcp import Client
from mcp.types import Implementation

from datagc.config import Config
from datagc.core import Service
from datagc.lists import ListStore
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
    before = dict(source.files)
    out = service.scan("/var/log")
    assert out["result"] == "candidates_found"
    assert out["list_id"]
    assert [i["number"] for i in out["items"]] == [1, 2, 3, 4]
    for item in out["items"]:
        assert set(item) == {"number", "path", "size_bytes", "last_read", "last_written"}
    assert out["total_bytes"] == 200 * GB
    assert source.deleted == [] and source.files == before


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


def _five_item_list(service, source):
    for n in range(1, 6):
        source.add(f"/data/f{n}.bin", size=n * GB)
    out = service.scan("/data")
    assert len(out["items"]) == 5
    return out["list_id"]


def test_R2_ex1_only_confirmed_items_are_deleted(service, source):
    list_id = _five_item_list(service, source)
    out = service.reclaim(list_id, [1, 2, 4])
    assert sorted(source.deleted) == ["/data/f1.bin", "/data/f2.bin", "/data/f4.bin"]
    assert set(source.files) == {"/data/f3.bin", "/data/f5.bin"}
    assert [(r["number"], r["outcome"]) for r in out["results"]] == [(1, "deleted"), (2, "deleted"), (4, "deleted")]
    assert out["freed_bytes"] == 7 * GB


def test_R2_ex2_item_changed_after_scan_is_skipped(service, source):
    source.add("/data/f1.bin", size=GB)
    source.add("/data/f2.bin", size=GB)
    list_id = service.scan("/data")["list_id"]
    source.write("/data/f1.bin", size=2 * GB)  # 掃描後被改過
    out = service.reclaim(list_id, [1, 2])
    assert source.deleted == ["/data/f2.bin"]
    r1, r2 = out["results"]
    assert (r1["number"], r1["outcome"]) == (1, "skipped_changed")
    assert "掃描後被改過，已跳過" in r1["reason"]
    assert (r2["number"], r2["outcome"]) == (2, "deleted")
    assert out["freed_bytes"] == GB


def test_R2_ex3_one_item_failing_does_not_stop_others(service, source):
    source.add("/data/f1.bin")
    source.add("/data/f2.bin")
    source.add("/data/f3.bin", deletable=False)
    list_id = service.scan("/data")["list_id"]
    out = service.reclaim(list_id, [1, 2, 3])
    assert source.deleted == ["/data/f1.bin", "/data/f2.bin"]
    r3 = out["results"][2]
    assert (r3["number"], r3["outcome"]) == (3, "failed")
    assert "no_permission" in r3["reason"]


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
    assert from_claude["list_id"] != from_other["list_id"]


def test_R3_ex2_delete_from_yesterdays_list_on_another_platform(config, source, clock):
    yesterday = Service(config=config, source=source, store=ListStore(config.state_dir, clock), clock=clock)
    for n in (1, 2, 3):
        source.add(f"/data/f{n}.bin", size=GB)
    list_id = call(yesterday, "claude-ai", "scan", {"folder": "/data"})["list_id"]

    clock.now += timedelta(days=1)
    source.write("/data/f3.bin", at_days_ago=0)  # 隔天有人改了第 3 項
    probed = []
    real_probe = source.probe
    source.probe = lambda p: probed.append(p) or real_probe(p)
    # 另一個平台：新的 server 實例（如同重新啟動的行程），只共用伺服器本機的清單目錄
    today = Service(config=config, source=source, store=ListStore(config.state_dir, clock), clock=clock)
    out = call(today, "other-mcp-client", "reclaim", {"list_id": list_id, "items": [1, 2]})
    assert [(r["number"], r["outcome"]) for r in out["results"]] == [(1, "deleted"), (2, "deleted")]
    assert source.deleted == ["/data/f1.bin", "/data/f2.bin"]
    assert probed == ["/data/f1.bin", "/data/f2.bin"]  # 刪前仍逐項檢查
    out3 = call(today, "other-mcp-client", "reclaim", {"list_id": list_id, "items": [3]})
    assert out3["results"][0]["outcome"] == "skipped_changed"
    assert "/data/f3.bin" in source.files


# ---- R4-例3、例4：Windows（假的 Windows 儲存來源：Windows 路徑規則＋DisableLastAccess）


@pytest.fixture
def windows(tmp_path, clock):
    def make(disable_last_access=2):
        source = FakeWindowsSource(disable_last_access=disable_last_access)
        config = Config(allowed_folders=("D:\\",), state_dir=tmp_path / "state")
        return Service(config=config, source=source, store=ListStore(config.state_dir, clock),
                       clock=clock), source
    return make


def test_R4_ex3_windows_d_drive_scan_and_reclaim(windows):
    service, source = windows(disable_last_access=2)  # 這台電腦記錄上次存取時間
    source.add("D:\\old\\a.iso", size=4 * GB, read_days_ago=400, written_days_ago=400)
    source.add("D:\\new\\b.iso", read_days_ago=3)
    out = service.scan("D:\\")
    assert out["result"] == "candidates_found"
    assert [i["path"] for i in out["items"]] == ["D:\\old\\a.iso"]
    res = service.reclaim(out["list_id"], [1])
    assert [(r["number"], r["outcome"]) for r in res["results"]] == [(1, "deleted")]
    assert source.deleted == ["D:\\old\\a.iso"]
    assert res["freed_bytes"] == 4 * GB and "4.0GB" in res["message"]


def test_R4_ex3_windows_scan_accepts_lowercase_and_forward_slashes(windows):
    service, source = windows()
    source.add("D:\\old\\a.iso")
    out = service.scan("d:/old/")
    assert out["result"] == "candidates_found" and out["folder"] == "d:\\old"
    assert service.reclaim(out["list_id"], [1])["results"][0]["outcome"] == "deleted"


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
