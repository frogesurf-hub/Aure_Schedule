"""v1.0 备份 / 恢复：BackupService 与 RestoreService。"""
from __future__ import annotations

import json
import zipfile
from datetime import datetime, timedelta

import pytest

from app import __version__
from app.config.paths import DATABASE_FILE_NAME, SETTINGS_FILE_NAME
from app.config.settings import SettingsStore
from app.database.migrations import MIGRATIONS, get_current_version
from app.services.backup_service import (
    AUTO_BACKUP_KEEP,
    BackupError,
    BackupService,
    RestoreService,
)

NOW = datetime(2026, 7, 15, 12, 0, 0)


@pytest.fixture
def settings(tmp_path):
    store = SettingsStore(tmp_path / "settings" / "settings.json")
    store.set_ui_scale_percent(125)   # 确保 settings 文件存在
    return store


@pytest.fixture
def clock_box():
    return {"now": NOW}


@pytest.fixture
def backups(db, settings, tmp_path, clock_box):
    return BackupService(
        db, settings,
        manual_dir=tmp_path / "backups" / "manual",
        auto_dir=tmp_path / "backups" / "auto",
        clock=lambda: clock_box["now"],
    )


@pytest.fixture
def restorer(db, settings, backups):
    return RestoreService(db, settings, backups)


# ---------- 手动备份 ----------

def test_manual_backup_contains_expected_files(backups, service):
    service.create_task("备份前任务", due_date=NOW.date())
    path = backups.create_backup(kind="manual")
    assert path.exists()
    assert path.name.startswith("AureSchedule_backup_20260715_120000")
    assert path.suffix == ".zip"
    with zipfile.ZipFile(path) as bundle:
        names = set(bundle.namelist())
        assert DATABASE_FILE_NAME in names
        assert SETTINGS_FILE_NAME in names
        assert "metadata.json" in names
        # 不包含日志 / 缓存
        assert not any("log" in n.lower() for n in names)
        assert not any("cache" in n.lower() for n in names)
        metadata = json.loads(bundle.read("metadata.json"))
    assert metadata["app_name"] == "Aure Schedule"
    assert metadata["app_version"] == __version__ == "1.4.1"
    assert metadata["database_schema_version"] == max(item.version for item in MIGRATIONS)
    assert "database" in metadata["contains"]
    assert "settings" in metadata["contains"]


def test_backup_missing_database_fails_clearly(settings, tmp_path):
    from app.database.connection import Database

    ghost = Database(tmp_path / "not_exist" / "ghost.db")
    service = BackupService(
        ghost, settings,
        manual_dir=tmp_path / "m", auto_dir=tmp_path / "a",
        clock=lambda: NOW,
    )
    with pytest.raises(BackupError) as exc:
        service.create_backup()
    assert "找不到数据库文件" in str(exc.value)


def test_backup_does_not_change_tasks(backups, service):
    task = service.create_task("不被改动", due_date=NOW.date())
    before = service.get_task(task.id)
    backups.create_backup()
    after = service.get_task(task.id)
    assert after.updated_at == before.updated_at
    assert after.title == before.title


def test_list_backups_sorted_and_limited(backups, clock_box):
    for offset in range(6):
        clock_box["now"] = NOW + timedelta(minutes=offset)
        backups.create_backup(kind="manual")
    infos = backups.list_backups(limit=5)
    assert len(infos) == 5
    stamps = [info.created_at for info in infos]
    assert stamps == sorted(stamps, reverse=True)   # 最新在前
    assert stamps[0] == NOW + timedelta(minutes=5)
    assert all(info.app_version == "1.4.1" for info in infos)
    assert all(info.size_bytes > 0 for info in infos)


# ---------- 自动备份 ----------

def test_auto_backup_triggers_after_24h(backups, settings, clock_box):
    first = backups.auto_backup_if_due()
    assert first is not None                        # 从未备份过 -> 触发
    assert settings.get_last_auto_backup_at() == "2026-07-15 12:00:00"
    # 未满 24 小时不触发
    clock_box["now"] = NOW + timedelta(hours=23)
    assert backups.auto_backup_if_due() is None
    # 超过 24 小时触发
    clock_box["now"] = NOW + timedelta(hours=25)
    second = backups.auto_backup_if_due()
    assert second is not None and second != first


def test_auto_backup_keeps_recent_seven(backups, clock_box):
    for day in range(AUTO_BACKUP_KEEP + 3):
        clock_box["now"] = NOW + timedelta(days=day)
        assert backups.auto_backup_if_due() is not None
    remaining = list(backups.auto_dir.glob("*.zip"))
    assert len(remaining) == AUTO_BACKUP_KEEP


