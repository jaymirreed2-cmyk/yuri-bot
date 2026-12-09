"""Yuri bot — on-demand Yuri GIFs for Femboy Order. No AI anywhere.

Separate bot from the main Kumie bot: its own token, its own process.
Slash commands only; member cache OFF; SQLite storage; no DMs to
members; no economy. Run with:

    python bot.py

Config comes entirely from the environment (see .env.example).
"""
from __future__ import annotations

import asyncio
import logging
import sys

import discord
from discord.ext import commands
from dotenv import load_dotenv

from cogs.yuri import YuriCog
from config import Config
from name_style import sync_saved_styles
from storage import YuriStore
from views import ReviewView


class YuriBot(commands.Bot):
    """The Yuri bot: slash commands, no member cache, no message content."""

    def __init__(self, config: Config, store: YuriStore | None = None) -> None:
        intents = discord.Intents(guilds=True)
        super().__init__(
            command_prefix="!",
            intents=intents,
            member_cache_flags=discord.MemberCacheFlags.none(),
            chunk_guilds_at_startup=False,
            max_messages=None,
        )
        self.config = config
        self.store = store or YuriStore(config.data_dir / "yuri.sqlite3")
        self._sync_retry_task: asyncio.Task[None] | None = None

    async def setup_hook(self) -> None:
        await self.add_cog(YuriCog(self, self.config, self.store))
        # Persistent review view: buttons keep working across restarts.
        self.add_view(ReviewView(self, self.config, self.store))
        # Re-apply any stored name style whose live style drifted.
        asyncio.create_task(sync_saved_styles(self))
        if not await self._sync_commands():
            # A failed sync must never take the bot down: she stays
            # online and retries once a minute later (e.g. a transient
            # Discord error, or a guild she is not in yet).
            self._sync_retry_task = asyncio.create_task(self._retry_sync_once())

    async def _sync_commands(self) -> bool:
        """Register slash commands. Returns False instead of raising.

        A bad sync used to crash startup outright (guild sync to a
        server she was not in yet), and three fast crashes made the
        launcher give up on her entirely. Now a sync failure is a
        warning and the bot stays online.
        """
        log = logging.getLogger("yuri")
        try:
            if self.config.guild_id is not None and (
                self.get_guild(self.config.guild_id) is None
            ):
                log.warning(
                    "Guild %s not found — she is not in it yet; "
                    "falling back to global sync",
                    self.config.guild_id,
                )
                synced = await self.tree.sync()
                log.info("Synced %d commands globally", len(synced))
            elif self.config.guild_id is not None:
                guild = discord.Object(id=self.config.guild_id)
                synced = await self.tree.sync(guild=guild)
                log.info(
                    "Synced %d commands to guild %s",
                    len(synced),
                    self.config.guild_id,
                )
            else:
                synced = await self.tree.sync()
                log.info("Synced %d commands globally", len(synced))
            return True
        except Exception:
            log.warning(
                "Command sync failed — bot stays online; "
                "commands may be missing until the retry or a restart",
                exc_info=True,
            )
            return False

    async def _retry_sync_once(self) -> None:
        await asyncio.sleep(60)
        await self._sync_commands()


async def main() -> int:
    load_dotenv()
    try:
        config = Config.from_env()
    except ValueError as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        print("Copy .env.example to .env and fill it in.", file=sys.stderr)
        return 2
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    log = logging.getLogger("yuri")
    log.info("Starting Yuri bot …")
    store = YuriStore(config.data_dir / "yuri.sqlite3")
    log.info(
        "Library: %d GIFs, %d submissions pending review",
        store.library_count(),
        store.pending_count(),
    )
    bot = YuriBot(config, store)

    @bot.event
    async def on_ready() -> None:
        log.info("Logged in as %s (%s)", bot.user, bot.user.id if bot.user else "?")

    try:
        await bot.start(config.token)
    finally:
        bot.store.close()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(main()))
    except KeyboardInterrupt:
        sys.exit(0)
