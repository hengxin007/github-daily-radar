from __future__ import annotations

import base64
import logging
from pathlib import Path
from typing import Any

import httpx

from radar.config import AppConfig
from radar.notifiers.base import Notifier

logger = logging.getLogger(__name__)


class OneBotNotifier(Notifier):
    """可选扩展：OneBot v11 (NapCat / Lagrange) QQ 机器人推送器。"""

    name = "onebot"

    def __init__(self, cfg: AppConfig) -> None:
        self.cfg = cfg

    def is_configured(self) -> bool:
        return bool(self.cfg.onebot_http_url and self.cfg.onebot_target_id)

    def _headers(self) -> dict[str, str]:
        h = {"Content-Type": "application/json"}
        if self.cfg.onebot_access_token:
            h["Authorization"] = f"Bearer {self.cfg.onebot_access_token}"
        return h

    def _call(self, client: httpx.Client, endpoint: str, payload: dict[str, Any]) -> None:
        r = client.post(f"{self.cfg.onebot_http_url}/{endpoint}", headers=self._headers(), json=payload)
        r.raise_for_status()
        data = r.json()
        if data.get("status") == "failed":
            raise RuntimeError(f"OneBot {endpoint} failed: {data}")

    def _send_msg(self, client: httpx.Client, message: list[dict[str, Any]]) -> None:
        is_group = self.cfg.onebot_target_type.lower() == "group"
        endpoint = "send_group_msg" if is_group else "send_private_msg"
        id_key = "group_id" if is_group else "user_id"
        self._call(client, endpoint, {id_key: int(self.cfg.onebot_target_id), "message": message})

    def send_text(self, text: str) -> None:
        with httpx.Client(timeout=30.0) as client:
            self._send_msg(client, [{"type": "text", "data": {"text": text}}])

    def send_digest(
        self,
        summary_text: str,
        daily_card_path: Path,
        community_card_path: Path,
        pdf_path: Path,
    ) -> None:
        with httpx.Client(timeout=60.0) as client:
            daily_b64 = base64.b64encode(daily_card_path.read_bytes()).decode("ascii")
            comm_b64 = base64.b64encode(community_card_path.read_bytes()).decode("ascii")

            self._send_msg(
                client,
                [
                    {"type": "text", "data": {"text": summary_text}},
                    {"type": "image", "data": {"file": f"base64://{daily_b64}"}},
                    {"type": "image", "data": {"file": f"base64://{comm_b64}"}},
                ],
            )

            # NapCat / OneBot file upload (requires shared path or base64 support depending on impl)
            is_group = self.cfg.onebot_target_type.lower() == "group"
            try:
                endpoint = "upload_group_file" if is_group else "upload_private_file"
                id_key = "group_id" if is_group else "user_id"
                self._call(
                    client,
                    endpoint,
                    {
                        id_key: int(self.cfg.onebot_target_id),
                        "file": str(pdf_path.resolve()),
                        "name": pdf_path.name,
                    },
                )
            except Exception as exc:
                logger.warning("[OneBot] PDF upload failed (images already sent): %s", exc)
