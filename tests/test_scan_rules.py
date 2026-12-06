"""規格不變式中，情境檔沒有直接涵蓋的掃描規則與非功能需求。"""
import dataclasses
import time



def test_no_allowed_folders_configured_rejects_every_scan(service, config):
    service.config = dataclasses.replace(config, allowed_folders=())
    out = service.scan("/data")
    assert out["result"] == "rejected" and "尚未設定允許範圍" in out["message"]


def test_dotdot_escape_is_rejected(service):
    assert service.scan("/data/../etc")["result"] == "rejected"


def test_sibling_with_same_prefix_is_rejected(service):
    assert service.scan("/database")["result"] == "rejected"


def test_relative_path_is_rejected(service):
    assert service.scan("data")["result"] == "rejected"


def test_subfolder_of_allowed_scope_is_accepted(service, source):
    source.add("/data/sub/a.bin")
    out = service.scan("/data/sub/")
    assert out["folder"] == "/data/sub" and out["result"] == "candidates_found"


def test_missing_folder_is_rejected(service, source):
    def walk(folder):
        raise NotADirectoryError(folder)
        yield  # pragma: no cover
    source.walk = walk
    out = service.scan("/data/nope")
    assert out["result"] == "rejected" and "/data/nope 不存在或不是資料夾" in out["message"]


def test_scan_never_deletes_or_probes(service, source):
    source.add("/data/a.bin")
    source.delete = source.probe = None  # 任何呼叫都會出錯
    assert service.scan("/data")["result"] == "candidates_found"


def test_only_subfolder_on_noatime_mount_is_undeterminable(service, source):
    source.noatime_dirs.add("/data/cold")
    source.add("/data/cold/x/a.bin")
    source.add("/data/cold/b.bin")
    source.add("/data/hot/c.bin")
    out = service.scan("/data")
    assert [i["path"] for i in out["items"]] == ["/data/hot/c.bin"]
    assert out["undeterminable"] == [{"path": "/data/cold", "reason": "read_time_not_recorded"}]
    assert out["files_examined"] == 3


def test_items_are_sorted_by_path_and_numbered_from_1(service, source):
    for p in ["/data/z.bin", "/data/a/b.bin", "/data/m.bin"]:
        source.add(p)
    out = service.scan("/data")
    assert [(i["number"], i["path"]) for i in out["items"]] == [
        (1, "/data/a/b.bin"), (2, "/data/m.bin"), (3, "/data/z.bin")]


def test_exactly_365_days_is_not_old(service, source):
    source.add("/data/edge.bin", read_days_ago=365, written_days_ago=365)
    assert service.scan("/data")["result"] == "nothing_to_reclaim"


def test_scan_100k_files_within_60_seconds(service, source):
    for n in range(100_000):
        source.add(f"/data/d{n % 100:02}/f{n:06}.bin", read_days_ago=200 + n % 400)
    start = time.perf_counter()
    out = service.scan("/data")
    elapsed = time.perf_counter() - start
    assert out["files_examined"] == 100_000
    assert elapsed < 60, elapsed
