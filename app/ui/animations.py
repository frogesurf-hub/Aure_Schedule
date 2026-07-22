"""轻量动效工具（v1.2）。

动效只服务于理解：淡入 / 淡出，时长 150~220ms，绝不阻塞交互。
`set_reduce_motion(True)` 后所有函数立即完成（直接显示 / 隐藏），
功能完全等价——测试与低偏好用户都走这条路径。

生命周期安全：动画对象以目标控件为 parent，控件销毁时随之释放；
同一控件重复触发时先停掉旧动画（快速切换不堆积）。
"""
from __future__ import annotations

import weakref

from PySide6.QtCore import QEasingCurve, QPropertyAnimation
from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

FADE_IN_MS = 180
FADE_OUT_MS = 160
PAGE_FADE_MS = 180

_ANIMATION_PROPERTY = "_aure_fade_animation"

_reduce_motion = False


def set_reduce_motion(enabled: bool) -> None:
    """全局“减少界面动效”开关；由 MainWindow 按设置同步。"""
    global _reduce_motion
    _reduce_motion = bool(enabled)


def is_reduce_motion() -> bool:
    return _reduce_motion


def _stop_previous(widget: QWidget) -> None:
    previous = widget.property(_ANIMATION_PROPERTY)
    widget.setProperty(_ANIMATION_PROPERTY, None)
    if isinstance(previous, QPropertyAnimation):
        try:
            previous.stop()
        except RuntimeError:
            pass    # 动画已随 DeleteWhenStopped 释放，属于正常情况


def _clear_effect(widget: QWidget) -> None:
    if widget.graphicsEffect() is not None:
        widget.setGraphicsEffect(None)


def fade_in(widget: QWidget, duration_ms: int = FADE_IN_MS) -> None:
    """淡入显示；reduce_motion 时直接 show，不创建动画对象。"""
    _stop_previous(widget)
    if _reduce_motion or duration_ms <= 0:
        _clear_effect(widget)
        widget.show()
        return
    effect = QGraphicsOpacityEffect(widget)
    widget.setGraphicsEffect(effect)
    widget.show()
    animation = QPropertyAnimation(effect, b"opacity", widget)
    animation.setDuration(duration_ms)
    animation.setStartValue(0.0)
    animation.setEndValue(1.0)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)

    widget_ref = weakref.ref(widget)

    def _done():
        current = widget_ref()
        if current is None:
            return
        try:
            _clear_effect(current)
            current.setProperty(_ANIMATION_PROPERTY, None)
        except RuntimeError:
            pass  # C++ 控件可能已随所属窗口销毁

    animation.finished.connect(_done)
    widget.setProperty(_ANIMATION_PROPERTY, animation)
    animation.start(
        QPropertyAnimation.DeletionPolicy.DeleteWhenStopped
    )


def fade_out(widget: QWidget, on_done=None,
             duration_ms: int = FADE_OUT_MS) -> None:
    """淡出后 hide 并回调；reduce_motion 时立即 hide + 回调。"""
    _stop_previous(widget)
    if _reduce_motion or duration_ms <= 0:
        _clear_effect(widget)
        widget.hide()
        if on_done is not None:
            on_done()
        return
    effect = QGraphicsOpacityEffect(widget)
    widget.setGraphicsEffect(effect)
    animation = QPropertyAnimation(effect, b"opacity", widget)
    animation.setDuration(duration_ms)
    animation.setStartValue(1.0)
    animation.setEndValue(0.0)
    animation.setEasingCurve(QEasingCurve.Type.InCubic)

    widget_ref = weakref.ref(widget)

    def _finish():
        current = widget_ref()
        if current is not None:
            try:
                current.hide()
                _clear_effect(current)
                current.setProperty(_ANIMATION_PROPERTY, None)
            except RuntimeError:
                pass  # C++ 控件可能已随所属窗口销毁
        if on_done is not None:
            on_done()

    animation.finished.connect(_finish)
    widget.setProperty(_ANIMATION_PROPERTY, animation)
    animation.start(
        QPropertyAnimation.DeletionPolicy.DeleteWhenStopped
    )


def page_fade_in(widget: QWidget) -> None:
    """页面切换的轻微淡入：内容立即可交互（只动透明度）。"""
    fade_in(widget, PAGE_FADE_MS)
