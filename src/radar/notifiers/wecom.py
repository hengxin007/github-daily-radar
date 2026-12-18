from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

import httpx

from radar.config import AppConfig
from radar.notifiers.base import Notifier

logger = logging.getLogger(__name__)


class WeComNotifier(Notifier):
    """企业微信自建应用推送器（通过“微信插件”同步到个人微信 PC/手机端）。
    严格使用 text + image + file 原生消息类型，100% 兼容个人微信查看。
    """

    name = "wecom"
    API_BASE = "https://qyapi.weixin.qq.com/cgi-bin"

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg

    def is_configured(self) -> bool:
        return bool(self.cfg.wecom_corp_id and self.cfg.wecom_agent_id and self.cfg.wecom_secret)

    def _get_token(self, client: httpx.Client) -> str:
        r = client.get(
            f"{self.API_BASE}/gettoken",
            params={
                "corpid": self.cfg.wecom_corp_id,
                "corpsecret": self.cfg.wecom_secret,
            },
        )
        r.raise_for_status()
        data = r.json()
        if data.get("errcode", 0) != 0:
            raise RuntimeError(f"企业微信获取 access_token 失败: {data}")
        return str(data["access_token"])

    def _upload_media(self, client: httpx.Client, token: str, media_type: str, file_path: Path) -> str:
        mime = "application/pdf" if media_type == "file" else "image/jpeg"
        if file_path.suffix.lower() == ".png":
            mime = "image/png"
        with file_path.open("rb") as fh:
            r = client.post(
                f"{self.API_BASE}/media/upload",
                params={"access_token": token, "type": media_type},
                files={"media": (file_path.name, fh, mime)},
            )
        r.raise_for_status()
        data = r.json()
        if data.get("errcode", 0) != 0:
            raise RuntimeError(f"企业微信上传素材 {file_path.name} 失败: {data}")
        return str(data["media_id"])

    def _send_message(self, client: httpx.Client, token: str, payload: dict[str, Any]) -> None:
        full_payload = {
            "touser": self.cfg.wecom_to_user,
            "agentid": int(self.cfg.wecom_agent_id),
            **payload,
        }
        r = client.post(
            f"{self.API_BASE}/message/send",
            params={"access_token": token},
            json=full_payload,
        )
        r.raise_for_status()
        data = r.json()
        errcode = data.get("errcode", 0)
        if errcode != 0:
            hint = ""
            if errcode == 60020:
                hint = "（请到企业微信后台 → 应用详情 → 企业可信IP 中添加当前 VPS 公网 IP）"
            raise RuntimeError(f"企业微信发送消息失败: {data}{hint}")

    def send_text(self, text: str) -> None:
        if not self.is_configured():
            raise RuntimeError("企业微信未配置 WECOM_CORP_ID / WECOM_AGENT_ID / WECOM_SECRET")
        with httpx.Client(timeout=30.0) as client:
            token = self._get_token(client)
            self._send_message(client, token, {"msgtype": "text", "text": {"content": text}})

    def send_digest(
        self,
        summary_text: str,
        daily_card_path: Path,
        community_card_path: Path,
        pdf_path: Path,
    ) -> None:
        if not self.is_configured():
            raise RuntimeError("企业微信未配置 WECOM_CORP_ID / WECOM_AGENT_ID / WECOM_SECRET")

        with httpx.Client(timeout=60.0) as client:
            token = self._get_token(client)

            # 1. Text briefing header
            logger.info("[WeCom] Sending text summary...")
            self._send_message(client, token, {"msgtype": "text", "text": {"content": summary_text}})
            time.sleep(0.6)

            # 2. Daily Trending Card image
            logger.info("[WeCom] Uploading & sending daily card: %s", daily_card_path.name)
            daily_mid = self._upload_media(client, token, "image", daily_card_path)
            self._send_message(client, token, {"msgtype": "image", "image": {"media_id": daily_mid}})
            time.sleep(0.6)

            # 3. Community Picks Card image
            logger.info("[WeCom] Uploading & sending community card: %s", community_card_path.name)
            comm_mid = self._upload_media(client, token, "image", community_card_path)
            self._send_message(client, token, {"msgtype": "image", "image": {"media_id": comm_mid}})
            time.sleep(0.6)

            # 4. Detailed PDF report file
            logger.info("[WeCom] Uploading & sending PDF report: %s", pdf_path.name)
            pdf_mid = self._upload_media(client, token, "file", pdf_path)
            self._send_message(client, token, {"msgtype": "file", "file": {"media_id": pdf_mid}})

        logger.info("[WeCom] All 4 messages (text + 2 images + PDF) delivered successfully!")
