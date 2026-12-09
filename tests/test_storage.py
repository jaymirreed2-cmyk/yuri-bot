"""Tests for the SQLite store: library + review queue lifecycle."""
from __future__ import annotations

from pathlib import Path

import pytest

from storage import (
    YuriStore,
    library_dir,
    pending_dir,
    promote_pending,
    remove_pending,
    store_pending,
)


@pytest.fixture
def store(tmp_path: Path) -> YuriStore:
    """A store backed by a temp SQLite file."""
    db = YuriStore(tmp_path / "data" / "yuri.sqlite3")
    yield db
    db.close()


def test_library_add_and_random_pick(store: YuriStore, gif_bytes: bytes) -> None:
    assert store.random_library_entry() is None
    assert store.library_count() == 0
    first = store.add_library("a" * 64, "a" * 64 + ".gif", None, 1, "Alice", None)
    second = store.add_library("b" * 64, "b" * 64 + ".gif", None, 2, "Bob", None)
    assert store.library_count() == 2
    # Same content hash dedupes to the existing row.
    assert store.add_library("a" * 64, "a" * 64 + ".gif", None, 1, "Alice", None) == first
    assert store.library_count() == 2
    picked = store.random_library_entry()
    assert picked is not None
    assert picked["id"] in (first, second)
    assert store.get_library_entry(first)["submitter_name"] == "Alice"
    assert store.get_library_by_sha("b" * 64)["id"] == second
    assert store.get_library_by_sha("c" * 64) is None


def test_submission_lifecycle(store: YuriStore) -> None:
    assert store.pending_count() == 0
    sub_id = store.add_submission(7, "Carol", "d" * 64, "d" * 64 + ".gif", None)
    row = store.get_submission(sub_id)
    assert row is not None
    assert row["status"] == "pending"
    assert store.pending_count() == 1
    store.set_review_message(sub_id, 111, 222)
    found = store.get_submission_by_review_message(222)
    assert found is not None and found["id"] == sub_id
    assert store.get_submission_by_review_message(999) is None
    store.decide_submission(sub_id, "approved", 9, library_id=5, feed_message_id=333)
    decided = store.get_submission(sub_id)
    assert decided is not None
    assert decided["status"] == "approved"
    assert decided["decided_by_id"] == 9
    assert decided["library_id"] == 5
    assert decided["feed_message_id"] == 333
    assert decided["decided_at"]
    assert store.pending_count() == 0


def test_media_file_helpers(tmp_path: Path, gif_bytes: bytes) -> None:
    data_dir = tmp_path / "data"
    sha256, file_name = store_pending(data_dir, gif_bytes, ".gif")
    assert (pending_dir(data_dir) / file_name).is_file()
    assert file_name == f"{sha256}.gif"
    dest = promote_pending(data_dir, file_name)
    assert dest == library_dir(data_dir) / file_name
    assert dest.is_file()
    assert not (pending_dir(data_dir) / file_name).exists()
    # Removing a missing pending file is a no-op, not an error.
    remove_pending(data_dir, file_name)
    remove_pending(data_dir, "nonexistent.gif")


def test_library_category_defaults_to_general(store: YuriStore) -> None:
    entry_id = store.add_library("a" * 64, "a" * 64 + ".gif", None, 1, "Alice", None)
    assert store.get_library_entry(entry_id)["category"] == "general"
    assert store.library_count_by_category() == {"general": 1}


def test_library_category_filter(store: YuriStore) -> None:
    store.add_library("a" * 64, "a" * 64 + ".gif", None, 1, "Alice", None, "kiss")
    store.add_library("b" * 64, "b" * 64 + ".gif", None, 2, "Bob", None, "hug")
    store.add_library("c" * 64, "c" * 64 + ".gif", None, 3, "Carol", None)
    assert store.library_count_by_category() == {
        "general": 1,
        "hug": 1,
        "kiss": 1,
    }
    for _ in range(5):
        picked = store.random_library_entry(category="kiss")
        assert picked is not None
        assert picked["category"] == "kiss"
        assert picked["sha256"] == "a" * 64
    assert store.random_library_entry(category="missing") is None
    # Unfiltered picks still see every row.
    assert store.random_library_entry() is not None


def test_migrate_library_category_on_old_database(tmp_path: Path) -> None:
    """A pre-category database gains the column; old rows read 'general'."""
    import sqlite3

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True)
    db_path = data_dir / "yuri.sqlite3"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE library (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sha256 TEXT NOT NULL UNIQUE,
            file_name TEXT NOT NULL,
            source_url TEXT,
            submitter_id INTEGER,
            submitter_name TEXT,
            approved_by_id INTEGER,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "INSERT INTO library (sha256, file_name, created_at) "
        "VALUES (?, ?, ?)",
        ("e" * 64, "e" * 64 + ".gif", "2026-11-24T00:00:00+00:00"),
    )
    conn.commit()
    conn.close()
    store = YuriStore(db_path)
    try:
        row = store.get_library_entry(1)
        assert row is not None
        assert row["category"] == "general"
        assert store.library_count_by_category() == {"general": 1}
        # Opening again is a no-op (migration is idempotent).
        store2 = YuriStore(db_path)
        try:
            assert store2.library_count() == 1
        finally:
            store2.close()
    finally:
        store.close()
