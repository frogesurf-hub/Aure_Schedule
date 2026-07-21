"""Aure Schedule 启动入口。

用法（项目根目录）：
    .\\.venv\\Scripts\\python.exe run.py
"""
import sys


def _record_import_failure(exc: BaseException) -> None:
    """Best-effort logging for failures before app.main.main can run."""
    try:
        from app.utils.startup_diagnostics import StartupDiagnosticLog

        diagnostics = StartupDiagnosticLog()
        diagnostics.write_launch(
            sys.argv,
            startup_mode="--startup" in sys.argv[1:],
        )
        diagnostics.write_exception("application_import_failed", exc)
    except Exception:
        pass


def _load_main():
    try:
        from app.main import main
    except Exception as exc:
        _record_import_failure(exc)
        raise
    return main


if __name__ == "__main__":
    raise SystemExit(_load_main()())
