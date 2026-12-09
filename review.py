"""Review-queue service: submission intake, review cards, approve/deny.

This module owns the Discord I/O for the queue (fetching channels,
posting cards and feed embeds). The pure pieces — embed layouts in
``feed.py``, bytes validation in ``intake.py``, rows in ``storage.py`` —
stay separate so they can be tested without Discord.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import discord

from config import Config
from feed import build_decided_embed, build_feed_embed, build_review_embed
from intake import IntakeError, explain_rejection, normalize_image, sha256_hex
from storage import (
    library_dir,
    pending_dir,
    promote_pending,
    remove_pending,
    store_pending,
)


class ReviewError(ValueError):
    """A review action could not be carried out (message safe to show)."""


# Discord's default bot/webhook upload limit is 20 MiB (raised from 8 MiB
# in Sept 2026); boosted servers allow more (50 MiB at Level 2,
# 100 MiB at Level 3). The library is served as attachments, so a
# bigger file could never be posted by the bot — refuse it at add
# time instead of landing a GIF /yuri can never serve.
MAX_SEND_BYTES = 20 * 1024 * 1024


async def add_direct_to_library(
    store: Any,
    config: Config,
    user_id: int,
    user_name: str,
    data: bytes,
    source_url: str | None,
    category: str = "kiss",
) -> tuple[dict[str, Any], bool]:
    """Validate bytes and add them straight to the library (no queue).

    Used by the owner's /addkiss command. Returns ``(entry, existed)``
    — ``existed`` is True when the GIF was already in the library
    (same content hash), in which case nothing was added. Raises
    :class:`intake.IntakeError` with a submitter-safe reason when the
    bytes are refused or too big to send.
    """
    prepared = normalize_image(data)
    if prepared is None:
        reason = explain_rejection(data) or "the file is not a usable image"
        raise IntakeError(f"That GIF was refused: {reason}.")
    normalized, suffix = prepared
    if len(normalized) > MAX_SEND_BYTES:
        size_mb = len(normalized) / (1024 * 1024)
        raise IntakeError(
            f"That GIF is {size_mb:.1f} MB — over the 20 MB send limit, "
            "so the bot couldn't post it. A smaller version would work."
        )
    digest = sha256_hex(normalized)
    existing = store.get_library_by_sha(digest)
    if existing is not None:
        return existing, True
    sha256, file_name = store_pending(config.data_dir, normalized, suffix)
    promote_pending(config.data_dir, file_name)
    library_id = store.add_library(
        sha256, file_name, source_url, user_id, user_name, user_id, category
    )
    entry = store.get_library_entry(library_id)
    assert entry is not None
    return entry, False


async def create_submission(
    store: Any,
    config: Config,
    submitter_id: int,
    submitter_name: str,
    data: bytes,
    source_url: str | None,
) -> dict[str, Any]:
    """Validate bytes and record a pending submission; return its row.

    Raises :class:`intake.IntakeError` when the bytes are not an
    acceptable image, with a submitter-safe reason.
    """
    prepared = normalize_image(data)
    if prepared is None:
        reason = explain_rejection(data) or "the file is not a usable image"
        raise IntakeError(f"That GIF was refused: {reason}.")
    normalized, suffix = prepared
    sha256, file_name = store_pending(config.data_dir, normalized, suffix)
    submission_id = store.add_submission(
        submitter_id, submitter_name, sha256, file_name, source_url
    )
    submission = store.get_submission(submission_id)
    assert submission is not None
    return submission


async def post_review_card(
    bot: discord.Client, config: Config, store: Any, submission: dict[str, Any]
) -> discord.Message:
    """Post the submission's review card to the review channel.

    The GIF is attached to the card message so staff can see exactly
    what they are approving. Records the message id on the row.
    """
    channel = await bot.fetch_channel(config.review_channel_id)
    file_path = pending_dir(config.data_dir) / submission["file_name"]
    embed = build_review_embed(submission)
    embed.set_image(url=f"attachment://{submission['file_name']}")
    from views import ReviewView

    view = ReviewView(bot, config, store)
    message = await channel.send(
        embed=embed,
        file=discord.File(file_path, filename=submission["file_name"]),
        view=view,
    )
    store.set_review_message(submission["id"], channel.id, message.id)
    return message


async def post_to_feed(
    bot: discord.Client,
    config: Config,
    entry: dict[str, Any],
) -> discord.Message:
    """Post an approved library entry to the public feed channel."""
    channel = await bot.fetch_channel(config.feed_channel_id)
    embed = build_feed_embed(entry)
    file_path = library_dir(config.data_dir) / entry["file_name"]
    if Path(file_path).is_file():
        embed.set_image(url=f"attachment://{entry['file_name']}")
        return await channel.send(
            embed=embed,
            file=discord.File(file_path, filename=entry["file_name"]),
        )
    if entry.get("source_url"):
        embed.set_image(url=entry["source_url"])
        return await channel.send(embed=embed)
    raise ReviewError("approved entry has no file and no source URL")


async def approve_submission(
    bot: discord.Client,
    config: Config,
    store: Any,
    submission: dict[str, Any],
    approver_id: int,
) -> dict[str, Any]:
    """Approve a pending submission: library + feed post + row update.

    Returns the new library row. Raises :class:`ReviewError` when the
    submission is not pending or its file is missing.
    """
    if submission["status"] != "pending":
        raise ReviewError(f"Submission #{submission['id']} was already decided.")
    file_path = pending_dir(config.data_dir) / submission["file_name"]
    if not file_path.is_file():
        raise ReviewError(
            f"Submission #{submission['id']} has no stored file to approve."
        )
    promote_pending(config.data_dir, submission["file_name"])
    library_id = store.add_library(
        submission["sha256"],
        submission["file_name"],
        submission.get("source_url"),
        submission["submitter_id"],
        submission["submitter_name"],
        approver_id,
    )
    entry = store.get_library_entry(library_id)
    assert entry is not None
    feed_message = await post_to_feed(bot, config, entry)
    store.decide_submission(
        submission["id"],
        "approved",
        approver_id,
        library_id=library_id,
        feed_message_id=feed_message.id,
    )
    return entry


async def deny_submission(
    store: Any, submission: dict[str, Any], denier_id: int
) -> None:
    """Deny a pending submission: file deleted, no public trace."""
    if submission["status"] != "pending":
        raise ReviewError(f"Submission #{submission['id']} was already decided.")
    store.decide_submission(submission["id"], "denied", denier_id)
    # store.data_dir is the <data_dir> the store's database lives in.
    remove_pending(store.data_dir, submission["file_name"])


def decided_embed(submission: dict[str, Any], status: str, decided_by_id: int):
    """Review-card embed after a decision (thin wrapper for the view)."""
    return build_decided_embed(submission, status, decided_by_id)


__all__ = [
    "ReviewError",
    "approve_submission",
    "create_submission",
    "decided_embed",
    "deny_submission",
    "post_review_card",
    "post_to_feed",
]
