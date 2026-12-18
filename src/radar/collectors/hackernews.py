from __future__ import annotations

import html
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from radar.collectors.github import extract_github_repo
from radar.models import CommunityThread, HotTopic

logger = logging.getLogger(__name__)

TAG_RE = re.compile(r"<[^>]+>")


def _clean_hn_html(raw: str, max_len: int = 240) -> str:
    if not raw:
        return ""
    text = TAG_RE.sub(" ", raw)
    text = html.unescape(text)
    text = " ".join(text.split())
    if len(text) > max_len:
        return text[: max_len - 1].rstrip() + "…"
    return text


class HackerNewsCollector:
    FIREBASE_BASE = "https://hacker-news.firebaseio.com/v0"
    ALGOLIA_BASE = "https://hn.algolia.com/api/v1"

    def __init__(self, proxy: str | None = None, tz: str = "Asia/Shanghai") -> None:
        self.proxy = proxy
        self.tz = ZoneInfo(tz)

    def _get_json(self, client: httpx.Client, url: str, params: dict[str, Any] | None = None) -> Any:
        r = client.get(url, params=params)
        r.raise_for_status()
        return r.json()

    def _fetch_item(self, item_id: int) -> dict[str, Any] | None:
        try:
            with httpx.Client(timeout=12.0, proxy=self.proxy) as client:
                data = self._get_json(client, f"{self.FIREBASE_BASE}/item/{item_id}.json")
                return data if isinstance(data, dict) else None
        except Exception:
            return None

    def collect_discoveries_and_hot(
        self,
        top_limit: int = 80,
        show_limit: int = 60,
        min_score: int = 15,
    ) -> tuple[dict[str, CommunityThread], list[HotTopic]]:
        """Return (repo_full_name_lower -> CommunityThread, top HN HotTopics)."""
        with httpx.Client(timeout=15.0, proxy=self.proxy) as client:
            top_ids: list[int] = self._get_json(client, f"{self.FIREBASE_BASE}/topstories.json")[:top_limit]
            show_ids: list[int] = self._get_json(client, f"{self.FIREBASE_BASE}/showstories.json")[:show_limit]

        # Preserve order: topstories first (for frontpage hot topics), then showstories
        ordered_ids: list[int] = []
        seen: set[int] = set()
        for sid in top_ids + show_ids:
            if sid not in seen:
                seen.add(sid)
                ordered_ids.append(sid)

        items_by_id: dict[int, dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=12) as pool:
            fut_map = {pool.submit(self._fetch_item, sid): sid for sid in ordered_ids}
            for fut in as_completed(fut_map):
                sid = fut_map[fut]
                data = fut.result()
                if data:
                    items_by_id[sid] = data

        hot_topics: list[HotTopic] = []
        for sid in top_ids[:20]:
            story = items_by_id.get(sid)
            if not story or story.get("dead") or story.get("deleted"):
                continue
            score = int(story.get("score") or 0)
            title = str(story.get("title") or "").strip()
            if not title:
                continue
            hot_topics.append(
                HotTopic(
                    source="Hacker News",
                    title=title,
                    title_zh="",
                    url=f"https://news.ycombinator.com/item?id={sid}",
                    score=score,
                    comments_count=int(story.get("descendants") or 0),
                )
            )
            if len(hot_topics) >= 5:
                break

        discovered: dict[str, CommunityThread] = {}
        for sid in ordered_ids:
            story = items_by_id.get(sid)
            if not story or story.get("dead") or story.get("deleted"):
                continue
            score = int(story.get("score") or 0)
            if score < min_score:
                continue
            url = str(story.get("url") or "")
            text = str(story.get("text") or "")
            repo_name = extract_github_repo(url) or extract_github_repo(text)
            if not repo_name:
                continue

            key = repo_name.lower()
            ts = int(story.get("time") or 0)
            dt_str = (
                datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(self.tz).strftime("%Y-%m-%d %H:%M")
                if ts
                else ""
            )

            thread = CommunityThread(
                source="Hacker News",
                title=str(story.get("title") or "").strip(),
                url=f"https://news.ycombinator.com/item?id={sid}",
                score=score,
                comments_count=int(story.get("descendants") or 0),
                created_at=dt_str,
            )

            # Keep higher-scoring HN thread if repo appears multiple times
            if key not in discovered or thread.score > discovered[key].score:
                discovered[key] = thread

        # Fetch top comments for discovered threads (limited to top 20 by score for speed)
        top_discovered = sorted(discovered.items(), key=lambda kv: kv[1].score, reverse=True)[:20]
        with ThreadPoolExecutor(max_workers=6) as pool:
            for _, thread in top_discovered:
                sid = int(thread.url.split("id=")[-1])
                story = items_by_id.get(sid) or {}
                kids = list(story.get("kids") or [])[:5]
                if kids:
                    pool.submit(self._populate_comments, thread, kids, 3)

        logger.info("HN collected %d GitHub repo candidates and %d hot topics", len(discovered), len(hot_topics))
        return discovered, hot_topics

    def _populate_comments(self, thread: CommunityThread, kid_ids: list[int], max_comments: int = 3) -> None:
        comments: list[str] = []
        for kid in kid_ids:
            if len(comments) >= max_comments:
                break
            c = self._fetch_item(kid)
            if not c or c.get("dead") or c.get("deleted"):
                continue
            cleaned = _clean_hn_html(str(c.get("text") or ""), max_len=240)
            if len(cleaned) >= 20:
                comments.append(cleaned)
        thread.top_comments = comments

    def search_repo_discussions(
        self, full_name: str, max_threads: int = 1, max_comments: int = 3
    ) -> list[CommunityThread]:
        """Search Algolia HN API for real community discussions mentioning this repo."""
        try:
            with httpx.Client(timeout=12.0, proxy=self.proxy) as client:
                data = self._get_json(
                    client,
                    f"{self.ALGOLIA_BASE}/search",
                    params={
                        "query": full_name,
                        "tags": "story",
                        "hitsPerPage": 5,
                    },
                )
        except Exception as exc:
            logger.debug("HN Algolia search failed for %s: %s", full_name, exc)
            return []

        hits = data.get("hits") or []
        results: list[CommunityThread] = []
        full_lower = full_name.lower()

        for hit in hits:
            hit_url = str(hit.get("url") or "").lower()
            hit_title = str(hit.get("title") or "")
            points = int(hit.get("points") or 0)
            num_comments = int(hit.get("num_comments") or 0)
            if points < 5 and num_comments < 3:
                continue
            # Ensure relevance: repo full_name in URL or repo name in title
            repo_short = full_lower.split("/", 1)[-1]
            if full_lower not in hit_url and repo_short not in hit_title.lower():
                continue

            obj_id = hit.get("objectID")
            if not obj_id:
                continue

            created = str(hit.get("created_at") or "")[:10]
            thread = CommunityThread(
                source="Hacker News",
                title=hit_title.strip(),
                url=f"https://news.ycombinator.com/item?id={obj_id}",
                score=points,
                comments_count=num_comments,
                created_at=created,
            )

            # Pull a few top comments via Algolia items endpoint
            try:
                with httpx.Client(timeout=10.0, proxy=self.proxy) as client:
                    item_data = self._get_json(client, f"{self.ALGOLIA_BASE}/items/{obj_id}")
                    children = item_data.get("children") or []
                    for ch in children:
                        if len(thread.top_comments) >= max_comments:
                            break
                        cleaned = _clean_hn_html(str(ch.get("text") or ""), max_len=240)
                        if len(cleaned) >= 20:
                            thread.top_comments.append(cleaned)
            except Exception:
                pass

            results.append(thread)
            if len(results) >= max_threads:
                break

        return results
