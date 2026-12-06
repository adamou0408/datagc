"""規則：允許範圍、舊檔判斷、指紋比對。工具層透過 Service 使用，不直接碰作業系統。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from .config import Config
from .lists import ListStore
from .storage import DeleteRefused, Fingerprint, StorageSource

REASON_TEXT = {"no_permission": "no_permission：沒有權限", "not_found": "not_found：檔案不存在"}

OLD_AFTER = timedelta(days=365)


def _iso(t_ns: int) -> str:
    return datetime.fromtimestamp(t_ns / 1e9, tz=timezone.utc).isoformat()


def _human(n: int) -> str:
    for unit, size in (("TB", 10**12), ("GB", 10**9), ("MB", 10**6), ("KB", 10**3)):
        if n >= size:
            return f"{n / size:.1f}{unit}"
    return f"{n}B"


@dataclass
class Service:
    config: Config
    source: StorageSource
    store: ListStore
    clock: Callable[[], datetime]

    def _reject(self, message: str) -> dict:
        return {"result": "rejected", "message": message}

    def scan(self, folder: str) -> dict:
        allowed = self.config.allowed_folders
        scope = "、".join(allowed)
        if not allowed:
            return self._reject("尚未設定允許範圍，所有掃描都拒絕")
        paths = self.source.paths  # 路徑規則跟著儲存來源（Windows 不分大小寫）
        folder = paths.normalize(folder)
        if not paths.within(folder, allowed):
            return self._reject(f"{folder} 不在允許範圍；允許範圍：{scope}")
        cutoff_ns = int((self.clock() - OLD_AFTER).timestamp() * 10**9)
        examined = 0
        candidates, skipped = [], []
        reliable: dict[str, bool] = {}
        undeterminable: set[str] = set()

        def is_reliable(d: str) -> bool:
            if d not in reliable:
                reliable[d] = self.source.read_time_reliable(d)
            return reliable[d]

        def topmost_unreliable(d: str) -> str:
            # d 在掃描資料夾內；往上找，直到掃描資料夾或遇到可信的上層為止
            while not paths.same(d, folder) and not is_reliable(paths.dirname(d)):
                d = paths.dirname(d)
            return d

        try:
            entries = list(self.source.walk(folder))
        except NotADirectoryError:
            return self._reject(f"{folder} 不存在或不是資料夾")
        for e in entries:
            if e.kind == "symlink":
                skipped.append({"path": e.path, "reason": "symlink_not_followed"})
            elif e.kind == "no_permission":
                skipped.append({"path": e.path, "reason": "no_permission"})
            elif e.kind == "file":
                examined += 1
                d = paths.dirname(e.path)
                if not is_reliable(d):
                    undeterminable.add(topmost_unreliable(d))
                    continue
                if e.atime_ns < cutoff_ns and e.mtime_ns < cutoff_ns:
                    candidates.append(e)
        candidates.sort(key=lambda e: e.path)
        stored, items = [], []
        for n, e in enumerate(candidates, start=1):
            items.append({"number": n, "path": e.path, "size_bytes": e.size,
                          "last_read": _iso(e.atime_ns), "last_written": _iso(e.mtime_ns)})
            fp = e.fingerprint
            stored.append({"number": n, "path": e.path, "size": fp.size,
                           "mtime_ns": fp.mtime_ns, "file_id": fp.file_id})
        total = sum(e.size for e in candidates)
        list_id = self.store.save({"folder": folder, "items": stored})
        if items:
            result = "candidates_found"
            message = f"{folder} 有 {len(items)} 個可回收的檔案，共 {_human(total)}"
        else:
            result = "nothing_to_reclaim"
            message = f"沒有可回收的檔案：掃了 {folder}、看了 {examined:,} 個檔案"
        skipped.sort(key=lambda x: x["path"])
        undet = sorted(undeterminable)
        undet_out = [{"path": d, "reason": "read_time_not_recorded"} for d in undet]
        notes = [f"{d} 無法判斷多久沒被讀取" for d in undet]
        notes += [f"{x['path']} 沒有權限，已跳過" if x["reason"] == "no_permission"
                 else f"{x['path']} 是捷徑，未跟進" for x in skipped]
        message = "；".join([message, *notes])
        return {"result": result, "list_id": list_id, "folder": folder,
                "files_examined": examined, "items": items, "total_bytes": total,
                "skipped": skipped, "undeterminable": undet_out, "message": message}

    def _check_and_delete(self, it: dict) -> tuple[str, str]:
        """刪前重新檢查：仍在允許範圍內、不是捷徑、指紋與掃描時相同。回傳 (outcome, reason)。
        捷徑與指紋的檢查由儲存來源在刪除的同一次操作內完成，避免檢查後被調包。"""
        path = it["path"]
        roots = [r for r in self.config.allowed_folders if self.source.paths.within(path, (r,))]
        if not roots:
            return "skipped_outside_scope", "已不在允許範圍，已跳過"
        expected = Fingerprint(it["size"], it["mtime_ns"], it["file_id"])
        try:
            self.source.delete(path, max(roots, key=len), expected)
        except DeleteRefused as e:
            if e.outcome == "failed":
                return "failed", REASON_TEXT.get(e.reason, e.reason)
            return e.outcome, e.reason
        except OSError as e:
            return "failed", f"無法檢查或刪除檔案：{e.strerror or type(e).__name__}"
        return "deleted", ""

    def reclaim(self, list_id: str, items: list[int]) -> dict:
        record = self.store.load(list_id)
        if record is None:
            self.store.log({"list_id": list_id, "items": list(items), "results": "unknown_list",
                            "freed_bytes": 0})
            return {"list_id": list_id, "error": "unknown_list", "results": [], "freed_bytes": 0,
                    "message": f"清單 {list_id} 不存在或已逾期（保存 30 天）"}
        by_number = {it["number"]: it for it in record["items"]}
        results, errors, freed = [], [], 0
        for number in dict.fromkeys(items):  # 去重、保留順序
            it = by_number.get(number)
            if it is None:
                errors.append({"number": number, "error": "unknown_item"})
                continue
            outcome, reason = self._check_and_delete(it)
            if outcome == "deleted":
                freed += it["size"]
            results.append({"number": number, "path": it["path"], "outcome": outcome, "reason": reason})
        self.store.log({"list_id": list_id, "items": list(items),
                        "results": [{"number": r["number"], "outcome": r["outcome"]} for r in results]
                        + errors, "freed_bytes": freed})
        return {"list_id": list_id, "results": results, "errors": errors, "freed_bytes": freed,
                "message": f"刪除 {sum(r['outcome'] == 'deleted' for r in results)} 項，釋放 {_human(freed)}"}
