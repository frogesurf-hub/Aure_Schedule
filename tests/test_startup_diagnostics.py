"""Login-startup arguments, diagnostics, and UI lifecycle tests."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import run as run_entrypoint

from app.config.paths import get_database_path, get_theme_assets_dir
from app.main import _configure_window_presentation, _run_ui_lifecycle
from app.utils.startup_diagnostics import (
    StartupDiagnosticLog,
    build_launch_context,
    get_startup_log_path,
    parse_startup_arguments,
)


def test_startup_argument_is_exact_and_removed_before_qt():
    qt_arguments, startup_mode = parse_startup_arguments(
        ["run.py", "--style", "Fusion", "--startup", "--startup-mode"]
    )
    assert startup_mode is True
    assert qt_arguments == [
        "run.py",
        "--style",
        "Fusion",
        "--startup-mode",
    ]

    untouched, startup_mode = parse_startup_arguments(
        ["run.py", "--startup-mode"]
    )
    assert startup_mode is False
    assert untouched == ["run.py", "--startup-mode"]


def test_launch_context_redacts_unknown_and_sensitive_arguments():
    context = build_launch_context(
        [
            "run.py",
            "--startup",
            "--token",
            "secret-value",
            "--password=hunter2",
        ],
        startup_mode=True,
    )
    assert context["arguments"] == [
        "run.py", "--startup", "<redacted>", "<redacted>", "<redacted>"
    ]


def test_startup_log_uses_local_appdata():
    path = get_startup_log_path(
        {"LOCALAPPDATA": r"C:\Users\Tester\AppData\Local"}
    )
    assert path == Path(
        r"C:\Users\Tester\AppData\Local"
    ) / "Aure_Schedule" / "logs" / "startup.log"


def test_startup_log_creates_directory_and_records_traceback(tmp_path):
    path = tmp_path / "missing" / "logs" / "startup.log"
    diagnostics = StartupDiagnosticLog(path)

    assert diagnostics.write("launch_test", startup_mode=True)
    try:
        raise RuntimeError("startup boom")
    except RuntimeError as exc:
        assert diagnostics.write_exception("initialization_failed", exc)

    records = [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
    ]
    assert records[0]["event"] == "launch_test"
    assert records[0]["startup_mode"] is True
    assert records[0]["timestamp"]
    assert records[1]["event"] == "initialization_failed"
    assert records[1]["exception_type"] == "RuntimeError"
    assert "startup boom" in records[1]["traceback"]


def test_entrypoint_import_failure_is_written_to_startup_log(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(
        run_entrypoint.sys,
        "argv",
        ["run.py", "--startup", "--token", "secret-value"],
    )

    run_entrypoint._record_import_failure(RuntimeError("import boom"))

    records = [
        json.loads(line)
        for line in get_startup_log_path().read_text(
            encoding="utf-8"
        ).splitlines()
    ]
    assert [record["event"] for record in records] == [
        "launch", "application_import_failed"
    ]
    assert records[0]["startup_mode"] is True
    assert records[0]["arguments"] == [
        "run.py",
        "--startup",
        "<redacted>",
        "<redacted>",
    ]
    assert "import boom" in records[1]["traceback"]


def test_startup_log_failure_never_escapes(tmp_path):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("blocked", encoding="utf-8")
    diagnostics = StartupDiagnosticLog(blocker / "startup.log")

    assert diagnostics.write("cannot_write") is False
    assert diagnostics.write_exception("also_safe", RuntimeError("x")) is False


def test_data_and_resource_paths_do_not_depend_on_cwd(tmp_path, monkeypatch):
    appdata = tmp_path / "App Data"
    other_directory = tmp_path / "unrelated-working-directory"
    other_directory.mkdir()
    monkeypatch.setenv("APPDATA", str(appdata))

    expected_database = get_database_path()
    expected_theme = get_theme_assets_dir()
    monkeypatch.chdir(other_directory)

    assert get_database_path() == expected_database
    assert get_theme_assets_dir() == expected_theme
    assert get_database_path().is_absolute()
    assert get_theme_assets_dir().is_absolute()


def test_launch_context_explicitly_reports_no_single_instance_exit():
    context = build_launch_context(
        ["run.py", "--startup"],
        startup_mode=True,
    )
    assert context["startup_mode"] is True
    assert context["single_instance_guard"] == "not_configured"
    assert context["single_instance_exit"] is False
    assert Path(context["executable"]).is_absolute()
    assert Path(context["program_directory"]).is_absolute()
    assert Path(context["database_path"]).is_absolute()


class _FakeApp:
    def __init__(self, exit_code=0):
        self.quit_on_last_window_closed = None
        self.exec_calls = 0
        self.exit_code = exit_code

    def setQuitOnLastWindowClosed(self, enabled):
        self.quit_on_last_window_closed = bool(enabled)

    def exec(self):
        self.exec_calls += 1
        return self.exit_code


class _FakeWindow:
    def __init__(self, tray_available):
        self.tray_available = tray_available
        self.restore_calls = 0
        self.show_calls = 0
        self.onboarding_calls = 0
        self.reminder_calls = 0

    def restore_window_state(self):
        self.restore_calls += 1

    def show(self):
        self.show_calls += 1

    def show_onboarding(self):
        self.onboarding_calls += 1

    def start_reminders(self):
        self.reminder_calls += 1


class _FakeSettings:
    def get_onboarding_completed(self):
        return False


class _FakeBackup:
    def auto_backup_if_due(self):
        return None


class _FakeLogger:
    def info(self, *_args):
        pass


class _FakeDiagnostics:
    def __init__(self):
        self.events = []

    def write(self, event, **fields):
        self.events.append((event, fields))
        return True


@pytest.mark.parametrize(
    ("startup_mode", "tray_available", "hidden", "show_calls"),
    [
        (True, True, True, 0),
        (True, False, False, 1),
        (False, True, False, 1),
    ],
)
def test_window_presentation_has_safe_tray_fallback(
    startup_mode, tray_available, hidden, show_calls
):
    app = _FakeApp()
    window = _FakeWindow(tray_available)

    assert _configure_window_presentation(
        app, window, startup_mode=startup_mode
    ) is hidden
    assert window.restore_calls == 1
    assert window.show_calls == show_calls
    assert app.quit_on_last_window_closed is (not tray_available)


@pytest.mark.parametrize(
    ("tray_available", "expected_show_calls"),
    [(True, 0), (False, 1)],
)
def test_startup_mode_reaches_event_loop_without_onboarding_or_early_exit(
    tray_available, expected_show_calls
):
    app = _FakeApp(exit_code=23)
    window = _FakeWindow(tray_available)
    diagnostics = _FakeDiagnostics()

    result = _run_ui_lifecycle(
        app,
        window,
        _FakeSettings(),
        _FakeBackup(),
        _FakeLogger(),
        diagnostics,
        startup_mode=True,
    )

    assert result == 23
    assert app.exec_calls == 1
    assert window.show_calls == expected_show_calls
    assert window.onboarding_calls == 0
    assert window.reminder_calls == 1
    assert ("event_loop", {
        "state": "enter",
        "startup_mode": True,
        "single_instance_exit": False,
    }) in diagnostics.events


def test_manual_launch_still_shows_window_and_onboarding():
    app = _FakeApp()
    window = _FakeWindow(tray_available=True)

    assert _run_ui_lifecycle(
        app,
        window,
        _FakeSettings(),
        _FakeBackup(),
        _FakeLogger(),
        _FakeDiagnostics(),
        startup_mode=False,
    ) == 0
    assert window.show_calls == 1
    assert window.onboarding_calls == 1
    assert app.exec_calls == 1
