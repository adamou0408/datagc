"""本機資料夾實作：用暫存資料夾、os.utime 設定讀取／寫入時間、注入的 mounts 檔。"""
import os
from datetime import timedelta

import pytest

from datagc.config import Config
from datagc.core import Service
from datagc.lists import ListStore
from datagc.storage import DeleteRefused, Fingerprint, LocalFolderSource, parse_mounts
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
    config = Config(allowed_folders=(str(data),), state_dir=tmp_path / "state")
    svc = Service(config=config, source=LocalFolderSource(mounts_path=str(mounts)),
                  store=ListStore(config.state_dir, clock), clock=clock)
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


def test_local_scan_and_reclaim_end_to_end(local):
    svc, data = local
    make_file(data / "a.bin", size=5)
    make_file(data / "sub" / "b.bin", size=7)
    make_file(data / "recent.bin", read_days_ago=3)
    out = svc.scan(str(data))
    assert [i["path"] for i in out["items"]] == [str(data / "a.bin"), str(data / "sub" / "b.bin")]
    assert out["files_examined"] == 3 and out["total_bytes"] == 12
    assert (data / "a.bin").exists()  # scan 不刪
    res = svc.reclaim(out["list_id"], [2])
    assert res["results"][0]["outcome"] == "deleted" and res["freed_bytes"] == 7
    assert not (data / "sub" / "b.bin").exists() and (data / "a.bin").exists()
    assert (data / "sub").is_dir()  # 不刪資料夾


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


def test_local_reclaim_detects_modification(local):
    svc, data = local
    f = make_file(data / "a.bin", size=5)
    list_id = svc.scan(str(data))["list_id"]
    f.write_bytes(b"y" * 5)  # 同大小，但寫入時間變了
    out = svc.reclaim(list_id, [1])
    assert out["results"][0]["outcome"] == "skipped_changed" and f.exists()


def test_local_reclaim_detects_replacement_by_another_file(local):
    svc, data = local
    f = make_file(data / "a.bin", size=5)
    list_id = svc.scan(str(data))["list_id"]
    st = f.stat()
    # 先建新檔（舊檔還在，所以識別碼一定不同）再蓋過去；大小與時間都一樣
    new = make_file(data / "a.tmp", size=5)
    os.utime(new, ns=(st.st_atime_ns, st.st_mtime_ns))
    os.replace(new, f)
    assert svc.reclaim(list_id, [1])["results"][0]["outcome"] == "skipped_changed"


def test_local_reclaim_detects_parent_replaced_by_symlink_outside(local, tmp_path):
    svc, data = local
    make_file(data / "sub" / "a.bin", size=5)
    list_id = svc.scan(str(data))["list_id"]
    outside = tmp_path / "outside"
    make_file(outside / "a.bin", size=5)
    (data / "sub" / "a.bin").unlink()
    (data / "sub").rmdir()
    os.symlink(outside, data / "sub")
    out = svc.reclaim(list_id, [1])
    assert out["results"][0]["outcome"] == "skipped_outside_scope"
    assert (outside / "a.bin").exists()


def test_local_delete_missing_file_is_changed(tmp_path):
    with pytest.raises(DeleteRefused) as e:
        LocalFolderSource().delete(str(tmp_path / "missing"), str(tmp_path), Fingerprint(0, 0, ""))
    assert e.value.outcome == "skipped_changed"


def test_local_delete_refuses_path_outside_root(tmp_path):
    f = make_file(tmp_path / "x.bin")
    with pytest.raises(DeleteRefused) as e:
        LocalFolderSource().delete(str(f), str(tmp_path / "data"), Fingerprint(0, 0, ""))
    assert e.value.outcome == "skipped_outside_scope" and f.exists()


def test_local_delete_refuses_symlinked_root(tmp_path):
    real = tmp_path / "real"
    f = make_file(real / "x.bin")
    os.symlink(real, tmp_path / "alias")
    st = f.stat()
    fp = Fingerprint(st.st_size, st.st_mtime_ns, f"{st.st_dev}:{st.st_ino}")
    with pytest.raises(DeleteRefused) as e:
        LocalFolderSource().delete(str(tmp_path / "alias" / "x.bin"), str(tmp_path / "alias"), fp)
    assert e.value.outcome == "skipped_outside_scope" and f.exists()


def test_local_list_survives_restart_and_expires(local, tmp_path, mounts):
    svc, data = local
    make_file(data / "a.bin")
    list_id = svc.scan(str(data))["list_id"]
    assert (tmp_path / "state" / "lists" / f"{list_id}.json").exists()
    later = Clock(svc.clock() + timedelta(days=31))
    again = Service(config=svc.config, source=LocalFolderSource(mounts_path=str(mounts)),
                    store=ListStore(svc.config.state_dir, later), clock=later)
    assert again.reclaim(list_id, [1])["error"] == "unknown_list"


# ---- 驗收退回第 1 次：路徑中間的捷徑、reclaim 檢查與刪除之間的競態


def test_local_scan_through_intermediate_symlink_is_not_followed(local, tmp_path):
    svc, data = local
    outside = tmp_path / "etc"
    make_file(outside / "sub" / "secret.conf")
    os.symlink(outside, data / "link")
    out = svc.scan(str(data / "link" / "sub"))
    assert not any(str(outside) in i["path"] or "/link/" in i["path"] for i in out["items"])
    assert out["files_examined"] == 0
    assert out["skipped"] == [{"path": str(data / "link"), "reason": "symlink_not_followed"}]


class _SwapParentBeforeDelete(LocalFolderSource):
    """在工具層的範圍檢查之後、儲存來源刪除之前，把上層資料夾換成指向範圍外的捷徑。"""

    def __init__(self, mounts_path, swap):
        super().__init__(mounts_path=mounts_path)
        self.swap = swap

    def delete(self, path, root, expected):
        self.swap()
        return super().delete(path, root, expected)


def _swap_parent_to_outside(data, tmp_path):
    outside = tmp_path / "outside"
    make_file(outside / "a.bin", size=5)

    def swap():
        if (data / "sub").is_symlink():
            return
        os.rename(data / "sub", tmp_path / "moved")
        os.symlink(outside, data / "sub")
        # 範圍外的檔案與掃描時的指紋完全相同，只能靠不跟進捷徑擋下
        st = (tmp_path / "moved" / "a.bin").stat()
        os.utime(outside / "a.bin", ns=(st.st_atime_ns, st.st_mtime_ns))
    return outside, swap


def test_local_reclaim_parent_swapped_to_symlink_between_check_and_delete(local, tmp_path, mounts):
    svc, data = local
    make_file(data / "sub" / "a.bin", size=5)
    list_id = svc.scan(str(data))["list_id"]
    outside, swap = _swap_parent_to_outside(data, tmp_path)
    svc.source = _SwapParentBeforeDelete(str(mounts), swap)
    out = svc.reclaim(list_id, [1])
    assert out["results"][0]["outcome"] in ("skipped_outside_scope", "skipped_changed")
    assert (outside / "a.bin").exists()


def test_local_reclaim_parent_swapped_to_symlink_before_reclaim(local, tmp_path):
    svc, data = local
    make_file(data / "sub" / "a.bin", size=5)
    list_id = svc.scan(str(data))["list_id"]
    outside, swap = _swap_parent_to_outside(data, tmp_path)
    swap()
    out = svc.reclaim(list_id, [1])
    assert out["results"][0]["outcome"] in ("skipped_outside_scope", "skipped_changed")
    assert (outside / "a.bin").exists()
