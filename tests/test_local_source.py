"""本機資料夾實作（Linux 的 LocalFolderSource）：用暫存資料夾、os.utime 設定讀取／寫入時間、注入的 mounts 檔。

只在非 Windows 執行：LocalFolderSource 用 /proc/mounts 與符號連結（Windows 建立需特殊權限），
Windows 改用 WindowsFolderSource。這裡涵蓋的行為在 tests/test_windows_real.py 以目錄連接做同等的真機測試（不是放寬）。
"""
import os
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32",
                                reason="Linux 本機實作；Windows 的對應測試在 test_windows_real.py")

from datagc.config import Config
from datagc.core import Service
from datagc.storage import LocalFolderSource, parse_mounts
from fakes import Clock, days_ago

MOUNTS_RELATIME = "rootfs / ext4 rw,relatime 0 0\n"


def make_file(path, size=10, read_days_ago=400, written_days_ago=400):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    os.utime(path, ns=(days_ago(read_days_ago), days_ago(written_days_ago)))
    return path


@pytest.fixture
def mounts(tmp_path):
    p = tmp_path / "mounts"
    p.write_text(MOUNTS_RELATIME)
    return p


@pytest.fixture
def local(tmp_path, mounts):
    data = tmp_path / "data"
    data.mkdir()
    clock = Clock()
    config = Config(allowed_folders=(str(data),))
    svc = Service(config=config, source=LocalFolderSource(mounts_path=str(mounts)), clock=clock)
    return svc, data


def test_parse_mounts_decodes_escaped_spaces():
    m = parse_mounts("/dev/sdb1 /mnt/my\\040disk ext4 rw,noatime 0 0\n")
    assert m == [("/mnt/my disk", {"rw", "noatime"})]


def test_read_time_reliable_uses_longest_mount_point(tmp_path):
    mounts = tmp_path / "mounts"
    cold = tmp_path / "cold"
    mounts.write_text(f"rootfs / ext4 rw,relatime 0 0\n/dev/sdb1 {cold} ext4 rw,noatime 0 0\n")
    src = LocalFolderSource(mounts_path=str(mounts))
    assert src.read_time_reliable(str(tmp_path)) is True
    assert src.read_time_reliable(str(cold / "sub")) is False


def test_lazytime_relatime_is_reliable(tmp_path):
    mounts = tmp_path / "mounts"
    mounts.write_text("rootfs / ext4 rw,relatime,lazytime 0 0\n")
    assert LocalFolderSource(mounts_path=str(mounts)).read_time_reliable(str(tmp_path))


def test_local_scan_end_to_end(local):
    svc, data = local
    make_file(data / "a.bin", size=5)
    make_file(data / "sub" / "b.bin", size=7)
    make_file(data / "recent.bin", read_days_ago=3)
    out = svc.scan(str(data))
    assert [i["path"] for i in out["items"]] == [str(data / "a.bin"), str(data / "sub" / "b.bin")]
    assert out["files_examined"] == 3 and out["total_bytes"] == 12
    assert (data / "a.bin").read_bytes() == b"x" * 5 and (data / "sub" / "b.bin").exists()  # scan 不刪不改


def test_local_symlinks_are_not_followed_nor_listed(local, tmp_path):
    svc, data = local
    outside = tmp_path / "etc"
    make_file(outside / "passwd")
    os.symlink(outside, data / "link")
    make_file(data / "real.bin")
    os.symlink(data / "real.bin", data / "alias.bin")
    out = svc.scan(str(data))
    assert [i["path"] for i in out["items"]] == [str(data / "real.bin")]
    assert sorted(s["path"] for s in out["skipped"]) == [str(data / "alias.bin"), str(data / "link")]
    assert all(s["reason"] == "symlink_not_followed" for s in out["skipped"])


def test_local_scan_root_that_is_a_symlink_is_not_followed(local, tmp_path):
    svc, data = local
    make_file(tmp_path / "elsewhere" / "x.bin")
    os.symlink(tmp_path / "elsewhere", data / "jump")
    out = svc.scan(str(data / "jump"))
    assert out["items"] == [] and out["skipped"] == [{"path": str(data / "jump"), "reason": "symlink_not_followed"}]


def test_local_noatime_mount_is_undeterminable(local, mounts):
    svc, data = local
    mounts.write_text(MOUNTS_RELATIME + f"/dev/sdb1 {data} ext4 rw,noatime 0 0\n")
    make_file(data / "a.bin")
    out = svc.scan(str(data))
    assert out["items"] == []
    assert out["undeterminable"] == [{"path": str(data), "reason": "read_time_not_recorded"}]


def test_local_missing_folder_is_rejected(local):
    svc, data = local
    assert svc.scan(str(data / "nope"))["result"] == "rejected"


# ---- 驗收退回第 1 次：路徑中間的捷徑


def test_local_scan_through_intermediate_symlink_is_not_followed(local, tmp_path):
    svc, data = local
    outside = tmp_path / "etc"
    make_file(outside / "sub" / "secret.conf")
    os.symlink(outside, data / "link")
    out = svc.scan(str(data / "link" / "sub"))
    assert not any(str(outside) in i["path"] or "/link/" in i["path"] for i in out["items"])
    assert out["files_examined"] == 0
    assert out["skipped"] == [{"path": str(data / "link"), "reason": "symlink_not_followed"}]
