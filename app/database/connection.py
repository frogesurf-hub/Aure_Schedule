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
        self._savepoint_serial = 0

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

    @property
    def is_connected(self) -> bool:
        return self._conn is not None

    def backup_to(self, destination: Path | str) -> None:
        """用 SQLite backup API 安全复制到目标文件（运行中也一致）。"""
        destination = Path(destination)
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            if self._conn is not None:
                target = sqlite3.connect(str(destination))
                try:
                    self._conn.backup(target)
                finally:
                    target.close()
            else:
                # 未连接：直接以只读方式打开源文件再备份
                source = sqlite3.connect(str(self._path))
                target = sqlite3.connect(str(destination))
                try:
                    source.backup(target)
                finally:
                    target.close()
                    source.close()
            logger.info("数据库已备份到: %s", destination)
        except (OSError, sqlite3.Error) as exc:
            logger.exception("数据库备份失败: %s", destination)
            raise DatabaseError("数据库备份失败，请检查磁盘空间与权限。") from exc

    def quick_check(self) -> bool:
        """轻量完整性检查（PRAGMA quick_check）；异常视为不通过。"""
        try:
            row = self._require_conn().execute("PRAGMA quick_check").fetchone()
            return bool(row) and str(row[0]).lower() == "ok"
        except (sqlite3.Error, DatabaseError):
            logger.exception("数据库完整性检查失败")
            return False

    def _require_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise DatabaseError("数据库尚未连接。")
        return self._conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Run writes in an explicit transaction, including schema DDL."""
        conn = self._require_conn()
        savepoint = None
        try:
            if conn.in_transaction:
                self._savepoint_serial += 1
                savepoint = f"aure_nested_{self._savepoint_serial}"
                conn.execute(f"SAVEPOINT {savepoint}")
            else:
                # sqlite3 does not automatically BEGIN for every DDL
                # statement. An explicit BEGIN keeps migrations atomic.
                conn.execute("BEGIN")
            yield conn
            if savepoint is not None:
                conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            else:
                conn.commit()
        except sqlite3.Error as exc:
            if savepoint is not None:
                conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            else:
                conn.rollback()
            logger.exception("数据库事务失败，已回滚")
            raise DatabaseError(_GENERIC_ERROR_MESSAGE) from exc
        except Exception:
            if savepoint is not None:
                conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
                conn.execute(f"RELEASE SAVEPOINT {savepoint}")
            else:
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
