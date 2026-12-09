"""Persistent review-queue view: Approve / Deny buttons on a submission card.

Same card pattern as the main bot's ForumGuard review cards. The view is
persistent (``timeout=None``) and registered once at startup, so review
buttons keep working across bot restarts. Which submission a button acts
on is recovered from the review message's id — the buttons carry fixed
custom_ids, so one registered view serves every card.
"""
from __future__ import annotations

from typing import Any

import discord

from config import Config
from review import (
    ReviewError,
    approve_submission,
    decided_embed,
    deny_submission,
)


def _is_staff(interaction: discord.Interaction) -> bool:
    """Staff = anyone with Manage Messages in the review guild.

    The review channel is staff-only by design; the permission check is
    the second gate so a leaked card can never be decided by a member.
    """
    perms = getattr(interaction.user, "guild_permissions", None)
    return bool(perms and perms.manage_messages)


class ReviewView(discord.ui.View):
    """Approve/Deny buttons for one Yuri submission review card."""

    def __init__(self, bot: discord.Client, config: Config, store: Any) -> None:
        super().__init__(timeout=None)
        self.bot = bot
        self.config = config
        self.store = store

    async def _lookup(self, interaction: discord.Interaction):
        message = interaction.message
        if message is None:
            return None
        return self.store.get_submission_by_review_message(message.id)

    async def _reject(self, interaction: discord.Interaction, text: str) -> None:
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await interaction.response.send_message(text, ephemeral=True)

    @discord.ui.button(
        label="Approve", style=discord.ButtonStyle.success, custom_id="yuri:approve"
    )
    async def approve(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        """Approve: library + feed post, then mark the card decided."""
        if not _is_staff(interaction):
            await self._reject(
                interaction, "Only staff can review submissions."
            )
            return
        submission = await self._lookup(interaction)
        if submission is None:
            await self._reject(
                interaction, "This review card is no longer tracked."
            )
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await approve_submission(
                self.bot, self.config, self.store, submission, interaction.user.id
            )
        except ReviewError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        fresh = self.store.get_submission(submission["id"])
        assert fresh is not None
        if interaction.message is not None:
            await interaction.message.edit(
                embed=decided_embed(fresh, "approved", interaction.user.id),
                view=None,
            )
        await interaction.followup.send(
            f"Submission #{submission['id']} approved and posted to the feed.",
            ephemeral=True,
        )

    @discord.ui.button(
        label="Deny", style=discord.ButtonStyle.danger, custom_id="yuri:deny"
    )
    async def deny(
        self, interaction: discord.Interaction, button: discord.ui.Button
    ) -> None:
        """Deny: file deleted, no public trace, card marked decided."""
        if not _is_staff(interaction):
            await self._reject(
                interaction, "Only staff can review submissions."
            )
            return
        submission = await self._lookup(interaction)
        if submission is None:
            await self._reject(
                interaction, "This review card is no longer tracked."
            )
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await deny_submission(self.store, submission, interaction.user.id)
        except ReviewError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        fresh = self.store.get_submission(submission["id"])
        assert fresh is not None
        if interaction.message is not None:
            await interaction.message.edit(
                embed=decided_embed(fresh, "denied", interaction.user.id),
                view=None,
            )
        await interaction.followup.send(
            f"Submission #{submission['id']} denied and removed.",
            ephemeral=True,
        )
