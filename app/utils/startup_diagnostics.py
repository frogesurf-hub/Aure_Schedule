"""Best-effort diagnostics for Windows login startup.

This logger is deliberately independent from the application's normal logging
setup.  It can therefore capture failures which happen before the regular log
directory or rotating file handler is available.
"""
from __future__ import annotations

import json
import os
import sys
import traceback
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from app.config.paths import APP_DIR_NAME, get_database_path


STARTUP_ARGUMENT = "--startup"
STARTUP_LOG_FILE_NAME = "startup.log"


def redact_arguments(argv: Sequence[str]) -> list[str]:
    """Keep only known-safe startup arguments in the diagnostic log.

    The executable/script entry and the exact application-owned startup flag
    are useful for diagnosis. Other values are represented without persisting
    possible passwords, tokens, credentials, or user content.
    """
    arguments = [str(argument) for argument in argv]
    if not arguments:
        return []
    return [
        arguments[0],
        *(
            argument if argument == STARTUP_ARGUMENT else "<redacted>"
            for argument in arguments[1:]
        ),
    ]


def parse_startup_arguments(
    argv: Sequence[str] | None = None,
) -> tuple[list[str], bool]:
    """Return Qt arguments and whether an exact ``--startup`` was supplied.

    The application-specific switch is removed before arguments are handed to
    Qt.  Similar-looking values are intentionally preserved.
    """
    arguments = list(sys.argv if argv is None else argv)
    if not arguments:
        return [], False
    startup_mode = STARTUP_ARGUMENT in arguments[1:]
    qt_arguments = [arguments[0]]
    qt_arguments.extend(
        argument
        for argument in arguments[1:]
        if argument != STARTUP_ARGUMENT
    )
    return qt_arguments, startup_mode


def get_startup_log_path(
    environment: Mapping[str, str] | None = None,
) -> Path:
    """Return the startup log under the current user's local app data."""
    env = os.environ if environment is None else environment
    local_appdata = env.get("LOCALAPPDATA") or env.get("APPDATA")
    root = (
        Path(local_appdata)
        if local_appdata
        else Path.home() / "AppData" / "Local"
    )
    return root / APP_DIR_NAME / "logs" / STARTUP_LOG_FILE_NAME


def get_program_directory(
    *,
    frozen: bool | None = None,
    executable: str | Path | None = None,
) -> Path:
    """Return the installed exe directory or the development project root."""
    is_frozen = (
        bool(getattr(sys, "frozen", False))
        if frozen is None
        else bool(frozen)
    )
    if is_frozen:
        return Path(executable or sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def build_launch_context(
    argv: Sequence[str],
    *,
    startup_mode: bool,
) -> dict[str, Any]:
    """Build the non-business launch context written to ``startup.log``."""
    return {
        "executable": str(Path(sys.executable).resolve()),
        "frozen": bool(getattr(sys, "frozen", False)),
        "arguments": redact_arguments(argv),
        "working_directory": str(Path.cwd()),
        "program_directory": str(get_program_directory()),
        "database_path": str(get_database_path().resolve()),
        "startup_mode": bool(startup_mode),
        # No single-instance guard exists at present.  Keeping this explicit
        # makes it possible to distinguish that fact from a guard rejection.
        "single_instance_guard": "not_configured",
        "single_instance_exit": False,
    }


class StartupDiagnosticLog:
    """Append JSON-lines startup milestones without ever blocking launch."""

    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else get_startup_log_path()

    def write(self, event: str, **fields: Any) -> bool:
        """Append one event; return False instead of propagating any failure."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            record = {
                "timestamp": datetime.now().astimezone().isoformat(
                    timespec="seconds"
                ),
                "event": str(event),
                **fields,
            }
            with self.path.open("a", encoding="utf-8") as stream:
                json.dump(record, stream, ensure_ascii=False, default=str)
                stream.write("\n")
            return True
        except Exception:
            # Startup diagnostics are observational.  A permissions problem or
            # a full disk must never become a new reason for startup to fail.
            return False

    def write_launch(self, argv: Sequence[str], *, startup_mode: bool) -> bool:
        try:
            context = build_launch_context(
                argv,
                startup_mode=startup_mode,
            )
        except Exception as exc:
            return self.write(
                "launch_context_failed",
                startup_mode=bool(startup_mode),
                error=repr(exc),
            )
        return self.write("launch", **context)

    def write_exception(self, event: str, exc: BaseException) -> bool:
        try:
            formatted = "".join(
                traceback.format_exception(type(exc), exc, exc.__traceback__)
            )
            return self.write(
                event,
                exception_type=type(exc).__name__,
                exception=str(exc),
                traceback=formatted,
            )
        except Exception:
            # Formatting an unusual third-party exception may itself fail.
            # Diagnostics must never become a second startup failure.
            return False
