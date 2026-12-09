"""Tests for seed.py: new {"gifs": [...]} shape + old {"urls": [...]} shape."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import seed
from config import Config
from seed import parse_seed_entries
from storage import YuriStore


def test_parse_seed_entries_new_shape() -> None:
    entries = parse_seed_entries(
        {
            "gifs": [
                {"url": "https://cdn.example.com/k1.gif", "category": "kiss"},
                {"url": "https://cdn.example.com/h1.gif", "category": "hug"},
                {"url": "https://cdn.example.com/g1.gif"},
                {"url": "  ", "category": "kiss"},
                {"category": "kiss"},
                "not-a-dict",
            ]
        }
    )
    assert entries == [
        ("https://cdn.example.com/k1.gif", "kiss"),
        ("https://cdn.example.com/h1.gif", "hug"),
        ("https://cdn.example.com/g1.gif", "general"),
    ]


def test_parse_seed_entries_old_shape() -> None:
    entries = parse_seed_entries(
        {"urls": ["https://cdn.example.com/a.gif", "  ", 42]}
    )
    assert entries == [("https://cdn.example.com/a.gif", "general")]


def test_parse_seed_entries_unknown_shape() -> None:
    assert parse_seed_entries({"nonsense": []}) is None
    assert parse_seed_entries(["not", "a", "dict"]) is None
    assert parse_seed_entries(None) is None


def _seed_config(tmp_path: Path, seed_file: Path) -> Config:
    return Config(
        token="x",
        feed_channel_id=222,
        review_channel_id=111,
        data_dir=tmp_path / "data",
        seed_file=seed_file,
    )


async def _fake_fetch(url: str) -> bytes:
    return b"fake-gif-bytes:" + url.encode()


def _fake_normalize(data: bytes):
    import hashlib

    # Pretend every fetched blob is a valid GIF (offline: no Pillow).
    return data, ".gif"


async def test_seed_new_shape_stores_categories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_file = tmp_path / "seed.json"
    seed_file.write_text(
        json.dumps(
            {
                "gifs": [
                    {"url": "https://cdn.example.com/k1.gif", "category": "kiss"},
                    {"url": "https://cdn.example.com/h1.gif", "category": "hug"},
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(seed, "fetch_url_image", _fake_fetch)
    monkeypatch.setattr(seed, "normalize_image", _fake_normalize)
    added, skipped, failed = await seed.seed(_seed_config(tmp_path, seed_file))
    assert (added, skipped, failed) == (2, 0, 0)
    store = YuriStore(tmp_path / "data" / "yuri.sqlite3")
    try:
        assert store.library_count_by_category() == {"hug": 1, "kiss": 1}
        kiss = store.random_library_entry(category="kiss")
        assert kiss is not None
        assert kiss["source_url"] == "https://cdn.example.com/k1.gif"
    finally:
        store.close()


async def test_seed_old_shape_defaults_to_general(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_file = tmp_path / "seed.json"
    seed_file.write_text(
        json.dumps({"urls": ["https://cdn.example.com/a.gif"]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(seed, "fetch_url_image", _fake_fetch)
    monkeypatch.setattr(seed, "normalize_image", _fake_normalize)
    added, skipped, failed = await seed.seed(_seed_config(tmp_path, seed_file))
    assert (added, skipped, failed) == (1, 0, 0)
    store = YuriStore(tmp_path / "data" / "yuri.sqlite3")
    try:
        assert store.library_count_by_category() == {"general": 1}
    finally:
        store.close()


async def test_seed_rerun_skips_duplicates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed_file = tmp_path / "seed.json"
    seed_file.write_text(
        json.dumps(
            {"gifs": [{"url": "https://cdn.example.com/k1.gif", "category": "kiss"}]}
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(seed, "fetch_url_image", _fake_fetch)
    monkeypatch.setattr(seed, "normalize_image", _fake_normalize)
    config = _seed_config(tmp_path, seed_file)
    assert await seed.seed(config) == (1, 0, 0)
    assert await seed.seed(config) == (0, 1, 0)


async def test_seed_missing_file_is_noop(tmp_path: Path) -> None:
    config = _seed_config(tmp_path, tmp_path / "nope.json")
    assert await seed.seed(config) == (0, 0, 0)


def test_append_seed_entry_creates_and_dedupes(tmp_path: Path) -> None:
    from seed import append_seed_entry

    seed_file = tmp_path / "seed.json"
    assert append_seed_entry(seed_file, "https://cdn.example.com/k1.gif", "kiss")
    assert json.loads(seed_file.read_text(encoding="utf-8")) == {
        "gifs": [{"url": "https://cdn.example.com/k1.gif", "category": "kiss"}]
    }
    # Same URL again: no duplicate row.
    assert not append_seed_entry(
        seed_file, "https://cdn.example.com/k1.gif", "kiss"
    )
    assert len(parse_seed_entries(json.loads(seed_file.read_text(encoding="utf-8")))) == 1


def test_append_seed_entry_adds_to_existing_file(tmp_path: Path) -> None:
    from seed import append_seed_entry

    seed_file = tmp_path / "seed.json"
    seed_file.write_text(
        json.dumps(
            {"gifs": [{"url": "https://cdn.example.com/k1.gif", "category": "kiss"}]}
        ),
        encoding="utf-8",
    )
    assert append_seed_entry(seed_file, "https://cdn.example.com/h1.gif", "hug")
    entries = parse_seed_entries(json.loads(seed_file.read_text(encoding="utf-8")))
    assert entries == [
        ("https://cdn.example.com/k1.gif", "kiss"),
        ("https://cdn.example.com/h1.gif", "hug"),
    ]


def test_append_seed_entry_unknown_shape_is_noop(tmp_path: Path) -> None:
    from seed import append_seed_entry

    seed_file = tmp_path / "seed.json"
    seed_file.write_text(json.dumps({"nonsense": []}), encoding="utf-8")
    assert not append_seed_entry(seed_file, "https://cdn.example.com/k1.gif", "kiss")
