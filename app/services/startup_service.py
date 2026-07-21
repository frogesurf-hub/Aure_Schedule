"""Windows 用户登录开机启动服务。

启动项保存在当前用户的 Run 注册表键中，不需要管理员权限。
本模块只管理 Aure Schedule 自己的固定值，不枚举或修改其他程序。
"""
from __future__ import annotations

import sys
from collections.abc import Callable
from enum import Enum
from pathlib import Path
from typing import Protocol


RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "Aure_Schedule"


class StartupServiceError(RuntimeError):
    """开机启动状态读取或修改失败。"""


class StartupStatus(str, Enum):
    """Aure Schedule 当前启动项的真实状态。"""

    ENABLED = "enabled"
    ABSENT = "absent"
    STALE = "stale"


class RegistryBackend(Protocol):
    """开机启动所需的最小注册表接口，便于测试注入替身。"""

    def read(self, key_path: str, value_name: str) -> object | None:
        ...

    def write(self, key_path: str, value_name: str, value: str) -> None:
        ...

    def delete(self, key_path: str, value_name: str) -> None:
        ...


class WinRegistryBackend:
    """使用标准库 winreg 访问当前用户注册表。"""

    def __init__(self, winreg_module=None):
        if winreg_module is None:
            try:
                import winreg as winreg_module
            except ImportError as exc:  # pragma: no cover - 非 Windows 降级
                raise StartupServiceError(
                    "当前系统不支持 Windows 开机自动启动。"
                ) from exc
        self._winreg = winreg_module

    def read(self, key_path: str, value_name: str) -> object | None:
        try:
            with self._winreg.OpenKey(
                self._winreg.HKEY_CURRENT_USER,
                key_path,
                0,
                self._winreg.KEY_READ,
            ) as key:
                value, _value_type = self._winreg.QueryValueEx(key, value_name)
                return value
        except FileNotFoundError:
            return None

    def write(self, key_path: str, value_name: str, value: str) -> None:
        with self._winreg.CreateKeyEx(
            self._winreg.HKEY_CURRENT_USER,
            key_path,
            0,
            self._winreg.KEY_SET_VALUE,
        ) as key:
            self._winreg.SetValueEx(
                key, value_name, 0, self._winreg.REG_SZ, value
            )

    def delete(self, key_path: str, value_name: str) -> None:
        with self._winreg.OpenKey(
            self._winreg.HKEY_CURRENT_USER,
            key_path,
            0,
            self._winreg.KEY_SET_VALUE,
        ) as key:
            self._winreg.DeleteValue(key, value_name)


def _quote_path(path: Path) -> str:
    """为注册表 Run 命令中的文件路径添加明确的双引号。"""
    return f'"{path}"'


def _build_startup_spec(
    *,
    frozen: bool | None,
    executable: str | Path | None,
    project_root: str | Path | None,
    path_is_file: Callable[[Path], bool],
) -> tuple[str, tuple[Path, ...]]:
    """同时返回注册表命令及启动所依赖的真实文件。"""
    is_frozen = (
        bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    )
    executable_path = Path(executable or sys.executable).expanduser().resolve()

    if is_frozen:
        command = f"{_quote_path(executable_path)} --startup"
        return command, (executable_path,)

    root = (
        Path(project_root)
        if project_root is not None
        else Path(__file__).resolve().parents[2]
    ).expanduser().resolve()
    script_path = (root / "run.py").resolve()
    pythonw_path = executable_path.with_name("pythonw.exe")
    interpreter = pythonw_path if path_is_file(pythonw_path) else executable_path
    command = (
        f"{_quote_path(interpreter)} {_quote_path(script_path)} --startup"
    )
    return command, (interpreter, script_path)


def build_startup_command(
    *,
    frozen: bool | None = None,
    executable: str | Path | None = None,
    project_root: str | Path | None = None,
    path_is_file: Callable[[Path], bool] | None = None,
) -> str:
    """构建不依赖工作目录的 Windows 登录启动命令。

    打包后只启动当前 exe。开发环境则使用同一虚拟环境中的
    pythonw.exe（不存在时回退当前解释器）运行绝对路径 run.py。
    路径始终显式加双引号，并传入专用的 --startup 参数。
    """
    command, _targets = _build_startup_spec(
        frozen=frozen,
        executable=executable,
        project_root=project_root,
        path_is_file=path_is_file or Path.is_file,
    )
    return command


class WindowsStartupService:
    """读取并幂等维护 Aure Schedule 的当前用户启动项。"""

    def __init__(
        self,
        backend: RegistryBackend | None = None,
        *,
        frozen: bool | None = None,
        executable: str | Path | None = None,
        project_root: str | Path | None = None,
        path_is_file: Callable[[Path], bool] | None = None,
    ):
        self._backend = backend if backend is not None else WinRegistryBackend()
        self._path_is_file = path_is_file or Path.is_file
        self._command, self._targets = _build_startup_spec(
            frozen=frozen,
            executable=executable,
            project_root=project_root,
            path_is_file=self._path_is_file,
        )

    @property
    def command(self) -> str:
        return self._command

    def _read_value(self) -> object | None:
        try:
            return self._backend.read(RUN_KEY_PATH, RUN_VALUE_NAME)
        except OSError as exc:
            raise StartupServiceError(
                f"读取 Windows 开机启动状态失败：{exc}"
            ) from exc

    def _targets_exist(self) -> bool:
        try:
            return all(self._path_is_file(path) for path in self._targets)
        except OSError as exc:
            raise StartupServiceError(
                f"检查 Windows 开机启动目标失败：{exc}"
            ) from exc

    def _validate_targets(self) -> None:
        try:
            missing = [
                path
                for path in self._targets
                if not self._path_is_file(path)
            ]
        except OSError as exc:
            raise StartupServiceError(
                f"检查 Windows 开机启动目标失败：{exc}"
            ) from exc
        if missing:
            paths = "、".join(str(path) for path in missing)
            raise StartupServiceError(
                f"无法开启 Windows 开机自动启动，启动目标不存在：{paths}"
            )

    def get_status(self) -> StartupStatus:
        """按注册表真实值返回开启、不存在或路径失效状态。"""
        value = self._read_value()
        if value is None:
            return StartupStatus.ABSENT
        if value != self._command or not self._targets_exist():
            return StartupStatus.STALE
        return StartupStatus.ENABLED

    def is_enabled(self) -> bool:
        return self.get_status() is StartupStatus.ENABLED

    def enable(self) -> str:
        """校验目标、写入命令并读回验证；正确开启时保持幂等。"""
        self._validate_targets()
        if self._read_value() == self._command:
            return self._command
        try:
            self._backend.write(RUN_KEY_PATH, RUN_VALUE_NAME, self._command)
        except OSError as exc:
            raise StartupServiceError(
                f"开启 Windows 开机自动启动失败：{exc}"
            ) from exc
        try:
            written_value = self._read_value()
        except StartupServiceError as exc:
            raise StartupServiceError(
                f"开启 Windows 开机自动启动失败：写入后无法验证。{exc}"
            ) from exc
        if written_value != self._command:
            raise StartupServiceError(
                "开启 Windows 开机自动启动失败："
                "写入后读取的注册表值与预期不一致。"
            )
        return self._command

    def disable(self) -> None:
        """仅删除 Aure Schedule 自己的值；不存在时视为已关闭。"""
        try:
            self._backend.delete(RUN_KEY_PATH, RUN_VALUE_NAME)
        except FileNotFoundError:
            return
        except OSError as exc:
            raise StartupServiceError(
                f"关闭 Windows 开机自动启动失败：{exc}"
            ) from exc