def test_auto_backup_disabled_does_nothing(backups, settings):
    settings.set_auto_backup_enabled(False)
    assert backups.auto_backup_if_due() is None
    assert list(backups.auto_dir.glob("*.zip")) == []
    assert settings.get_last_auto_backup_at() is None


def test_auto_backup_failure_recorded_not_raised(settings, tmp_path):
    from app.database.connection import Database

    ghost = Database(tmp_path / "none" / "ghost.db")
    service = BackupService(
        ghost, settings,
        manual_dir=tmp_path / "m", auto_dir=tmp_path / "a",
        clock=lambda: NOW,
    )
    assert service.auto_backup_if_due() is None     # 不抛出
    assert service.last_auto_backup_error
    assert "找不到数据库文件" in service.last_auto_backup_error


# ---------- 恢复 ----------

def test_restore_valid_backup_and_rollback_point(
    backups, restorer, service, db
):
    keep = service.create_task("备份时存在", due_date=NOW.date())
    backup_path = backups.create_backup()
    later = service.create_task("备份后新增", due_date=NOW.date())
    manual_before = len(list(backups.manual_dir.glob("*.zip")))

    rollback = restorer.restore_backup(backup_path)
    # 恢复前自动创建了回滚备份（不删除旧备份）
    assert rollback.exists()
    assert len(list(backups.manual_dir.glob("*.zip"))) == manual_before + 1
    # 数据回到备份时状态
    assert service.get_task(keep.id) is not None
    assert service.get_task(later.id) is None
    # 恢复后 migration 已执行
    assert get_current_version(db) == max(item.version for item in MIGRATIONS)


def test_restore_rejects_plain_zip(restorer, tmp_path):
    fake = tmp_path / "fake.zip"
    with zipfile.ZipFile(fake, "w") as bundle:
        bundle.writestr("hello.txt", "hi")
    with pytest.raises(BackupError) as exc:
        restorer.validate_backup(fake)
    assert "缺少备份元数据" in str(exc.value)


def test_restore_rejects_non_zip(restorer, tmp_path):
    plain = tmp_path / "notzip.zip"
    plain.write_text("not a zip", encoding="utf-8")
    with pytest.raises(BackupError) as exc:
        restorer.validate_backup(plain)
    assert "不是有效的备份压缩包" in str(exc.value)


def _make_backup_zip(path, metadata, include_db: bool = True):
    with zipfile.ZipFile(path, "w") as bundle:
        bundle.writestr("metadata.json", json.dumps(metadata))
        if include_db:
            bundle.writestr(DATABASE_FILE_NAME, b"placeholder")


def test_restore_rejects_missing_database(restorer, tmp_path):
    bad = tmp_path / "nodb.zip"
    _make_backup_zip(
        bad,
        {"app_name": "Aure Schedule", "database_schema_version": 9},
        include_db=False,
    )
    with pytest.raises(BackupError) as exc:
        restorer.validate_backup(bad)
    assert "不包含数据库文件" in str(exc.value)


def test_restore_rejects_too_old_schema(restorer, tmp_path):
    old = tmp_path / "old.zip"
    _make_backup_zip(
        old, {"app_name": "Aure Schedule", "database_schema_version": 5}
    )
    with pytest.raises(BackupError) as exc:
        restorer.validate_backup(old)
    assert "版本过旧或结构不完整" in str(exc.value)


def test_restore_rejects_newer_schema(restorer, tmp_path):
    newer = tmp_path / "newer.zip"
    _make_backup_zip(
        newer, {"app_name": "Aure Schedule", "database_schema_version": 99}
    )
    with pytest.raises(BackupError) as exc:
        restorer.validate_backup(newer)
    assert "更新版本" in str(exc.value)


def test_restore_failure_rolls_back(backups, restorer, service, db, tmp_path):
    """备份 zip 校验通过但数据库损坏时：恢复失败并回滚到原数据。"""
    keep = service.create_task("原数据", due_date=NOW.date())
    corrupted = tmp_path / "corrupted.zip"
    _make_backup_zip(
        corrupted,
        {"app_name": "Aure Schedule", "database_schema_version": 9},
        include_db=True,   # 数据库内容是无效字节
    )
    with pytest.raises(BackupError) as exc:
        restorer.restore_backup(corrupted)
    assert "已回滚" in str(exc.value)
    # 原数据仍在，数据库可用
    assert service.get_task(keep.id) is not None
    assert db.quick_check()
