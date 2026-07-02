"""UI 缩放：设置解析、持久化、管理器同步与样式表生成（纯逻辑层）。"""
from __future__ import annotations

import json

import pytest

from app.config.settings import (
    SettingsStore,
    UI_SCALE_DEFAULT,
    UI_SCALE_MAX,
    UI_SCALE_MIN,
    clamp_ui_scale,
    parse_ui_scale,
)
from app.ui.scaling import UiScaleManager, spx
from app.ui.theme import _scale_qss_px, build_stylesheet


@pytest.fixture
def store(tmp_path):
    return SettingsStore(tmp_path / "settings" / "settings.json")


@pytest.fixture
def manager(store):
    return UiScaleManager(store)


# ---------- 输入解析与钳制 ----------

@pytest.mark.parametrize("raw, expected", [
    (110, 110),
    (125.0, 125),
    ("125", 125),
    ("125%", 125),
    ("  150 %  ", 150),
    ("80", 80),
])
def test_parse_ui_scale_accepts_common_forms(raw, expected):
    assert parse_ui_scale(raw) == expected


@pytest.mark.parametrize("raw", ["abc", "", "  ", None, True, "12x", "%", []])
def test_parse_ui_scale_rejects_garbage(raw):
    assert parse_ui_scale(raw) is None


def test_clamp_ui_scale_limits_range():
    assert clamp_ui_scale(79) == UI_SCALE_MIN
    assert clamp_ui_scale(80) == 80
    assert clamp_ui_scale(160) == 160
    assert clamp_ui_scale(300) == UI_SCALE_MAX


# ---------- 设置持久化 ----------

def test_default_scale_is_110(store):
    assert UI_SCALE_DEFAULT == 110
    assert store.get_ui_scale_percent() == 110


def test_set_and_reload_roundtrip(store, tmp_path):
    store.set_ui_scale_percent(125)
    # 重新创建 store（模拟重启）仍读取到持久化值
    reloaded = SettingsStore(store.path)
    assert reloaded.get_ui_scale_percent() == 125


def test_corrupt_settings_file_falls_back(store):
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text("{ 这不是 JSON", encoding="utf-8")
    assert store.get_ui_scale_percent() == UI_SCALE_DEFAULT


def test_non_dict_settings_falls_back(store):
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
    assert store.get_ui_scale_percent() == UI_SCALE_DEFAULT


def test_out_of_range_persisted_value_clamped(store):
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(
        json.dumps({"ui_scale_percent": 999}), encoding="utf-8"
    )
    assert store.get_ui_scale_percent() == UI_SCALE_MAX


def test_unparseable_persisted_value_falls_back(store):
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(
        json.dumps({"ui_scale_percent": "很大"}), encoding="utf-8"
    )
    assert store.get_ui_scale_percent() == UI_SCALE_DEFAULT


def test_set_preserves_other_settings_keys(store):
    store.path.parent.mkdir(parents=True, exist_ok=True)
    store.path.write_text(
        json.dumps({"future_key": "keep"}), encoding="utf-8"
    )
    store.set_ui_scale_percent(120)
    data = json.loads(store.path.read_text(encoding="utf-8"))
    assert data["future_key"] == "keep"
    assert data["ui_scale_percent"] == 120


# ---------- 缩放管理器 ----------

@pytest.mark.parametrize("percent", [80, 100, 110, 125, 150, 160])
def test_manager_applies_supported_percents(manager, percent):
    assert manager.set_percent(percent) == percent
    assert manager.percent == percent
    assert spx(100) == percent


def test_manager_clamps_out_of_range(manager):
    assert manager.set_percent(50) == UI_SCALE_MIN
    assert manager.set_percent(999) == UI_SCALE_MAX


def test_manager_ignores_invalid_input(manager):
    manager.set_percent(125)
    assert manager.set_percent("乱写的") == 125
    assert manager.set_percent(None) == 125
    assert manager.percent == 125


def test_manager_parses_percent_string(manager):
    assert manager.set_percent("125%") == 125


def test_manager_persists_to_settings(store):
    UiScaleManager(store).set_percent(140)
    assert SettingsStore(store.path).get_ui_scale_percent() == 140
    # 新管理器（模拟重启）以持久化值初始化
    assert UiScaleManager(SettingsStore(store.path)).percent == 140


def test_manager_emits_signal_once_per_change(manager):
    seen: list[int] = []
    manager.scale_changed.connect(seen.append)
    manager.set_percent(125)
    manager.set_percent(125)   # 相同值不重复发信号
    manager.set_percent("abc")  # 非法输入不发信号
    assert seen == [125]


def test_manager_steps(manager):
    manager.set_percent(110)
    assert manager.step_up() == 115
    assert manager.step_down() == 110
    manager.set_percent(UI_SCALE_MAX)
    assert manager.step_up() == UI_SCALE_MAX
    manager.set_percent(UI_SCALE_MIN)
    assert manager.step_down() == UI_SCALE_MIN


def test_no_compounding_on_repeated_changes(manager):
    """多次切换基于基准值重算，绝不累乘。"""
    for percent in (125, 150, 125, 110, 160, 110):
        manager.set_percent(percent)
    assert manager.percent == 110
    assert spx(100) == 110
    assert spx(38) == round(38 * 1.10)


# ---------- 样式表生成 ----------

def test_scale_qss_px_rewrites_from_base():
    qss = "QWidget { font-size: 13px; height: 36px; border: 1px solid red; }"
    scaled = _scale_qss_px(qss, 1.5)
    assert "font-size: 20px" in scaled       # 13 * 1.5 = 19.5 -> 20
    assert "height: 54px" in scaled
    assert "border: 2px" in scaled

    shrunk = _scale_qss_px(qss, 0.8)
    assert "font-size: 10px" in shrunk
    assert "border: 1px" in shrunk           # 最小 1px，不消失


def test_build_stylesheet_uses_factor():
    base = build_stylesheet(1.0)
    scaled = build_stylesheet(1.6)
    assert "font-size: 13px" in base
    assert "font-size: 21px" in scaled       # 13 * 1.6 = 20.8 -> 21
    assert base != scaled
    # 同一倍率重复生成结果一致（从基准重算，无状态累积）
    assert build_stylesheet(1.6) == scaled
