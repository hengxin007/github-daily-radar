from __future__ import annotations

import json
import logging
import re
from collections import Counter
from typing import Any

import httpx

from radar.config import AppConfig
from radar.models import DailyDigest, RepoItem
from radar.processors.translator import FreeTranslator
from radar.storage import HistoryStore

logger = logging.getLogger(__name__)


def _trim_sentence(text: str, max_len: int = 58) -> str:
    t = " ".join((text or "").split()).strip()
    if not t:
        return "暂无仓库简介，请点击链接查看详情。"
    if len(t) <= max_len:
        return t if t.endswith(("。", ".", "!", "！", "?", "？")) else f"{t}。"
    return t[: max_len - 1].rstrip("，,；; ") + "…"


class DigestAnalyzer:
    """Dual-mode digest analyzer:
    - Default (LLM_ENABLED=false): zero-cost rule engine + optional free EN->ZH translation.
    - Upgraded (LLM_ENABLED=true): OpenAI-compatible LLM deep research report, with automatic fallback.
    """

    def __init__(self, cfg: AppConfig, store: HistoryStore) -> None:
        self.cfg = cfg
        self.store = store
        self.translator = FreeTranslator(
            store=store,
            enabled=cfg.free_translate_enabled,
            proxy=cfg.http_proxy,
        )

    def process(self, digest: DailyDigest) -> DailyDigest:
        all_repos = digest.trending_top + digest.trending_extra + digest.community_picks

        if self.cfg.llm_enabled and self.cfg.llm_api_key:
            logger.info("LLM mode enabled (%s), running deep research analysis", self.cfg.llm_model)
            try:
                self._process_with_llm(digest, all_repos)
                digest.mode = "llm"
                return digest
            except Exception as exc:
                msg = f"LLM 分析失败，已自动降级为纯爬虫模式: {exc}"
                logger.warning(msg)
                digest.warnings.append(msg)

        logger.info("Running zero-cost crawler + translation analysis")
        digest.mode = "crawler"
        self._process_rule_based(digest, all_repos)
        return digest

    def _process_rule_based(self, digest: DailyDigest, all_repos: list[RepoItem]) -> None:
        for repo in all_repos:
            raw_desc = repo.description_en or (
                repo.community_threads[0].title if repo.community_threads else ""
            )
            zh_desc = self.translator.translate(raw_desc) if raw_desc else ""
            repo.description_zh = zh_desc or raw_desc or "暂无项目描述"
            repo.one_liner_zh = _trim_sentence(repo.description_zh, max_len=56)

            # Build objective summary & metadata fields
            repo.summary_zh = repo.description_zh
            if repo.topics:
                repo.use_cases_zh = f"相关方向 / 标签：{', '.join(repo.topics[:6])}。"
            elif repo.language:
                repo.use_cases_zh = f"基于 {repo.language} 生态的开源项目，具体场景请结合仓库 README 评估。"
            else:
                repo.use_cases_zh = "请查看 GitHub 仓库主页与 README 了解具体部署与适用场景。"

            # Star trend analysis using official rolling daily or local SQLite history
            if repo.stars_today is not None:
                ratio = (repo.stars_today / max(repo.stars, 1)) * 100
                if ratio >= 8 and repo.stars >= 200:
                    repo.star_trend_zh = (
                        f"GitHub 官方日榜滚动新增 +{repo.stars_today:,}（约占总 Star 的 {ratio:.1f}%），短期爆发关注度高。"
                    )
                else:
                    repo.star_trend_zh = (
                        f"GitHub 官方日榜滚动新增 +{repo.stars_today:,}（累计 {repo.stars:,}），持续受到社区关注。"
                    )
            elif repo.star_delta_local is not None and repo.prev_snapshot_date:
                sign = "+" if repo.star_delta_local >= 0 else ""
                repo.star_trend_zh = (
                    f"本地历史库在 {repo.prev_snapshot_date} 记录为 {repo.prev_stars:,} Star，"
                    f"本次为 {repo.stars:,}（跨日变化 {sign}{repo.star_delta_local:,}）。"
                )
            else:
                repo.star_trend_zh = (
                    f"当前累计 {repo.stars:,} Star（首次入库记录，明日将自动计算 24 小时跨日增量）。"
                )

            # Community discussion & comment summary
            if repo.community_threads:
                parts: list[str] = []
                for th in repo.community_threads[:2]:
                    th.title_zh = self.translator.translate(th.title)
                    src_tag = f"{th.source}({th.subreddit})" if th.subreddit else th.source
                    parts.append(
                        f"{src_tag} 讨论《{th.title_zh}》（{th.score} 赞 / {th.comments_count} 评）"
                    )
                    if th.top_comments:
                        first_comment_zh = self.translator.translate(th.top_comments[0])
                        parts.append(f"热评摘录：“{first_comment_zh}”")
                repo.community_feedback_zh = "；".join(parts)
            else:
                repo.community_feedback_zh = "暂未检索到近期的 HN / Reddit 独立讨论帖，建议结合 GitHub Issues 与 Releases 评估。"

            # Cautions
            lic_hint = f"协议为 {repo.license_name}" if repo.license_name else "请核对仓库开源许可协议"
            commit_hint = (
                f"最近提交 {repo.last_commit_utc}" if repo.last_commit_utc else "请核对维护活跃度"
            )
            repo.cautions_zh = f"{lic_hint}；{commit_hint}；生产使用前建议检查权限需求、依赖安全与实际兼容性。"

        # Translate hot topics
        for ht in digest.hn_hot_topics + digest.reddit_hot_topics:
            ht.title_zh = self.translator.translate(ht.title)

        # Build main observation
        langs = Counter(r.language for r in digest.trending_top if r.language)
        top_langs = "、".join(f"{lang}({cnt})" for lang, cnt in langs.most_common(3)) or "多语言分布"
        top_gainer = max(
            digest.trending_top,
            key=lambda r: r.stars_today or 0,
            default=None,
        )
        gainer_str = (
            f"今日日榜增量最高为 {top_gainer.full_name}（+{top_gainer.stars_today:,}）"
            if top_gainer and top_gainer.stars_today is not None
            else ""
        )
        digest.main_observation_zh = (
            f"本日共收录 GitHub 日榜 Top {len(digest.trending_top)} 与社区精选 {len(digest.community_picks)} 个项目。"
            f"日榜主要语言分布：{top_langs}。"
            f"{gainer_str + '。' if gainer_str else ''}"
            f"当前为纯爬虫 + 免费翻译模式（0 LLM 费用），保留客观数据与社区原帖讨论链接。"
        )

    def _call_llm_json(self, system_prompt: str, user_payload: str) -> dict[str, Any]:
        url = f"{self.cfg.llm_base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.cfg.llm_api_key}",
            "Content-Type": "application/json",
        }
        body: dict[str, Any] = {
            "model": self.cfg.llm_model,
            "temperature": 0.3,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_payload},
            ],
            "response_format": {"type": "json_object"},
        }
        with httpx.Client(timeout=90.0, proxy=self.cfg.http_proxy) as client:
            r = client.post(url, headers=headers, json=body)
            if r.status_code == 400 and "response_format" in r.text:
                # Some OpenAI-compatible gateways don't support response_format
                body.pop("response_format", None)
                r = client.post(url, headers=headers, json=body)
            r.raise_for_status()
            content = r.json()["choices"][0]["message"]["content"]

        # Extract JSON block if wrapped in markdown fences
        fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", content, re.S)
        raw_json = fence.group(1) if fence else content.strip()
        return json.loads(raw_json)

    def _process_with_llm(self, digest: DailyDigest, all_repos: list[RepoItem]) -> None:
        # First populate rule-based defaults so any partial missing field still has clean data
        self._process_rule_based(digest, all_repos)

        system_prompt = (
            "你是一位严谨的开源技术分析师，负责撰写《GitHub 每日开源观察》中文研报。"
            "严格基于提供的客观数据、README 摘要和社区评论进行分析，禁止编造未证实的因果或数据。"
            "请返回严格的 JSON 对象，结构为：\n"
            "{\n"
            '  "main_observation_zh": "2-3句概括当日榜单与社区核心技术趋势",\n'
            '  "repos": {\n'
            '    "owner/repo": {\n'
            '      "one_liner_zh": "15-32字精准中文一句话描述（句号结尾）",\n'
            '      "summary_zh": "1-2句客观项目简介",\n'
            '      "use_cases_zh": "典型使用场景",\n'
            '      "growth_analysis_zh": "增长/关注原因分析（克制客观，不臆造因果）",\n'
            '      "target_audience_zh": "适合人群",\n'
            '      "community_feedback_zh": "基于所给社区讨论与评论的正反面客观总结（无讨论则说明暂无）",\n'
            '      "star_trend_zh": "基于数据与历史快照的 Star 趋势客观判断",\n'
            '      "cautions_zh": "使用注意事项（许可、安全、兼容性等）"\n'
            "    }\n"
            "  }\n"
            "}"
        )

        # Process in batches of 7 repos to stay well within output token limits
        batch_size = 7
        for i in range(0, len(all_repos), batch_size):
            batch = all_repos[i : i + batch_size]
            payload_items = []
            for r in batch:
                payload_items.append(
                    {
                        "full_name": r.full_name,
                        "section": r.section,
                        "language": r.language,
                        "stars": r.stars,
                        "forks": r.forks,
                        "stars_today": r.stars_today,
                        "prev_snapshot_date": r.prev_snapshot_date,
                        "prev_stars": r.prev_stars,
                        "last_commit_utc": r.last_commit_utc,
                        "license": r.license_name,
                        "description_en": r.description_en,
                        "readme_excerpt": r.readme_excerpt[:800],
                        "sources": r.sources,
                        "threads": [
                            {
                                "source": t.source,
                                "subreddit": t.subreddit,
                                "title": t.title,
                                "score": t.score,
                                "comments_count": t.comments_count,
                                "created_at": t.created_at,
                                "top_comments": t.top_comments[:3],
                            }
                            for t in r.community_threads[:2]
                        ],
                    }
                )

            result = self._call_llm_json(
                system_prompt,
                json.dumps({"date": digest.date_str, "repos": payload_items}, ensure_ascii=False),
            )
            if i == 0 and result.get("main_observation_zh"):
                digest.main_observation_zh = str(result["main_observation_zh"]).strip()

            repos_map = result.get("repos") or {}
            for r in batch:
                info = repos_map.get(r.full_name) or repos_map.get(r.full_name.lower())
                if not isinstance(info, dict):
                    continue
                for fld in (
                    "one_liner_zh",
                    "summary_zh",
                    "use_cases_zh",
                    "growth_analysis_zh",
                    "target_audience_zh",
                    "community_feedback_zh",
                    "star_trend_zh",
                    "cautions_zh",
                ):
                    val = str(info.get(fld) or "").strip()
                    if val:
                        setattr(r, fld, val)
