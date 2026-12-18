from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


@dataclass
class AppConfig:
    base_dir: Path
    data_dir: Path
    output_dir: Path
    db_path: Path

    tz: str = "Asia/Shanghai"
    collect_time: str = "09:20"
    push_time: str = "09:30"
    retention_days: int = 30
    http_proxy: str | None = None

    github_token: str = ""

    llm_enabled: bool = False
    llm_base_url: str = "https://api.deepseek.com/v1"
    llm_api_key: str = ""
    llm_model: str = "deepseek-chat"
    free_translate_enabled: bool = True

    notifiers: list[str] = field(default_factory=lambda: ["wecom"])

    wecom_corp_id: str = ""
    wecom_agent_id: str = ""
    wecom_secret: str = ""
    wecom_to_user: str = "@all"

    onebot_http_url: str = ""
    onebot_access_token: str = ""
    onebot_target_type: str = "private"
    onebot_target_id: str = ""

    pushplus_token: str = ""

    yaml_cfg: dict[str, Any] = field(default_factory=dict)

    @property
    def github_cfg(self) -> dict[str, Any]:
        return self.yaml_cfg.get("github", {})

    @property
    def community_cfg(self) -> dict[str, Any]:
        return self.yaml_cfg.get("community", {})

    @property
    def feedback_cfg(self) -> dict[str, Any]:
        return self.yaml_cfg.get("feedback", {})

    @property
    def render_cfg(self) -> dict[str, Any]:
        return self.yaml_cfg.get("render", {})


def load_config(project_root: Path | None = None) -> AppConfig:
    root = project_root or Path(os.getenv("RADAR_ROOT", Path.cwd())).resolve()
    env_file = root / ".env"
    if env_file.exists():
        load_dotenv(env_file, override=False)
    else:
        load_dotenv(override=False)

    cfg_path = root / "config.yaml"
    yaml_cfg: dict[str, Any] = {}
    if cfg_path.exists():
        with cfg_path.open("r", encoding="utf-8") as fh:
            yaml_cfg = yaml.safe_load(fh) or {}

    data_dir = Path(os.getenv("RADAR_DATA_DIR", root / "data")).resolve()
    output_dir = data_dir / "output"
    db_path = data_dir / "history.db"
    data_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    raw_notifiers = os.getenv("NOTIFIERS", "wecom")
    notifiers = [n.strip().lower() for n in raw_notifiers.split(",") if n.strip()]

    proxy = os.getenv("HTTP_PROXY") or os.getenv("HTTPS_PROXY") or None
    if proxy and not proxy.strip():
        proxy = None

    return AppConfig(
        base_dir=root,
        data_dir=data_dir,
        output_dir=output_dir,
        db_path=db_path,
        tz=os.getenv("TZ", "Asia/Shanghai").strip() or "Asia/Shanghai",
        collect_time=os.getenv("COLLECT_TIME", "09:20").strip() or "09:20",
        push_time=os.getenv("PUSH_TIME", "09:30").strip() or "09:30",
        retention_days=_env_int("RETENTION_DAYS", 30),
        http_proxy=proxy,
        github_token=os.getenv("GITHUB_TOKEN", "").strip(),
        llm_enabled=_env_bool("LLM_ENABLED", False),
        llm_base_url=os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1").strip().rstrip("/"),
        llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
        llm_model=os.getenv("LLM_MODEL", "deepseek-chat").strip() or "deepseek-chat",
        free_translate_enabled=_env_bool("FREE_TRANSLATE_ENABLED", True),
        notifiers=notifiers,
        wecom_corp_id=os.getenv("WECOM_CORP_ID", "").strip(),
        wecom_agent_id=os.getenv("WECOM_AGENT_ID", "").strip(),
        wecom_secret=os.getenv("WECOM_SECRET", "").strip(),
        wecom_to_user=os.getenv("WECOM_TO_USER", "@all").strip() or "@all",
        onebot_http_url=os.getenv("ONEBOT_HTTP_URL", "").strip().rstrip("/"),
        onebot_access_token=os.getenv("ONEBOT_ACCESS_TOKEN", "").strip(),
        onebot_target_type=os.getenv("ONEBOT_TARGET_TYPE", "private").strip() or "private",
        onebot_target_id=os.getenv("ONEBOT_TARGET_ID", "").strip(),
        pushplus_token=os.getenv("PUSHPLUS_TOKEN", "").strip(),
        yaml_cfg=yaml_cfg,
    )
