"""Tests for Saphhime's hardened startup sync (offline, no Discord).

A bad command sync used to crash startup outright: guild sync to a
server she was not in yet raised, and three fast crashes made the
launcher give up on her entirely. Sync failures must now be warnings,
never fatal, with a global-sync fallback and one delayed retry.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord

from bot import YuriBot
from config import Config
from storage import YuriStore


def _make_bot(tmp_path, **overrides):
    base = {
        "token": "x",
        "feed_channel_id": 222,
        "review_channel_id": 111,
        "data_dir": tmp_path / "data",
    }
    base.update(overrides)
    config = Config(**base)
    store = YuriStore(config.data_dir / "yuri.sqlite3")
    return YuriBot(config, store), store


async def test_sync_failure_keeps_bot_online(tmp_path):
    bot, store = _make_bot(tmp_path)
    try:
        bot.tree.sync = AsyncMock(side_effect=RuntimeError("Discord is down"))
        # Must not raise: the bot stays online and schedules a retry.
        await bot.setup_hook()
        assert bot.get_cog("YuriCog") is not None
        assert bot._sync_retry_task is not None
        assert not bot._sync_retry_task.done()
    finally:
        if bot._sync_retry_task is not None:
            bot._sync_retry_task.cancel()
            try:
                await bot._sync_retry_task
            except asyncio.CancelledError:
                pass
        store.close()


async def test_guild_sync_falls_back_to_global_when_not_in_guild(tmp_path):
    bot, store = _make_bot(tmp_path, guild_id=1169255609061888011)
    try:
        bot.tree.sync = AsyncMock(return_value=[])
        assert await bot._sync_commands() is True
        bot.tree.sync.assert_awaited_once()
        _, kwargs = bot.tree.sync.await_args
        assert "guild" not in kwargs
    finally:
        store.close()


async def test_guild_sync_used_when_in_guild(tmp_path):
    bot, store = _make_bot(tmp_path, guild_id=1169255609061888011)
    try:
        bot.get_guild = lambda guild_id: SimpleNamespace(id=guild_id)  # type: ignore[method-assign]
        bot.tree.sync = AsyncMock(return_value=[])
        assert await bot._sync_commands() is True
        _, kwargs = bot.tree.sync.await_args
        assert kwargs["guild"].id == 1169255609061888011
    finally:
        store.close()


async def test_global_sync_failure_returns_false(tmp_path):
    bot, store = _make_bot(tmp_path)
    try:
        bot.tree.sync = AsyncMock(side_effect=discord.DiscordException("nope"))
        assert await bot._sync_commands() is False
    finally:
        store.close()
