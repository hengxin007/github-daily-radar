from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class Notifier(ABC):
    name: str = "base"

    @abstractmethod
    def is_configured(self) -> bool:
        """Return True if required credentials are present."""

    @abstractmethod
    def send_text(self, text: str) -> None:
        """Send a plain text notification or alert."""

    @abstractmethod
    def send_digest(
        self,
        summary_text: str,
        daily_card_path: Path,
        community_card_path: Path,
        pdf_path: Path,
    ) -> None:
        """Send the full daily package: summary + 2 cards + PDF report."""
