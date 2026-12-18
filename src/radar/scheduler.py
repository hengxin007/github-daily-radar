from __future__ import annotations

import logging
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from radar.config import AppConfig
from radar.pipeline import generate_daily_digest, notify_error_alert, push_daily_digest

logger = logging.getLogger(__name__)


def _parse_hhmm(val: str) -> tuple[int, int]:
    parts = val.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"时间格式必须为 HH:MM，当前值: {val!r}")
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"时间超出范围: {val!r}")
    return hour, minute


def run_scheduler(cfg: AppConfig) -> None:
    tz = ZoneInfo(cfg.tz)
    scheduler = BlockingScheduler(timezone=tz)

    c_hour, c_min = _parse_hhmm(cfg.collect_time)
    p_hour, p_min = _parse_hhmm(cfg.push_time)

    def job_collect() -> None:
        logger.info("=== Scheduled job: COLLECT & RENDER started ===")
        try:
            generate_daily_digest(cfg)
            logger.info("=== Scheduled job: COLLECT & RENDER completed ===")
        except Exception as exc:
            logger.exception("Scheduled collect failed: %s", exc)
            notify_error_alert(cfg, "每日采集与渲染", exc)

    def job_push() -> None:
        logger.info("=== Scheduled job: PUSH started ===")
        try:
            push_daily_digest(cfg, force_regenerate=False)
            logger.info("=== Scheduled job: PUSH completed ===")
        except Exception as exc:
            logger.exception("Scheduled push failed: %s", exc)
            notify_error_alert(cfg, "每日定时推送", exc)

    if (c_hour, c_min) == (p_hour, p_min):
        def job_combined() -> None:
            logger.info("=== Scheduled job: COLLECT + PUSH started ===")
            try:
                push_daily_digest(cfg, force_regenerate=True)
                logger.info("=== Scheduled job: COLLECT + PUSH completed ===")
            except Exception as exc:
                logger.exception("Scheduled combined run failed: %s", exc)
                notify_error_alert(cfg, "每日采集并推送", exc)

        scheduler.add_job(
            job_combined,
            CronTrigger(hour=p_hour, minute=p_min, timezone=tz),
            id="daily_combined",
            misfire_grace_time=900,
        )
        logger.info("Scheduler armed (%s): daily collect+push at %02d:%02d", cfg.tz, p_hour, p_min)
    else:
        scheduler.add_job(
            job_collect,
            CronTrigger(hour=c_hour, minute=c_min, timezone=tz),
            id="daily_collect",
            misfire_grace_time=900,
        )
        scheduler.add_job(
            job_push,
            CronTrigger(hour=p_hour, minute=p_min, timezone=tz),
            id="daily_push",
            misfire_grace_time=900,
        )
        logger.info(
            "Scheduler armed (%s): daily collect at %02d:%02d, push at %02d:%02d",
            cfg.tz,
            c_hour,
            c_min,
            p_hour,
            p_min,
        )

    scheduler.start()
