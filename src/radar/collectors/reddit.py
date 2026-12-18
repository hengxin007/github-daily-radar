from __future__ import annotations

import logging
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from radar.collectors.github import extract_github_repo
from radar.models import CommunityThread, HotTopic

logger = logging.getLogger(__name__)

REDDIT_UA = "linux:github-daily-radar:v1.0 (by /u/github_daily_radar)"


class RedditCollector:
    def __init__(self, proxy: str | None = None, tz: str = "Asia/Shanghai") -> None:
        self.proxy = proxy
        self.tz = ZoneInfo(tz)
        self.headers = {
            "User-Agent": REDDIT_UA,
            "Accept": "application/json, application/atom+xml;q=0.9",
        }

    def _fetch_subreddit_json(self, client: httpx.Client, sub: str, limit: int) -> list[dict[str, Any]]:
        url = f"https://www.reddit.com/r/{sub}/hot.json"
        r = client.get(url, params={"limit": limit, "raw_json": 1})
        if r.status_code != 200:
            raise RuntimeError(f"Reddit JSON HTTP {r.status_code} for r/{sub}")
        data = r.json()
        children = (data.get("data") or {}).get("children") or []
        return [c.get("data") or {} for c in children if isinstance(c, dict)]

    def _fetch_subreddit_rss(self, client: httpx.Client, sub: str) -> list[dict[str, Any]]:
        url = f"https://www.reddit.com/r/{sub}/.rss"
        r = client.get(url)
        if r.status_code != 200:
            raise RuntimeError(f"Reddit RSS HTTP {r.status_code} for r/{sub}")
        root = ET.fromstring(r.text)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        posts: list[dict[str, Any]] = []
        for entry in root.findall("atom:entry", ns):
            title = entry.findtext("atom:title", default="", namespaces=ns)
            link_el = entry.find("atom:link", ns)
            permalink = link_el.attrib.get("href", "") if link_el is not None else ""
            content = entry.findtext("atom:content", default="", namespaces=ns)
            updated = entry.findtext("atom:updated", default="", namespaces=ns)
            posts.append(
                {
                    "title": title,
                    "permalink_full": permalink,
                    "url": "",
                    "selftext": content,
                    "score": 20,  # RSS doesn't expose score; treat hot items as eligible
                    "num_comments": 0,
                    "created_iso": updated,
                    "subreddit": sub,
                }
            )
        return posts

    def collect_discoveries_and_hot(
        self,
        subreddits: list[str],
        posts_per_sub: int = 30,
        min_score: int = 10,
    ) -> tuple[dict[str, CommunityThread], list[HotTopic], list[str]]:
        discovered: dict[str, CommunityThread] = {}
        hot_topics: list[HotTopic] = []
        warnings: list[str] = []

        failed_subs: list[str] = []
        with httpx.Client(timeout=15.0, follow_redirects=True, proxy=self.proxy, headers=self.headers) as client:
            for idx, sub in enumerate(subreddits):
                if idx > 0:
                    time.sleep(1.2)
                posts: list[dict[str, Any]] = []
                try:
                    posts = self._fetch_subreddit_json(client, sub, posts_per_sub)
                except Exception as exc_json:
                    logger.debug("Reddit JSON failed for r/%s (%s), trying RSS fallback", sub, exc_json)
                    try:
                        time.sleep(0.8)
                        posts = self._fetch_subreddit_rss(client, sub)
                    except Exception as exc_rss:
                        logger.warning("Reddit r/%s skipped: %s", sub, exc_rss)
                        failed_subs.append(f"r/{sub}")
                        continue

                # Record top 1 non-stickied hot topic per subreddit
                for p in posts:
                    if p.get("stickied"):
                        continue
                    title = str(p.get("title") or "").strip()
                    if not title:
                        continue
                    permalink = p.get("permalink_full") or f"https://www.reddit.com{p.get('permalink', '')}"
                    hot_topics.append(
                        HotTopic(
                            source="Reddit",
                            title=title,
                            title_zh="",
                            url=permalink,
                            score=int(p.get("score") or 0),
                            comments_count=int(p.get("num_comments") or 0),
                            subreddit=f"r/{sub}",
                        )
                    )
                    break

                for p in posts:
                    if p.get("stickied"):
                        continue
                    score = int(p.get("score") or 0)
                    if score < min_score:
                        continue
                    url_field = str(p.get("url") or "")
                    selftext = str(p.get("selftext") or "")
                    repo_name = extract_github_repo(url_field) or extract_github_repo(selftext)
                    if not repo_name:
                        continue

                    key = repo_name.lower()
                    permalink = p.get("permalink_full") or f"https://www.reddit.com{p.get('permalink', '')}"
                    ts = p.get("created_utc")
                    if ts:
                        dt_str = datetime.fromtimestamp(float(ts), tz=timezone.utc).astimezone(self.tz).strftime(
                            "%Y-%m-%d %H:%M"
                        )
                    else:
                        dt_str = str(p.get("created_iso") or "")[:16].replace("T", " ")

                    thread = CommunityThread(
                        source="Reddit",
                        title=str(p.get("title") or "").strip(),
                        url=permalink,
                        score=score,
                        comments_count=int(p.get("num_comments") or 0),
                        created_at=dt_str,
                        subreddit=f"r/{sub}",
                    )
                    if key not in discovered or thread.score > discovered[key].score:
                        discovered[key] = thread

        if failed_subs:
            if len(failed_subs) == len(subreddits):
                warnings.append("Reddit 当前 IP 临时限流（已自动降级为仅展示 Hacker News 社区精选）")
            else:
                warnings.append(f"Reddit 部分板块临时限流已跳过：{', '.join(failed_subs)}")

        logger.info("Reddit collected %d GitHub repo candidates and %d hot topics", len(discovered), len(hot_topics))
        return discovered, hot_topics, warnings

    def search_repo_discussions(
        self, full_name: str, max_threads: int = 1, max_comments: int = 2
    ) -> list[CommunityThread]:
        """Search Reddit for discussions mentioning this GitHub repo."""
        try:
            with httpx.Client(timeout=12.0, follow_redirects=True, proxy=self.proxy, headers=self.headers) as client:
                r = client.get(
                    "https://www.reddit.com/search.json",
                    params={
                        "q": f'"{full_name}" OR "github.com/{full_name}"',
                        "sort": "relevance",
                        "t": "year",
                        "limit": 4,
                        "raw_json": 1,
                    },
                )
                if r.status_code != 200:
                    return []
                children = ((r.json().get("data") or {}).get("children")) or []
        except Exception as exc:
            logger.debug("Reddit search failed for %s: %s", full_name, exc)
            return []

        results: list[CommunityThread] = []
        for c in children:
            p = c.get("data") or {}
            score = int(p.get("score") or 0)
            num_comments = int(p.get("num_comments") or 0)
            if score < 5 and num_comments < 2:
                continue
            permalink = f"https://www.reddit.com{p.get('permalink', '')}"
            ts = p.get("created_utc")
            created = (
                datetime.fromtimestamp(float(ts), tz=timezone.utc).strftime("%Y-%m-%d")
                if ts
                else ""
            )
            thread = CommunityThread(
                source="Reddit",
                title=str(p.get("title") or "").strip(),
                url=permalink,
                score=score,
                comments_count=num_comments,
                created_at=created,
                subreddit=f"r/{p.get('subreddit', '')}" if p.get("subreddit") else "",
            )

            # Try fetching top 2 comments for this thread
            if p.get("permalink") and max_comments > 0:
                try:
                    with httpx.Client(
                        timeout=10.0, follow_redirects=True, proxy=self.proxy, headers=self.headers
                    ) as client:
                        cr = client.get(
                            f"https://www.reddit.com{p['permalink']}.json",
                            params={"limit": 5, "sort": "top", "raw_json": 1},
                        )
                        if cr.status_code == 200:
                            payload = cr.json()
                            if isinstance(payload, list) and len(payload) > 1:
                                c_list = ((payload[1].get("data") or {}).get("children")) or []
                                for item in c_list:
                                    if len(thread.top_comments) >= max_comments:
                                        break
                                    body = str((item.get("data") or {}).get("body") or "").strip()
                                    body = " ".join(body.split())
                                    if len(body) >= 20 and body != "[deleted]" and body != "[removed]":
                                        thread.top_comments.append(
                                            body[:239].rstrip() + "…" if len(body) > 240 else body
                                        )
                except Exception:
                    pass

            results.append(thread)
            if len(results) >= max_threads:
                break

        return results
