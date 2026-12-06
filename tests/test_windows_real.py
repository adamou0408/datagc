"""Windows 真機測試：真的建立檔案、目錄連接，讀真的登錄值，掃描後檔案都還在。只在 Windows 執行。

對應：specs/H-001-reclaim.md 不變式 1、3、5、9；R4-例3、例4。在 Linux 上自動略過（不是放寬：這些行為
在 Linux 上以 tests/test_windows.py 覆寫 lstat、注入登錄值測過，這裡驗證真正的系統呼叫）。
"""
import os
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="只在 Windows 執行的真機測試")

from datagc.config import Config  # noqa: E402
from datagc.core import Service  # noqa: E402
from datagc.paths import WINDOWS  # noqa: E402
from datagc.storage import WindowsFolderSource, read_disable_last_access  # noqa: E402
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
    # 暫存目錄可能含 8.3 短檔名（例：C:\Users\RUNNER~1）；先展開成長檔名，讓報告路徑與預期路徑一致
    return tmp_path.resolve()


@pytest.fixture
def win(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    clock = Clock()
    config = Config(allowed_folders=(str(data),))
    svc = Service(config=config, source=WindowsFolderSource(disable_last_access=lambda: 2), clock=clock)
    return svc, data


def test_real_registry_disable_last_access_is_readable():
    value = read_disable_last_access()
    assert isinstance(value, int) and 0 <= value <= 0xFF


def test_real_scan_old_file_and_file_is_still_there(win):
    svc, data = win
    make_file(data / "old" / "a.iso", size=5)
    make_file(data / "new.iso", read_days_ago=3)
    out = svc.scan(str(data))
    assert [i["path"] for i in out["items"]] == [str(data / "old" / "a.iso")]
    assert out["total_bytes"] == 5
    assert (data / "old" / "a.iso").read_bytes() == b"x" * 5  # 仍然存在、內容沒變


def test_real_scan_case_insensitive_and_forward_slashes(tmp_path):
    data = tmp_path / "data"
    make_file(data / "a.iso", size=5)
    config = Config(allowed_folders=(str(data).upper(),))
    svc = Service(config=config, source=WindowsFolderSource(disable_last_access=lambda: 2), clock=Clock())
    out = svc.scan(str(data).lower().replace("\\", "/"))
    assert out["result"] == "candidates_found" and len(out["items"]) == 1
    assert (data / "a.iso").exists()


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


# ---- T-003：tests/test_local_source.py（Linux 實作，在 Windows 略過）涵蓋的行為，在 Windows 以目錄連接做同等測試


def test_real_scan_root_that_is_a_junction_is_not_followed(win, tmp_path):
    # 對應 test_local_scan_root_that_is_a_symlink_is_not_followed
    svc, data = win
    make_file(tmp_path / "elsewhere" / "x.bin")
    junction(data / "jump", tmp_path / "elsewhere")
    out = svc.scan(str(data / "jump"))
    assert out["items"] == [] and out["skipped"] == [{"path": str(data / "jump"), "reason": "symlink_not_followed"}]


@pytest.mark.parametrize("variant", [str, str.upper, str.lower, lambda p: p.replace("\\", "/")])
def test_real_scan_through_intermediate_junction_is_not_followed(win, tmp_path, variant):
    # 對應 test_local_scan_through_intermediate_symlink_is_not_followed；路徑大小寫與分隔符不同也一樣擋下
    svc, data = win
    outside = tmp_path / "etc"
    make_file(outside / "sub" / "secret.conf")
    junction(data / "link", outside)
    out = svc.scan(variant(str(data / "link" / "sub")))
    assert out["items"] == [] and out["files_examined"] == 0
    assert len(out["skipped"]) == 1 and out["skipped"][0]["reason"] == "symlink_not_followed"
    assert WINDOWS.same(out["skipped"][0]["path"], str(data / "link"))
    if variant is str:
        assert out["skipped"] == [{"path": str(data / "link"), "reason": "symlink_not_followed"}]


def test_real_missing_folder_is_rejected(win):
    svc, data = win
    assert svc.scan(str(data / "nope"))["result"] == "rejected"
