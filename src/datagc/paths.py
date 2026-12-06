"""路徑規則（純函式）：正規化、允許範圍比對、逐段上層。Linux 用 posixpath，Windows 用 ntpath。

兩種規則都可在任何平台上呼叫，平台相依的判斷因此能在 Linux 上測。
"""
from __future__ import annotations

import ntpath
import os
import posixpath
from types import ModuleType


class PathRules:
    def __init__(self, pm: ModuleType):
        self.pm = pm
        self.sep = pm.sep

    def normalize(self, path: str) -> str:
        """Windows 會把 `/` 換成 `\\`、合併重複分隔字元並解開 `..`。"""
        return self.pm.normpath(path)

    def key(self, path: str) -> str:
        """比對用的形式：Windows 不分大小寫。"""
        return self.pm.normcase(self.pm.normpath(path))

    def same(self, a: str, b: str) -> bool:
        return self.key(a) == self.key(b)

    def within(self, path: str, roots) -> bool:
        p = self.key(path)
        for r in roots:
            r = self.key(r)
            if p == r or p.startswith(r.rstrip(self.sep) + self.sep):
                return True
        return False

    def isabs(self, path: str) -> bool:
        if self.pm is ntpath:
            # 不用 ntpath.isabs：Python 3.11／3.12 把 "/data" 當絕對路徑（3.13 才改）。
            # Windows 要有磁碟代號（或 UNC）且從根開始。
            drive, rest = ntpath.splitdrive(path)
            return bool(drive) and rest[:1] in ("\\", "/")
        return self.pm.isabs(path)

    def dirname(self, path: str) -> str:
        return self.pm.dirname(path)

    def prefixes(self, path: str) -> list[str]:
        """絕對路徑由上往下的每一層（不含根本身）。例：D:\\a\\b → [D:\\a, D:\\a\\b]。"""
        drive, tail = self.pm.splitdrive(self.pm.normpath(path))
        cur = drive
        if tail.startswith(self.sep):
            cur += self.sep
        out = []
        for part in tail.split(self.sep):
            if part:
                cur = self.pm.join(cur, part)
                out.append(cur)
        return out


POSIX = PathRules(posixpath)
WINDOWS = PathRules(ntpath)
NATIVE = WINDOWS if os.name == "nt" else POSIX
