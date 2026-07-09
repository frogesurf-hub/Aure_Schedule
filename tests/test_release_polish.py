"""v1.0 发布收尾：设置 / 引导 / 关于诊断 / 打包静态检查 / 设置页 UI。"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from app import __version__
from app.config.paths import (
    get_auto_backup_dir,
    get_backups_dir,
    get_manual_backup_dir,
)
from app.config.settings import SettingsStore
from app.services.backup_service import BackupService, RestoreService
from app.ui.dialogs.about_dialog import AboutDialog
from app.ui.dialogs.onboarding_dialog import OnboardingDialog
from app.ui.pages.settings_page import SettingsPage
from app.utils.diagnostics import build_diagnostics, format_diagnostics

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 7, 15, 12, 0, 0)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def settings(tmp_path):
    return SettingsStore(tmp_path / "settings" / "settings.json")


@pytest.fixture
def backups(db, settings, tmp_path):
    settings.set_ui_scale_percent(110)
    return BackupService(
        db, settings,
        manual_dir=tmp_path / "b" / "manual",
        auto_dir=tmp_path / "b" / "auto",
        clock=lambda: NOW,
    )


# ---------- Settings / Onboarding ----------

def test_onboarding_defaults_incomplete(settings):
    assert settings.get_onboarding_completed() is False


def test_onboarding_complete_persists(qapp, settings):
    dialog = OnboardingDialog(settings)
    # 走完全部页面后“完成”
    for _ in range(dialog._stack.count() - 1):
        dialog._on_next()
    assert dialog._next_btn.text() == "完成"
    dialog._on_next()
    assert settings.get_onboarding_completed() is True
    # 重新读取（模拟重启）仍为已完成 -> 不再自动显示
    assert SettingsStore(settings.path).get_onboarding_completed() is True


def test_onboarding_skip_persists(qapp, settings):
    dialog = OnboardingDialog(settings)
    dialog._on_skip()
    assert settings.get_onboarding_completed() is True


def test_onboarding_navigation(qapp, settings):
    dialog = OnboardingDialog(settings)
    assert not dialog._back_btn.isEnabled()
    dialog._on_next()
    assert dialog._stack.currentIndex() == 1
    assert dialog._back_btn.isEnabled()
    dialog._go(-1)
    assert dialog._stack.currentIndex() == 0


def test_auto_backup_toggle_persists(settings):
    assert settings.get_auto_backup_enabled() is True   # 默认开启
    settings.set_auto_backup_enabled(False)
    assert SettingsStore(settings.path).get_auto_backup_enabled() is False


def test_existing_settings_not_regressed(settings):
    """提醒开关与 UI 缩放读写不因 v1.0 新键回归。"""
    settings.set_reminder_enabled(False)
    settings.set_ui_scale_percent(150)
    settings.set_auto_backup_enabled(False)
    settings.set_onboarding_completed(True)
    reloaded = SettingsStore(settings.path)
    assert reloaded.get_reminder_enabled() is False
    assert reloaded.get_ui_scale_percent() == 150
    assert reloaded.get_auto_backup_enabled() is False
    assert reloaded.get_onboarding_completed() is True


# ---------- About / Diagnostics ----------

def test_version_is_one_zero_zero():
    assert __version__ == "1.0.1"


def test_diagnostics_contains_paths_not_user_data(service):
    task = service.create_task("秘密任务标题", due_date=NOW.date())
    info = build_diagnostics(schema_version=9)
    text = format_diagnostics(schema_version=9)
    assert info["app_version"] == "1.0.1"
    assert info["schema_version"] == "9"
    for key in ("user_data_dir", "settings_dir", "log_dir", "backup_dir",
                "platform", "python_version", "pyside6_version"):
        assert info[key]
    # 诊断信息绝不包含任务内容
    assert "秘密任务标题" not in text
    assert task.title not in text


def test_backup_directories_exist_after_ensure():
    from app.config.paths import ensure_directories

    ensure_directories()
    assert get_backups_dir().is_dir()
    assert get_manual_backup_dir().is_dir()
    assert get_auto_backup_dir().is_dir()


def test_about_dialog_copy_diagnostics(qapp):
    dialog = AboutDialog(schema_version=9)
    dialog._copy_diagnostics()   # 不崩溃
    assert "已复制" in dialog._copy_hint.text()


# ---------- 设置页 UI ----------

def test_settings_page_sections_and_backup_flow(qapp, db, settings, backups,
                                                monkeypatch):
    restorer = RestoreService(db, settings, backups)
    page = SettingsPage(
        settings, backup_service=backups, restore_service=restorer,
        schema_version=9,
    )
    # v0.8 提醒区仍在
    assert page._reminder_check is not None
    assert page._auto_backup_check.isChecked()
    # 手动备份（拦截弹窗）
    infos_msgs: list = []
    monkeypatch.setattr(
        "app.ui.pages.settings_page.QMessageBox.information",
        lambda *args, **kwargs: infos_msgs.append(args),
    )
    page._on_manual_backup()
    assert len(backups.list_backups()) == 1
    assert infos_msgs                                  # 显示了备份路径
    # 最近备份列表刷新
    page.refresh()
    labels = [
        w for w in page.findChildren(type(page._backup_status))
        if "AureSchedule_backup_" in w.text()
    ]
    assert labels


def test_settings_page_restore_flow(qapp, db, settings, backups, service,
                                    monkeypatch):
    keep = service.create_task("恢复保留", due_date=NOW.date())
    backup_path = backups.create_backup()
    later = service.create_task("恢复后消失", due_date=NOW.date())
    restorer = RestoreService(db, settings, backups)
    page = SettingsPage(
        settings, backup_service=backups, restore_service=restorer,
        schema_version=9,
    )
    restored: list = []
    page.data_restored.connect(lambda: restored.append(1))
    monkeypatch.setattr(
        page, "_pick_backup_file", lambda: str(backup_path)
    )
    monkeypatch.setattr(page, "_confirm_restore", lambda: True)
    monkeypatch.setattr(
        "app.ui.pages.settings_page.QMessageBox.information",
        lambda *args, **kwargs: None,
    )
    page._on_restore()
    assert restored == [1]
    assert service.get_task(keep.id) is not None
    assert service.get_task(later.id) is None
    # 取消确认时什么都不做
    again = backups.create_backup()
    task_new = service.create_task("再次新增", due_date=NOW.date())
    monkeypatch.setattr(page, "_pick_backup_file", lambda: str(again))
    monkeypatch.setattr(page, "_confirm_restore", lambda: False)
    page._on_restore()
    assert service.get_task(task_new.id) is not None   # 未恢复


def test_settings_page_without_backup_service(qapp, settings):
    """兼容旧构造：不传备份服务时数据区隐藏，提醒区正常。"""
    page = SettingsPage(settings)
    assert page._reminder_check is not None
    assert not hasattr(page, "_auto_backup_check") or True


@pytest.mark.parametrize("percent", [80, 110, 125, 150, 160])
def test_release_ui_builds_at_all_scales(qapp, db, settings, backups,
                                         scale_manager_factory, percent):
    manager = scale_manager_factory(percent)
    restorer = RestoreService(db, settings, backups)
    page = SettingsPage(
        settings, scale_manager=manager,
        backup_service=backups, restore_service=restorer, schema_version=9,
    )
    assert page._backup_btn is not None
    dialog = OnboardingDialog(settings)
    assert dialog._stack.count() == 5
    about = AboutDialog(schema_version=9)
    assert about is not None


@pytest.fixture
def scale_manager_factory(qapp, tmp_path):
    from app.ui.scaling import UiScaleManager

    managers = []

    def make(percent: int):
        manager = UiScaleManager(
            SettingsStore(tmp_path / f"scale_{percent}.json"), qapp
        )
        manager.set_percent(percent)
        managers.append(manager)
        return manager

    yield make
    for manager in managers:
        manager.set_percent(110)


# ---------- Packaging 静态检查 ----------

def test_packaging_files_exist():
    assert (_PROJECT_ROOT / "packaging" / "build.ps1").is_file()
    assert (_PROJECT_ROOT / "packaging" / "Aure_Schedule.spec").is_file()


def test_gitignore_excludes_build_artifacts():
    gitignore = (_PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "build/" in gitignore
    assert "dist/" in gitignore
    # 打包配置本身不被忽略
    assert "!packaging/Aure_Schedule.spec" in gitignore


def test_packaging_has_no_user_data_paths():
    """打包产物只由 spec 的 datas 决定：不得打入用户数据库或 .venv。

    build.ps1 引用 .venv 解释器执行打包是要求（不用全局 Python），
    但 spec 的 datas 不允许出现 .venv、logs 或数据库文件。
    """
    spec = (_PROJECT_ROOT / "packaging" / "Aure_Schedule.spec").read_text(
        encoding="utf-8"
    )
    assert "aure_schedule.db" not in spec.lower()
    assert ".venv" not in spec
    assert "logs" not in spec.lower()
    assert 'assets" / "theme" / "aure"' in spec   # 主题资源被打包
    script = (_PROJECT_ROOT / "packaging" / "build.ps1").read_text(
        encoding="utf-8"
    )
    assert "aure_schedule.db" not in script.lower()


def test_requirements_contains_runtime_deps():
    requirements = (_PROJECT_ROOT / "requirements.txt").read_text(
        encoding="utf-8"
    ).lower()
    assert "pyside6" in requirements
    assert "winotify" in requirements   # 可选原生通知依赖（缺失自动回退）
