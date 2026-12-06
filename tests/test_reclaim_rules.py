"""規格介面契約與非功能需求中，情境檔沒有直接涵蓋的規則。"""
import json
from datetime import timedelta

from fakes import GB


def _scan_two(service, source):
    source.add("/data/f1.bin", size=GB)
    source.add("/data/f2.bin", size=GB)
    return service.scan("/data")["list_id"]


def test_unknown_list_id(service, source):
    out = service.reclaim("20270301-deadbeef", [1])
    assert out["error"] == "unknown_list"
    assert out["results"] == [] and out["freed_bytes"] == 0
    assert source.deleted == []


def test_malformed_list_id_is_unknown_list_not_a_path(service):
    assert service.reclaim("../../etc/passwd", [1])["error"] == "unknown_list"


def test_unknown_item_is_reported_and_other_items_still_processed(service, source):
    list_id = _scan_two(service, source)
    out = service.reclaim(list_id, [9, 2])
    assert out["errors"] == [{"number": 9, "error": "unknown_item"}]
    assert [(r["number"], r["outcome"]) for r in out["results"]] == [(2, "deleted")]


def test_duplicate_item_numbers_are_processed_once(service, source):
    list_id = _scan_two(service, source)
    out = service.reclaim(list_id, [1, 1])
    assert [(r["number"], r["outcome"]) for r in out["results"]] == [(1, "deleted")]
    assert out["freed_bytes"] == GB


def test_list_expires_after_30_days(service, source, clock):
    list_id = _scan_two(service, source)
    clock.now += timedelta(days=30)
    assert "error" not in service.reclaim(list_id, [1])
    clock.now += timedelta(seconds=1)
    assert service.reclaim(list_id, [2])["error"] == "unknown_list"
    assert "/data/f2.bin" in source.files


def test_each_reclaim_writes_one_log_line(service, source, config):
    list_id = _scan_two(service, source)
    service.reclaim(list_id, [1])
    service.reclaim("20270301-00000000", [1])
    lines = (config.state_dir / "reclaim.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert set(first) >= {"time", "list_id", "items", "results", "freed_bytes"}
    assert first["list_id"] == list_id and first["items"] == [1] and first["freed_bytes"] == GB
    assert first["results"] == [{"number": 1, "outcome": "deleted"}]
    assert json.loads(lines[1])["results"] == "unknown_list"


def test_item_no_longer_in_allowed_scope_is_skipped(service, source, config):
    import dataclasses
    list_id = _scan_two(service, source)
    service.config = dataclasses.replace(config, allowed_folders=("/var/log",))
    out = service.reclaim(list_id, [1])
    assert out["results"][0]["outcome"] == "skipped_outside_scope"
    assert source.deleted == []


def test_item_replaced_by_symlink_is_skipped(service, source):
    list_id = _scan_two(service, source)
    del source.files["/data/f1.bin"]
    source.symlinks["/data/f1.bin"] = "/data/f2.bin"
    out = service.reclaim(list_id, [1])
    assert out["results"][0]["outcome"] == "skipped_changed"
    assert source.deleted == []


def test_item_whose_real_path_escapes_scope_is_skipped(service, source):
    from datagc.storage import Probe
    list_id = _scan_two(service, source)
    real_probe = source.probe
    source.probe = lambda p: Probe(status="file", real_path="/etc/f1.bin",
                                   fingerprint=real_probe(p).fingerprint)
    out = service.reclaim(list_id, [1])
    assert out["results"][0]["outcome"] == "skipped_outside_scope"
    assert source.deleted == []


def test_item_already_deleted_is_skipped_changed(service, source):
    list_id = _scan_two(service, source)
    service.reclaim(list_id, [1])
    out = service.reclaim(list_id, [1])
    assert out["results"][0]["outcome"] == "skipped_changed"
    assert out["freed_bytes"] == 0


def test_probe_error_fails_only_that_item(service, source):
    list_id = _scan_two(service, source)
    real_probe = source.probe

    def probe(p):
        if p == "/data/f1.bin":
            raise PermissionError(13, "Permission denied")
        return real_probe(p)
    source.probe = probe
    out = service.reclaim(list_id, [1, 2])
    assert [(r["number"], r["outcome"]) for r in out["results"]] == [(1, "failed"), (2, "deleted")]
