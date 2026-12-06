"""儲存來源介面（列出、能否判斷讀取時間、取指紋、刪除）與本機資料夾實作。

工具層與規則只透過 StorageSource 碰檔案；H-002 會加另一種實作，不改工具層。
"""
from __future__ import annotations

import errno
import os
import stat as stat_mod
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Iterator, Literal


@dataclass(frozen=True)
class Fingerprint:
    """掃描當時的大小、最後寫入時間與檔案識別碼，用來判斷「掃描後被改過」。"""

    size: int
    mtime_ns: int
    file_id: str


@dataclass(frozen=True)
class Entry:
    """列出時遇到的東西。file 帶完整資訊；symlink 與 no_permission 只帶路徑。"""

    kind: Literal["file", "symlink", "no_permission"]
    path: str
    size: int = 0
    atime_ns: int = 0
    mtime_ns: int = 0
    file_id: str = ""

    @property
    def fingerprint(self) -> Fingerprint:
        return Fingerprint(self.size, self.mtime_ns, self.file_id)


@dataclass(frozen=True)
class Probe:
    """一個路徑現在的狀態。real_path 是解開所有捷徑後的實際位置。"""

    status: Literal["file", "symlink", "missing", "other"]
    real_path: str
    fingerprint: Fingerprint | None = None


class DeleteRefused(Exception):
    """刪前檢查不通過或刪除失敗。outcome：skipped_changed｜skipped_outside_scope｜failed。"""

    def __init__(self, outcome: str, reason: str):
        super().__init__(outcome, reason)
        self.outcome = outcome
        self.reason = reason


class DeleteFailed(DeleteRefused):
    """刪除失敗；reason 是原因代碼（例：no_permission）。"""

    def __init__(self, reason: str):
        super().__init__("failed", reason)


def changed(detail: str = "") -> DeleteRefused:
    return DeleteRefused("skipped_changed", "掃描後被改過，已跳過" + (f"（{detail}）" if detail else ""))


def outside_scope(where: str) -> DeleteRefused:
    return DeleteRefused("skipped_outside_scope", f"{where} 不在允許範圍或經過捷徑，已跳過")


class StorageSource(ABC):
    @abstractmethod
    def walk(self, folder: str) -> Iterator[Entry]:
        """走訪資料夾（不跟進捷徑），回報一般檔案、捷徑、讀不到的資料夾；不中斷。
        folder 不存在或不是資料夾時丟 NotADirectoryError。"""

    @abstractmethod
    def read_time_reliable(self, folder: str) -> bool:
        """這個資料夾的讀取時間是否可信。"""

    @abstractmethod
    def probe(self, path: str) -> Probe:
        """取一個路徑現在的狀態與指紋。"""

    @abstractmethod
    def delete(self, path: str, root: str, expected: Fingerprint) -> None:
        """刪一個一般檔案。刪前在同一次操作內重新檢查：從允許範圍根 root 到檔案都不經過捷徑、
        檔案不是捷徑、指紋等於 expected。不通過或失敗丟 DeleteRefused。"""


def _decode_mount_field(s: str) -> str:
    # /proc/mounts 以 \040 之類的八進位跳脫空白等字元
    out, i = [], 0
    while i < len(s):
        if s[i] == "\\" and i + 4 <= len(s) and s[i + 1:i + 4].isdigit():
            out.append(chr(int(s[i + 1:i + 4], 8)))
            i += 4
        else:
            out.append(s[i])
            i += 1
    return "".join(out)


def parse_mounts(text: str) -> list[tuple[str, set[str]]]:
    """回傳 (掛載點, 掛載選項) 清單。"""
    mounts = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        mounts.append((_decode_mount_field(parts[1]), set(parts[3].split(","))))
    return mounts


