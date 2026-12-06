"""Windows 支援中與平台相依、但可在 Linux 上測的部分（純函式與注入假的 Win32 呼叫）。

對應：specs/H-001-reclaim.md 不變式 3、5、12；R4-例3、例4。
"""
import pytest

from datagc.paths import POSIX, WINDOWS


@pytest.mark.parametrize("path", ["D:\\old\\a.iso", "d:\\OLD\\a.iso", "D:/old/a.iso", "d:/old\\A.ISO", "D:\\"])
def test_windows_scope_is_case_insensitive_and_accepts_both_slashes(path):
    assert WINDOWS.within(path, ["D:\\"])


@pytest.mark.parametrize("path", ["C:\\Windows\\a.dll", "E:\\old", "D:\\data2\\x", "D:\\data\\..\\x"])
def test_windows_scope_rejects_other_drives_and_siblings(path):
    assert not WINDOWS.within(path, ["D:\\data"])


def test_posix_scope_stays_case_sensitive():
    assert POSIX.within("/data/a", ["/data"])
    assert not POSIX.within("/Data/a", ["/data"])
    assert not POSIX.within("/data2/a", ["/data"])


def test_prefixes_walk_down_from_drive_root():
    assert WINDOWS.prefixes("D:/old\\sub\\a.iso") == ["D:\\old", "D:\\old\\sub", "D:\\old\\sub\\a.iso"]
    assert WINDOWS.prefixes("D:\\") == []
    assert POSIX.prefixes("/data/sub") == ["/data", "/data/sub"]


@pytest.mark.parametrize("body, expected", [
    ("allowed_folders = ['D:\\\\']", ("D:\\",)),          # README 的寫法（TOML 單引號內反斜線照字面）
    ('allowed_folders = ["D:\\\\"]', ("D:\\",)),
    ("allowed_folders = ['d:/Data/']", ("d:\\Data",)),
])
def test_config_accepts_windows_folders(tmp_path, body, expected):
    from datagc.config import load_config
    p = tmp_path / "datagc.toml"
    p.write_text(body)
    assert load_config(p, rules=WINDOWS).allowed_folders == expected


@pytest.mark.parametrize("folder", ["D:", "old\\a", "/data"])
def test_config_rejects_non_absolute_windows_folders(tmp_path, folder):
    from datagc.config import ConfigError, load_config
    p = tmp_path / "datagc.toml"
    p.write_text(f"allowed_folders = ['{folder}']")
    with pytest.raises(ConfigError):
        load_config(p, rules=WINDOWS)


# ---- 不變式 3：DisableLastAccess 0／2 可信，1／3 整台電腦不可信


@pytest.mark.parametrize("raw, reliable", [
    (0, True), (1, False), (2, True), (3, False),
    # Windows 10 1803 起登錄值的高位元是「系統管理」旗標，只看低位元組
    (0x80000000, True), (0x80000001, False), (0x80000002, True), (0x80000003, False),
])
def test_disable_last_access_decides_read_time_reliability(raw, reliable):
    from datagc.storage import WindowsFolderSource
    src = WindowsFolderSource(disable_last_access=lambda: raw)
    assert src.read_time_reliable("D:\\") is reliable
    assert src.read_time_reliable("D:\\old\\deep") is reliable  # 整台電腦一致


@pytest.mark.parametrize("reader", [lambda: 7, lambda: (_ for _ in ()).throw(FileNotFoundError("no value"))])
def test_unknown_or_unreadable_disable_last_access_is_not_reliable(reader):
    from datagc.storage import WindowsFolderSource
    assert WindowsFolderSource(disable_last_access=reader).read_time_reliable("D:\\") is False


def test_windows_source_uses_windows_path_rules():
    from datagc.storage import WindowsFolderSource
    assert WindowsFolderSource(disable_last_access=lambda: 2).paths is WINDOWS


# ---- 不變式 5：重新導向點（符號連結、目錄連接）一律當捷徑

import os
import stat as stat_mod
from types import SimpleNamespace

from datagc.storage import FILE_ATTRIBUTE_REPARSE_POINT, LocalFolderSource, is_link_stat


