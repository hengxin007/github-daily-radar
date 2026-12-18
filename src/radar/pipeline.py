from __future__ import annotations

import gc
import json
import logging
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from radar.collectors.github import GitHubCollector
from radar.collectors.hackernews import HackerNewsCollector
from radar.collectors.reddit import RedditCollector
from radar.config import AppConfig
from radar.models import CommunityThread, DailyDigest, RepoItem
from radar.notifiers import build_notifiers
from radar.processors.analyzer import DigestAnalyzer
from radar.renderers.html_renderer import RenderedArtifacts, ReportRenderer
from radar.storage import HistoryStore

logger = logging.getLogger(__name__)


def _build_summary_text(digest: DailyDigest) -> str:
    lines = [
        f"📡 GitHub 每日开源雷达 · {digest.date_str}",
        f"采集时间：北京时间 {digest.collected_at_bjt}（{'AI 深度版' if digest.mode == 'llm' else '纯爬虫免费版'}）",
        "",
        "🔥 今日日榜 Top 3：",
    ]
    for r in digest.trending_top[:3]:
        lines.append(f"{r.rank}. {r.full_name} ({r.stars_today_display} / ★{r.stars_display})")
        lines.append(f"   {r.one_liner_zh}")

    if digest.community_picks:
        lines.append("")
        lines.append("🌱 社区精选亮点（HN / Reddit）：")
        for r in digest.community_picks[:3]:
            src = "/".join(r.sources)
            lines.append(f"• {r.full_name} [{src}, ★{r.stars_display}] — {r.one_liner_zh}")

    lines.append("")
    lines.append("👇 下方已附：2 张高清简报图 + 1 份带可点击链接的完整 PDF 报告。")

    if digest.warnings:
        lines.append("")
        lines.append("⚠️ 本次采集提示：" + "；".join(digest.warnings))

    return "\n".join(lines)


def _cleanup_old_outputs(output_dir: Path, retention_days: int, today_str: str) -> None:
    if retention_days <= 0 or not output_dir.exists():
        return
    cutoff = date.fromisoformat(today_str) - timedelta(days=retention_days)
    for child in output_dir.iterdir():
        if not child.is_dir():
            continue
        try:
            folder_date = date.fromisoformat(child.name)
        except ValueError:
            continue
        if folder_date < cutoff:
            logger.info("Removing expired output folder: %s", child)
            shutil.rmtree(child, ignore_errors=True)


