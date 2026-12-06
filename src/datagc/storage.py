"""儲存來源介面（列出、能否判斷讀取時間）與本機資料夾實作。只讀，沒有刪除、移動、修改檔案的操作（D-012）。

工具層與規則只透過 StorageSource 碰檔案；H-002 會加另一種實作，不改工具層。
"""
from __future__ import annotations

import os
import stat as stat_mod
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, Iterator, Literal

from .paths import POSIX, WINDOWS, PathRules


@dataclass(frozen=True)
class Entry:
    """列出時遇到的東西。file 帶完整資訊；symlink 與 no_permission 只帶路徑。"""

    kind: Literal["file", "symlink", "no_permission"]
    path: str
    size: int = 0
    atime_ns: int = 0
    mtime_ns: int = 0
    file_id: str = ""


class StorageSource(ABC):
    paths: PathRules = POSIX  # 這個來源的路徑規則；Windows 來源用 WINDOWS
    @abstractmethod
    def walk(self, folder: str) -> Iterator[Entry]:
        """走訪資料夾（不跟進捷徑），回報一般檔案、捷徑、讀不到的資料夾；不中斷。
        folder 不存在或不是資料夾時丟 NotADirectoryError。"""

    @abstractmethod
    def read_time_reliable(self, folder: str) -> bool:
        """這個資料夾的讀取時間是否可信。"""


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


FILE_ATTRIBUTE_REPARSE_POINT = 0x400


def is_link_stat(st) -> bool:
    """捷徑判斷：POSIX 符號連結，或 Windows 任何重新導向點（符號連結、目錄連接、掛載點等）。"""
    return stat_mod.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)


def _under(path: str, folder: str) -> bool:
    return path == folder or path.startswith(folder.rstrip("/") + "/")


class LocalFolderSource(StorageSource):
    """本機資料夾。讀取時間是否可信看 /proc/mounts：掛載選項有 noatime 就不可信；
    relatime（最多延遲一天更新）視為可信。"""

    def __init__(self, mounts_path: str = "/proc/mounts"):
        self.mounts_path = mounts_path

    def _lstat(self, path: str):
        """不跟隨捷徑的檔案資訊。測試可覆寫以模擬 Windows 的重新導向點。"""
        return os.lstat(path)

    def _file_id(self, st) -> str:
        return f"{st.st_dev}:{st.st_ino}"

    def _first_link(self, path: str) -> str | None:
        """從根往下，回傳路徑上第一個是捷徑（或重新導向點）的部分；都不是就回 None。"""
        for cur in self.paths.prefixes(self.paths.pm.abspath(path)):
            try:
                st = self._lstat(cur)
            except OSError:
                return None  # 不存在或讀不到：之後的步驟會照實回報
            if is_link_stat(st):
                return cur
        return None

    def walk(self, folder: str) -> Iterator[Entry]:
        link = self._first_link(folder)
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
                    children = [c.path for c in it]
            except PermissionError:
                yield Entry(kind="no_permission", path=d)
                continue
            except FileNotFoundError:
                continue  # 掃描中被移走
            for path in children:
                try:
                    st = self._lstat(path)
                    if is_link_stat(st):
                        yield Entry(kind="symlink", path=path)
                    elif stat_mod.S_ISDIR(st.st_mode):
                        stack.append(path)
                    elif stat_mod.S_ISREG(st.st_mode):
                        yield Entry(kind="file", path=path, size=st.st_size,
                                    atime_ns=st.st_atime_ns, mtime_ns=st.st_mtime_ns,
                                    file_id=self._file_id(st))
                except FileNotFoundError:
                    continue  # 掃描中被刪掉
                except PermissionError:
                    yield Entry(kind="no_permission", path=path)

    def read_time_reliable(self, folder: str) -> bool:
        with open(self.mounts_path, encoding="utf-8") as f:
            mounts = parse_mounts(f.read())
        real = os.path.realpath(folder)
        best, best_opts = "", set()
        for point, opts in mounts:
            if _under(real, point) and len(point) >= len(best):
                best, best_opts = point, opts
        return "noatime" not in best_opts


# ---- Windows


def read_disable_last_access() -> int:
    """讀登錄 HKLM\\SYSTEM\\CurrentControlSet\\Control\\FileSystem\\NtfsDisableLastAccessUpdate 的低位元組。
    Windows 10 1803 起值形如 0x80000002，高位元表示由系統管理，低位元組才是 0～3。"""
    import winreg  # 只有 Windows 有

    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\FileSystem") as k:
        value, _ = winreg.QueryValueEx(k, "NtfsDisableLastAccessUpdate")
    if not isinstance(value, int):
        raise TypeError(f"NtfsDisableLastAccessUpdate 不是整數：{value!r}")
    return value & 0xFF


def windows_file_id(volume_serial: int, file_index: int) -> str:
    """磁碟區序號取低 32 位元、檔案索引取低 64 位元，讓 os.stat 與 GetFileInformationByHandle 的結果一致。"""
    return f"{volume_serial & 0xFFFFFFFF}:{file_index & 0xFFFFFFFFFFFFFFFF}"


def last_access_reliable(value: int) -> bool:
    """DisableLastAccess：0（使用者管理、開啟）與 2（系統管理、開啟）可信；1、3（關閉）不可信。
    其他值看不懂，當作不可信。"""
    return (value & 0xFF) in (0, 2)


class WindowsFolderSource(LocalFolderSource):
    """Windows 本機資料夾。讀取時間是否可信看整台電腦的 DisableLastAccess（讀取方式可注入）；
    符號連結、目錄連接與其他重新導向點一律當捷徑。"""

    paths = WINDOWS

    def __init__(self, disable_last_access: Callable[[], int] = read_disable_last_access):
        super().__init__()
        self.disable_last_access = disable_last_access

    def read_time_reliable(self, folder: str) -> bool:
        try:
            value = self.disable_last_access()
        except (OSError, ValueError, TypeError):
            return False  # 讀不到或看不懂設定（例如舊版 Windows 沒有這個值）：無法判斷，不列候選
        if not isinstance(value, int) or isinstance(value, bool):
            return False  # 非整數的值同樣看不懂
        return last_access_reliable(value)

    def _file_id(self, st) -> str:
        return windows_file_id(st.st_dev, st.st_ino)
