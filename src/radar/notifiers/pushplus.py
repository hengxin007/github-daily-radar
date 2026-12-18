from __future__ import annotations

import logging
from pathlib import Path

import httpx

from radar.config import AppConfig
from radar.notifiers.base import Notifier

logger = logging.getLogger(__name__)


class PushPlusNotifier(Notifier):
    """可选扩展：PushPlus 微信服务号推送（纯文字/HTML 摘要，不支持 PDF 附件）。"""

    name = "pushplus"
    API_URL = "https://www.pushplus.plus/send"

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg

    def is_configured(self) -> bool:
        return bool(self.cfg.pushplus_token)

    def send_text(self, text: str) -> None:
        self._post("GitHub 每日开源雷达通知", text)

    def send_digest(
        self,
        summary_text: str,
        daily_card_path: Path,
        community_card_path: Path,
        pdf_path: Path,
    ) -> None:
        body = (
            f"{summary_text}\n\n"
            f"（提示：PushPlus 不支持直接发送 PDF 附件，完整图片与 PDF 已保存在服务器：{pdf_path.parent}；"
            f"如需在微信直接看高清图和 PDF，请使用 wecom 企业微信自建应用通道。）"
        )
        self._post("GitHub 每日开源雷达简报", body)

    def _post(self, title: str, content: str) -> None:
        with httpx.Client(timeout=20.0) as client:
            r = client.post(
                self.API_URL,
                json={
                    "token": self.cfg.pushplus_token,
                    "title": title,
                    "content": content.replace("\n", "<br/>"),
                    "template": "html",
                },
            )
            r.raise_for_status()
            data = r.json()
            if data.get("code") != 200:
                raise RuntimeError(f"PushPlus 推送失败: {data}")
