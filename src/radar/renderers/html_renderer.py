from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from playwright.sync_api import sync_playwright

from radar.config import AppConfig
from radar.models import DailyDigest

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).parent / "templates"


@dataclass
class RenderedArtifacts:
    daily_card_path: Path
    community_card_path: Path
    pdf_path: Path
    output_dir: Path


class ReportRenderer:
    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg
        self.env = Environment(
            loader=FileSystemLoader(str(TEMPLATES_DIR)),
            autoescape=select_autoescape(["html", "xml"]),
        )

    def _launch_browser(self, p):
        launch_args = [
            "--no-sandbox",
            "--disable-dev-shm-usage",
            "--disable-gpu",
            "--font-render-hinting=none",
        ]
        try:
            return p.chromium.launch(headless=True, args=launch_args)
        except Exception as exc:
            # Helpful local fallback on Windows/macOS where Edge/Chrome is already installed
            for channel in ("msedge", "chrome"):
                try:
                    logger.info("Bundled Chromium unavailable (%s), trying channel=%s", exc, channel)
                    return p.chromium.launch(headless=True, channel=channel, args=launch_args)
                except Exception:
                    continue
            raise

    def render(self, digest: DailyDigest) -> RenderedArtifacts:
        day_dir = self.cfg.output_dir / digest.date_str
        day_dir.mkdir(parents=True, exist_ok=True)

        rcfg = self.cfg.render_cfg
        card_width = int(rcfg.get("card_width", 1920))
        img_fmt = str(rcfg.get("image_format", "jpeg")).lower()
        if img_fmt not in {"jpeg", "png"}:
            img_fmt = "jpeg"
        ext = "jpg" if img_fmt == "jpeg" else "png"
        jpeg_quality = int(rcfg.get("jpeg_quality", 92))
        pdf_format = str(rcfg.get("pdf_format", "A4"))

        daily_html = self.env.get_template("daily_card.html").render(digest=digest)
        community_html = self.env.get_template("community_card.html").render(digest=digest)
        report_html = self.env.get_template("report_pdf.html").render(digest=digest)

        # Save HTML snapshots as well for easy debugging or local viewing
        (day_dir / "daily_card.html").write_text(daily_html, encoding="utf-8")
        (day_dir / "community_card.html").write_text(community_html, encoding="utf-8")
        (day_dir / "report.html").write_text(report_html, encoding="utf-8")

        daily_card_path = day_dir / f"github-daily-{digest.date_str}.{ext}"
        community_card_path = day_dir / f"github-community-{digest.date_str}.{ext}"
        pdf_path = day_dir / f"github-trending-{digest.date_str}.pdf"

        shot_kwargs = {"full_page": True, "type": img_fmt}
        if img_fmt == "jpeg":
            shot_kwargs["quality"] = jpeg_quality

        logger.info("Launching headless Chromium to render cards and PDF into %s", day_dir)
        with sync_playwright() as p:
            browser = self._launch_browser(p)
            try:
                # 1. Render GitHub Daily Trending Card
                page = browser.new_page(viewport={"width": card_width, "height": 1080}, device_scale_factor=1)
                page.set_content(daily_html, wait_until="load")
                page.evaluate("() => document.fonts.ready")
                page.screenshot(path=str(daily_card_path), **shot_kwargs)
                page.close()

                # 2. Render Community Picks Card
                page = browser.new_page(viewport={"width": card_width, "height": 1080}, device_scale_factor=1)
                page.set_content(community_html, wait_until="load")
                page.evaluate("() => document.fonts.ready")
                page.screenshot(path=str(community_card_path), **shot_kwargs)
                page.close()

                # 3. Render Detailed PDF Report
                page = browser.new_page(viewport={"width": 1240, "height": 1754})
                page.set_content(report_html, wait_until="load")
                page.evaluate("() => document.fonts.ready")
                page.pdf(
                    path=str(pdf_path),
                    format=pdf_format,
                    print_background=True,
                    prefer_css_page_size=True,
                )
                page.close()
            finally:
                browser.close()

        logger.info(
            "Rendered artifacts: daily=%s (%.1fKB), community=%s (%.1fKB), pdf=%s (%.1fKB)",
            daily_card_path.name,
            daily_card_path.stat().st_size / 1024,
            community_card_path.name,
            community_card_path.stat().st_size / 1024,
            pdf_path.name,
            pdf_path.stat().st_size / 1024,
        )
        return RenderedArtifacts(
            daily_card_path=daily_card_path,
            community_card_path=community_card_path,
            pdf_path=pdf_path,
            output_dir=day_dir,
        )
