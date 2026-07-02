"""SQLite 连接统一封装。

- 所有数据库访问都经过 Database 类，禁止业务代码直接 import sqlite3。
- 写操作统一走 transaction() 上下文，出错自动回滚并写日志。
- 对外抛出 DatabaseError，携带简洁中文信息，不向用户暴露底层堆栈。
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Sequence

from app.utils.logger import get_logger

logger = get_logger("database.connection")

_GENERIC_ERROR_MESSAGE = "数据库操作失败，请稍后重试。"


class DatabaseError(Exception):
    """数据库层错误，message 为可直接展示给用户的简洁中文。"""


class Database:
    """单连接 SQLite 封装（v0.1 为单线程 GUI 应用，单连接足够）。"""

    def __init__(self, db_path: Path | str):
        self._path = Path(db_path)
        self._conn: sqlite3.Connection | None = None

    @property
    def path(self) -> Path:
        return self._path

    def connect(self) -> None:
        if self._conn is not None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self._path))
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON")
            self._conn = conn
            logger.info("数据库已连接: %s", self._path)
        except (OSError, sqlite3.Error):
            logger.exception("打开数据库失败: %s", self._path)
            raise DatabaseError("无法打开本地数据库，请检查磁盘权限。") from None

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None
            logger.info("数据库连接已关闭: %s", self._path)

    def _require_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise DatabaseError("数据库尚未连接。")
        return self._conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """写操作事务：成功提交，失败回滚并记录日志。"""
        conn = self._require_conn()
        try:
            yield conn
            conn.commit()
        except sqlite3.Error as exc:
            conn.rollback()
            logger.exception("数据库事务失败，已回滚")
            raise DatabaseError(_GENERIC_ERROR_MESSAGE) from exc
        except Exception:
            conn.rollback()
            raise

    def query_all(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        conn = self._require_conn()
        try:
            return conn.execute(sql, params).fetchall()
        except sqlite3.Error as exc:
            logger.exception("查询失败: %s", sql)
            raise DatabaseError(_GENERIC_ERROR_MESSAGE) from exc

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Row | None:
        conn = self._require_conn()
        try:
            return conn.execute(sql, params).fetchone()
        except sqlite3.Error as exc:
            logger.exception("查询失败: %s", sql)
            raise DatabaseError(_GENERIC_ERROR_MESSAGE) from exc
