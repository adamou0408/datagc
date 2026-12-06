"""設定檔：允許範圍。外部輸入在這裡驗證一次。"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass

from .paths import NATIVE, PathRules


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    allowed_folders: tuple[str, ...] = ()


def load_config(path: str | os.PathLike | None, rules: PathRules = NATIVE) -> Config:
    """讀 TOML 設定檔。檔案不存在或沒有 allowed_folders 時，允許範圍為空（所有掃描都拒絕）。
    rules 決定路徑規則（預設依執行平台；Windows 接受 `D:\\`、`D:/data`）。"""
    if path is None or not os.path.exists(path):
        return Config()
    with open(path, "rb") as f:
        raw = f.read()
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
        hint = ""
        if b"\\" in raw:
            # 雙引號字串裡的反斜線是跳脫字元："D:\data" 的 \d 不合法、"D:\" 的 \" 讓字串沒結束
            hint = ("；Windows 路徑請用單引號（例：allowed_folders = ['D:\\data']），"
                    "或在雙引號內把反斜線寫成兩個（\"D:\\\\data\"）")
        raise ConfigError(f"設定檔 {path} 不是有效的 TOML：{e}{hint}") from e
    folders = data.get("allowed_folders", [])
    if not isinstance(folders, list) or not all(isinstance(x, str) for x in folders):
        raise ConfigError("allowed_folders 必須是字串清單")
    for x in folders:
        if not rules.isabs(x):
            raise ConfigError(f"allowed_folders 必須是絕對路徑：{x}")
    return Config(allowed_folders=tuple(rules.normalize(x) for x in folders))
