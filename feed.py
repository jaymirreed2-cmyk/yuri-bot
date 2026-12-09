"""Embed builders for the Yuri bot.

Pure functions (no Discord I/O) so the card layouts are unit-testable.
Same pink as the main bot's booster panels (0xFF69B4).
"""
from __future__ import annotations

from typing import Any

import discord

PINK = 0xFF69B4


def build_feed_embed(entry: dict[str, Any]) -> discord.Embed:
    """Embed for a library GIF as served by /yuri or posted to the feed.

    The caller attaches the GIF file and calls
    ``embed.set_image(url="attachment://<file_name>")`` for local files,
    or sets the image to ``entry["source_url"]`` for remote entries.
    """
    embed = discord.Embed(title="Yuri 💕", colour=PINK)
    submitter = entry.get("submitter_name")
    if submitter:
        embed.set_footer(text=f"Submitted by {submitter}")
    else:
        embed.set_footer(text="From the Yuri library")
    return embed


def build_kiss_embed(
    invoker_id: int, target_id: int
) -> discord.Embed:
    """Embed for /yuri-kiss: who kissed whom, with the GIF attached.

    Both people are real Discord mentions (<@id>), not raw username
    text, so the target gets pinged and both names are clickable.

    The caller attaches the GIF file and calls
    ``embed.set_image(url="attachment://<file_name>")`` for local files,
    or sets the image to ``entry["source_url"]`` for remote entries —
    the same serving pattern as /yuri.
    """
    embed = discord.Embed(
        title="Yuri Kiss 💕",
        description=f"<@{invoker_id}> kissed <@{target_id}> 💕",
        colour=PINK,
    )
    return embed


def build_review_embed(submission: dict[str, Any]) -> discord.Embed:
    """Embed for a pending submission's staff review card."""
    embed = discord.Embed(
        title="New Yuri submission",
        description=(
            f"Submitted by <@{submission['submitter_id']}> "
            f"({submission['submitter_name']})"
        ),
        colour=PINK,
    )
    source = submission.get("source_url")
    if source:
        embed.add_field(name="Source", value=source, inline=False)
    else:
        embed.add_field(name="Source", value="Attachment upload", inline=False)
    embed.set_footer(text=f"Submission #{submission['id']} • awaiting review")
    return embed


def build_decided_embed(
    submission: dict[str, Any], status: str, decided_by_id: int
) -> discord.Embed:
    """Review card after a decision: green for approved, red for denied."""
    embed = build_review_embed(submission)
    if status == "approved":
        embed.colour = discord.Colour.green()
        embed.set_footer(
            text=f"Submission #{submission['id']} • approved by <@{decided_by_id}>"
        )
    else:
        embed.colour = discord.Colour.red()
        embed.set_footer(
            text=f"Submission #{submission['id']} • denied by <@{decided_by_id}>"
        )
    return embed
