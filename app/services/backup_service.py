"""数据备份与恢复（v1.0）。

- 手动备份 / 自动备份：SQLite backup API 安全复制 + settings + metadata.json
  打包为 zip，绝不包含日志、缓存或项目文件；
- 恢复：校验 zip → 先创建当前数据的回滚备份 → 替换数据文件 → 重跑
  migration；失败时尽量回滚到恢复前状态；
- 所有错误抛 BackupError，message 为可直接展示的中文。
"""
from __future__ import annotations

import json
import shutil
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from app import __version__
from app.config.paths import (
    DATABASE_FILE_NAME,
    SETTINGS_FILE_NAME,
    get_auto_backup_dir,
    get_manual_backup_dir,
)
from app.database.connection import Database, DatabaseError
from app.database.migrations import apply_migrations, get_current_version
from app.utils.logger import get_logger

logger = get_logger("services.backup_service")

APP_NAME = "Aure Schedule"
METADATA_FILE_NAME = "metadata.json"
BACKUP_PREFIX = "AureSchedule_backup_"
AUTO_BACKUP_INTERVAL_HOURS = 24
AUTO_BACKUP_KEEP = 7
# 恢复兼容下限：v0.9（schema 9）与接近当前 schema 的备份；更旧的拒绝
MIN_RESTORE_SCHEMA = 8

_DATETIME_FORMAT = "%Y-%m-%d %H:%M:%S"


class BackupError(Exception):
    """备份 / 恢复错误，message 为可直接展示给用户的中文。"""


@dataclass(frozen=True)
class BackupInfo:
    path: Path
    created_at: datetime
    size_bytes: int
    app_version: str
    kind: str          # manual / auto


def _system_now() -> datetime:
    return datetime.now().replace(microsecond=0)


