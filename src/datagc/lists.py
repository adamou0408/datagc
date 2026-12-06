"""清單保存（伺服器本機檔案，30 天逾期）與 reclaim 紀錄。"""
from __future__ import annotations

import json
import os
import re
import secrets
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

LIST_TTL = timedelta(days=30)
_ID_RE = re.compile(r"^[0-9]{8}-[0-9a-f]{8}$")


class ListStore:
    def __init__(self, state_dir: str | os.PathLike, clock: Callable[[], datetime]):
        self.dir = Path(state_dir)
        self.lists_dir = self.dir / "lists"
        self.log_path = self.dir / "reclaim.log"
        self.clock = clock

    def save(self, data: dict) -> str:
        self.lists_dir.mkdir(parents=True, exist_ok=True)
        now = self.clock()
        while True:
            list_id = f"{now:%Y%m%d}-{secrets.token_hex(4)}"
            target = self.lists_dir / f"{list_id}.json"
            if not target.exists():
                break
        record = {"list_id": list_id, "created_at": now.isoformat(), **data}
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, target)
        return list_id

    def load(self, list_id: str) -> dict | None:
        """清單不存在、編號格式不對或已逾期 30 天都回 None。"""
        if not isinstance(list_id, str) or not _ID_RE.match(list_id):
            return None
        target = self.lists_dir / f"{list_id}.json"
        if not target.exists():
            return None
        record = json.loads(target.read_text(encoding="utf-8"))
        if self.clock() - datetime.fromisoformat(record["created_at"]) > LIST_TTL:
            return None
        return record

    def log(self, entry: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"time": self.clock().isoformat(), **entry}, ensure_ascii=False)
        with open(self.log_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
