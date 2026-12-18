from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from radar.config import load_config
from radar.notifiers import build_notifiers
from radar.pipeline import generate_daily_digest, push_daily_digest
from radar.scheduler import run_scheduler


def _setup_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
    )
    if not verbose:
        logging.getLogger("httpx").setLevel(logging.WARNING)
        logging.getLogger("httpcore").setLevel(logging.WARNING)


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="github-radar",
        description="GitHub 每日开源雷达 — 采集、视觉简报图与 PDF 生成、每日定时微信/QQ推送",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--daemon", action="store_true", help="常驻定时模式（按 COLLECT_TIME / PUSH_TIME 每日运行）")
    mode.add_argument("--now", action="store_true", help="立即执行一次完整采集、渲染并推送")
    mode.add_argument("--dry-run", action="store_true", help="仅采集并渲染本地 2 张图 + PDF，不发送推送")
    mode.add_argument("--test-notify", action="store_true", help="发送一条测试消息以验证微信/QQ推送配置")
    parser.add_argument("--root", type=Path, default=None, help="项目根目录（默认当前工作目录）")
    parser.add_argument("-v", "--verbose", action="store_true", help="输出详细调试日志")
    args = parser.parse_args()

    _setup_logging(args.verbose)
    cfg = load_config(args.root)

    if args.test_notify:
        notifiers = build_notifiers(cfg)
        if not notifiers:
            print("未启用任何推送通道，请检查 .env 中的 NOTIFIERS。")
            return 1
        ok_count = 0
        for n in notifiers:
            if not n.is_configured():
                print(f"[跳过] 通道 {n.name} 缺少必要环境变量。")
                continue
            n.send_text(
                f"✅ GitHub 每日开源雷达推送测试成功！\n"
                f"当前定时：每日 {cfg.collect_time} 采集渲染，{cfg.push_time}（{cfg.tz}）准点推送。"
            )
            print(f"[成功] 通道 {n.name} 测试消息已送达。")
            ok_count += 1
        return 0 if ok_count > 0 else 1

    if args.dry_run:
        digest, artifacts, summary = generate_daily_digest(cfg)
        print("\n" + "=" * 60)
        print(summary)
        print("=" * 60)
        print(f"日榜卡片图: {artifacts.daily_card_path}")
        print(f"社区精选图: {artifacts.community_card_path}")
        print(f"完整 PDF : {artifacts.pdf_path}")
        return 0

    if args.now:
        push_daily_digest(cfg, force_regenerate=True)
        return 0

    # Default to daemon mode
    run_scheduler(cfg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