def generate_daily_digest(cfg: AppConfig) -> tuple[DailyDigest, RenderedArtifacts, str]:
    tz = ZoneInfo(cfg.tz)
    now = datetime.now(tz)
    today_str = now.strftime("%Y-%m-%d")
    time_str = now.strftime("%H:%M")

    store = HistoryStore(cfg.db_path)
    gh = GitHubCollector(token=cfg.github_token, proxy=cfg.http_proxy)
    hn = HackerNewsCollector(proxy=cfg.http_proxy, tz=cfg.tz)
    reddit = RedditCollector(proxy=cfg.http_proxy, tz=cfg.tz)

    digest = DailyDigest(
        date_str=today_str,
        collected_at_bjt=time_str,
        mode="llm" if (cfg.llm_enabled and cfg.llm_api_key) else "crawler",
    )

    gh_cfg = cfg.github_cfg
    comm_cfg = cfg.community_cfg
    fb_cfg = cfg.feedback_cfg

    # 1. Fetch GitHub Trending
    try:
        trending_all = gh.fetch_trending(
            language=str(gh_cfg.get("language", "")),
            since=str(gh_cfg.get("since", "daily")),
        )
        digest.trending_total_seen = len(trending_all)
        top_n = int(gh_cfg.get("top_n", 10))
        digest.trending_top = trending_all[:top_n]
        if gh_cfg.get("include_extra_in_pdf", True) and len(trending_all) > top_n:
            extra_limit = int(gh_cfg.get("extra_limit", 2))
            extras = trending_all[top_n : top_n + extra_limit]
            for r in extras:
                r.section = "trending_extra"
            digest.trending_extra = extras
    except Exception as exc:
        msg = f"GitHub Trending 抓取异常: {exc}"
        logger.error(msg)
        digest.warnings.append(msg)

    trending_names_lower = {
        r.full_name.lower() for r in (digest.trending_top + digest.trending_extra)
    }

    # 2. Fetch Community Discoveries (Hacker News & Reddit)
    hn_candidates: dict[str, CommunityThread] = {}
    reddit_candidates: dict[str, CommunityThread] = {}

    hn_cfg = comm_cfg.get("hackernews", {})
    if hn_cfg.get("enabled", True):
        try:
            hn_candidates, digest.hn_hot_topics = hn.collect_discoveries_and_hot(
                top_limit=int(hn_cfg.get("top_stories_limit", 80)),
                show_limit=int(hn_cfg.get("show_stories_limit", 60)),
                min_score=int(hn_cfg.get("min_score", 15)),
            )
        except Exception as exc:
            msg = f"Hacker News 采集失败（已降级继续）: {exc}"
            logger.warning(msg)
            digest.warnings.append(msg)

    rd_cfg = comm_cfg.get("reddit", {})
    if rd_cfg.get("enabled", True):
        try:
            subs = list(
                rd_cfg.get(
                    "subreddits",
                    ["programming", "selfhosted", "MachineLearning", "LocalLLaMA", "opensource"],
                )
            )
            reddit_candidates, digest.reddit_hot_topics, rd_warns = reddit.collect_discoveries_and_hot(
                subreddits=subs,
                posts_per_sub=int(rd_cfg.get("posts_per_sub", 30)),
                min_score=int(rd_cfg.get("min_score", 10)),
            )
            digest.warnings.extend(rd_warns)
        except Exception as exc:
            msg = f"Reddit 采集失败（已降级继续）: {exc}"
            logger.warning(msg)
            digest.warnings.append(msg)

    # 3. Merge & rank community picks, excluding trending & recently pushed repos
    recent_comm = store.get_recent_community_repos(
        today_str, days=int(comm_cfg.get("dedup_days", 7))
    )
    merged: dict[str, dict] = {}

    for key, th in hn_candidates.items():
        if key in trending_names_lower or key in recent_comm:
            continue
        merged[key] = {
            "full_name": key,
            "sources": ["Hacker News"],
            "threads": [th],
            "weight": th.score + th.comments_count * 2,
            "discovered_at": th.created_at,
        }

    for key, th in reddit_candidates.items():
        if key in trending_names_lower or key in recent_comm:
            continue
        if key in merged:
            merged[key]["sources"].append("Reddit")
            merged[key]["threads"].append(th)
            # Multi-source bonus
            merged[key]["weight"] += th.score + th.comments_count * 2 + 120
        else:
            merged[key] = {
                "full_name": key,
                "sources": ["Reddit"],
                "threads": [th],
                "weight": th.score + th.comments_count * 2,
                "discovered_at": th.created_at,
            }

    # Pre-select top 18 candidates to enrich via GitHub API, then keep top N valid repos
    comm_top_n = int(comm_cfg.get("top_n", 10))
    min_stars = int(comm_cfg.get("min_stars", 5))
    ranked_candidates = sorted(merged.values(), key=lambda x: x["weight"], reverse=True)[: comm_top_n + 8]

    candidate_items: list[RepoItem] = []
    for entry in ranked_candidates:
        candidate_items.append(
            RepoItem(
                full_name=entry["full_name"],
                url=f"https://github.com/{entry['full_name']}",
                section="community",
                sources=entry["sources"],
                discovered_at=entry["discovered_at"] or f"{today_str} {time_str}",
                recorded_date=today_str,
                community_threads=entry["threads"],
            )
        )

    # 4. Enrich both Trending & Community candidates via GitHub API
    fetch_readme = bool(cfg.llm_enabled and cfg.llm_api_key)
    all_to_enrich = digest.trending_top + digest.trending_extra + candidate_items
    gh.enrich_repos(all_to_enrich, fetch_readme=fetch_readme)

    # Filter community picks that actually exist and meet min_stars
    valid_community = [r for r in candidate_items if r.stars >= min_stars]
    if len(valid_community) < comm_top_n:
        # Fallback: include newly-created gems (< min_stars) that still resolved cleanly
        seen_comm = {r.full_name.lower() for r in valid_community}
        for r in candidate_items:
            if r.full_name.lower() not in seen_comm and (r.last_commit_utc or r.description_en):
                valid_community.append(r)
                seen_comm.add(r.full_name.lower())
    digest.community_picks = valid_community[:comm_top_n]
    for idx, r in enumerate(digest.community_picks, start=1):
        r.rank = idx

    # 5. Backfill real community discussions (HN Algolia + Reddit) for Trending items
    if fb_cfg.get("enabled", True):
        max_threads = int(fb_cfg.get("max_threads_per_repo", 2))
        max_comments = int(fb_cfg.get("max_comments_per_thread", 3))

        def _fetch_feedback(repo: RepoItem) -> None:
            threads: list[CommunityThread] = []
            hn_found = hn.search_repo_discussions(repo.full_name, max_threads=1, max_comments=max_comments)
            threads.extend(hn_found)
            if len(threads) < max_threads:
                rd_found = reddit.search_repo_discussions(
                    repo.full_name, max_threads=1, max_comments=max(1, max_comments - 1)
                )
                threads.extend(rd_found)
            repo.community_threads = threads[:max_threads]

        trending_targets = digest.trending_top + digest.trending_extra
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = [pool.submit(_fetch_feedback, r) for r in trending_targets]
            for f in as_completed(futs):
                try:
                    f.result()
                except Exception:
                    pass

    # 6. Attach SQLite previous snapshots (for cross-day Star delta) & persist today's snapshots
    final_repos = digest.trending_top + digest.trending_extra + digest.community_picks
    store.attach_previous_snapshots(final_repos, today_str)

    # 7. Analyze & translate (dual-mode: pure crawler + free translate OR OpenAI-compat LLM)
    analyzer = DigestAnalyzer(cfg, store)
    analyzer.process(digest)

    # Save snapshots after full processing
    store.save_snapshots(final_repos, today_str)

    # 8. Render 2 HD Cards + clickable PDF report
    renderer = ReportRenderer(cfg)
    artifacts = renderer.render(digest)

    # Save structured JSON archive for future inspection
    digest_json_path = artifacts.output_dir / f"digest-{today_str}.json"
    digest_json_path.write_text(
        json.dumps(
            {
                "date": digest.date_str,
                "collected_at_bjt": digest.collected_at_bjt,
                "mode": digest.mode,
                "main_observation_zh": digest.main_observation_zh,
                "warnings": digest.warnings,
                "trending_top": [r.to_dict() for r in digest.trending_top],
                "trending_extra": [r.to_dict() for r in digest.trending_extra],
                "community_picks": [r.to_dict() for r in digest.community_picks],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    summary_text = _build_summary_text(digest)
    store.save_generated_run(
        run_date=today_str,
        daily_card_path=artifacts.daily_card_path,
        community_card_path=artifacts.community_card_path,
        pdf_path=artifacts.pdf_path,
        summary_text=summary_text,
    )

    _cleanup_old_outputs(cfg.output_dir, cfg.retention_days, today_str)
    pruned = store.prune_and_compact(today_str)
    if any(pruned.values()):
        logger.info("SQLite maintenance pruned records: %s", pruned)
    gc.collect()
    return digest, artifacts, summary_text


def push_daily_digest(cfg: AppConfig, force_regenerate: bool = False) -> None:
    tz = ZoneInfo(cfg.tz)
    today_str = datetime.now(tz).strftime("%Y-%m-%d")
    store = HistoryStore(cfg.db_path)

    run = None if force_regenerate else store.get_run(today_str)
    if run:
        daily_p = Path(run["daily_card_path"])
        comm_p = Path(run["community_card_path"])
        pdf_p = Path(run["pdf_path"])
        if daily_p.exists() and comm_p.exists() and pdf_p.exists():
            summary_text = run["summary_text"] or f"📡 GitHub 每日开源雷达 · {today_str}"
        else:
            run = None

    if not run:
        logger.info("No pre-generated artifacts for %s; generating now before push...", today_str)
        _, artifacts, summary_text = generate_daily_digest(cfg)
        daily_p = artifacts.daily_card_path
        comm_p = artifacts.community_card_path
        pdf_p = artifacts.pdf_path

    notifiers = build_notifiers(cfg)
    if not notifiers:
        raise RuntimeError("未配置任何推送通道（请检查 .env 中的 NOTIFIERS）")

    delivered = 0
    errors: list[str] = []
    for n in notifiers:
        if not n.is_configured():
            logger.warning("Notifier '%s' is enabled in NOTIFIERS but missing credentials; skipped.", n.name)
            continue
        try:
            n.send_digest(summary_text, daily_p, comm_p, pdf_p)
            delivered += 1
        except Exception as exc:
            logger.exception("Notifier '%s' failed: %s", n.name, exc)
            errors.append(f"{n.name}: {exc}")

    if delivered > 0:
        store.mark_pushed(today_str)
        logger.info("Daily digest pushed via %d notifier(s).", delivered)
    if errors and delivered == 0:
        raise RuntimeError("所有推送通道均失败: " + " | ".join(errors))


def notify_error_alert(cfg: AppConfig, context: str, exc: Exception) -> None:
    msg = f"⚠️ GitHub 每日开源雷达运行异常\n阶段：{context}\n错误：{exc}\n请登录圣何塞 VPS 查看 `docker compose logs`。"
    for n in build_notifiers(cfg):
        if n.is_configured():
            try:
                n.send_text(msg)
            except Exception:
                logger.exception("Failed to send error alert via %s", n.name)
