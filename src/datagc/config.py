"""設定檔：允許範圍與清單保存位置。外部輸入在這裡驗證一次。"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

DEFAULT_STATE_DIR = Path.home() / ".local" / "state" / "datagc"


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    allowed_folders: tuple[str, ...] = ()
    state_dir: Path = DEFAULT_STATE_DIR


def normalize(path: str) -> str:
    return os.path.normpath(path)


def within(path: str, roots) -> bool:
    return any(path == r or path.startswith(r.rstrip("/") + "/") for r in roots)


def load_config(path: str | os.PathLike | None) -> Config:
    """讀 TOML 設定檔。檔案不存在或沒有 allowed_folders 時，允許範圍為空（所有掃描都拒絕）。"""
    if path is None or not os.path.exists(path):
        return Config()
    with open(path, "rb") as f:
        data = tomllib.load(f)
    folders = data.get("allowed_folders", [])
    if not isinstance(folders, list) or not all(isinstance(x, str) for x in folders):
        raise ConfigError("allowed_folders 必須是字串清單")
    for x in folders:
        if not os.path.isabs(x):
            raise ConfigError(f"allowed_folders 必須是絕對路徑：{x}")
    state_dir = data.get("state_dir", str(DEFAULT_STATE_DIR))
    if not isinstance(state_dir, str):
        raise ConfigError("state_dir 必須是字串")
    return Config(allowed_folders=tuple(normalize(x) for x in folders), state_dir=Path(state_dir))
