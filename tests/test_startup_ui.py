"""Settings-page integration tests for Windows startup state."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from app.config.settings import SettingsStore
from app.services.startup_service import StartupServiceError, StartupStatus
from app.ui.pages.settings_page import SettingsPage


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class FakeStartupService:
    def __init__(self, status=StartupStatus.ABSENT):
        self.status = status
        self.enable_calls = 0
        self.disable_calls = 0
        self.fail_enable = False

    def get_status(self):
        return self.status

    def enable(self):
        self.enable_calls += 1
        if self.fail_enable:
            raise StartupServiceError("write failed")
        self.status = StartupStatus.ENABLED

    def disable(self):
        self.disable_calls += 1
        self.status = StartupStatus.ABSENT


def _page(tmp_path, startup):
    return SettingsPage(
        SettingsStore(tmp_path / "settings.json"),
        startup_service=startup,
    )


def test_initial_state_comes_from_registry_service(qapp, tmp_path):
    startup = FakeStartupService(StartupStatus.ENABLED)
    page = _page(tmp_path, startup)
    assert page._startup_check.isChecked()
    assert startup.enable_calls == 0
    assert startup.disable_calls == 0


def test_refresh_detects_external_removal_without_writing(qapp, tmp_path):
    startup = FakeStartupService(StartupStatus.ENABLED)
    page = _page(tmp_path, startup)
    startup.status = StartupStatus.ABSENT
    page.refresh()
    assert not page._startup_check.isChecked()
    assert startup.enable_calls == 0
    assert startup.disable_calls == 0


def test_toggle_enables_and_disables(qapp, tmp_path):
    startup = FakeStartupService()
    page = _page(tmp_path, startup)
    page._startup_check.click()
    assert startup.enable_calls == 1
    assert page._startup_check.isChecked()
    page._startup_check.click()
    assert startup.disable_calls == 1
    assert not page._startup_check.isChecked()


def test_stale_path_is_unchecked_and_can_be_repaired(qapp, tmp_path):
    startup = FakeStartupService(StartupStatus.STALE)
    page = _page(tmp_path, startup)
    assert not page._startup_check.isChecked()
    assert page._startup_hint.text()
    page._startup_check.click()
    assert startup.status is StartupStatus.ENABLED
    assert page._startup_check.isChecked()


def test_write_failure_warns_and_checkbox_returns_to_truth(
    qapp, tmp_path, monkeypatch
):
    startup = FakeStartupService()
    startup.fail_enable = True
    warnings = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        lambda *args: warnings.append(args[2]),
    )
    page = _page(tmp_path, startup)
    page._startup_check.click()
    assert warnings == ["write failed"]
    assert not page._startup_check.isChecked()


def test_missing_service_is_safe(qapp, tmp_path):
    page = _page(tmp_path, None)
    assert not page._startup_check.isEnabled()
    assert not page._startup_check.isChecked()
    assert page._startup_hint.text()
