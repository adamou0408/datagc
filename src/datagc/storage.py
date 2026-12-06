"""儲存來源介面（列出、能否判斷讀取時間、取指紋、刪除）與本機資料夾實作。

工具層與規則只透過 StorageSource 碰檔案；H-002 會加另一種實作，不改工具層。
"""
from __future__ import annotations

import errno
import os
import stat as stat_mod
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable, Iterator, Literal

from .paths import POSIX, WINDOWS, PathRules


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
    paths: PathRules = POSIX  # 這個來源的路徑規則；Windows 來源用 WINDOWS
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


FILE_ATTRIBUTE_DIRECTORY = 0x10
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

    def probe(self, path: str) -> Probe:
        real = os.path.realpath(path)
        try:
            st = self._lstat(path)
        except FileNotFoundError:
            return Probe(status="missing", real_path=real)
        if is_link_stat(st):
            return Probe(status="symlink", real_path=real)
        if not stat_mod.S_ISREG(st.st_mode):
            return Probe(status="other", real_path=real)
        return Probe(status="file", real_path=real,
                     fingerprint=Fingerprint(st.st_size, st.st_mtime_ns, self._file_id(st)))

    def delete(self, path: str, root: str, expected: Fingerprint) -> None:
        if self._first_link(root) is not None:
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


_EPOCH_AS_FILETIME = 116444736000000000  # 1970-01-01 以 FILETIME（1601 起算、100ns）表示


def filetime_to_ns(filetime: int) -> int:
    """FILETIME 轉成與 os.stat 的 st_mtime_ns 相同的值。"""
    return (filetime - _EPOCH_AS_FILETIME) * 100


def windows_file_id(volume_serial: int, file_index: int) -> str:
    """磁碟區序號取低 32 位元、檔案索引取低 64 位元，讓 os.stat 與 GetFileInformationByHandle 的結果一致。"""
    return f"{volume_serial & 0xFFFFFFFF}:{file_index & 0xFFFFFFFFFFFFFFFF}"


def strip_extended_prefix(path: str) -> str:
    """GetFinalPathNameByHandleW 回傳 `\\\\?\\D:\\...` 或 `\\\\?\\UNC\\server\\...`，去掉前綴。"""
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    if path.startswith("\\\\?\\"):
        return path[4:]
    return path


MAX_PATH = 260


def long_path(path: str) -> str:
    """Win32 開檔時，路徑長度達 MAX_PATH（260）就加 `\\\\?\\` 前綴（UNC 用 `\\\\?\\UNC\\`）。
    path 須已正規化成絕對路徑；已有前綴就不變。"""
    if path.startswith("\\\\?\\") or len(path) < MAX_PATH:
        return path
    if path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + path[2:]
    return "\\\\?\\" + path


def last_access_reliable(value: int) -> bool:
    """DisableLastAccess：0（使用者管理、開啟）與 2（系統管理、開啟）可信；1、3（關閉）不可信。
    其他值看不懂，當作不可信。"""
    return (value & 0xFF) in (0, 2)


@dataclass(frozen=True)
class HandleInfo:
    """以控制代碼取得的檔案屬性與指紋。"""

    attributes: int
    fingerprint: Fingerprint


ERROR_SHARING_VIOLATION = 32
ERROR_LOCK_VIOLATION = 33


def _win_reason(e: OSError) -> str:
    if getattr(e, "winerror", None) in (ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION):
        return "in_use"
    return _os_reason(e)


