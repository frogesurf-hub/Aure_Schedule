"""通知服务（v0.8）：通知抽象 + 原生 Windows 通知 + 应用内 Toast 兜底。

提醒引擎只产出批次并调用 Notifier.send，不关心具体通知后端。
原生通知不可用 / 失败时自动回退到应用内 Toast，绝不让提醒流程崩溃。
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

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
    """尝试创建原生通知器；不可用时返回 None（改用应用内 Toast）。"""
    try:
        return WindowsNotifier()
    except Exception:
        logger.info("原生 Windows 通知不可用，将使用应用内 Toast 兜底")
        return None


class FallbackNotifier(Notifier):
    """优先原生通知，失败自动回退应用内 Toast；始终不抛出。"""

    def __init__(self, primary: Notifier | None, fallback: Notifier):
        self._primary = primary
        self._fallback = fallback

    def send(self, title, body, severity="soon", payload=None) -> None:
        if self._primary is not None:
            try:
                self._primary.send(title, body, severity, payload)
                return
            except Exception:
                logger.exception("原生通知失败，回退到应用内 Toast")
        self._fallback.send(title, body, severity, payload)


def notify_batch(notifier: Notifier, batch) -> None:
    """把一个提醒批次作为一条汇总通知发送。"""
    severity = getattr(batch.severity, "value", batch.severity)
    notifier.send(batch.title, batch.body(), severity=severity)
