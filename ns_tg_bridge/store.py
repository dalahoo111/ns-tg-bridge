"""落盘存储：SQLite 键值表 + Fernet 字段级加密。

- NodeSeek Cookie、Bot Token 等密钥一律加密后入库；库文件与主密钥均为 0600。
- 主密钥只在首次启动时生成。密钥文件丢失而库里已有密文时拒绝启动，不会静默换新密钥。
"""

from __future__ import annotations

import logging
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet, InvalidToken

SHANGHAI = ZoneInfo("Asia/Shanghai")
SCHEMA = "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)"

log = logging.getLogger(__name__)


def now_str() -> str:
    return datetime.now(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")


class Store:
    def __init__(self, db_path: str | os.PathLike[str], key_path: str | os.PathLike[str]) -> None:
        self.db_path, self.key_path = Path(db_path), Path(key_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.fernet = Fernet(self._load_or_create_key())
        with self._db() as conn:
            conn.execute(SCHEMA)
        os.chmod(self.db_path, 0o600)

    @classmethod
    def open(cls, data_dir: str | os.PathLike[str]) -> "Store":
        return cls(Path(data_dir) / "bridge.db", Path(data_dir) / "master.key")

    def _load_or_create_key(self) -> bytes:
        if self.key_path.exists():
            raw = self.key_path.read_bytes().strip()
            if raw:
                return raw
        if self._db_has_ciphertext():
            raise RuntimeError(f"主密钥 {self.key_path} 不存在或为空，但 {self.db_path} 里已有密文。"
                               "请恢复原密钥文件；换新密钥会让已保存的 Cookie / Token 全部解不开。")
        key = Fernet.generate_key()
        self.key_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(key)
        return key

    def _db_has_ciphertext(self) -> bool:
        if not self.db_path.exists():
            return False
        conn = sqlite3.connect(self.db_path, timeout=15)
        try:
            # Fernet 密文固定以 gAAAA 开头
            return conn.execute("SELECT 1 FROM settings WHERE value LIKE 'gAAAA%' LIMIT 1").fetchone() is not None
        except sqlite3.Error:
            return False
        finally:
            conn.close()

    @contextmanager
    def _db(self):
        """每次操作自建连接并在退出时关闭（sqlite3 的 with conn 只提交、不关闭，长期轮询会堆积句柄）。"""
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def get(self, key: str, default: str | None = None) -> str | None:
        with self._db() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set(self, key: str, value: str) -> None:
        with self._db() as conn:
            conn.execute("INSERT INTO settings(key, value) VALUES(?, ?) "
                         "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))

    def get_secret(self, key: str) -> str:
        raw = self.get(key)
        if not raw:
            return ""
        try:
            return self.fernet.decrypt(raw.encode()).decode("utf-8")
        except (InvalidToken, ValueError) as exc:
            log.warning("解密 %s 失败：%s", key, type(exc).__name__)
            return ""

    def set_secret(self, key: str, value: str) -> None:
        if value:
            self.set(key, self.fernet.encrypt(value.encode()).decode())
        else:
            with self._db() as conn:
                conn.execute("DELETE FROM settings WHERE key=?", (key,))
