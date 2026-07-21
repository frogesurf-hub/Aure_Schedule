"""Windows 开机启动服务：命令、真实状态、幂等与失败降级。"""
from __future__ import annotations

from pathlib import Path

import pytest

from app.services.startup_service import (
    RUN_KEY_PATH,
    RUN_VALUE_NAME,
    StartupServiceError,
    StartupStatus,
    WindowsStartupService,
    build_startup_command,
)


class FakeRegistry:
    """仅存内存的注册表替身，测试绝不访问真实 HKCU。"""

    def __init__(self):
        self.values: dict[tuple[str, str], object] = {}
        self.write_calls: list[tuple[str, str, str]] = []
        self.delete_calls: list[tuple[str, str]] = []
        self.read_error: OSError | None = None
        self.read_after_write_error: OSError | None = None
        self.write_error: OSError | None = None
        self.delete_error: OSError | None = None
        self.drop_writes = False
        self.write_replacement: object | None = None

    def read(self, key_path: str, value_name: str) -> object | None:
        if self.read_error is not None:
            raise self.read_error
        if (
            self.read_after_write_error is not None
            and self.write_calls
        ):
            raise self.read_after_write_error
        return self.values.get((key_path, value_name))

    def write(self, key_path: str, value_name: str, value: str) -> None:
        if self.write_error is not None:
            raise self.write_error
        self.write_calls.append((key_path, value_name, value))
        if self.drop_writes:
            return
        stored = (
            self.write_replacement
            if self.write_replacement is not None
            else value
        )
        self.values[(key_path, value_name)] = stored

    def delete(self, key_path: str, value_name: str) -> None:
        if self.delete_error is not None:
            raise self.delete_error
        key = (key_path, value_name)
        if key not in self.values:
            raise FileNotFoundError(value_name)
        self.delete_calls.append(key)
        del self.values[key]


def _development_paths(tmp_path: Path) -> tuple[Path, Path, Path]:
    root = tmp_path / "Aure Project With Spaces"
    scripts = root / ".venv" / "Scripts"
    scripts.mkdir(parents=True)
    python = scripts / "python.exe"
    pythonw = scripts / "pythonw.exe"
    run_py = root / "run.py"
    python.touch()
    pythonw.touch()
    run_py.touch()
    return root, python, pythonw


def test_packaged_command_quotes_executable_and_adds_startup(tmp_path):
    executable = tmp_path / "Program Files" / "Aure Schedule.exe"
    command = build_startup_command(frozen=True, executable=executable)
    assert command == f'"{executable.resolve()}" --startup'
    assert "run.py" not in command


def test_packaged_command_quotes_path_even_without_spaces(tmp_path):
    executable = tmp_path / "Aure.exe"
    command = build_startup_command(frozen=True, executable=executable)
    assert command == f'"{executable.resolve()}" --startup'


def test_development_command_uses_pythonw_absolute_script_and_startup(tmp_path):
    root, python, pythonw = _development_paths(tmp_path)
    command = build_startup_command(
        frozen=False, executable=python, project_root=root
    )
    assert command == (
        f'"{pythonw.resolve()}" "{(root / "run.py").resolve()}" --startup'
    )


def test_development_command_falls_back_to_quoted_current_python(tmp_path):
    root, python, pythonw = _development_paths(tmp_path)
    pythonw.unlink()
    command = build_startup_command(
        frozen=False, executable=python, project_root=root
    )
    assert command == (
        f'"{python.resolve()}" "{(root / "run.py").resolve()}" --startup'
    )


@pytest.fixture
def registry():
    return FakeRegistry()


@pytest.fixture
def service(registry, tmp_path):
    executable = tmp_path / "Installed App" / "Aure Schedule.exe"
    executable.parent.mkdir(parents=True)
    executable.touch()
    return WindowsStartupService(
        registry, frozen=True, executable=executable
    )


def test_status_distinguishes_absent_enabled_and_stale(service, registry):
    assert service.get_status() is StartupStatus.ABSENT
    registry.values[(RUN_KEY_PATH, RUN_VALUE_NAME)] = service.command
    assert service.get_status() is StartupStatus.ENABLED
    assert service.is_enabled() is True
    registry.values[(RUN_KEY_PATH, RUN_VALUE_NAME)] = '"D:\\Old\\Aure.exe"'
    assert service.get_status() is StartupStatus.STALE
    assert service.is_enabled() is False