def _under(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


class LocalFolderSource(StorageSource):
    """本機資料夾。讀取時間是否可信看 /proc/mounts：掛載選項有 noatime 就不可信；
    relatime（最多延遲一天更新）視為可信。"""

    def __init__(self, mounts_path: str = "/proc/mounts"):
        self.mounts_path = mounts_path

    @staticmethod
    def _first_symlink(path: str) -> str | None:
        """從 / 往下，回傳路徑上第一個是捷徑的部分；都不是就回 None。"""
        cur = "/"
        for part in os.path.normpath(os.path.abspath(path)).split("/"):
            if not part:
                continue
            cur = os.path.join(cur, part)
            if os.path.islink(cur):
                return cur
        return None

    def walk(self, folder: str) -> Iterator[Entry]:
        link = self._first_symlink(folder)
        if link is not None:
            yield Entry(kind="symlink", path=link)
            return
        if not os.path.isdir(folder):
            raise NotADirectoryError(folder)
        stack = [folder]
        while stack:
            d = stack.pop()
            try:
                with os.scandir(d) as it:
                    children = list(it)
            except PermissionError:
                yield Entry(kind="no_permission", path=d)
                continue
            except FileNotFoundError:
                continue  # 掃描中被移走
            for c in children:
                try:
                    if c.is_symlink():
                        yield Entry(kind="symlink", path=c.path)
                    elif c.is_dir(follow_symlinks=False):
                        stack.append(c.path)
                    elif c.is_file(follow_symlinks=False):
                        st = c.stat(follow_symlinks=False)
                        yield Entry(kind="file", path=c.path, size=st.st_size,
                                    atime_ns=st.st_atime_ns, mtime_ns=st.st_mtime_ns,
                                    file_id=f"{st.st_dev}:{st.st_ino}")
                except FileNotFoundError:
                    continue  # 掃描中被刪掉
                except PermissionError:
                    yield Entry(kind="no_permission", path=c.path)

    def read_time_reliable(self, folder: str) -> bool:
        with open(self.mounts_path, encoding="utf-8") as f:
            mounts = parse_mounts(f.read())
        real = os.path.realpath(folder)
        best, best_opts = "", set()
        for point, opts in mounts:
            if _under(real, point) and len(point) >= len(best):
                best, best_opts = point, opts
        return "noatime" not in best_opts

    def probe(self, path: str) -> Probe:
        real = os.path.realpath(path)
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            return Probe(status="missing", real_path=real)
        if stat_mod.S_ISLNK(st.st_mode):
            return Probe(status="symlink", real_path=real)
        if not stat_mod.S_ISREG(st.st_mode):
            return Probe(status="other", real_path=real)
        return Probe(status="file", real_path=real,
                     fingerprint=Fingerprint(st.st_size, st.st_mtime_ns, f"{st.st_dev}:{st.st_ino}"))

    def delete(self, path: str, root: str, expected: Fingerprint) -> None:
        if self._first_symlink(root) is not None:
            raise outside_scope(root)
        rel = os.path.relpath(path, root)
        parts = rel.split(os.sep)
        if rel.startswith("..") or os.path.isabs(rel) or not parts[-1] or parts[-1] in (".", ".."):
            raise outside_scope(path)
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        try:
            fd = os.open(root, flags)
        except OSError as e:
            raise DeleteFailed(e.strerror or type(e).__name__) from None
        try:
            for part in parts[:-1]:
                try:
                    nfd = os.open(part, flags, dir_fd=fd)
                except FileNotFoundError:
                    raise changed("上層資料夾已不存在") from None
                except (NotADirectoryError, OSError) as e:
                    if isinstance(e, NotADirectoryError) or e.errno == errno.ELOOP:
                        raise outside_scope(path) from None  # 上層被換成捷徑或檔案
                    raise DeleteFailed(_os_reason(e)) from None
                os.close(fd)
                fd = nfd
            name = parts[-1]
            try:
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                raise changed("檔案已不存在") from None
            except OSError as e:
                raise DeleteFailed(_os_reason(e)) from None
            if stat_mod.S_ISLNK(st.st_mode):
                raise changed("現在是捷徑")
            if not stat_mod.S_ISREG(st.st_mode):
                raise changed("已不是一般檔案")
            if Fingerprint(st.st_size, st.st_mtime_ns, f"{st.st_dev}:{st.st_ino}") != expected:
                raise changed()
            try:
                os.unlink(name, dir_fd=fd)
            except OSError as e:
                raise DeleteFailed(_os_reason(e)) from None
        finally:
            os.close(fd)


def _os_reason(e: OSError) -> str:
    if isinstance(e, PermissionError):
        return "no_permission"
    if isinstance(e, FileNotFoundError):
        return "not_found"
    return e.strerror or type(e).__name__
