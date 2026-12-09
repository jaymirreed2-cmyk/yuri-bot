"""Seed the Yuri library from a JSON list of GIF URLs.

Usage:
    python seed.py

Reads ``seed_library.json`` (or ``$YURI_SEED_FILE``) — a JSON object
in one of two shapes:

- ``{"gifs": [{"url": "...", "category": "kiss"}, ...]}`` — the
  current shape; each entry carries its library category.
- ``{"urls": ["...", ...]}`` — the v1 shape, still accepted; those
  entries get category ``'general'``.

Direct GIF links work best (R2/CDN URLs are stable, unlike signed
Discord attachment URLs). Each URL is fetched through the DNS-pinned
intake path, validated with Pillow (GIFs preserved, 20 MB cap, videos
rejected), and stored as a library file. Duplicates (same content
hash) are skipped.

Seeding is Kumie's call — the seed file ships empty. Add URLs, run
this script, restart the bot (or just run it while the bot is running;
the library is read live from SQLite).
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from config import Config
from intake import IntakeError, fetch_url_image, normalize_image, sha256_hex
from storage import YuriStore, promote_pending, remove_pending, store_pending


def parse_seed_entries(payload: object) -> list[tuple[str, str]] | None:
    """Normalize a seed file payload to (url, category) pairs.

    Returns None when the payload is not a recognized seed shape.
    """
    if not isinstance(payload, dict):
        return None
    gifs = payload.get("gifs")
    if isinstance(gifs, list):
        entries: list[tuple[str, str]] = []
        for item in gifs:
            if not isinstance(item, dict):
                continue
            url = item.get("url")
            if not isinstance(url, str) or not url.strip():
                continue
            category = item.get("category")
            entries.append(
                (
                    url.strip(),
                    category.strip() if isinstance(category, str) and category.strip() else "general",
                )
            )
        return entries
    urls = payload.get("urls")
    if isinstance(urls, list):
        return [
            (url.strip(), "general")
            for url in urls
            if isinstance(url, str) and url.strip()
        ]
    return None


def append_seed_entry(seed_path: Path, url: str, category: str) -> bool:
    """Append one ``{"url", "category"}`` entry to the seed file.

    Used by /addkiss so a URL-added GIF survives a re-seed. Dedupes
    by URL and writes atomically. Returns True when an entry was
    added, False when the URL was already there or the file could
    not be read/written (a bad seed file must never break the add
    itself — the library row is already stored by then).
    """
    try:
        if seed_path.is_file():
            payload = json.loads(seed_path.read_text(encoding="utf-8"))
        else:
            payload = {"gifs": []}
        entries = parse_seed_entries(payload)
        if entries is None:
            return False
        if any(existing_url == url for existing_url, _ in entries):
            return False
        gifs = payload.get("gifs")
        if not isinstance(gifs, list):
            return False
        gifs.append({"url": url, "category": category})
        tmp_path = seed_path.with_name(seed_path.name + ".tmp")
        tmp_path.write_text(
            json.dumps(payload, indent=2) + "\n", encoding="utf-8"
        )
        os.replace(tmp_path, seed_path)
        return True
    except (OSError, ValueError):
        return False


async def seed(config: Config) -> tuple[int, int, int]:
    """Load the seed file into the library.

    Returns (added, skipped, failed). Prints one line per URL.
    """
    seed_path = config.seed_file
    if not seed_path.is_file():
        print(f"No seed file at {seed_path} — nothing to do.")
        return 0, 0, 0
    try:
        payload = json.loads(seed_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"Seed file {seed_path} is not readable JSON: {exc}")
        return 0, 0, 1
    entries = parse_seed_entries(payload)
    if entries is None:
        print(
            f"Seed file {seed_path} needs a top-level "
            '{"gifs": [{"url": ..., "category": ...}]} or '
            '{"urls": [...]} list.'
        )
        return 0, 0, 1

    store = YuriStore(config.data_dir / "yuri.sqlite3")
    added = skipped = failed = 0
    try:
        for url, category in entries:
            try:
                raw = await fetch_url_image(url)
                prepared = normalize_image(raw)
                if prepared is None:
                    print(f"FAIL {url}: not a usable image")
                    failed += 1
                    continue
                normalized, suffix = prepared
                digest = sha256_hex(normalized)
                if store.get_library_by_sha(digest) is not None:
                    print(f"SKIP {url}: already in the library")
                    skipped += 1
                    continue
                sha256, file_name = store_pending(
                    config.data_dir, normalized, suffix
                )
                promote_pending(config.data_dir, file_name)
                store.add_library(
                    sha256, file_name, url, None, None, None, category
                )
                print(f"OK   [{category}] {url}")
                added += 1
            except IntakeError as exc:
                print(f"FAIL {url}: {exc}")
                failed += 1
    finally:
        store.close()
    print(f"Seed done: {added} added, {skipped} skipped, {failed} failed.")
    return added, skipped, failed


def _config_for_seed() -> Config:
    """Config for seeding: token/channels are not needed, so stub them."""
    load_dotenv()
    try:
        return Config.from_env()
    except ValueError:
        # Seeding does not need a token or channels — build a minimal
        # config from just the data dir / seed file overrides.
        import os

        return Config(
            token="",
            feed_channel_id=0,
            review_channel_id=0,
            data_dir=Path((os.environ.get("YURI_DATA_DIR") or "data").strip() or "data"),
            seed_file=Path(
                (os.environ.get("YURI_SEED_FILE") or "seed_library.json").strip()
                or "seed_library.json"
            ),
        )


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(seed(_config_for_seed()))[2] == 0 else 1)
