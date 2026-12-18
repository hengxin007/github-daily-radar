from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Iterable

from radar.models import RepoItem


class HistoryStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS repo_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    full_name TEXT NOT NULL,
                    snapshot_date TEXT NOT NULL,
                    stars INTEGER NOT NULL,
                    forks INTEGER NOT NULL,
                    section TEXT NOT NULL,
                    sources TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    UNIQUE(full_name, snapshot_date, section)
                );

                CREATE INDEX IF NOT EXISTS idx_snapshots_repo_date
                    ON repo_snapshots(full_name, snapshot_date DESC);

                CREATE INDEX IF NOT EXISTS idx_snapshots_section_date
                    ON repo_snapshots(section, snapshot_date DESC);

                CREATE TABLE IF NOT EXISTS daily_runs (
                    run_date TEXT PRIMARY KEY,
                    generated_at TEXT,
                    pushed_at TEXT,
                    daily_card_path TEXT,
                    community_card_path TEXT,
                    pdf_path TEXT,
                    summary_text TEXT,
                    status TEXT DEFAULT 'pending'
                );

                CREATE TABLE IF NOT EXISTS translation_cache (
                    src_text TEXT PRIMARY KEY,
                    zh_text TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )

    def get_recent_community_repos(self, today: str, days: int = 7) -> set[str]:
        if days <= 0:
            return set()
        today_dt = date.fromisoformat(today)
        cutoff = (today_dt - timedelta(days=days)).isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT lower(full_name) AS name
                FROM repo_snapshots
                WHERE section = 'community'
                  AND snapshot_date >= ?
                  AND snapshot_date < ?
                """,
                (cutoff, today),
            ).fetchall()
        return {row["name"] for row in rows}

    def attach_previous_snapshots(self, items: Iterable[RepoItem], today: str) -> None:
        with self._connect() as conn:
            for item in items:
                row = conn.execute(
                    """
                    SELECT snapshot_date, stars
                    FROM repo_snapshots
                    WHERE lower(full_name) = lower(?)
                      AND snapshot_date < ?
                    ORDER BY snapshot_date DESC
                    LIMIT 1
                    """,
                    (item.full_name, today),
                ).fetchone()
                if row:
                    item.prev_snapshot_date = str(row["snapshot_date"])
                    item.prev_stars = int(row["stars"])
                    item.star_delta_local = item.stars - item.prev_stars

    def save_snapshots(self, items: Iterable[RepoItem], snapshot_date: str) -> None:
        now = datetime.utcnow().isoformat(timespec="seconds") + "Z"
        with self._connect() as conn:
            for item in items:
                conn.execute(
                    """
                    INSERT INTO repo_snapshots
                        (full_name, snapshot_date, stars, forks, section, sources, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(full_name, snapshot_date, section) DO UPDATE SET
                        stars = excluded.stars,
                        forks = excluded.forks,
                        sources = excluded.sources,
                        created_at = excluded.created_at
                    """,
                    (
                        item.full_name,
                        snapshot_date,
                        item.stars,
                        item.forks,
                        item.section,
                        ",".join(item.sources),
                        now,
                    ),
                )

    def get_cached_translation(self, src_text: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT zh_text FROM translation_cache WHERE src_text = ?",
                (src_text,),
            ).fetchone()
        return str(row["zh_text"]) if row else None

    def save_cached_translation(self, src_text: str, zh_text: str) -> None:
        now = datetime.utcnow().isoformat(timespec="seconds") + "Z"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO translation_cache (src_text, zh_text, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(src_text) DO UPDATE SET
                    zh_text = excluded.zh_text,
                    updated_at = excluded.updated_at
                """,
                (src_text, zh_text, now),
            )

    def save_generated_run(
        self,
        run_date: str,
        daily_card_path: Path,
        community_card_path: Path,
        pdf_path: Path,
        summary_text: str,
    ) -> None:
        now = datetime.utcnow().isoformat(timespec="seconds") + "Z"
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO daily_runs
                    (run_date, generated_at, daily_card_path, community_card_path, pdf_path, summary_text, status)
                VALUES (?, ?, ?, ?, ?, ?, 'generated')
                ON CONFLICT(run_date) DO UPDATE SET
                    generated_at = excluded.generated_at,
                    daily_card_path = excluded.daily_card_path,
                    community_card_path = excluded.community_card_path,
                    pdf_path = excluded.pdf_path,
                    summary_text = excluded.summary_text,
                    status = CASE WHEN daily_runs.status = 'pushed' THEN 'pushed' ELSE 'generated' END
                """,
                (
                    run_date,
                    now,
                    str(daily_card_path),
                    str(community_card_path),
                    str(pdf_path),
                    summary_text,
                ),
            )

    def get_run(self, run_date: str) -> dict | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM daily_runs WHERE run_date = ?",
                (run_date,),
            ).fetchone()
        return dict(row) if row else None

    def mark_pushed(self, run_date: str) -> None:
        now = datetime.utcnow().isoformat(timespec="seconds") + "Z"
        with self._connect() as conn:
            conn.execute(
                "UPDATE daily_runs SET pushed_at = ?, status = 'pushed' WHERE run_date = ?",
                (now, run_date),
            )

    def prune_and_compact(
        self,
        today: str,
        cache_retention_days: int = 60,
        snapshot_retention_days: int = 365,
        run_retention_days: int = 365,
    ) -> dict[str, int]:
        """Keep SQLite permanently bounded (<5MB even after years of unattended runs)."""
        today_dt = date.fromisoformat(today)
        cache_cutoff = (today_dt - timedelta(days=cache_retention_days)).isoformat()
        snap_cutoff = (today_dt - timedelta(days=snapshot_retention_days)).isoformat()
        run_cutoff = (today_dt - timedelta(days=run_retention_days)).isoformat()

        with self._connect() as conn:
            c1 = conn.execute(
                "DELETE FROM translation_cache WHERE updated_at < ?",
                (cache_cutoff,),
            ).rowcount
            c2 = conn.execute(
                "DELETE FROM repo_snapshots WHERE snapshot_date < ?",
                (snap_cutoff,),
            ).rowcount
            c3 = conn.execute(
                "DELETE FROM daily_runs WHERE run_date < ?",
                (run_cutoff,),
            ).rowcount

        # Run VACUUM on the 1st of each month (or when rows were deleted) to reclaim disk pages
        if today_dt.day == 1 or (c1 + c2 + c3) >= 100:
            conn = sqlite3.connect(self.db_path)
            try:
                conn.execute("VACUUM")
            finally:
                conn.close()

        return {"cache_deleted": c1, "snapshots_deleted": c2, "runs_deleted": c3}
