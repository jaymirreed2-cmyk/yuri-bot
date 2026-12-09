"""Slash commands for the Yuri bot: /yuri, /yuri-kiss, /submit, /addkiss.

Slash commands ONLY (no prefix commands, no message-content intent).
Both install contexts are enabled day one — guild installs and user
installs — via ``allowed_contexts`` / ``allowed_installs`` below.

No AI, no DMs, no economy. /yuri serves a random approved GIF from
the library as an embed; /submit takes a GIF attachment or URL into
the staff review queue (or straight to the feed when
APPROVAL_REQUIRED=false — the one-line config flip). /addkiss lets the
owner add a GIF straight to the library, skipping the queue.
/namestyle lets the owner set Saphhime's per-server display name
style (font + effect + colors, no Nitro needed — bots get styles
free on their own guild profile).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from config import Config
from feed import build_feed_embed, build_kiss_embed
from intake import IntakeError, fetch_url_image
from name_style import (
    apply_name_style,
    clear_name_style,
    describe_style,
    effect_choices,
    font_choices,
    parse_color,
    validate_colors,
)
from review import (
    ReviewError,
    add_direct_to_library,
    approve_submission,
    create_submission,
    post_review_card,
)
from seed import append_seed_entry
from storage import YuriStore, library_dir

ALL_CONTEXTS = app_commands.AppCommandContext(
    guild=True, dm_channel=True, private_channel=True
)
ALL_INSTALLS = app_commands.AppInstallationType(guild=True, user=True)

MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024


def _submitter_name(user: Any) -> str:
    """Display name for credits: global name, else username."""
    return getattr(user, "display_name", None) or getattr(user, "name", "someone")


class YuriCog(commands.Cog):
    """The Yuri bot's slash commands."""

    def __init__(self, bot: commands.Bot, config: Config, store: YuriStore) -> None:
        self.bot = bot
        self.config = config
        self.store = store
        # Both install contexts, day one (spec). These must be real
        # AppCommandContext / AppInstallationType instances — discord.py
        # merges them at sync time, and a plain list of the enum ints
        # raises AttributeError inside to_dict(), which made every sync
        # fail silently and left zero commands registered.
        for command in (
            self.yuri,
            self.submit,
            self.yuri_kiss,
            self.addkiss,
            self.namestyle,
            self.namestyle_clear,
        ):
            command.allowed_contexts = app_commands.AppCommandContext(
                guild=True, dm_channel=True, private_channel=True
            )
            command.allowed_installs = app_commands.AppInstallationType(
                guild=True, user=True
            )

    # -- /yuri -----------------------------------------------------------

    @app_commands.command(
        name="yuri", description="Get a random Yuri GIF from the library."
    )
    async def yuri(self, interaction: discord.Interaction) -> None:
        """Serve a random approved GIF as an embed."""
        entry = self.store.random_library_entry()
        if entry is None:
            await interaction.response.send_message(
                "The Yuri library is empty for now — use /submit to add the "
                "first GIF!",
                ephemeral=True,
            )
            return
        embed = build_feed_embed(entry)
        file_path = library_dir(self.config.data_dir) / entry["file_name"]
        if Path(file_path).is_file():
            embed.set_image(url=f"attachment://{entry['file_name']}")
            await interaction.response.send_message(
                embed=embed,
                file=discord.File(file_path, filename=entry["file_name"]),
            )
        elif entry.get("source_url"):
            embed.set_image(url=entry["source_url"])
            await interaction.response.send_message(embed=embed)
        else:  # pragma: no cover - defensive; every row has a file or URL
            await interaction.response.send_message(
                "That library entry has no image to show.",
                ephemeral=True,
            )

    # -- /yuri-kiss ------------------------------------------------------

    @app_commands.command(
        name="yuri-kiss",
        description="Kiss someone with a random Yuri kiss GIF.",
    )
    @app_commands.describe(target="Who to kiss.")
    async def yuri_kiss(
        self, interaction: discord.Interaction, target: discord.User
    ) -> None:
        """Serve a random kiss-category GIF as a kiss embed.

        Never falls back to a non-kiss GIF: when the library has no
        kiss GIFs yet, the member is pointed at /submit instead.
        """
        entry = self.store.random_library_entry(category="kiss")
        if entry is None:
            await interaction.response.send_message(
                "No kiss GIFs in the library yet — use /submit to add "
                "one!",
                ephemeral=True,
            )
            return
        embed = build_kiss_embed(interaction.user.id, target.id)
        file_path = library_dir(self.config.data_dir) / entry["file_name"]
        if Path(file_path).is_file():
            embed.set_image(url=f"attachment://{entry['file_name']}")
            await interaction.response.send_message(
                embed=embed,
                file=discord.File(file_path, filename=entry["file_name"]),
            )
        elif entry.get("source_url"):
            embed.set_image(url=entry["source_url"])
            await interaction.response.send_message(embed=embed)
        else:  # pragma: no cover - defensive; every row has a file or URL
            await interaction.response.send_message(
                "That library entry has no image to show.",
                ephemeral=True,
            )

    # -- /namestyle + /namestyle-clear ----------------------------------

    @app_commands.command(
        name="namestyle",
        description="Set Saphhime's display name style for this server (owner only).",
    )
    @app_commands.describe(
        font="Which font her name wears.",
        effect="Which effect.",
        color="A color: #RRGGBB or pink, white, black, red, blue, purple, gold, green.",
        color2="Second color — only for Gradient.",
    )
    @app_commands.choices(font=font_choices(), effect=effect_choices())
    async def namestyle(
        self,
        interaction: discord.Interaction,
        font: int,
        effect: int = 1,
        color: str | None = None,
        color2: str | None = None,
    ) -> None:
        """Owner-only style picker: the bot's own per-server profile.

        No Nitro needed — Discord lets bots wear a display name style
        on their own guild profile for free. In chat only the font
        shows; colors and effects show on her profile card and in DMs.
        """
        if interaction.user.id != self.config.owner_id:
            await interaction.response.send_message(
                "Only Kumie can change Saphhime's name style.",
                ephemeral=True,
            )
            return
        if interaction.guild is None:
            await interaction.response.send_message(
                "This only works in a server — run it where Saphhime "
                "is installed as a server bot.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        colors: list[int] = []
        for raw in (color, color2):
            if raw is None:
                continue
            parsed = parse_color(raw)
            if parsed is None:
                await interaction.followup.send(
                    f"`{raw}` isn't a color I understand — use `#RRGGBB` "
                    "or a name like pink.",
                    ephemeral=True,
                )
                return
            colors.append(parsed)
        error = validate_colors(effect, colors)
        if error is not None:
            await interaction.followup.send(error, ephemeral=True)
            return
        try:
            member = await apply_name_style(
                self.bot.http, interaction.guild.id, font, effect, colors,
            )
        except discord.Forbidden:
            await interaction.followup.send(
                "Saphhime isn't in this server, so there's no profile "
                "to style here.",
                ephemeral=True,
            )
            return
        except discord.NotFound:
            await interaction.followup.send(
                "Discord couldn't find her profile in this server.",
                ephemeral=True,
            )
            return
        except discord.HTTPException as exc:
            await interaction.followup.send(
                f"Couldn't apply that style ({type(exc).__name__}).",
                ephemeral=True,
            )
            return
        self.store.save_name_style(
            interaction.guild.id, font, effect, colors,
        )
        live = (member or {}).get("display_name_styles") or {}
        if live.get("font_id") == font and live.get("effect_id") == effect:
            await interaction.followup.send(
                "Style applied here: **"
                f"{describe_style(font, effect, colors)}**. 💕",
                ephemeral=True,
            )
        else:
            await interaction.followup.send(
                "Discord didn't take that style — still showing: **"
                f"{describe_style(live.get('font_id', 11), live.get('effect_id', 1), live.get('colors', []))}**.",
                ephemeral=True,
            )

    @app_commands.command(
        name="namestyle-clear",
        description="Reset Saphhime's display name style to default (owner only).",
    )
    async def namestyle_clear(self, interaction: discord.Interaction) -> None:
        """Owner-only reset: GG Sans + Solid + no colors."""
        if interaction.user.id != self.config.owner_id:
            await interaction.response.send_message(
                "Only Kumie can change Saphhime's name style.",
                ephemeral=True,
            )
            return
        if interaction.guild is None:
            await interaction.response.send_message(
                "This only works in a server — run it where Saphhime "
                "is installed as a server bot.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        try:
            await clear_name_style(self.bot.http, interaction.guild.id)
        except (discord.Forbidden, discord.NotFound):
            await interaction.followup.send(
                "Saphhime isn't in this server, so there's no profile "
                "to reset here.",
                ephemeral=True,
            )
            return
        except discord.HTTPException as exc:
            await interaction.followup.send(
                f"Couldn't reset the style ({type(exc).__name__}).",
                ephemeral=True,
            )
            return
        self.store.clear_name_style(interaction.guild.id)
        await interaction.followup.send(
            "Style cleared — back to default (GG Sans + Solid). 💕",
            ephemeral=True,
        )

    # -- /addkiss ------------------------------------------------------

    @app_commands.command(
        name="addkiss",
        description="Add a GIF straight to the library (owner only).",
    )
    @app_commands.describe(
        attachment="A GIF file to add.",
        url="A direct link to a GIF to add.",
        category="Which shelf it goes on.",
    )
    @app_commands.choices(
        category=[
            app_commands.Choice(name="Kiss", value="kiss"),
            app_commands.Choice(name="Hug", value="hug"),
            app_commands.Choice(name="General", value="general"),
        ]
    )
    async def addkiss(
        self,
        interaction: discord.Interaction,
        attachment: discord.Attachment | None = None,
        url: str | None = None,
        category: str = "kiss",
    ) -> None:
        """Owner-only direct add: same intake, no review queue.

        URL adds are also appended to the seed file so a re-seed
        reproduces them. Attachment adds have no stable URL to seed
        from, so they live in the library DB + files only — pull the
        server DB before building a deploy zip, or a deploy would
        overwrite them with the local DB.
        """
        if interaction.user.id != self.config.owner_id:
            await interaction.response.send_message(
                "Only Kumie can add GIFs straight to the library — "
                "use /submit and staff will review it.",
                ephemeral=True,
            )
            return
        if (attachment is None) == (url is None):
            await interaction.response.send_message(
                "Give me exactly one GIF: either attach a file or paste a URL.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        try:
            if attachment is not None:
                data, source_url = await self._read_attachment(attachment)
            else:
                assert url is not None
                data = await fetch_url_image(url.strip())
                source_url = url.strip()
            entry, existed = await add_direct_to_library(
                self.store,
                self.config,
                interaction.user.id,
                _submitter_name(interaction.user),
                data,
                source_url,
                category,
            )
        except IntakeError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        if existed:
            await interaction.followup.send(
                f"That GIF is already in the library as "
                f"{entry['category']} #{entry['id']}.",
                ephemeral=True,
            )
            return
        if source_url:
            append_seed_entry(self.config.seed_file, source_url, category)
        counts = self.store.library_count_by_category()
        total = self.store.library_count()
        where = "/yuri and /yuri-kiss" if category == "kiss" else "/yuri"
        await interaction.followup.send(
            f"Added — {category} #{entry['id']} in the library "
            f"(now {counts.get(category, 0)} {category}, {total} total). "
            f"It'll come up in {where} now. 💕",
            ephemeral=True,
        )

    # -- /submit ---------------------------------------------------------

    @app_commands.command(
        name="submit",
        description="Submit a Yuri GIF for the library (attachment or URL).",
    )
    @app_commands.describe(
        attachment="A GIF file to submit.",
        url="A direct link to a GIF to submit.",
    )
    async def submit(
        self,
        interaction: discord.Interaction,
        attachment: discord.Attachment | None = None,
        url: str | None = None,
    ) -> None:
        """Intake a GIF into the review queue (or straight to the feed)."""
        if (attachment is None) == (url is None):
            await interaction.response.send_message(
                "Give me exactly one GIF: either attach a file or paste a URL.",
                ephemeral=True,
            )
            return
        if (
            self.config.submissions_channel_id is not None
            and interaction.guild is not None
            and interaction.channel is not None
            and interaction.channel.id != self.config.submissions_channel_id
        ):
            await interaction.response.send_message(
                "Please submit GIFs in "
                f"<#{self.config.submissions_channel_id}>.",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True)
        try:
            if attachment is not None:
                data, source_url = await self._read_attachment(attachment)
            else:
                assert url is not None
                data = await fetch_url_image(url.strip())
                source_url = url.strip()
        except IntakeError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        try:
            submission = await create_submission(
                self.store,
                self.config,
                interaction.user.id,
                _submitter_name(interaction.user),
                data,
                source_url,
            )
        except IntakeError as exc:
            await interaction.followup.send(str(exc), ephemeral=True)
            return
        if not self.config.approval_required:
            # Straight-posting flip: same intake, no review queue.
            try:
                await approve_submission(
                    self.bot,
                    self.config,
                    self.store,
                    submission,
                    interaction.user.id,
                )
            except ReviewError as exc:
                await interaction.followup.send(str(exc), ephemeral=True)
                return
            await interaction.followup.send(
                "Posted straight to the feed — thanks for the GIF! 💕",
                ephemeral=True,
            )
            return
        try:
            await post_review_card(
                self.bot, self.config, self.store, submission
            )
        except (discord.HTTPException, discord.NotFound) as exc:
            await interaction.followup.send(
                f"Your GIF was accepted but the review card could not be "
                f"posted ({exc}). Staff have been pinged by the log instead.",
                ephemeral=True,
            )
            return
        await interaction.followup.send(
            "Got it — your GIF is in the staff review queue. "
            "You'll see it in the feed once it's approved! 💕",
            ephemeral=True,
        )

    async def _read_attachment(
        self, attachment: discord.Attachment
    ) -> tuple[bytes, None]:
        """Read an attachment with the 20 MB cap; videos never reach Pillow."""
        if attachment.size > MAX_ATTACHMENT_BYTES:
            raise IntakeError("That file exceeds the 20 MB limit.")
        content_type = (attachment.content_type or "").lower()
        if content_type.startswith("video/"):
            raise IntakeError("Videos are not accepted — GIFs and images only.")
        return await attachment.read(), None
