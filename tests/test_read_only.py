"""不變式 1、10（R6，D-012）：程式中沒有任何刪除、移動、改名、寫入使用者檔案的呼叫。

靜態檢查 src/ 的原始碼：用語法樹找呼叫，再用文字比對補上 Win32 名稱等字串。
"""
import ast
import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"

# 呼叫這些方法或函式就會刪除、移動、改名、改內容或改屬性
FORBIDDEN_CALLS = {
    "remove", "unlink", "rmdir", "removedirs", "rmtree", "move", "rename", "renames",
    "truncate", "write_text", "write_bytes", "chmod", "lchmod", "chown", "lchown", "utime",
    "mkdir", "makedirs", "symlink", "link", "hardlink_to", "symlink_to", "touch", "copy",
    "copy2", "copyfile", "copytree", "mkfifo", "mknod",
}
# 只有在 os／shutil／pathlib 模組上才算（str.replace 之類不算）
FORBIDDEN_MODULE_CALLS = {("os", "replace"), ("os", "truncate"), ("os", "ftruncate"), ("os", "write")}
# 原始碼中不應出現的字串（任務單 T-004 列出的呼叫，以及 Win32 刪除／移動 API、搬到回收筒的套件）
FORBIDDEN_TEXT = [
    r"os\.remove", r"os\.unlink", r"unlink\(", r"rmdir", r"shutil\.rmtree", r"shutil\.move",
    r"os\.rename", r"os\.replace", r"DeleteFile", r"SetFileInformationByHandle", r"MoveFile",
    r"FILE_DISPOSITION", r"send2trash", r"SHFileOperation", r"IFileOperation", r"\bctypes\b",
]
WRITE_FLAGS = {"O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND"}


def _open_mode(call: ast.Call):
    for kw in call.keywords:
        if kw.arg == "mode":
            return kw.value
    return call.args[1] if len(call.args) > 1 else None


def violations(source: str, name: str = "<src>") -> list[str]:
    found = []
    tree = ast.parse(source, name)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        attr = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else None
        owner = f.value.id if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else None
        where = f"{name}:{node.lineno}"
        if attr in FORBIDDEN_CALLS:
            found.append(f"{where} 呼叫 {attr}()")
        if (owner, attr) in FORBIDDEN_MODULE_CALLS:
            found.append(f"{where} 呼叫 {owner}.{attr}()")
        if attr == "open" and owner == "os":
            names = {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}
            if names & WRITE_FLAGS:
                found.append(f"{where} os.open 帶寫入旗標 {sorted(names & WRITE_FLAGS)}")
        elif attr == "open":
            mode = _open_mode(node)
            if mode is not None and not (isinstance(mode, ast.Constant) and isinstance(mode.value, str)):
                found.append(f"{where} open() 的模式不是固定字串，無法確認唯讀")
            elif mode is not None and set(mode.value) & set("wax+"):
                found.append(f"{where} open() 以寫入模式 {mode.value!r} 開檔")
    for pattern in FORBIDDEN_TEXT:
        for m in re.finditer(pattern, source):
            found.append(f"{name}:{source.count(chr(10), 0, m.start()) + 1} 出現 {pattern}")
    return found


def test_src_has_no_delete_move_or_write_calls():
    files = sorted(SRC.rglob("*.py"))
    assert files, "找不到 src/ 的原始碼"
    found = [v for p in files for v in violations(p.read_text(encoding="utf-8"), str(p.relative_to(SRC)))]
    assert found == []


@pytest.mark.parametrize("snippet", [
    "import os\nos.remove(p)", "import os\nos.unlink(p, dir_fd=fd)", "from pathlib import Path\nPath(p).unlink()",
    "import shutil\nshutil.rmtree(p)", "import shutil\nshutil.move(a, b)", "import os\nos.rename(a, b)",
    "import os\nos.replace(a, b)", "p.rmdir()", "open(p, 'w')", "open(p, mode='a')", "open(p, 'r+b')",
    "open(p, m)", "import os\nos.open(p, os.O_WRONLY | os.O_CREAT)", "p.write_text('x')",
    "k.SetFileInformationByHandle(h, 4, d, 1)", "k.DeleteFileW(p)",
])
def test_static_check_catches_each_kind_of_write(snippet):
    # 檢查本身要能抓到，否則上一個測試可能空過
    assert violations(snippet)


@pytest.mark.parametrize("snippet", [
    "open(p)", "open(p, 'rb')", "open(p, encoding='utf-8')", "import os\nos.open(p, os.O_RDONLY)",
    "s.replace('a', 'b')", "os.scandir(d)", "os.lstat(p)",
])
def test_static_check_allows_reading(snippet):
    assert violations(snippet) == []
