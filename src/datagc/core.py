"""規則：允許範圍、舊檔判斷。工具層透過 Service 使用，不直接碰作業系統。只讀，不改任何檔案（D-012）。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from .config import Config
from .storage import StorageSource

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
        items = [{"number": n, "path": e.path, "size_bytes": e.size,
                  "last_read": _iso(e.atime_ns), "last_written": _iso(e.mtime_ns)}
                 for n, e in enumerate(candidates, start=1)]
        total = sum(e.size for e in candidates)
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
        return {"result": result, "folder": folder,
                "files_examined": examined, "items": items, "total_bytes": total,
                "skipped": skipped, "undeterminable": undet_out, "message": message}