@pytest.mark.parametrize("st, expected", [
    (SimpleNamespace(st_mode=stat_mod.S_IFDIR, st_file_attributes=0x10 | FILE_ATTRIBUTE_REPARSE_POINT), True),  # junction
    (SimpleNamespace(st_mode=stat_mod.S_IFLNK, st_file_attributes=FILE_ATTRIBUTE_REPARSE_POINT), True),  # 符號連結
    (SimpleNamespace(st_mode=stat_mod.S_IFREG, st_file_attributes=0x20 | FILE_ATTRIBUTE_REPARSE_POINT), True),
    (SimpleNamespace(st_mode=stat_mod.S_IFDIR, st_file_attributes=0x10), False),
    (SimpleNamespace(st_mode=stat_mod.S_IFREG, st_file_attributes=0x20), False),
    (SimpleNamespace(st_mode=stat_mod.S_IFLNK), True),  # Linux 沒有 st_file_attributes
    (SimpleNamespace(st_mode=stat_mod.S_IFREG), False),
])
def test_is_link_stat_treats_every_reparse_point_as_link(st, expected):
    assert is_link_stat(st) is expected


class _MarkedReparse(LocalFolderSource):
    """在 Linux 上模擬 Windows：指定的資料夾在 lstat 時帶 FILE_ATTRIBUTE_REPARSE_POINT（像目錄連接）。"""

    def __init__(self, marked):
        super().__init__()
        self.marked = {str(m) for m in marked}

    def _lstat(self, path):
        st = os.lstat(path)
        attrs = FILE_ATTRIBUTE_REPARSE_POINT if str(path) in self.marked else 0
        return SimpleNamespace(st_mode=st.st_mode, st_file_attributes=attrs, st_size=st.st_size,
                               st_atime_ns=st.st_atime_ns, st_mtime_ns=st.st_mtime_ns,
                               st_dev=st.st_dev, st_ino=st.st_ino)


def test_walk_does_not_enter_reparse_point_directory(tmp_path):
    (tmp_path / "data" / "link").mkdir(parents=True)
    (tmp_path / "data" / "link" / "system.dll").write_bytes(b"x")
    (tmp_path / "data" / "a.iso").write_bytes(b"x")
    src = _MarkedReparse([tmp_path / "data" / "link"])
    got = [(e.kind, e.path) for e in src.walk(str(tmp_path / "data"))]
    assert sorted(got) == [("file", str(tmp_path / "data" / "a.iso")),
                           ("symlink", str(tmp_path / "data" / "link"))]


def test_walk_into_folder_below_reparse_point_is_refused(tmp_path):
    (tmp_path / "data" / "link" / "sub").mkdir(parents=True)
    (tmp_path / "data" / "link" / "sub" / "x").write_bytes(b"x")
    src = _MarkedReparse([tmp_path / "data" / "link"])
    got = [(e.kind, e.path) for e in src.walk(str(tmp_path / "data" / "link" / "sub"))]
    assert got == [("symlink", str(tmp_path / "data" / "link"))]


# ---- 不變式 12：Windows 刪除（控制代碼）。Win32 呼叫以假的 api 注入。

from datagc.storage import filetime_to_ns, strip_extended_prefix, windows_file_id


@pytest.mark.parametrize("raw, expected", [
    ("\\\\?\\D:\\old\\a.iso", "D:\\old\\a.iso"),
    ("\\\\?\\UNC\\server\\share\\a", "\\\\server\\share\\a"),
    ("D:\\old\\a.iso", "D:\\old\\a.iso"),
])
def test_strip_extended_prefix(raw, expected):
    assert strip_extended_prefix(raw) == expected