def test_status_is_stale_when_registered_target_disappears(
    service, registry, tmp_path
):
    registry.values[(RUN_KEY_PATH, RUN_VALUE_NAME)] = service.command
    executable = tmp_path / "Installed App" / "Aure Schedule.exe"
    executable.unlink()
    assert service.get_status() is StartupStatus.STALE
    assert service.is_enabled() is False


def test_enable_rejects_missing_packaged_target(registry, tmp_path):
    executable = tmp_path / "Missing" / "Aure Schedule.exe"
    service = WindowsStartupService(
        registry, frozen=True, executable=executable
    )
    with pytest.raises(StartupServiceError, match="启动目标不存在"):
        service.enable()
    assert registry.write_calls == []


def test_enable_rejects_missing_development_script(registry, tmp_path):
    root, python, _pythonw = _development_paths(tmp_path)
    (root / "run.py").unlink()
    service = WindowsStartupService(
        registry,
        frozen=False,
        executable=python,
        project_root=root,
    )
    with pytest.raises(StartupServiceError, match="run.py"):
        service.enable()
    assert registry.write_calls == []


def test_enable_validates_target_before_idempotent_return(
    service, registry, tmp_path
):
    registry.values[(RUN_KEY_PATH, RUN_VALUE_NAME)] = service.command
    executable = tmp_path / "Installed App" / "Aure Schedule.exe"
    executable.unlink()
    with pytest.raises(StartupServiceError, match="启动目标不存在"):
        service.enable()
    assert registry.write_calls == []


def test_enable_is_idempotent_and_repairs_stale_value(service, registry):
    registry.values[(RUN_KEY_PATH, RUN_VALUE_NAME)] = "obsolete command"
    assert service.enable() == service.command
    assert registry.values == {
        (RUN_KEY_PATH, RUN_VALUE_NAME): service.command
    }
    assert registry.write_calls == [
        (RUN_KEY_PATH, RUN_VALUE_NAME, service.command)
    ]

    assert service.enable() == service.command
    assert len(registry.values) == 1
    assert len(registry.write_calls) == 1


@pytest.mark.parametrize("failure_mode", ["dropped", "tampered"])
def test_enable_rejects_missing_or_tampered_writeback(
    service, registry, failure_mode
):
    if failure_mode == "dropped":
        registry.drop_writes = True
    else:
        registry.write_replacement = '"C:\\Unexpected\\Aure.exe" --startup'

    with pytest.raises(StartupServiceError, match="写入后读取"):
        service.enable()

    assert registry.write_calls == [
        (RUN_KEY_PATH, RUN_VALUE_NAME, service.command)
    ]


def test_enable_wraps_readback_error(service, registry):
    registry.read_after_write_error = PermissionError("readback denied")
    with pytest.raises(
        StartupServiceError, match="写入后无法验证"
    ) as caught:
        service.enable()
    assert isinstance(caught.value.__cause__, StartupServiceError)
    assert isinstance(caught.value.__cause__.__cause__, PermissionError)


def test_disable_is_idempotent_and_only_deletes_own_value(service, registry):
    other_key = (RUN_KEY_PATH, "OtherProgram")
    registry.values[other_key] = "other.exe"
    service.enable()

    service.disable()
    assert service.get_status() is StartupStatus.ABSENT
    assert registry.values == {other_key: "other.exe"}
    assert registry.delete_calls == [(RUN_KEY_PATH, RUN_VALUE_NAME)]

    service.disable()
    assert registry.values == {other_key: "other.exe"}


def test_manual_deletion_is_detected(service, registry):
    service.enable()
    del registry.values[(RUN_KEY_PATH, RUN_VALUE_NAME)]
    assert service.get_status() is StartupStatus.ABSENT


@pytest.mark.parametrize(
    ("operation", "error_attribute", "message"),
    [
        ("get_status", "read_error", "读取 Windows 开机启动状态失败"),
        ("enable", "write_error", "开启 Windows 开机自动启动失败"),
        ("disable", "delete_error", "关闭 Windows 开机自动启动失败"),
    ],
)
def test_registry_failures_become_controlled_chinese_errors(
    service, registry, operation, error_attribute, message
):
    if operation == "enable":
        registry.values[(RUN_KEY_PATH, RUN_VALUE_NAME)] = "stale"
    if operation == "disable":
        registry.values[(RUN_KEY_PATH, RUN_VALUE_NAME)] = service.command
    setattr(registry, error_attribute, PermissionError("access denied"))

    with pytest.raises(StartupServiceError, match=message) as caught:
        getattr(service, operation)()

    assert isinstance(caught.value.__cause__, PermissionError)
