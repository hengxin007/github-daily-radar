from __future__ import annotations

import logging
import re

import httpx

from radar.storage import HistoryStore

logger = logging.getLogger(__name__)

CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def is_mostly_chinese(text: str) -> bool:
    if not text:
        return False
    cjk_count = len(CJK_RE.findall(text))
    return cjk_count >= max(3, int(len(text) * 0.25))


TECH_POST_FIXES: list[tuple[str, str]] = [
    ("法学硕士", "LLM"),
    ("显示 HN：", "Show HN："),
    ("显示 HN:", "Show HN:"),
    ("展示 HN：", "Show HN："),
    ("黑客新闻", "Hacker News"),
    ("克劳德", "Claude"),
    ("氛围编码", "Vibe Coding"),
    ("后期培训", "后训练"),
    ("格兰诺拉麦片", "Granola"),
]


def _post_fix_tech_terms(text: str) -> str:
    out = text
    for bad, good in TECH_POST_FIXES:
        out = out.replace(bad, good)
    return out


class FreeTranslator:
    """Zero-key EN->ZH translator backed by Google Translate public endpoint + SQLite cache."""

    ENDPOINT = "https://translate.googleapis.com/translate_a/single"

    def __init__(
        self,
        store: HistoryStore | None = None,
        enabled: bool = True,
        proxy: str | None = None,
    ) -> None:
        self.store = store
        self.enabled = enabled
        self.proxy = proxy

    def translate(self, text: str) -> str:
        cleaned = " ".join((text or "").split()).strip()
        if not cleaned or not self.enabled or is_mostly_chinese(cleaned):
            return cleaned

        if self.store:
            cached = self.store.get_cached_translation(cleaned)
            if cached:
                return _post_fix_tech_terms(cached)

        try:
            with httpx.Client(timeout=10.0, proxy=self.proxy) as client:
                r = client.get(
                    self.ENDPOINT,
                    params={
                        "client": "gtx",
                        "sl": "auto",
                        "tl": "zh-CN",
                        "dt": "t",
                        "q": cleaned[:1200],
                    },
                )
                if r.status_code == 200:
                    data = r.json()
                    parts = [seg[0] for seg in (data[0] or []) if seg and seg[0]]
                    zh = _post_fix_tech_terms("".join(parts).strip())
                    if zh:
                        if self.store:
                            self.store.save_cached_translation(cleaned, zh)
                        return zh
        except Exception as exc:
            logger.debug("Free translation failed (%s), falling back to original text", exc)

        return cleaned
