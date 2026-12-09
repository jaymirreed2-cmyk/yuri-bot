"""SQLite storage for the Yuri bot: the approved GIF library and the
review queue.

Media bytes live on disk under ``<data_dir>/media/`` (pending submissions
in ``pending/``, approved GIFs in ``library/``), named by content hash so
a resubmitted GIF dedupes instead of duplicating. The database only
stores metadata and file names; file names are always
``<sha256>.<ext>`` and paths are built by this module, never from
user input.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS library (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sha256 TEXT NOT NULL UNIQUE,
    file_name TEXT NOT NULL,
    source_url TEXT,
    submitter_id INTEGER,
    submitter_name TEXT,
    approved_by_id INTEGER,
    category TEXT NOT NULL DEFAULT 'general',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    submitter_id INTEGER NOT NULL,
    submitter_name TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    file_name TEXT NOT NULL,
    source_url TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    review_message_id INTEGER,
    review_channel_id INTEGER,
    feed_message_id INTEGER,
    library_id INTEGER REFERENCES library(id),
    created_at TEXT NOT NULL,
    decided_by_id INTEGER,
    decided_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_submissions_status ON submissions(status);
CREATE INDEX IF NOT EXISTS idx_submissions_review_message
    ON submissions(review_message_id);
CREATE TABLE IF NOT EXISTS guild_name_styles (
    guild_id INTEGER PRIMARY KEY,
    font_id INTEGER NOT NULL,
    effect_id INTEGER NOT NULL,
    colors_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def utcnow_iso() -> str:
    """UTC timestamp in ISO format for created/decided columns."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def pending_dir(data_dir: Path) -> Path:
    """Directory holding not-yet-reviewed submission files."""
    return Path(data_dir) / "media" / "pending"


def library_dir(data_dir: Path) -> Path:
    """Directory holding approved library files."""
    return Path(data_dir) / "media" / "library"


