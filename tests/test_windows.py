"""Windows 支援中與平台相依、但可在 Linux 上測的部分（純函式與覆寫 lstat、注入登錄值）。

對應：specs/H-001-reclaim.md 不變式 3、5、9；R4-例3、例4。
"""
import pytest

from datagc.paths import NATIVE, POSIX, WINDOWS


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


@pytest.mark.parametrize("body", [
    'allowed_folders = ["D:\\data"]',   # \d 不是合法的跳脫字元
    'allowed_folders = ["D:\\"]',       # \" 讓字串沒有結束
    "state_dir = \"C:\\Users\\me\"",   # \U 被當成 Unicode 跳脫
])
def test_double_quoted_windows_path_says_use_single_quotes(tmp_path, body):
    from datagc.config import ConfigError, load_config
    p = tmp_path / "datagc.toml"
    p.write_text(body, encoding="utf-8")
    with pytest.raises(ConfigError) as e:
        load_config(p, rules=WINDOWS)
    assert "Windows 路徑請用單引號" in str(e.value) and str(p) in str(e.value)


def test_invalid_toml_without_backslash_has_no_windows_hint(tmp_path):
    from datagc.config import ConfigError, load_config
    p = tmp_path / "datagc.toml"
    p.write_text('allowed_folders = ["/data"', encoding="utf-8")
    with pytest.raises(ConfigError) as e:
        load_config(p)
    assert "不是有效的 TOML" in str(e.value) and "單引號" not in str(e.value)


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
    """在真的暫存資料夾上模擬重新導向點：指定的資料夾在 lstat 時帶 FILE_ATTRIBUTE_REPARSE_POINT（像目錄連接）。

    路徑規則用執行平台的（NATIVE）：在 Windows 上用 POSIX 規則時，posixpath.abspath 會把 `C:\\...`
    當相對路徑接在目前目錄後，逐段檢查的每一層都 lstat 失敗，等於沒檢查（T-003 在 Windows 的失敗原因）。
    比對前先用 paths.key 正規化（Windows 不分大小寫、`/` 與 `\\` 相同）。"""

    paths = NATIVE

    def __init__(self, marked):
        super().__init__()
        self.marked = {self.paths.key(str(m)) for m in marked}

    def _lstat(self, path):
        st = os.lstat(path)
        attrs = FILE_ATTRIBUTE_REPARSE_POINT if self.paths.key(str(path)) in self.marked else 0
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


# ---- 檔案識別碼、路徑中間的目錄連接、依平台選實作

from datagc.storage import WindowsFolderSource, windows_file_id


def test_windows_file_id_uses_low_32_bit_volume_serial_and_64_bit_index():
    # os.stat 可能給 64 位元的磁碟區序號與 128 位元的檔案識別碼；只取低 32＋64 位元
    assert windows_file_id(0x1234_5678_9ABC_DEF0, (1 << 64) | 0x42) == windows_file_id(0x9ABC_DEF0, 0x42)
    assert windows_file_id(0x9ABC_DEF0, 0x42) != windows_file_id(0x9ABC_DEF0, 0x43)


DIR = SimpleNamespace(st_mode=stat_mod.S_IFDIR, st_file_attributes=0x10)
JUNCTION = SimpleNamespace(st_mode=stat_mod.S_IFDIR, st_file_attributes=0x10 | FILE_ATTRIBUTE_REPARSE_POINT)


class FakeWinSource(WindowsFolderSource):
    """正式的 WindowsFolderSource，只把 lstat 換成登記好的結果（其餘路徑都是一般資料夾）。"""

    def __init__(self, stats=None):
        super().__init__(disable_last_access=lambda: 2)
        self.stats = {WINDOWS.key(k): v for k, v in (stats or {}).items()}

    def _lstat(self, path):
        return self.stats.get(WINDOWS.key(path), DIR)


@pytest.mark.parametrize("folder", [
    "D:\\data\\link\\sub", "d:/DATA/LINK/sub", "D:\\Data/Link\\.\\sub\\", "d:\\data\\x\\..\\LiNk\\sub",
])
def test_windows_walk_refuses_intermediate_junction_regardless_of_case_and_slashes(folder):
    # 目錄連接登記成 D:\data\link，掃描路徑的大小寫與分隔符不同
    src = FakeWinSource(stats={"D:\\data\\link": JUNCTION})
    got = list(src.walk(folder))
    assert [e.kind for e in got] == ["symlink"]
    assert WINDOWS.same(got[0].path, "D:\\data\\link")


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
