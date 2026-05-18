"""
Store module — SQLite database for local article state + Supabase for public data.

Manages: articles, sources, claims, activity log (SQLite)
          comments, users (Supabase — via supabase-py)
"""

import logging
import sqlite3
import uuid
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

logger = logging.getLogger("ed.store")


class Store:
    """Local SQLite store for ED's article pipeline state."""

    def __init__(self, config: dict):
        self.db_path = Path(config["paths"]["db_path"])
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

        # Supabase client (lazy, for comments/auth)
        self._supabase = None
        self._supabase_config = config.get("supabase", {})

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self):
        with self._get_conn() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS articles (
                    id TEXT PRIMARY KEY,
                    seed_video_id TEXT NOT NULL,
                    seed_video_url TEXT NOT NULL,
                    angle TEXT DEFAULT '',
                    title TEXT,
                    slug TEXT UNIQUE,
                    body_md TEXT,
                    transcript_text TEXT,
                    status TEXT DEFAULT 'draft',
                    confidence REAL,
                    review_required INTEGER DEFAULT 0,
                    published_at TEXT,
                    created_at TEXT DEFAULT (datetime('now')),
                    updated_at TEXT DEFAULT (datetime('now'))
                );

                CREATE TABLE IF NOT EXISTS sources (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    article_id TEXT NOT NULL,
                    url TEXT NOT NULL,
                    source_type TEXT,
                    title TEXT,
                    excerpt TEXT,
                    credibility_score REAL,
                    used_in_article INTEGER DEFAULT 0,
                    created_at TEXT DEFAULT (datetime('now')),
                    FOREIGN KEY (article_id) REFERENCES articles(id)
                );

                CREATE TABLE IF NOT EXISTS claims (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    article_id TEXT NOT NULL,
                    claim_text TEXT NOT NULL,
                    source_url TEXT,
                    confidence REAL,
                    verified INTEGER DEFAULT 0,
                    created_at TEXT DEFAULT (datetime('now')),
                    FOREIGN KEY (article_id) REFERENCES articles(id)
                );

                CREATE TABLE IF NOT EXISTS activity_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    article_id TEXT,
                    action TEXT NOT NULL,
                    detail TEXT DEFAULT '',
                    duration_ms INTEGER,
                    created_at TEXT DEFAULT (datetime('now'))
                );

                CREATE INDEX IF NOT EXISTS idx_articles_status ON articles(status);
                CREATE INDEX IF NOT EXISTS idx_sources_article ON sources(article_id);
                CREATE INDEX IF NOT EXISTS idx_activity_article ON activity_log(article_id);
            """)
        logger.debug(f"Database ready: {self.db_path}")

    # ── Article CRUD ──────────────────────────────────────────

    def create_article(
        self,
        seed_video_id: str,
        seed_video_url: str,
        angle: str = "",
    ) -> dict:
        """Create a new article record. Returns the row as dict."""
        article_id = str(uuid.uuid4())[:8]  # Short ID for readability
        now = datetime.now(timezone.utc).isoformat()
        with self._get_conn() as conn:
            conn.execute(
                """INSERT INTO articles (id, seed_video_id, seed_video_url, angle, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (article_id, seed_video_id, seed_video_url, angle, now, now),
            )
        return self.get_article(article_id)

    def get_article(self, article_id: str) -> Optional[dict]:
        with self._get_conn() as conn:
            row = conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,)).fetchone()
        return dict(row) if row else None

    def update_article(self, article_id: str, **kwargs):
        """Update article fields. Only provided kwargs are updated."""
        if not kwargs:
            return
        now = datetime.now(timezone.utc).isoformat()
        kwargs["updated_at"] = now
        set_clause = ", ".join(f"{k} = ?" for k in kwargs)
        values = list(kwargs.values()) + [article_id]
        with self._get_conn() as conn:
            conn.execute(
                f"UPDATE articles SET {set_clause} WHERE id = ?",
                values,
            )

    def list_articles(self, status: Optional[str] = None, limit: int = 20) -> list[dict]:
        with self._get_conn() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM articles WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM articles ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    # ── Sources ───────────────────────────────────────────────

    def add_source(self, article_id: str, source: dict):
        with self._get_conn() as conn:
            conn.execute(
                """INSERT INTO sources (article_id, url, source_type, title, excerpt, credibility_score)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    article_id,
                    source.get("url", ""),
                    source.get("source_type", ""),
                    source.get("title", ""),
                    source.get("excerpt", ""),
                    source.get("credibility_score"),
                ),
            )

    def get_sources(self, article_id: str) -> list[dict]:
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM sources WHERE article_id = ? ORDER BY id",
                (article_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ── Claims ────────────────────────────────────────────────

    def add_claim(self, article_id: str, claim: dict):
        with self._get_conn() as conn:
            conn.execute(
                """INSERT INTO claims (article_id, claim_text, source_url, confidence, verified)
                   VALUES (?, ?, ?, ?, ?)""",
                (
                    article_id,
                    claim.get("claim_text", ""),
                    claim.get("source_url", ""),
                    claim.get("confidence"),
                    claim.get("verified", 0),
                ),
            )

    def get_claims(self, article_id: str) -> list[dict]:
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM claims WHERE article_id = ? ORDER BY id",
                (article_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    # ── Activity Log ──────────────────────────────────────────

    def log_activity(self, article_id: str, action: str, detail: str = ""):
        with self._get_conn() as conn:
            conn.execute(
                "INSERT INTO activity_log (article_id, action, detail) VALUES (?, ?, ?)",
                (article_id, action, detail),
            )

    def get_activity(self, article_id: str, limit: int = 20) -> list[dict]:
        with self._get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM activity_log WHERE article_id = ? ORDER BY created_at DESC LIMIT ?",
                (article_id, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    # ── Supabase (Public Data) ────────────────────────────────

    def _get_supabase(self):
        """Lazy-init Supabase client."""
        if self._supabase is None:
            supabase_url = self._supabase_config.get("url", "")
            supabase_key = self._supabase_config.get("anon_key", "")
            if not supabase_url or not supabase_key:
                logger.warning("Supabase not configured — comments unavailable.")
                return None
            from supabase import create_client
            self._supabase = create_client(supabase_url, supabase_key)
        return self._supabase

    def get_comments(self, article_slug: str) -> list[dict]:
        """Fetch comments for an article from Supabase."""
        supabase = self._get_supabase()
        if not supabase:
            return []
        try:
            result = supabase.table("comments") \
                .select("id, body, created_at, user_id") \
                .eq("article_slug", article_slug) \
                .order("created_at", desc=False) \
                .execute()
            return result.data or []
        except Exception as e:
            logger.error(f"Failed to fetch comments: {e}")
            return []
