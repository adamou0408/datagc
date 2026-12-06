"""可替換的儲存來源與可控制的時間，供測試模擬讀取時間、權限、捷徑、「不記錄讀取時間」。只讀，沒有刪除。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from datagc.paths import WINDOWS
from datagc.storage import Entry, StorageSource, last_access_reliable

TODAY = datetime(2027, 3, 1, tzinfo=timezone.utc)
GB = 10**9


def ns(dt: datetime) -> int:
    return int(dt.timestamp()) * 10**9


def days_ago(n: float, today: datetime = TODAY) -> int:
    return ns(today - timedelta(days=n))


class Clock:
    def __init__(self, now: datetime = TODAY):
        self.now = now

    def __call__(self) -> datetime:
        return self.now


@dataclass
class FakeFile:
    size: int
    atime_ns: int
    mtime_ns: int
    file_id: str


@dataclass
class FakeSource(StorageSource):
    files: dict[str, FakeFile] = field(default_factory=dict)
    unreadable_dirs: set[str] = field(default_factory=set)
    symlinks: dict[str, str] = field(default_factory=dict)
    noatime_dirs: set[str] = field(default_factory=set)
    _next_id: int = 0

    def add(self, path, size=1, read_days_ago=400.0, written_days_ago=400.0):
        self._next_id += 1
        self.files[path] = FakeFile(size, days_ago(read_days_ago), days_ago(written_days_ago),
                                    f"fake:{self._next_id}")

    def _under(self, path, folder):
        return self.paths.within(path, (folder,))

    def walk(self, folder):
        for d in sorted(self.unreadable_dirs):
            if self._under(d, folder):
                yield Entry(kind="no_permission", path=d)
        for link in sorted(self.symlinks):
            if self._under(link, folder):
                yield Entry(kind="symlink", path=link)
        for path, f in self.files.items():
            if self._under(path, folder) and not any(self._under(path, d) for d in self.unreadable_dirs):
                yield Entry(kind="file", path=path, size=f.size, atime_ns=f.atime_ns,
                            mtime_ns=f.mtime_ns, file_id=f.file_id)

    def read_time_reliable(self, folder):
        return not any(self._under(folder, d) for d in self.noatime_dirs)


@dataclass
class FakeWindowsSource(FakeSource):
    """Windows 路徑規則（不分大小寫、`/` 與 `\\` 混用）；讀取時間可信度看整台電腦的 DisableLastAccess。"""

    paths = WINDOWS
    disable_last_access: int = 2

    def read_time_reliable(self, folder):
        return last_access_reliable(self.disable_last_access)
