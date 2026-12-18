from __future__ import annotations

import base64
import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

import httpx
from bs4 import BeautifulSoup

from radar.models import RepoItem

logger = logging.getLogger(__name__)

GITHUB_REPO_RE = re.compile(
    r"https?://(?:www\.)?github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(?:/|$|\?|#)"
)

EXCLUDED_OWNERS = {
    "topics",
    "trending",
    "explore",
    "marketplace",
    "sponsors",
    "settings",
    "notifications",
    "pulls",
    "issues",
    "orgs",
    "users",
    "features",
    "pricing",
    "enterprise",
    "login",
    "signup",
    "about",
    "security",
    "collections",
    "events",
    "apps",
    "blog",
    "search",
}


def extract_github_repo(url: str) -> str | None:
    if not url:
        return None
    m = GITHUB_REPO_RE.search(url)
    if not m:
        return None
    owner, repo = m.group(1), m.group(2)
    if owner.lower() in EXCLUDED_OWNERS:
        return None
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not repo or repo.lower() in {"issues", "pulls", "wiki", "releases"}:
        return None
    return f"{owner}/{repo}"


def _parse_int(text: str) -> int:
    digits = re.sub(r"[^\d]", "", text or "")
    return int(digits) if digits else 0


class GitHubCollector:
    def __init__(self, token: str = "", proxy: str | None = None) -> None:
        self.token = token.strip()
        self.proxy = proxy
        self.api_headers: dict[str, str] = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "github-daily-radar/1.0",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            self.api_headers["Authorization"] = f"Bearer {self.token}"

    def _client(self, timeout: float = 20.0) -> httpx.Client:
        return httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            proxy=self.proxy,
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36"},
        )

    def fetch_trending(self, language: str = "", since: str = "daily") -> list[RepoItem]:
        lang_part = f"/{language.strip().lower()}" if language.strip() else ""
        url = f"https://github.com/trending{lang_part}?since={since}"
        logger.info("Fetching GitHub Trending: %s", url)

        with self._client(timeout=25.0) as client:
            resp = client.get(url)
            resp.raise_for_status()
            html = resp.text

        soup = BeautifulSoup(html, "lxml")
        articles = soup.select("article.Box-row")
        items: list[RepoItem] = []

        for idx, art in enumerate(articles, start=1):
            h2_a = art.select_one("h2 a")
            if not h2_a or not h2_a.get("href"):
                continue
            href = h2_a["href"].strip("/")
            parts = [p.strip() for p in href.split("/") if p.strip()]
            if len(parts) < 2:
                continue
            full_name = f"{parts[0]}/{parts[1]}"

            desc_el = art.select_one("p")
            description = " ".join(desc_el.get_text(" ", strip=True).split()) if desc_el else ""

            lang_el = art.select_one("[itemprop='programmingLanguage']")
            lang = lang_el.get_text(strip=True) if lang_el else ""

            stars = 0
            forks = 0
            for link in art.select("a.Link--muted"):
                lhref = link.get("href", "")
                if lhref.endswith("/stargazers"):
                    stars = _parse_int(link.get_text(strip=True))
                elif lhref.endswith("/forks"):
                    forks = _parse_int(link.get_text(strip=True))

            stars_today: int | None = None
            today_el = art.select_one("span.d-inline-block.float-sm-right")
            if today_el:
                val = _parse_int(today_el.get_text(strip=True))
                stars_today = val

            items.append(
                RepoItem(
                    full_name=full_name,
                    url=f"https://github.com/{full_name}",
                    rank=idx,
                    section="trending",
                    description_en=description,
                    language=lang,
                    stars=stars,
                    forks=forks,
                    stars_today=stars_today,
                )
            )

        logger.info("Parsed %d repositories from GitHub Trending", len(items))
        return items

    def _enrich_one(self, item: RepoItem, fetch_readme: bool = False) -> bool:
        api_url = f"https://api.github.com/repos/{item.full_name}"
        try:
            with httpx.Client(timeout=15.0, follow_redirects=True, proxy=self.proxy) as client:
                r = client.get(api_url, headers=self.api_headers)
                if r.status_code == 403 and "rate limit" in r.text.lower():
                    logger.warning("GitHub API rate limit hit while enriching %s", item.full_name)
                    return False
                if r.status_code != 200:
                    logger.debug("GitHub API %s returned %d", item.full_name, r.status_code)
                    return False
                data: dict[str, Any] = r.json()
                item.full_name = data.get("full_name") or item.full_name
                item.url = data.get("html_url") or item.url
                if data.get("description"):
                    item.description_en = data["description"].strip()
                if data.get("language"):
                    item.language = data["language"]
                item.stars = int(data.get("stargazers_count", item.stars) or 0)
                item.forks = int(data.get("forks_count", item.forks) or 0)
                pushed = data.get("pushed_at") or data.get("updated_at") or ""
                if pushed:
                    item.last_commit_utc = f"{pushed[:10]} UTC"
                lic = data.get("license")
                if isinstance(lic, dict) and lic.get("spdx_id") and lic["spdx_id"] != "NOASSERTION":
                    item.license_name = lic["spdx_id"]
                item.topics = list(data.get("topics") or [])[:6]

                if fetch_readme:
                    rr = client.get(f"{api_url}/readme", headers=self.api_headers)
                    if rr.status_code == 200:
                        rdata = rr.json()
                        content = rdata.get("content", "")
                        if content:
                            decoded = base64.b64decode(content).decode("utf-8", errors="ignore")
                            cleaned = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", decoded)
                            cleaned = re.sub(r"<[^>]+>", " ", cleaned)
                            cleaned = re.sub(r"\s+", " ", cleaned).strip()
                            item.readme_excerpt = cleaned[:1500]
                return True
        except Exception as exc:
            logger.warning("Failed to enrich %s via GitHub API: %s", item.full_name, exc)
            return False

    def enrich_repos(self, items: list[RepoItem], fetch_readme: bool = False) -> int:
        if not items:
            return 0
        # Be conservative with concurrency if unauthenticated (60 req/hr limit)
        max_workers = 6 if self.token else 3
        success = 0
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futs = [pool.submit(self._enrich_one, it, fetch_readme) for it in items]
            for fut in as_completed(futs):
                if fut.result():
                    success += 1
        logger.info("Enriched %d/%d repos via GitHub API", success, len(items))
        return success