def _atomic_write(path: Path, data: bytes) -> None:
    """Write bytes atomically (temp file + rename) into ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".tmp-", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_path, path)
    finally:
        try:
            tmp_path.unlink()
        except OSError:
            pass


def store_pending(data_dir: Path, data: bytes, suffix: str) -> tuple[str, str]:
    """Store normalized bytes as a pending file; return (sha256, file_name)."""
    digest = hashlib.sha256(data).hexdigest()
    file_name = f"{digest}{suffix}"
    _atomic_write(pending_dir(data_dir) / file_name, data)
    return digest, file_name


def promote_pending(data_dir: Path, file_name: str) -> Path:
    """Move a pending file into the library; return its library path."""
    source = pending_dir(data_dir) / file_name
    dest = library_dir(data_dir) / file_name
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.replace(source, dest)
    return dest


def remove_pending(data_dir: Path, file_name: str) -> None:
    """Delete a pending file, ignoring a missing file."""
    try:
        (pending_dir(data_dir) / file_name).unlink()
    except OSError:
        pass


class YuriStore:
    """Thread-safe SQLite store for the library and the review queue."""

    def __init__(self, db_path: Path) -> None:
        db_path = Path(db_path)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self.data_dir = db_path.parent
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._migrate_library_category()
            self._conn.commit()

    def _migrate_library_category(self) -> None:
        """Add the library.category column to pre-category databases.

        Fresh databases get the column from _SCHEMA; databases created
        before the category feature gain it here (existing rows keep
        the 'general' default). Idempotent — a no-op when present.
        """
        columns = {
            row[1]
            for row in self._conn.execute("PRAGMA table_info(library)")
        }
        if "category" not in columns:
            self._conn.execute(
                "ALTER TABLE library "
                "ADD COLUMN category TEXT NOT NULL DEFAULT 'general'"
            )

    def close(self) -> None:
        """Close the underlying connection (tests / shutdown)."""
        with self._lock:
            self._conn.close()

    # -- library ---------------------------------------------------------

    def add_library(
        self,
        sha256: str,
        file_name: str,
        source_url: str | None,
        submitter_id: int | None,
        submitter_name: str | None,
        approved_by_id: int | None,
        category: str = "general",
    ) -> int:
        """Insert a library row; returns its id (existing id on duplicate)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM library WHERE sha256 = ?", (sha256,)
            ).fetchone()
            if row is not None:
                return int(row["id"])
            cursor = self._conn.execute(
                """
                INSERT INTO library
                    (sha256, file_name, source_url, submitter_id,
                     submitter_name, approved_by_id, category, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    sha256,
                    file_name,
                    source_url,
                    submitter_id,
                    submitter_name,
                    approved_by_id,
                    category,
                    utcnow_iso(),
                ),
            )
            self._conn.commit()
            return int(cursor.lastrowid)

    def get_library_entry(self, entry_id: int) -> dict[str, Any] | None:
        """Return one library row as a dict, or None."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM library WHERE id = ?", (entry_id,)
            ).fetchone()
            return dict(row) if row is not None else None

    def get_library_by_sha(self, sha256: str) -> dict[str, Any] | None:
        """Return the library row for a content hash, or None."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM library WHERE sha256 = ?", (sha256,)
            ).fetchone()
            return dict(row) if row is not None else None

    def random_library_entry(
        self, category: str | None = None
    ) -> dict[str, Any] | None:
        """Return a random approved library row, or None when empty.

        When ``category`` is given, only rows in that category are
        considered (e.g. "kiss" for /yuri-kiss).
        """
        with self._lock:
            if category is None:
                row = self._conn.execute(
                    "SELECT * FROM library ORDER BY RANDOM() LIMIT 1"
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT * FROM library WHERE category = ? "
                    "ORDER BY RANDOM() LIMIT 1",
                    (category,),
                ).fetchone()
            return dict(row) if row is not None else None

    def library_count(self) -> int:
        """Number of approved GIFs in the library."""
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS n FROM library").fetchone()
            return int(row["n"])

    def library_count_by_category(self) -> dict[str, int]:
        """Number of approved GIFs per category ({} when empty)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT category, COUNT(*) AS n FROM library GROUP BY category"
            ).fetchall()
            return {str(row["category"]): int(row["n"]) for row in rows}

    # -- submissions -----------------------------------------------------

    def add_submission(
        self,
        submitter_id: int,
        submitter_name: str,
        sha256: str,
        file_name: str,
        source_url: str | None,
    ) -> int:
        """Insert a pending submission row; returns its id."""
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO submissions
                    (submitter_id, submitter_name, sha256, file_name,
                     source_url, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    submitter_id,
                    submitter_name,
                    sha256,
                    file_name,
                    source_url,
                    utcnow_iso(),
                ),
            )
            self._conn.commit()
            return int(cursor.lastrowid)

    def get_submission(self, submission_id: int) -> dict[str, Any] | None:
        """Return one submission row as a dict, or None."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM submissions WHERE id = ?", (submission_id,)
            ).fetchone()
            return dict(row) if row is not None else None

    def get_submission_by_review_message(
        self, review_message_id: int
    ) -> dict[str, Any] | None:
        """Find a submission by the review card's message id."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM submissions WHERE review_message_id = ?",
                (review_message_id,),
            ).fetchone()
            return dict(row) if row is not None else None

    def set_review_message(
        self, submission_id: int, review_channel_id: int, review_message_id: int
    ) -> None:
        """Record where the review card was posted."""
        with self._lock:
            self._conn.execute(
                """
                UPDATE submissions
                SET review_channel_id = ?, review_message_id = ?
                WHERE id = ?
                """,
                (review_channel_id, review_message_id, submission_id),
            )
            self._conn.commit()

    def decide_submission(
        self,
        submission_id: int,
        status: str,
        decided_by_id: int,
        library_id: int | None = None,
        feed_message_id: int | None = None,
    ) -> None:
        """Mark a submission approved/denied, recording who decided."""
        with self._lock:
            self._conn.execute(
                """
                UPDATE submissions
                SET status = ?, decided_by_id = ?, decided_at = ?,
                    library_id = ?, feed_message_id = ?
                WHERE id = ?
                """,
                (
                    status,
                    decided_by_id,
                    utcnow_iso(),
                    library_id,
                    feed_message_id,
                    submission_id,
                ),
            )
            self._conn.commit()

    def pending_count(self) -> int:
        """Number of submissions still awaiting review."""
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM submissions WHERE status = 'pending'"
            ).fetchone()
            return int(row["n"])

    # -- name styles -----------------------------------------------------

    def save_name_style(
        self, guild_id: int, font_id: int, effect_id: int, colors: list[int]
    ) -> None:
        """Remember one guild's chosen display name style."""
        import json

        with self._lock:
            self._conn.execute(
                """INSERT INTO guild_name_styles
                       (guild_id, font_id, effect_id, colors_json, updated_at)
                   VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(guild_id) DO UPDATE SET
                     font_id = excluded.font_id,
                     effect_id = excluded.effect_id,
                     colors_json = excluded.colors_json,
                     updated_at = excluded.updated_at""",
                (
                    int(guild_id),
                    font_id,
                    effect_id,
                    json.dumps(colors),
                    utcnow_iso(),
                ),
            )
            self._conn.commit()

    def load_name_style(self, guild_id: int) -> dict[str, Any] | None:
        """Return one guild's stored style, or None when it has none."""
        import json

        with self._lock:
            row = self._conn.execute(
                "SELECT font_id, effect_id, colors_json FROM guild_name_styles"
                " WHERE guild_id = ?",
                (int(guild_id),),
            ).fetchone()
        if row is None:
            return None
        return {
            "font_id": int(row["font_id"]),
            "effect_id": int(row["effect_id"]),
            "colors": json.loads(row["colors_json"]),
        }

    def clear_name_style(self, guild_id: int) -> None:
        """Forget one guild's stored style."""
        with self._lock:
            self._conn.execute(
                "DELETE FROM guild_name_styles WHERE guild_id = ?",
                (int(guild_id),),
            )
            self._conn.commit()

    def all_name_style_guild_ids(self) -> list[int]:
        """Guild ids with a stored style (for the startup sync)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT guild_id FROM guild_name_styles",
            ).fetchall()
        return [int(row["guild_id"]) for row in rows]
