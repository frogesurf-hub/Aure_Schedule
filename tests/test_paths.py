"""路径服务测试：新数据目录、旧目录隔离与失败安全。"""
from __future__ import annotations

import pytest

from app.config import paths


def test_paths_follow_appdata(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert paths.get_user_data_dir() == tmp_path / "Aure_Schedule"
    assert paths.get_database_path() == (
        tmp_path / "Aure_Schedule" / "data" / "aure_schedule.db"
    )
    assert paths.get_logs_dir() == tmp_path / "Aure_Schedule" / "logs"
    assert paths.get_settings_file_path() == (
        tmp_path / "Aure_Schedule" / "settings" / "settings.json"
    )


def test_ensure_directories_creates_tree(monkeypatch, tmp_path):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    paths.ensure_directories()
    assert paths.get_data_dir().is_dir()
    assert paths.get_logs_dir().is_dir()
    assert paths.get_settings_dir().is_dir()
    # 重复调用不报错
    paths.ensure_directories()


def test_new_project_does_not_touch_old_space_schedule_dir(
    monkeypatch, tmp_path
):
    """新项目只创建 Aure_Schedule，绝不创建或写入旧 Space_Schedule 目录。"""
    monkeypatch.setenv("APPDATA", str(tmp_path))
    old_dir = tmp_path / "Space_Schedule"
    old_dir.mkdir()
    old_marker = old_dir / "data"
    old_marker.mkdir()
    (old_marker / "space_schedule.db").write_bytes(b"legacy")

    paths.ensure_directories()

    # 新目录树建立在 Aure_Schedule 下
    assert (tmp_path / "Aure_Schedule" / "data").is_dir()
    # 旧目录原样保留：不迁移、不改写、不删除
    assert (old_marker / "space_schedule.db").read_bytes() == b"legacy"
    assert sorted(p.name for p in old_dir.iterdir()) == ["data"]
    # 所有派生路径都不指向旧目录
    for path in (
        paths.get_user_data_dir(), paths.get_database_path(),
        paths.get_logs_dir(), paths.get_settings_file_path(),
    ):
        assert "Space_Schedule" not in str(path)


def test_ensure_directories_failure_raises_catchable_oserror(
    monkeypatch, tmp_path
):
    """目录创建失败时抛出 OSError（应用入口捕获后提示并安全退出）。"""
    blocker = tmp_path / "blocked"
    blocker.write_text("occupied", encoding="utf-8")
    # APPDATA 指向一个普通文件，mkdir 必然失败
    monkeypatch.setenv("APPDATA", str(blocker))
    with pytest.raises(OSError):
        paths.ensure_directories()
    # 失败不破坏原有文件
    assert blocker.read_text(encoding="utf-8") == "occupied"


def test_appdata_missing_falls_back_to_home(monkeypatch):
    monkeypatch.delenv("APPDATA", raising=False)
    root = paths.get_appdata_root()
    assert root.name == "Roaming"
    assert paths.get_user_data_dir().name == "Aure_Schedule"