class BackupService:
    def __init__(
        self,
        db: Database,
        settings_store,
        manual_dir: Path | None = None,
        auto_dir: Path | None = None,
        clock: Callable[[], datetime] | None = None,
        app_version: str = __version__,
    ):
        self._db = db
        self._settings = settings_store
        self._manual_dir = Path(manual_dir) if manual_dir else get_manual_backup_dir()
        self._auto_dir = Path(auto_dir) if auto_dir else get_auto_backup_dir()
        self._clock = clock or _system_now
        self._app_version = app_version
        self.last_auto_backup_error: str | None = None

    @property
    def manual_dir(self) -> Path:
        return self._manual_dir

    @property
    def auto_dir(self) -> Path:
        return self._auto_dir

    # ---------- 创建备份 ----------

    def _unique_path(self, directory: Path, stamp: str) -> Path:
        base = f"{BACKUP_PREFIX}{stamp}"
        candidate = directory / f"{base}.zip"
        counter = 1
        while candidate.exists():
            candidate = directory / f"{base}_{counter}.zip"
            counter += 1
        return candidate

    def create_backup(self, kind: str = "manual") -> Path:
        """创建一次备份；返回 zip 路径。不改变任何任务数据。"""
        if not self._db.path.exists():
            raise BackupError("找不到数据库文件，无法创建备份。")
        now = self._clock()
        directory = self._auto_dir if kind == "auto" else self._manual_dir
        directory.mkdir(parents=True, exist_ok=True)
        target = self._unique_path(directory, now.strftime("%Y%m%d_%H%M%S"))
        try:
            schema_version = get_current_version(self._db)
        except DatabaseError:
            schema_version = None
        contains = ["database"]
        metadata = {
            "app_name": APP_NAME,
            "app_version": self._app_version,
            "created_at": now.strftime(_DATETIME_FORMAT),
            "database_schema_version": schema_version,
            "kind": kind,
            "contains": contains,
        }
        try:
            with tempfile.TemporaryDirectory() as tmp:
                db_copy = Path(tmp) / DATABASE_FILE_NAME
                # SQLite backup API：运行中也能得到一致副本
                self._db.backup_to(db_copy)
                with zipfile.ZipFile(
                    target, "w", compression=zipfile.ZIP_DEFLATED
                ) as bundle:
                    bundle.write(db_copy, DATABASE_FILE_NAME)
                    settings_path = Path(self._settings.path)
                    if settings_path.exists():
                        contains.append("settings")
                        bundle.write(settings_path, SETTINGS_FILE_NAME)
                    bundle.writestr(
                        METADATA_FILE_NAME,
                        json.dumps(metadata, ensure_ascii=False, indent=2),
                    )
        except (OSError, DatabaseError, zipfile.BadZipFile) as exc:
            target.unlink(missing_ok=True)
            message = (
                str(exc) if isinstance(exc, DatabaseError)
                else "创建备份失败，请检查磁盘空间与权限。"
            )
            logger.exception("创建备份失败: %s", target)
            raise BackupError(message) from exc
        logger.info("已创建%s备份: %s", "自动" if kind == "auto" else "手动", target)
        return target

    # ---------- 备份列表 ----------

    def list_backups(self, limit: int = 5) -> list[BackupInfo]:
        """最近备份（手动 + 自动合并），按创建时间倒序。"""
        results: list[BackupInfo] = []
        for directory, kind in (
            (self._manual_dir, "manual"), (self._auto_dir, "auto"),
        ):
            if not directory.is_dir():
                continue
            for path in directory.glob("*.zip"):
                results.append(self._read_info(path, kind))
        results.sort(key=lambda info: info.created_at, reverse=True)
        return results[:limit]

    def _read_info(self, path: Path, kind: str) -> BackupInfo:
        created = datetime.fromtimestamp(int(path.stat().st_mtime))
        version = "?"
        try:
            with zipfile.ZipFile(path) as bundle:
                metadata = json.loads(bundle.read(METADATA_FILE_NAME))
            version = str(metadata.get("app_version", "?"))
            created = datetime.strptime(
                metadata["created_at"], _DATETIME_FORMAT
            )
        except (OSError, KeyError, ValueError, zipfile.BadZipFile):
            pass  # 无法读取元数据时退回文件时间
        return BackupInfo(
            path=path,
            created_at=created,
            size_bytes=path.stat().st_size,
            app_version=version,
            kind=kind,
        )

    # ---------- 自动备份 ----------

    def auto_backup_if_due(self, now: datetime | None = None) -> Path | None:
        """启动时调用：开关开启且距上次超过 24 小时才备份。

        失败绝不抛出（不阻止应用启动），错误记录在
        last_auto_backup_error 与日志中。返回本次备份路径或 None。
        """
        self.last_auto_backup_error = None
        try:
            if not self._settings.get_auto_backup_enabled():
                return None
            now = now if now is not None else self._clock()
            last_raw = self._settings.get_last_auto_backup_at()
            if last_raw:
                try:
                    last = datetime.strptime(last_raw, _DATETIME_FORMAT)
                    due = now - last >= timedelta(
                        hours=AUTO_BACKUP_INTERVAL_HOURS
                    )
                except ValueError:
                    due = True
                if not due:
                    return None
            path = self.create_backup(kind="auto")
            self._settings.set_last_auto_backup_at(
                now.strftime(_DATETIME_FORMAT)
            )
            self._prune_auto_backups()
            return path
        except BackupError as exc:
            self.last_auto_backup_error = str(exc)
            logger.warning("自动备份失败：%s", exc)
            return None
        except Exception:
            self.last_auto_backup_error = "自动备份失败，详见日志。"
            logger.exception("自动备份出现未预期错误")
            return None

    def _prune_auto_backups(self) -> None:
        """自动备份最多保留最近 AUTO_BACKUP_KEEP 个（不动手动备份）。"""
        backups = sorted(
            self._auto_dir.glob("*.zip"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for stale in backups[AUTO_BACKUP_KEEP:]:
            try:
                stale.unlink()
                logger.info("清理过期自动备份: %s", stale)
            except OSError:
                logger.warning("无法清理自动备份: %s", stale)


class RestoreService:
    def __init__(self, db: Database, settings_store,
                 backup_service: BackupService):
        self._db = db
        self._settings = settings_store
        self._backups = backup_service

    # ---------- 校验 ----------

    def validate_backup(self, zip_path: Path | str) -> dict:
        """校验备份文件；通过返回 metadata，不通过抛 BackupError。"""
        zip_path = Path(zip_path)
        if not zip_path.is_file() or not zipfile.is_zipfile(zip_path):
            raise BackupError("所选文件不是有效的备份压缩包。")
        with zipfile.ZipFile(zip_path) as bundle:
            names = set(bundle.namelist())
            if METADATA_FILE_NAME not in names:
                raise BackupError(
                    "该文件缺少备份元数据，可能不是 Aure Schedule 备份。"
                )
            try:
                metadata = json.loads(bundle.read(METADATA_FILE_NAME))
            except (ValueError, UnicodeDecodeError):
                raise BackupError(
                    "备份元数据损坏，无法安全恢复。"
                ) from None
            if metadata.get("app_name") != APP_NAME:
                raise BackupError(
                    "该文件缺少备份元数据，可能不是 Aure Schedule 备份。"
                )
            if DATABASE_FILE_NAME not in names:
                raise BackupError("该备份不包含数据库文件，无法恢复。")
        schema = metadata.get("database_schema_version")
        if not isinstance(schema, int):
            raise BackupError("该备份版本过旧或结构不完整，无法安全恢复。")
        current = get_current_version(self._db)
        if schema < MIN_RESTORE_SCHEMA:
            raise BackupError("该备份版本过旧或结构不完整，无法安全恢复。")
        if schema > current:
            raise BackupError(
                "该备份来自更新版本的 Aure Schedule，当前版本无法恢复。"
            )
        return metadata

    # ---------- 恢复 ----------

    def restore_backup(self, zip_path: Path | str) -> Path:
        """恢复备份；返回恢复前自动创建的回滚备份路径。

        流程：校验 → 创建回滚备份 → 关库替换数据文件（含 settings）
        → 重连并跑 migration。失败时尽量回滚到恢复前数据。
        不删除任何旧备份。
        """
        zip_path = Path(zip_path)
        self.validate_backup(zip_path)
        # 恢复前先把当前数据备份为回滚点（放手动目录，不参与自动清理）
        rollback = self._backups.create_backup(kind="manual")
        try:
            self._apply_zip(zip_path)
            logger.info("备份恢复成功: %s（回滚点 %s）", zip_path, rollback)
            return rollback
        except Exception as first_error:
            logger.exception("恢复失败，尝试回滚: %s", zip_path)
            try:
                self._apply_zip(rollback)
                raise BackupError(
                    "恢复失败，已回滚到恢复前的数据。备份文件可能已损坏。"
                ) from first_error
            except BackupError:
                raise
            except Exception as rollback_error:
                logger.exception("回滚也失败")
                raise BackupError(
                    "恢复失败且回滚未完全成功，请勿继续操作，"
                    f"可手动使用回滚备份：{rollback}"
                ) from rollback_error

    def _apply_zip(self, zip_path: Path) -> None:
        """替换数据库（与 settings）并重跑 migration；调用方负责回滚。"""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            with zipfile.ZipFile(zip_path) as bundle:
                bundle.extract(DATABASE_FILE_NAME, tmp_dir)
                has_settings = SETTINGS_FILE_NAME in bundle.namelist()
                if has_settings:
                    bundle.extract(SETTINGS_FILE_NAME, tmp_dir)
            self._db.close()
            self._db.path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(tmp_dir / DATABASE_FILE_NAME, self._db.path)
            if has_settings:
                settings_path = Path(self._settings.path)
                settings_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(tmp_dir / SETTINGS_FILE_NAME, settings_path)
        self._db.connect()
        apply_migrations(self._db)