class Win32Api:
    """刪除用的 Win32 呼叫（ctypes）。只在 Windows 上建立。"""

    DELETE = 0x00010000
    FILE_READ_ATTRIBUTES = 0x80
    FILE_SHARE_ALL = 0x1 | 0x2 | 0x4  # READ | WRITE | DELETE：不妨礙別人，也不被別人擋住開檔以外的動作
    OPEN_EXISTING = 3
    FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
    FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
    FILE_DISPOSITION_INFO_CLASS = 4  # FileDispositionInfo

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        self.ctypes = ctypes

        class FILETIME(ctypes.Structure):
            _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]

        class BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
            _fields_ = [("dwFileAttributes", wintypes.DWORD), ("ftCreationTime", FILETIME),
                        ("ftLastAccessTime", FILETIME), ("ftLastWriteTime", FILETIME),
                        ("dwVolumeSerialNumber", wintypes.DWORD), ("nFileSizeHigh", wintypes.DWORD),
                        ("nFileSizeLow", wintypes.DWORD), ("nNumberOfLinks", wintypes.DWORD),
                        ("nFileIndexHigh", wintypes.DWORD), ("nFileIndexLow", wintypes.DWORD)]

        class FILE_DISPOSITION_INFO(ctypes.Structure):
            _fields_ = [("DeleteFile", wintypes.BOOLEAN)]

        self.BY_HANDLE_FILE_INFORMATION = BY_HANDLE_FILE_INFORMATION
        self.FILE_DISPOSITION_INFO = FILE_DISPOSITION_INFO
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        self.CreateFileW = k.CreateFileW
        self.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                     wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        self.CreateFileW.restype = wintypes.HANDLE
        self.GetFinalPathNameByHandleW = k.GetFinalPathNameByHandleW
        self.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
        self.GetFinalPathNameByHandleW.restype = wintypes.DWORD
        self.GetFileInformationByHandle = k.GetFileInformationByHandle
        self.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(BY_HANDLE_FILE_INFORMATION)]
        self.GetFileInformationByHandle.restype = wintypes.BOOL
        self.SetFileInformationByHandle = k.SetFileInformationByHandle
        self.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        self.SetFileInformationByHandle.restype = wintypes.BOOL
        self.CloseHandle = k.CloseHandle
        self.CloseHandle.argtypes = [wintypes.HANDLE]
        self.CloseHandle.restype = wintypes.BOOL
        self.INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    def _error(self):
        return self.ctypes.WinError(self.ctypes.get_last_error())

    def open(self, path: str):
        """開檔本身，不跟隨最後一段的重新導向點；資料夾也能開（BACKUP_SEMANTICS）。"""
        h = self.CreateFileW(path, self.DELETE | self.FILE_READ_ATTRIBUTES, self.FILE_SHARE_ALL, None,
                             self.OPEN_EXISTING,
                             self.FILE_FLAG_OPEN_REPARSE_POINT | self.FILE_FLAG_BACKUP_SEMANTICS, None)
        if h is None or h == self.INVALID_HANDLE_VALUE:
            raise self._error()
        return h

    def final_path(self, h) -> str:
        size = 1024
        while True:
            buf = self.ctypes.create_unicode_buffer(size)
            n = self.GetFinalPathNameByHandleW(h, buf, size, 0)  # FILE_NAME_NORMALIZED | VOLUME_NAME_DOS
            if n == 0:
                raise self._error()
            if n < size:
                return buf.value
            size = n + 1

    def info(self, h) -> HandleInfo:
        i = self.BY_HANDLE_FILE_INFORMATION()
        if not self.GetFileInformationByHandle(h, self.ctypes.byref(i)):
            raise self._error()
        size = (i.nFileSizeHigh << 32) | i.nFileSizeLow
        mtime = filetime_to_ns((i.ftLastWriteTime.high << 32) | i.ftLastWriteTime.low)
        index = (i.nFileIndexHigh << 32) | i.nFileIndexLow
        return HandleInfo(i.dwFileAttributes,
                          Fingerprint(size, mtime, windows_file_id(i.dwVolumeSerialNumber, index)))

    def mark_delete(self, h) -> None:
        """在同一個控制代碼上標記刪除；關閉控制代碼時檔案被刪掉。"""
        d = self.FILE_DISPOSITION_INFO(True)
        if not self.SetFileInformationByHandle(h, self.FILE_DISPOSITION_INFO_CLASS, self.ctypes.byref(d),
                                               self.ctypes.sizeof(d)):
            raise self._error()

    def close(self, h) -> None:
        if not self.CloseHandle(h):
            raise self._error()


class WindowsFolderSource(LocalFolderSource):
    """Windows 本機資料夾。讀取時間是否可信看整台電腦的 DisableLastAccess（讀取方式可注入）；
    符號連結、目錄連接與其他重新導向點一律當捷徑；刪除用不跟隨重新導向點的控制代碼完成檢查與刪除。"""

    paths = WINDOWS

    def __init__(self, disable_last_access: Callable[[], int] = read_disable_last_access, api=None):
        super().__init__()
        self.disable_last_access = disable_last_access
        self._api = api

    def read_time_reliable(self, folder: str) -> bool:
        try:
            value = self.disable_last_access()
        except (OSError, ValueError, TypeError):
            return False  # 讀不到或看不懂設定（例如舊版 Windows 沒有這個值）：無法判斷，不列候選
        if not isinstance(value, int) or isinstance(value, bool):
            return False  # 非整數的值同樣看不懂
        return last_access_reliable(value)

    @property
    def api(self):
        if self._api is None:
            self._api = Win32Api()
        return self._api

    def _file_id(self, st) -> str:
        return windows_file_id(st.st_dev, st.st_ino)

    def delete(self, path: str, root: str, expected: Fingerprint) -> None:
        paths = self.paths
        if self._first_link(root) is not None:
            raise outside_scope(root)
        if not paths.within(path, (root,)) or paths.same(path, root):
            raise outside_scope(path)
        path = paths.normalize(path)
        # 逐段檢查上層（允許範圍根以下）不是重新導向點。之後若被調包，開檔後的最終路徑檢查會擋下。
        for d in paths.prefixes(path)[:-1]:
            if not paths.within(d, (root,)) or paths.same(d, root):
                continue
            try:
                st = self._lstat(d)
            except FileNotFoundError:
                raise changed("上層資料夾已不存在") from None
            except OSError as e:
                raise DeleteFailed(_win_reason(e)) from None
            if is_link_stat(st) or not stat_mod.S_ISDIR(st.st_mode):
                raise outside_scope(path)
        api = self.api
        try:
            h = api.open(long_path(path))
        except FileNotFoundError:
            raise changed("檔案已不存在") from None
        except OSError as e:
            raise DeleteFailed(_win_reason(e)) from None
        try:
            try:
                final = strip_extended_prefix(api.final_path(h))
                info = api.info(h)
            except OSError as e:
                raise DeleteFailed(_win_reason(e)) from None
            # 中途有上層被換成重新導向點時，控制代碼實際指到的位置會不同
            if not paths.within(final, (root,)) or not paths.same(final, path):
                raise outside_scope(path)
            if info.attributes & FILE_ATTRIBUTE_REPARSE_POINT:
                raise changed("現在是捷徑")
            if info.attributes & FILE_ATTRIBUTE_DIRECTORY:
                raise changed("已不是一般檔案")
            if info.fingerprint != expected:
                raise changed()
            try:
                api.mark_delete(h)
            except OSError as e:
                raise DeleteFailed(_win_reason(e)) from None
        finally:
            api.close(h)
