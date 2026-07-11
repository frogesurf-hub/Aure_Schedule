"""通知服务（v0.8，v1.1 修正降级顺序）。

提醒引擎只产出批次并调用 Notifier.send，不关心具体通知后端。
降级顺序：原生 Windows 通知 → 系统托盘气泡 → 应用内 Toast
（仅主窗口可见时）→ 全部不可用只记 warning。绝不让提醒流程崩溃。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

from app.models.reminder import category_for_batch
from app.utils.logger import get_logger

logger = get_logger("services.notification_service")

_APP_ID = "Aure Schedule"


@dataclass(frozen=True)
class SentNotification:
    title: str
    body: str
    severity: str
    payload: dict | None = None


class Notifier(ABC):
    @abstractmethod
    def send(
        self, title: str, body: str, severity: str = "soon", payload=None
    ) -> None:
        ...


class FakeNotifier(Notifier):
    """测试替身：只记录被发送的通知，不做任何真实弹窗。"""

    def __init__(self):
        self.messages: list[SentNotification] = []

    def send(self, title, body, severity="soon", payload=None) -> None:
        self.messages.append(SentNotification(title, body, severity, payload))


class InAppToastNotifier(Notifier):
    """应用内 Toast 兜底；host 需实现 show_toast(title, body, severity)。"""

    def __init__(self, toast_host):
        self._host = toast_host

    def send(self, title, body, severity="soon", payload=None) -> None:
        self._host.show_toast(title, body, severity)


class WindowsNotifier(Notifier):
    """原生 Windows 本地通知（winotify）；构造或发送失败会抛出，由兜底捕获。"""

    def __init__(self):
        from winotify import Notification  # 未安装则 ImportError

        self._Notification = Notification

    def send(self, title, body, severity="soon", payload=None) -> None:
        toast = self._Notification(app_id=_APP_ID, title=title, msg=body)
        toast.show()


def create_windows_notifier() -> Notifier | None:
    """尝试创建原生通知器；不可用时返回 None。"""
    try:
        return WindowsNotifier()
    except Exception as exc:
        logger.info(
            "原生 Windows 通知后端不可用（%s: %s），"
            "将回退到托盘气泡 / 应用内 Toast",
            type(exc).__name__, exc,
        )
        return None


class FallbackNotifier(Notifier):
    """多级降级通知器；始终不抛出。

    顺序（v1.1 修正）：
    1. 原生 Windows 通知；
    2. 失败/不可用时，托盘气泡（tray_send 回调，返回是否已显示）；
    3. 仅当主窗口可见（window_visible 回调）时，应用内 Toast；
    4. 全部不可用只记 warning，不静默丢失也不崩溃。

    不注入 tray_send / window_visible 时退化为 v0.8 两级行为
    （原生 → 无条件应用内 Toast）。
    """

    def __init__(
        self,
        primary: Notifier | None,
        fallback: Notifier | None,
        tray_send: Callable[[str, str], bool] | None = None,
        window_visible: Callable[[], bool] | None = None,
        tray_actionable: Callable[[str, str, str], bool] | None = None,
    ):
        self._primary = primary
        self._fallback = fallback
        self._tray_send = tray_send
        self._window_visible = window_visible
        self._tray_actionable = tray_actionable

    def send(self, title, body, severity="soon", payload=None) -> None:
        # v1.1.1：带跳转上下文的汇总提醒优先走可点击托盘通知——
        # winotify 无进程内点击回调，托盘 messageClicked 才能可靠跳转。
        category = (payload or {}).get("category") if payload else None
        if category and self._tray_actionable is not None:
            try:
                if self._tray_actionable(title, body, str(category)):
                    return
            except Exception:
                logger.exception("可点击托盘通知失败，回退普通通知链")
        if self._primary is not None:
            try:
                self._primary.send(title, body, severity, payload)
                return
            except Exception as exc:
                logger.warning(
                    "原生通知发送失败（%s: %s），尝试后备通知渠道",
                    type(exc).__name__, exc,
                )
        if self._tray_send is not None:
            try:
                if self._tray_send(title, body):
                    return
            except Exception:
                logger.exception("托盘气泡通知失败，继续尝试应用内 Toast")
        if self._fallback is not None and (
            self._window_visible is None or self._window_visible()
        ):
            try:
                self._fallback.send(title, body, severity, payload)
                return
            except Exception:
                logger.exception("应用内 Toast 发送失败")
        logger.warning(
            "通知未能送达用户（原生 / 托盘不可用且主窗口隐藏）：%s", title
        )


def notify_batch(notifier: Notifier, batch, category: str | None = None) -> None:
    """把一个提醒批次作为一条汇总通知发送。

    category 为点击跳转的提醒中心分类；缺省按批次严重度映射，
    显式传入（如启动多批次统一 "all"）可覆盖。
    """
    severity = getattr(batch.severity, "value", batch.severity)
    if category is None:
        category = category_for_batch(batch)
    notifier.send(
        batch.title, batch.body(), severity=severity,
        payload={"category": category},
    )
