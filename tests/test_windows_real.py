"""Windows 真機測試：真的建立檔案、目錄連接，用 ctypes 控制代碼刪除。只在 Windows 執行。

對應：specs/H-001-reclaim.md 不變式 5、12；R4-例3、例4。在 Linux 上自動略過（不是放寬：這些行為
在 Linux 上以 tests/test_windows.py 的假 Win32 呼叫測過流程，這裡驗證真正的系統呼叫）。
"""
import os
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="只在 Windows 執行的真機測試")

from datagc.config import Config  # noqa: E402
from datagc.core import Service  # noqa: E402
from datagc.lists import ListStore  # noqa: E402
from datagc.storage import (DeleteRefused, Fingerprint, WindowsFolderSource,  # noqa: E402
                            read_disable_last_access)
from fakes import Clock, days_ago  # noqa: E402


def make_file(path, size=10, read_days_ago=400, written_days_ago=400):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    os.utime(path, ns=(days_ago(read_days_ago), days_ago(written_days_ago)))
    return path


def junction(link, target):
    import _winapi
    _winapi.CreateJunction(str(target), str(link))


@pytest.fixture
def tmp_path(tmp_path):
    # 暫存目錄可能含 8.3 短檔名（例：C:\Users\RUNNER~1）；控制代碼的最終路徑是長檔名，先展開
    return tmp_path.resolve()


@pytest.fixture
def win(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    clock = Clock()
    config = Config(allowed_folders=(str(data),), state_dir=tmp_path / "state")
    svc = Service(config=config, source=WindowsFolderSource(disable_last_access=lambda: 2),
                  store=ListStore(config.state_dir, clock), clock=clock)
    return svc, data


def test_real_registry_disable_last_access_is_readable():
    value = read_disable_last_access()
    assert isinstance(value, int) and 0 <= value <= 0xFF


def test_real_scan_and_delete_old_file(win):
    svc, data = win
    make_file(data / "old" / "a.iso", size=5)
    make_file(data / "new.iso", read_days_ago=3)
    out = svc.scan(str(data))
    assert [i["path"] for i in out["items"]] == [str(data / "old" / "a.iso")]
    res = svc.reclaim(out["list_id"], [1])
    assert res["results"][0]["outcome"] == "deleted" and res["freed_bytes"] == 5
    assert not (data / "old" / "a.iso").exists() and (data / "old").is_dir()


def test_real_scan_and_delete_case_insensitive_and_forward_slashes(tmp_path):
    data = tmp_path / "data"
    make_file(data / "a.iso", size=5)
    clock = Clock()
    config = Config(allowed_folders=(str(data).upper(),), state_dir=tmp_path / "state")
    svc = Service(config=config, source=WindowsFolderSource(disable_last_access=lambda: 2),
                  store=ListStore(config.state_dir, clock), clock=clock)
    out = svc.scan(str(data).lower().replace("\\", "/"))
    assert out["result"] == "candidates_found"
    assert svc.reclaim(out["list_id"], [1])["results"][0]["outcome"] == "deleted"
    assert not (data / "a.iso").exists()


def test_real_junction_is_not_followed_nor_listed(win, tmp_path):
    svc, data = win
    outside = tmp_path / "windows"
    make_file(outside / "system.dll")
    junction(data / "link", outside)
    make_file(data / "a.iso")
    out = svc.scan(str(data))
    assert [i["path"] for i in out["items"]] == [str(data / "a.iso")]
    assert {"path": str(data / "link"), "reason": "symlink_not_followed"} in out["skipped"]
    below = svc.scan(str(data / "link"))
    assert below["items"] == [] and below["files_examined"] == 0


def test_real_parent_swapped_to_junction_after_scan_is_not_deleted(win, tmp_path):
    svc, data = win
    make_file(data / "sub" / "a.iso", size=5)
    list_id = svc.scan(str(data))["list_id"]
    outside = tmp_path / "outside"
    make_file(outside / "a.iso", size=5)
    os.rename(data / "sub", tmp_path / "moved")
    junction(data / "sub", outside)
    out = svc.reclaim(list_id, [1])
    assert out["results"][0]["outcome"] in ("skipped_outside_scope", "skipped_changed")
    assert (outside / "a.iso").exists()


def test_real_handle_check_refuses_redirected_parent(tmp_path):
    """上層檢查之後才換成目錄連接（模擬競態）：只能靠控制代碼的最終路徑擋下。"""
    data = tmp_path / "data"
    make_file(data / "sub" / "a.iso", size=5)
    outside = tmp_path / "outside"
    target = make_file(outside / "a.iso", size=5)
    st = os.stat(target)

    class SkipParentCheck(WindowsFolderSource):
        def _lstat(self, path):
            st_real = os.lstat(path)
            if os.path.normcase(path) == os.path.normcase(str(data / "sub")):
                return os.stat(str(data))  # 假裝上層仍是一般資料夾
            return st_real

    os.rename(data / "sub", tmp_path / "moved")
    junction(data / "sub", outside)
    src = SkipParentCheck(disable_last_access=lambda: 2)
    fp = Fingerprint(st.st_size, st.st_mtime_ns, src._file_id(st))
    with pytest.raises(DeleteRefused) as e:
        src.delete(str(data / "sub" / "a.iso"), str(data), fp)
    assert e.value.outcome == "skipped_outside_scope"
    assert target.exists()


def test_real_modified_file_is_skipped(win):
    svc, data = win
    f = make_file(data / "a.iso", size=5)
    list_id = svc.scan(str(data))["list_id"]
    f.write_bytes(b"y" * 5)
    assert svc.reclaim(list_id, [1])["results"][0]["outcome"] == "skipped_changed"
    assert f.exists()


def test_real_read_only_file_fails_without_stopping_others(win):
    import stat
    svc, data = win
    make_file(data / "a.iso")
    ro = make_file(data / "b.iso")
    os.chmod(ro, stat.S_IREAD)
    try:
        list_id = svc.scan(str(data))["list_id"]
        out = svc.reclaim(list_id, [1, 2])
        assert [r["outcome"] for r in out["results"]] == ["deleted", "failed"]
        assert ro.exists()
    finally:
        os.chmod(ro, stat.S_IWRITE | stat.S_IREAD)
