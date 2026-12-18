from __future__ import annotations

from radar.config import AppConfig
from radar.notifiers.base import Notifier
from radar.notifiers.onebot import OneBotNotifier
from radar.notifiers.pushplus import PushPlusNotifier
from radar.notifiers.wecom import WeComNotifier


def build_notifiers(cfg: AppConfig) -> list[Notifier]:
    registry = {
        "wecom": WeComNotifier,
        "onebot": OneBotNotifier,
        "pushplus": PushPlusNotifier,
    }
    instances: list[Notifier] = []
    for name in cfg.notifiers:
        cls = registry.get(name)
        if cls:
            instances.append(cls(cfg))
    return instances
