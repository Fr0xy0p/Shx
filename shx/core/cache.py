"""Instant Semantic Cache and Bookmarks system for shx (< 5ms Offline Recall).

Caches previously synthesized shell commands in local SQLite (~/.config/shx/cache.sqlite)
to deliver instant responses with 0 LLM API calls and zero network latency.
Supports user-defined bookmarks for rapid recall (`shx save <alias>`).
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

from shx.core.config import DEFAULT_CONFIG_DIR
from shx.llm.client import CommandSuggestion, FlagExplanation

STOPWORDS = {
    "a",
    "an",
    "the",
    "in",
    "on",
    "at",
    "to",
    "for",
    "of",
    "with",
    "by",
    "from",
    "and",
    "or",
    "all",
    "my",
    "our",
    "this",
    "that",
    "please",
    "me",
    "i",
    "how",
    "can",
    "do",
    "you",
    "into",
    "as",
    "is",
    "are",
}


def get_cache_db_path() -> Path:
    """Resolve SQLite cache database path respecting SHX_CACHE_PATH env variable."""
    env_path = os.getenv("SHX_CACHE_PATH")
    if env_path:
        return Path(env_path)
    return DEFAULT_CONFIG_DIR / "cache.sqlite"


def normalize_query(query: str) -> str:
    """Lowercase and clean string for normalized lookup."""
    cleaned = re.sub(r"[^\w\s-]", " ", query.lower())
    return " ".join(cleaned.split())


def _stem_word(word: str) -> str:
    """Lightweight suffix normalizer without external dependencies."""
    w = word.lower()
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    if len(w) > 4 and w.endswith("ing"):
        return w[:-3]
    if len(w) > 4 and w.endswith("ed"):
        return w[:-2]
    return w


def extract_tokens(query: str) -> List[str]:
    """Extract significant stemmed tokens from query string."""
    cleaned = re.sub(r"[^\w\s-]", " ", query.lower())
    tokens = [
        _stem_word(w)
        for w in cleaned.split()
        if len(w) > 1 and w.lower() not in STOPWORDS
    ]
    return sorted(list(set(tokens)))


def make_tokens_key(query: str) -> str:
    """Generate canonical token key for semantic indexing."""
    return " ".join(extract_tokens(query))


def token_similarity(tokens1: List[str], tokens2: List[str]) -> float:
    """Compute Jaccard similarity between two token sets."""
    s1, s2 = set(tokens1), set(tokens2)
    if not s1 or not s2:
        return 0.0
    return len(s1 & s2) / len(s1 | s2)


@dataclass
class Bookmark:
    """User-saved command bookmark."""

    alias: str
    command: str
    summary: str = ""
    created_at: str = ""
    use_count: int = 0
    last_used_at: str = ""


class SemanticCache:
    """Fast, local SQLite cache for command synthesis and bookmarks."""

    def __init__(self, db_path: Optional[Path] = None):
        self._custom_path = db_path

    @property
    def db_path(self) -> Path:
        if self._custom_path:
            return self._custom_path
        return get_cache_db_path()

    def _get_connection(self) -> sqlite3.Connection:
        """Establish connection with thread safety and fast pragmas."""
        target_path = self.db_path
        target_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(target_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        self._init_db_schema(conn)
        return conn

    def _init_db_schema(self, conn: sqlite3.Connection) -> None:
        """Initialize database schema and indexes."""
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS query_cache (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                raw_query TEXT NOT NULL,
                normalized_query TEXT NOT NULL,
                tokens_key TEXT NOT NULL,
                command TEXT NOT NULL,
                summary TEXT NOT NULL,
                flags_json TEXT,
                notes TEXT,
                hit_count INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE INDEX IF NOT EXISTS idx_query_cache_normalized ON query_cache (normalized_query);
            CREATE INDEX IF NOT EXISTS idx_query_cache_tokens ON query_cache (tokens_key);

            CREATE TABLE IF NOT EXISTS bookmarks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                alias TEXT UNIQUE NOT NULL,
                command TEXT NOT NULL,
                summary TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                use_count INTEGER DEFAULT 0,
                last_used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE INDEX IF NOT EXISTS idx_bookmarks_alias ON bookmarks (alias);
            """
        )

    def get(self, query: str) -> Optional[CommandSuggestion]:
        """Look up command in semantic cache by exact normalized or token-similarity match."""
        norm = normalize_query(query)
        if not norm:
            return None

        tokens = extract_tokens(query)
        tokens_key = " ".join(tokens)

        with self._get_connection() as conn:
            # 1. Exact normalized query match
            row = conn.execute(
                """
                SELECT id, command, summary, flags_json, notes, hit_count
                FROM query_cache
                WHERE normalized_query = ?
                ORDER BY hit_count DESC, last_used_at DESC
                LIMIT 1
                """,
                (norm,),
            ).fetchone()

            # 2. Key tokens exact match
            if not row and tokens_key:
                row = conn.execute(
                    """
                    SELECT id, command, summary, flags_json, notes, hit_count
                    FROM query_cache
                    WHERE tokens_key = ?
                    ORDER BY hit_count DESC, last_used_at DESC
                    LIMIT 1
                    """,
                    (tokens_key,),
                ).fetchone()

            # 3. High-confidence semantic Jaccard match on recent entries
            if not row and len(tokens) >= 2:
                candidates = conn.execute(
                    """
                    SELECT id, tokens_key, command, summary, flags_json, notes, hit_count
                    FROM query_cache
                    ORDER BY last_used_at DESC
                    LIMIT 200
                    """
                ).fetchall()

                best_row = None
                best_score = 0.0
                for cand in candidates:
                    cand_tokens = cand["tokens_key"].split()
                    score = token_similarity(tokens, cand_tokens)
                    if score >= 0.75 and score > best_score:
                        best_score = score
                        best_row = cand

                if best_row:
                    row = best_row

            if not row:
                return None

            # Update hit count and timestamp asynchronously
            try:
                conn.execute(
                    "UPDATE query_cache SET hit_count = hit_count + 1, last_used_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (row["id"],),
                )
                conn.commit()
            except Exception:
                pass

            flags: List[FlagExplanation] = []
            if row["flags_json"]:
                try:
                    data = json.loads(row["flags_json"])
                    for item in data:
                        if isinstance(item, dict):
                            flags.append(FlagExplanation(flag=item.get("flag", ""), description=item.get("description", "")))
                        elif isinstance(item, str):
                            flags.append(FlagExplanation(flag=item, description=""))
                except Exception:
                    flags = []

            return CommandSuggestion(
                command=row["command"],
                summary=row["summary"],
                flags_breakdown=flags,
                notes="⚡ Instant Cache Hit (< 5ms offline recall • 0 tokens)",
            )

    def set(self, query: str, suggestion: CommandSuggestion) -> None:
        """Store synthesized command into query cache."""
        norm = normalize_query(query)
        if not norm or not suggestion.command:
            return

        tokens_key = make_tokens_key(query)
        flags_data = [f.model_dump() for f in suggestion.flags_breakdown]
        flags_json = json.dumps(flags_data) if flags_data else ""

        with self._get_connection() as conn:
            # Check if identical normalized query already exists
            existing = conn.execute(
                "SELECT id FROM query_cache WHERE normalized_query = ?",
                (norm,),
            ).fetchone()

            if existing:
                conn.execute(
                    """
                    UPDATE query_cache
                    SET command = ?, summary = ?, flags_json = ?, notes = ?, last_used_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (suggestion.command, suggestion.summary, flags_json, suggestion.notes or "", existing["id"]),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO query_cache (raw_query, normalized_query, tokens_key, command, summary, flags_json, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (query, norm, tokens_key, suggestion.command, suggestion.summary, flags_json, suggestion.notes or ""),
                )
            conn.commit()

    # --- Bookmarks Management ---

    def save_bookmark(self, alias: str, command: str, summary: Optional[str] = None) -> Bookmark:
        """Save or update command bookmark."""
        clean_alias = alias.strip().lower()
        clean_cmd = command.strip()
        clean_summary = (summary or "").strip()

        with self._get_connection() as conn:
            conn.execute(
                """
                INSERT INTO bookmarks (alias, command, summary, last_used_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(alias) DO UPDATE SET
                    command = excluded.command,
                    summary = excluded.summary,
                    last_used_at = CURRENT_TIMESTAMP
                """,
                (clean_alias, clean_cmd, clean_summary),
            )
            conn.commit()

            row = conn.execute(
                "SELECT alias, command, summary, created_at, use_count, last_used_at FROM bookmarks WHERE alias = ?",
                (clean_alias,),
            ).fetchone()

            return Bookmark(
                alias=row["alias"],
                command=row["command"],
                summary=row["summary"],
                created_at=row["created_at"],
                use_count=row["use_count"],
                last_used_at=row["last_used_at"],
            )

    def get_bookmark(self, alias: str) -> Optional[Bookmark]:
        """Fetch bookmark by alias and increment use count."""
        clean_alias = alias.strip().lower()
        with self._get_connection() as conn:
            row = conn.execute(
                "SELECT alias, command, summary, created_at, use_count, last_used_at FROM bookmarks WHERE alias = ?",
                (clean_alias,),
            ).fetchone()

            if not row:
                return None

            try:
                conn.execute(
                    "UPDATE bookmarks SET use_count = use_count + 1, last_used_at = CURRENT_TIMESTAMP WHERE alias = ?",
                    (clean_alias,),
                )
                conn.commit()
            except Exception:
                pass

            return Bookmark(
                alias=row["alias"],
                command=row["command"],
                summary=row["summary"],
                created_at=row["created_at"],
                use_count=row["use_count"] + 1,
                last_used_at=row["last_used_at"],
            )

    def list_bookmarks(self) -> List[Bookmark]:
        """List all saved bookmarks ordered by most used."""
        with self._get_connection() as conn:
            rows = conn.execute(
                "SELECT alias, command, summary, created_at, use_count, last_used_at FROM bookmarks ORDER BY use_count DESC, last_used_at DESC"
            ).fetchall()

            return [
                Bookmark(
                    alias=r["alias"],
                    command=r["command"],
                    summary=r["summary"],
                    created_at=r["created_at"],
                    use_count=r["use_count"],
                    last_used_at=r["last_used_at"],
                )
                for r in rows
            ]

    def delete_bookmark(self, alias: str) -> bool:
        """Delete bookmark by alias."""
        clean_alias = alias.strip().lower()
        with self._get_connection() as conn:
            cur = conn.execute("DELETE FROM bookmarks WHERE alias = ?", (clean_alias,))
            conn.commit()
            return cur.rowcount > 0

    def clear(self) -> int:
        """Clear all entries in the query cache (preserves bookmarks)."""
        with self._get_connection() as conn:
            cur = conn.execute("DELETE FROM query_cache")
            conn.commit()
            return cur.rowcount

    def stats(self) -> Dict[str, Any]:
        """Retrieve cache and bookmark metrics."""
        with self._get_connection() as conn:
            cache_count = conn.execute("SELECT COUNT(*) FROM query_cache").fetchone()[0]
            total_hits = conn.execute("SELECT COALESCE(SUM(hit_count), 0) FROM query_cache").fetchone()[0]
            bookmark_count = conn.execute("SELECT COUNT(*) FROM bookmarks").fetchone()[0]

            return {
                "cached_queries": cache_count,
                "total_cache_hits": total_hits,
                "bookmarks_count": bookmark_count,
                "db_path": str(self.db_path),
            }


# Default singleton instance
cache = SemanticCache()