def test_filetime_matches_python_st_mtime_ns():
    # 2027-03-01T00:00:00Z：FILETIME 以 1601 起算、單位 100ns
    unix_ns = 1803945600 * 10**9 + 1234500
    assert filetime_to_ns(116444736000000000 + unix_ns // 100) == unix_ns


def test_windows_file_id_uses_low_32_bit_volume_serial_and_64_bit_index():
    # os.stat 可能給 64 位元的磁碟區序號與 128 位元的檔案識別碼；控制代碼給 32＋64 位元
    assert windows_file_id(0x1234_5678_9ABC_DEF0, (1 << 64) | 0x42) == windows_file_id(0x9ABC_DEF0, 0x42)
    assert windows_file_id(0x9ABC_DEF0, 0x42) != windows_file_id(0x9ABC_DEF0, 0x43)


from datagc.storage import DeleteRefused, Fingerprint, HandleInfo, WindowsFolderSource

FP = Fingerprint(400, 1_700_000_000 * 10**9, "1234:42")
DIR = SimpleNamespace(st_mode=stat_mod.S_IFDIR, st_file_attributes=0x10)
JUNCTION = SimpleNamespace(st_mode=stat_mod.S_IFDIR, st_file_attributes=0x10 | FILE_ATTRIBUTE_REPARSE_POINT)


class FakeWinApi:
    """假的 Win32：open 依路徑回控制代碼；final_path 可指定（模擬中途上層被換成目錄連接）。"""

    def __init__(self, final=None, info=None, open_error=None, delete_error=None):
        self.final = final
        self.info_value = info or HandleInfo(attributes=0x20, fingerprint=FP)
        self.open_error, self.delete_error = open_error, delete_error
        self.calls = []

    def open(self, path):
        self.calls.append(("open", path))
        if self.open_error:
            raise self.open_error
        self.opened = path
        return 7

    def final_path(self, h):
        return "\\\\?\\" + (self.final or self.opened)

    def info(self, h):
        return self.info_value

    def mark_delete(self, h):
        self.calls.append(("mark_delete", h))
        if self.delete_error:
            raise self.delete_error

    def close(self, h):
        self.calls.append(("close", h))


class FakeWinSource(WindowsFolderSource):
    def __init__(self, api, stats=None):
        super().__init__(disable_last_access=lambda: 2, api=api)
        self.stats = {WINDOWS.key(k): v for k, v in (stats or {}).items()}

    def _lstat(self, path):
        return self.stats.get(WINDOWS.key(path), DIR)


def _refused(src, path="D:\\old\\a.iso", root="D:\\", expected=FP):
    with pytest.raises(DeleteRefused) as e:
        src.delete(path, root, expected)
    return e.value


def test_windows_delete_checks_and_deletes_through_the_same_handle():
    api = FakeWinApi()
    FakeWinSource(api).delete("D:\\old\\a.iso", "D:\\", FP)
    assert api.calls == [("open", "D:\\old\\a.iso"), ("mark_delete", 7), ("close", 7)]


def test_windows_delete_final_path_compared_case_insensitively():
    api = FakeWinApi(final="D:\\OLD\\A.ISO")
    FakeWinSource(api).delete("d:/old/a.iso", "D:\\", FP)
    assert ("mark_delete", 7) in api.calls


def test_windows_delete_refuses_when_handle_resolves_outside_scope():
    # 上層檢查之後、開檔之前，D:\old 被換成指向 C:\Windows 的目錄連接；指紋也被做得一樣
    api = FakeWinApi(final="C:\\Windows\\a.iso")
    e = _refused(FakeWinSource(api))
    assert e.outcome == "skipped_outside_scope"
    assert ("mark_delete", 7) not in api.calls and api.calls[-1] == ("close", 7)


def test_windows_delete_refuses_when_handle_resolves_elsewhere_inside_scope():
    api = FakeWinApi(final="D:\\other\\a.iso")
    assert _refused(FakeWinSource(api)).outcome == "skipped_outside_scope"
    assert ("mark_delete", 7) not in api.calls


def test_windows_delete_refuses_parent_junction_before_opening():
    api = FakeWinApi()
    e = _refused(FakeWinSource(api, stats={"D:\\old": JUNCTION}))
    assert e.outcome == "skipped_outside_scope" and api.calls == []


def test_windows_delete_refuses_root_below_junction():
    api = FakeWinApi()
    e = _refused(FakeWinSource(api, stats={"D:\\link": JUNCTION}), "D:\\link\\a.iso", "D:\\link")
    assert e.outcome == "skipped_outside_scope" and api.calls == []


def test_windows_delete_refuses_path_outside_root():
    api = FakeWinApi()
    assert _refused(FakeWinSource(api), "C:\\Windows\\a.iso").outcome == "skipped_outside_scope"
    assert _refused(FakeWinSource(api), "D:\\").outcome == "skipped_outside_scope"
    assert api.calls == []


@pytest.mark.parametrize("info, detail", [
    (HandleInfo(attributes=0x20 | FILE_ATTRIBUTE_REPARSE_POINT, fingerprint=FP), "捷徑"),
    (HandleInfo(attributes=0x10, fingerprint=FP), "一般檔案"),
    (HandleInfo(attributes=0x20, fingerprint=Fingerprint(401, FP.mtime_ns, FP.file_id)), ""),
    (HandleInfo(attributes=0x20, fingerprint=Fingerprint(FP.size, FP.mtime_ns + 1, FP.file_id)), ""),
    (HandleInfo(attributes=0x20, fingerprint=Fingerprint(FP.size, FP.mtime_ns, "1234:43")), ""),
])
def test_windows_delete_skips_changed_file(info, detail):
    api = FakeWinApi(info=info)
    e = _refused(FakeWinSource(api))
    assert e.outcome == "skipped_changed" and detail in e.reason
    assert ("mark_delete", 7) not in api.calls and api.calls[-1] == ("close", 7)


def test_windows_delete_missing_file_or_parent_is_changed():
    assert _refused(FakeWinSource(FakeWinApi(open_error=FileNotFoundError(2, "gone")))).outcome == "skipped_changed"

    class MissingParent(FakeWinSource):
        def _lstat(self, path):
            raise FileNotFoundError(path)
    assert _refused(MissingParent(FakeWinApi())).outcome == "skipped_changed"


def _winerror(cls, code):
    e = cls(13, "denied")
    e.winerror = code
    return e


@pytest.mark.parametrize("kw, reason", [
    ({"open_error": _winerror(PermissionError, 5)}, "no_permission"),
    ({"open_error": _winerror(PermissionError, 32)}, "in_use"),
    ({"delete_error": _winerror(PermissionError, 5)}, "no_permission"),
])
def test_windows_delete_failures_map_to_failed(kw, reason):
    api = FakeWinApi(**kw)
    e = _refused(FakeWinSource(api))
    assert (e.outcome, e.reason) == ("failed", reason)
    if "delete_error" in kw:
        assert api.calls[-1] == ("close", 7)


def test_server_picks_storage_source_by_platform():
    from datagc.server import make_local_source
    assert isinstance(make_local_source("win32"), WindowsFolderSource)
    linux = make_local_source("linux")
    assert type(linux) is LocalFolderSource and linux.paths is POSIX


# ---- 驗收退回第 1 次


@pytest.mark.parametrize("path, expected", [
    ("D:\\", True), ("d:/data", True), ("\\\\server\\share\\x", True),
    # Python 3.11／3.12 的 ntpath.isabs 把這些當絕對路徑；Windows 允許範圍必須有磁碟代號或 UNC
    ("/data", False), ("\\data", False),
    ("D:", False), ("D:data", False), ("data\\x", False), ("", False),
])
def test_windows_isabs_requires_drive_and_root_on_every_python_version(path, expected):
    assert WINDOWS.isabs(path) is expected


@pytest.mark.parametrize("path", ["/data", "/", "/var/log"])
def test_posix_isabs_unchanged(path):
    assert POSIX.isabs(path)
    assert not POSIX.isabs(path.lstrip("/") or "data")


from datagc.storage import long_path  # noqa: E402

LONG_DIR = "D:\\" + "\\".join(["d" * 50] * 5)  # 超過 260 字元


@pytest.mark.parametrize("path, expected", [
    ("D:\\old\\a.iso", "D:\\old\\a.iso"),
    (LONG_DIR + "\\a.iso", "\\\\?\\" + LONG_DIR + "\\a.iso"),
    ("\\\\server\\share\\" + "s" * 260, "\\\\?\\UNC\\server\\share\\" + "s" * 260),
    ("\\\\?\\" + LONG_DIR, "\\\\?\\" + LONG_DIR),  # 已有前綴就不再加
])
def test_long_path_adds_extended_prefix_only_beyond_260_chars(path, expected):
    assert long_path(path) == expected


def test_windows_delete_long_path_opens_with_prefix_and_compares_without_it():
    path = LONG_DIR + "\\a.iso"

    class Api(FakeWinApi):
        def final_path(self, h):
            return self.opened  # 開檔用 \\?\ 路徑，最終路徑也帶前綴

    api = Api()
    FakeWinSource(api).delete(path, "D:\\", FP)
    assert api.calls == [("open", "\\\\?\\" + path), ("mark_delete", 7), ("close", 7)]


@pytest.mark.parametrize("bad", ["2", b"\x02", None, [2]])
def test_non_integer_registry_value_is_not_reliable(bad, monkeypatch):
    import sys
    import types

    from datagc import storage

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    fake = types.SimpleNamespace(HKEY_LOCAL_MACHINE=0, OpenKey=lambda *a: Key(),
                                 QueryValueEx=lambda k, name: (bad, 1))
    monkeypatch.setitem(sys.modules, "winreg", fake)
    assert storage.WindowsFolderSource().read_time_reliable("D:\\") is False


@pytest.mark.parametrize("bad", ["2", None, 2.5])
def test_non_integer_injected_value_is_not_reliable(bad):
    assert WindowsFolderSource(disable_last_access=lambda: bad).read_time_reliable("D:\\") is False
