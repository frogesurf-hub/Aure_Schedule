"""路径服务测试。"""
from __future__ import annotations

from app.config import paths


def test_paths_follow_appdata(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert paths.get_user_data_dir() == tmp_path / "Space_Schedule"
    assert paths.get_database_path() == (
        tmp_path / "Space_Schedule" / "data" / "space_schedule.db"
    )
    assert paths.get_logs_dir() == tmp_path / "Space_Schedule" / "logs"


def test_ensure_directories_creates_tree(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    paths.ensure_directories()
    assert paths.get_data_dir().is_dir()
    assert paths.get_logs_dir().is_dir()
    # 重复调用不报错
    paths.ensure_directories()
