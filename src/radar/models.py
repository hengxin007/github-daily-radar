from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class CommunityThread:
    source: str  # "Hacker News" | "Reddit"
    title: str
    url: str
    score: int = 0
    comments_count: int = 0
    created_at: str = ""
    subreddit: str = ""
    top_comments: list[str] = field(default_factory=list)
    title_zh: str = ""


@dataclass
class RepoItem:
    full_name: str  # owner/repo
    url: str
    rank: int = 0
    section: str = "trending"  # "trending" | "trending_extra" | "community"
    description_en: str = ""
    description_zh: str = ""
    one_liner_zh: str = ""
    language: str = ""
    stars: int = 0
    forks: int = 0
    stars_today: int | None = None  # GitHub Trending rolling daily stars
    prev_stars: int | None = None
    prev_snapshot_date: str | None = None
    star_delta_local: int | None = None
    last_commit_utc: str = ""
    license_name: str = ""
    topics: list[str] = field(default_factory=list)
    readme_excerpt: str = ""

    # Community discovery info
    sources: list[str] = field(default_factory=list)  # e.g. ["Hacker News", "Reddit"]
    discovered_at: str = ""  # e.g. "2026-12-18 09:20"
    recorded_date: str = ""  # e.g. "2026-12-18"
    community_threads: list[CommunityThread] = field(default_factory=list)

    # Rich report fields (populated by LLM or rule-based analyzer)
    summary_zh: str = ""
    use_cases_zh: str = ""
    growth_analysis_zh: str = ""
    target_audience_zh: str = ""
    community_feedback_zh: str = ""
    star_trend_zh: str = ""
    cautions_zh: str = ""

    @property
    def owner(self) -> str:
        return self.full_name.split("/", 1)[0] if "/" in self.full_name else self.full_name

    @property
    def initials(self) -> str:
        raw = "".join(ch for ch in self.owner if ch.isalnum())
        return (raw[:2] or "GH").upper()

    @property
    def stars_display(self) -> str:
        return format_compact_number(self.stars)

    @property
    def forks_display(self) -> str:
        return format_compact_number(self.forks)

    @property
    def stars_today_display(self) -> str:
        if self.stars_today is not None:
            return f"+{self.stars_today:,}"
        if self.star_delta_local is not None and self.star_delta_local >= 0:
            return f"+{self.star_delta_local:,}"
        return "未核实"

    def to_dict(self) -> dict[str, Any]:
        return {
            "full_name": self.full_name,
            "url": self.url,
            "rank": self.rank,
            "section": self.section,
            "description_en": self.description_en,
            "description_zh": self.description_zh,
            "one_liner_zh": self.one_liner_zh,
            "language": self.language,
            "stars": self.stars,
            "forks": self.forks,
            "stars_today": self.stars_today,
            "prev_stars": self.prev_stars,
            "prev_snapshot_date": self.prev_snapshot_date,
            "star_delta_local": self.star_delta_local,
            "last_commit_utc": self.last_commit_utc,
            "license_name": self.license_name,
            "topics": self.topics,
            "sources": self.sources,
            "discovered_at": self.discovered_at,
            "recorded_date": self.recorded_date,
            "community_threads": [
                {
                    "source": t.source,
                    "title": t.title,
                    "title_zh": t.title_zh,
                    "url": t.url,
                    "score": t.score,
                    "comments_count": t.comments_count,
                    "created_at": t.created_at,
                    "subreddit": t.subreddit,
                    "top_comments": t.top_comments,
                }
                for t in self.community_threads
            ],
            "summary_zh": self.summary_zh,
            "use_cases_zh": self.use_cases_zh,
            "growth_analysis_zh": self.growth_analysis_zh,
            "target_audience_zh": self.target_audience_zh,
            "community_feedback_zh": self.community_feedback_zh,
            "star_trend_zh": self.star_trend_zh,
            "cautions_zh": self.cautions_zh,
        }


@dataclass
class HotTopic:
    source: str  # "Hacker News" | "Reddit"
    title: str
    title_zh: str
    url: str
    score: int
    comments_count: int
    subreddit: str = ""


@dataclass
class DailyDigest:
    date_str: str  # YYYY-MM-DD
    collected_at_bjt: str  # e.g. "09:20"
    mode: str  # "llm" | "crawler"
    trending_top: list[RepoItem] = field(default_factory=list)
    trending_extra: list[RepoItem] = field(default_factory=list)
    trending_total_seen: int = 0
    community_picks: list[RepoItem] = field(default_factory=list)
    hn_hot_topics: list[HotTopic] = field(default_factory=list)
    reddit_hot_topics: list[HotTopic] = field(default_factory=list)
    main_observation_zh: str = ""
    warnings: list[str] = field(default_factory=list)


def format_compact_number(num: int) -> str:
    if num >= 1_000_000:
        return f"{num / 1_000_000:.1f}m"
    if num >= 1_000:
        return f"{num / 1_000:.1f}k"
    return str(num)
