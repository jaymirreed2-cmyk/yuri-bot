"""Tests for the /yuri and /submit slash commands (offline fakes)."""
from __future__ import annotations

import discord
from discord.ext import commands

from cogs.yuri import YuriCog
from config import Config
from fakes import (
    FakeAttachment,
    FakeBot,
    FakeChannel,
    FakeInteraction,
    FakeUser,
)
from storage import YuriStore, library_dir, promote_pending, store_pending


def _make_config(tmp_path, **overrides):
    base = {
        "token": "x",
        "feed_channel_id": 222,
        "review_channel_id": 111,
        "data_dir": tmp_path / "data",
        "seed_file": tmp_path / "seed_library.json",
    }
    base.update(overrides)
    return Config(**base)


def _make_cog(tmp_path, **config_overrides):
    config = _make_config(tmp_path, **config_overrides)
    store = YuriStore(config.data_dir / "yuri.sqlite3")
    bot = commands.Bot(
        command_prefix="!", intents=discord.Intents(guilds=True)
    )
    cog = YuriCog(bot, config, store)
    return cog, config, store, bot


def test_commands_advertise_both_install_contexts(tmp_path):
    cog, _config, store, _bot = _make_cog(tmp_path)
    try:
        for cmd in (
            cog.yuri,
            cog.submit,
            cog.yuri_kiss,
            cog.addkiss,
            cog.namestyle,
            cog.namestyle_clear,
        ):
            assert cmd.allowed_contexts.guild is True
            assert cmd.allowed_contexts.dm_channel is True
            assert cmd.allowed_contexts.private_channel is True
            assert cmd.allowed_installs.guild is True
            assert cmd.allowed_installs.user is True
    finally:
        store.close()


async def test_commands_serialize_for_sync(tmp_path):
    """Regression: to_dict() is the exact path tree.sync() uses.

    The old code set allowed_contexts/allowed_installs to plain lists
    of the enum ints, which raised AttributeError inside to_dict() —
    so every sync failed silently and zero commands were registered
    on Discord even though the bot stayed online.
    """
    cog, _config, store, bot = _make_cog(tmp_path)
    try:
        await bot.add_cog(cog)
        tree_commands = bot.tree.get_commands()
        assert len(tree_commands) == 6
        assert {cmd.name for cmd in tree_commands} == {
            "yuri",
            "yuri-kiss",
            "submit",
            "addkiss",
            "namestyle",
            "namestyle-clear",
        }
        for cmd in tree_commands:
            payload = cmd.to_dict(bot.tree)
            assert payload["integration_types"] == [0, 1]
            assert payload["contexts"] == [0, 1, 2]
    finally:
        store.close()


async def test_yuri_empty_library(tmp_path):
    cog, _config, store, _bot = _make_cog(tmp_path)
    try:
        interaction = FakeInteraction(FakeUser(1))
        await cog.yuri.callback(cog, interaction)
        assert len(interaction.response.sent) == 1
        record = interaction.response.sent[0]
        assert record["kwargs"]["ephemeral"] is True
        assert "empty" in record["args"][0]
    finally:
        store.close()


async def test_yuri_serves_random_entry(tmp_path, gif_bytes):
    cog, config, store, _bot = _make_cog(tmp_path)
    try:
        _sha, file_name = store_pending(config.data_dir, gif_bytes, ".gif")
        promote_pending(config.data_dir, file_name)
        store.add_library(_sha, file_name, None, 7, "Carol", None)
        interaction = FakeInteraction(FakeUser(1))
        await cog.yuri.callback(cog, interaction)
        assert len(interaction.response.sent) == 1
        kwargs = interaction.response.sent[0]["kwargs"]
        assert kwargs["embed"].title == "Yuri 💕"
        assert kwargs["file"] is not None
        assert kwargs["embed"].image.url == f"attachment://{file_name}"
    finally:
        store.close()


async def test_submit_needs_exactly_one_input(tmp_path):
    cog, _config, store, _bot = _make_cog(tmp_path)
    try:
        interaction = FakeInteraction(FakeUser(1))
        await cog.submit.callback(cog, interaction)
        assert "exactly one" in interaction.response.sent[0]["args"][0]
        interaction = FakeInteraction(FakeUser(1))
        await cog.submit.callback(
            cog, interaction, attachment=FakeAttachment(b"x"), url="https://x/y.gif"
        )
        assert "exactly one" in interaction.response.sent[0]["args"][0]
    finally:
        store.close()


async def test_submit_channel_gate(tmp_path, gif_bytes):
    cog, _config, store, _bot = _make_cog(
        tmp_path, submissions_channel_id=555
    )
    try:
        channel = FakeChannel(999)
        interaction = FakeInteraction(
            FakeUser(1), guild=object(), channel=channel
        )
        await cog.submit.callback(
            cog, interaction, attachment=FakeAttachment(gif_bytes)
        )
        sent = interaction.response.sent[0]["args"][0]
        assert "<#555>" in sent
        assert store.pending_count() == 0
    finally:
        store.close()


async def test_submit_attachment_goes_to_review_queue(tmp_path, gif_bytes):
    cog, config, store, _bot = _make_cog(tmp_path)
    review_channel = FakeChannel(111)
    feed_channel = FakeChannel(222)
    fake_bot = FakeBot({111: review_channel, 222: feed_channel})
    cog.bot = fake_bot  # the cog posts cards/feed through the bot
    try:
        interaction = FakeInteraction(FakeUser(7, "Carol"))
        await cog.submit.callback(
            cog, interaction, attachment=FakeAttachment(gif_bytes)
        )
        assert interaction.response.deferred
        assert "review queue" in interaction.followup.sent[0]["args"][0]
        assert store.pending_count() == 1
        assert len(review_channel.sent) == 1
        assert len(feed_channel.sent) == 0
    finally:
        store.close()


async def test_submit_video_attachment_refused(tmp_path):
    cog, _config, store, _bot = _make_cog(tmp_path)
    try:
        interaction = FakeInteraction(FakeUser(7))
        await cog.submit.callback(
            cog,
            interaction,
            attachment=FakeAttachment(b"fake", content_type="video/mp4"),
        )
        assert "Videos are not accepted" in interaction.followup.sent[0]["args"][0]
        assert store.pending_count() == 0
    finally:
        store.close()


async def test_submit_garbage_attachment_refused(tmp_path):
    cog, _config, store, _bot = _make_cog(tmp_path)
    try:
        interaction = FakeInteraction(FakeUser(7))
        await cog.submit.callback(
            cog, interaction, attachment=FakeAttachment(b"not an image")
        )
        assert "refused" in interaction.followup.sent[0]["args"][0]
        assert store.pending_count() == 0
    finally:
        store.close()


async def test_submit_straight_posting_flip(tmp_path, gif_bytes):
    cog, config, store, _bot = _make_cog(tmp_path, approval_required=False)
    review_channel = FakeChannel(111)
    feed_channel = FakeChannel(222)
    cog.bot = FakeBot({111: review_channel, 222: feed_channel})
    try:
        interaction = FakeInteraction(FakeUser(7, "Carol"))
        await cog.submit.callback(
            cog, interaction, attachment=FakeAttachment(gif_bytes)
        )
        assert "straight to the feed" in interaction.followup.sent[0]["args"][0]
        assert store.pending_count() == 0
        assert store.library_count() == 1
        assert len(review_channel.sent) == 0
        assert len(feed_channel.sent) == 1
    finally:
        store.close()


def test_yuri_kiss_advertises_both_install_contexts(tmp_path):
    cog, _config, store, _bot = _make_cog(tmp_path)
    try:
        assert cog.yuri_kiss.allowed_contexts.guild is True
        assert cog.yuri_kiss.allowed_contexts.dm_channel is True
        assert cog.yuri_kiss.allowed_contexts.private_channel is True
        assert cog.yuri_kiss.allowed_installs.guild is True
        assert cog.yuri_kiss.allowed_installs.user is True
        assert cog.yuri_kiss.name == "yuri-kiss"
    finally:
        store.close()


async def test_yuri_kiss_empty_library(tmp_path):
    cog, _config, store, _bot = _make_cog(tmp_path)
    try:
        interaction = FakeInteraction(FakeUser(1))
        await cog.yuri_kiss.callback(cog, interaction, FakeUser(2, "Dana"))
        assert len(interaction.response.sent) == 1
        record = interaction.response.sent[0]
        assert record["kwargs"]["ephemeral"] is True
        assert "No kiss GIFs" in record["args"][0]
    finally:
        store.close()


async def test_yuri_kiss_no_kiss_gifs_no_fallback(tmp_path, gif_bytes):
    """A library with only general GIFs must NOT serve one for a kiss."""
    cog, config, store, _bot = _make_cog(tmp_path)
    try:
        _sha, file_name = store_pending(config.data_dir, gif_bytes, ".gif")
        promote_pending(config.data_dir, file_name)
        store.add_library(_sha, file_name, None, 7, "Carol", None)
        interaction = FakeInteraction(FakeUser(1))
        await cog.yuri_kiss.callback(cog, interaction, FakeUser(2, "Dana"))
        record = interaction.response.sent[0]
        assert record["kwargs"]["ephemeral"] is True
        assert "No kiss GIFs" in record["args"][0]
    finally:
        store.close()


async def test_yuri_kiss_serves_kiss_entry(tmp_path, gif_bytes):
    cog, config, store, _bot = _make_cog(tmp_path)
    try:
        _sha, file_name = store_pending(config.data_dir, gif_bytes, ".gif")
        promote_pending(config.data_dir, file_name)
        store.add_library(_sha, file_name, None, 7, "Carol", None, "kiss")
        interaction = FakeInteraction(FakeUser(1, "Alice"))
        await cog.yuri_kiss.callback(cog, interaction, FakeUser(2, "Dana"))
        assert len(interaction.response.sent) == 1
        kwargs = interaction.response.sent[0]["kwargs"]
        assert kwargs["embed"].title == "Yuri Kiss 💕"
        assert kwargs["embed"].description == "<@1> kissed <@2> 💕"
        assert kwargs["file"] is not None
        assert kwargs["embed"].image.url == f"attachment://{file_name}"
    finally:
        store.close()


# -- /addkiss ----------------------------------------------------------

# Config's default owner_id (Kumie). Tests use it directly so the
# owner gate is exercised against the real default, not a fixture.
OWNER_ID = 935389751488430120


async def test_addkiss_non_owner_refused(tmp_path, gif_bytes):
    cog, _config, store, _bot = _make_cog(tmp_path)
    try:
        interaction = FakeInteraction(FakeUser(999, "Mallory"))
        await cog.addkiss.callback(
            cog, interaction, attachment=FakeAttachment(gif_bytes)
        )
        sent = interaction.response.sent[0]["args"][0]
        assert "Only Kumie" in sent
        assert "/submit" in sent
        assert store.library_count() == 0
    finally:
        store.close()


async def test_addkiss_needs_exactly_one_input(tmp_path):
    cog, _config, store, _bot = _make_cog(tmp_path)
    try:
        interaction = FakeInteraction(FakeUser(OWNER_ID))
        await cog.addkiss.callback(cog, interaction)
        assert "exactly one" in interaction.response.sent[0]["args"][0]
        interaction = FakeInteraction(FakeUser(OWNER_ID))
        await cog.addkiss.callback(
            cog, interaction, attachment=FakeAttachment(b"x"), url="https://x/y.gif"
        )
        assert "exactly one" in interaction.response.sent[0]["args"][0]
        assert store.library_count() == 0
    finally:
        store.close()


async def test_addkiss_owner_adds_attachment(tmp_path, gif_bytes):
    cog, config, store, _bot = _make_cog(tmp_path)
    try:
        interaction = FakeInteraction(FakeUser(OWNER_ID, "Kumie"))
        await cog.addkiss.callback(
            cog, interaction, attachment=FakeAttachment(gif_bytes)
        )
        assert interaction.response.deferred
        assert "Added" in interaction.followup.sent[0]["args"][0]
        assert "kiss #1" in interaction.followup.sent[0]["args"][0]
        assert store.library_count() == 1
        assert store.library_count_by_category() == {"kiss": 1}
        entry = store.random_library_entry(category="kiss")
        assert entry is not None
        assert (library_dir(config.data_dir) / entry["file_name"]).is_file()
        assert entry["approved_by_id"] == OWNER_ID
    finally:
        store.close()


async def test_addkiss_category_option(tmp_path, gif_bytes):
    cog, _config, store, _bot = _make_cog(tmp_path)
    try:
        interaction = FakeInteraction(FakeUser(OWNER_ID, "Kumie"))
        await cog.addkiss.callback(
            cog,
            interaction,
            attachment=FakeAttachment(gif_bytes),
            category="hug",
        )
        assert "hug #1" in interaction.followup.sent[0]["args"][0]
        assert store.library_count_by_category() == {"hug": 1}
    finally:
        store.close()


async def test_addkiss_duplicate_attachment(tmp_path, gif_bytes):
    cog, _config, store, _bot = _make_cog(tmp_path)
    try:
        first = FakeInteraction(FakeUser(OWNER_ID, "Kumie"))
        await cog.addkiss.callback(
            cog, first, attachment=FakeAttachment(gif_bytes)
        )
        assert store.library_count() == 1
        second = FakeInteraction(FakeUser(OWNER_ID, "Kumie"))
        await cog.addkiss.callback(
            cog, second, attachment=FakeAttachment(gif_bytes)
        )
        assert "already in the library" in second.followup.sent[0]["args"][0]
        assert store.library_count() == 1
    finally:
        store.close()


async def test_addkiss_garbage_attachment_refused(tmp_path):
    cog, _config, store, _bot = _make_cog(tmp_path)
    try:
        interaction = FakeInteraction(FakeUser(OWNER_ID, "Kumie"))
        await cog.addkiss.callback(
            cog, interaction, attachment=FakeAttachment(b"not an image")
        )
        assert "refused" in interaction.followup.sent[0]["args"][0]
        assert store.library_count() == 0
    finally:
        store.close()


# -- /namestyle ----------------------------------------------------------

from types import SimpleNamespace


class _FakeHTTP:
    """Records the name-style PATCH and echoes the style back."""

    def __init__(self):
        self.calls = []

    async def request(self, route, *, json=None):
        self.calls.append((route.method, route.url, json))
        return {
            "display_name_styles": {
                "font_id": json["display_name_font_id"],
                "effect_id": json["display_name_effect_id"],
                "colors": json["display_name_colors"],
            }
        }


def _namestyle_cog(tmp_path):
    cog, _config, store, _bot = _make_cog(tmp_path)
    http = _FakeHTTP()
    cog.bot.http = http
    return cog, store, http


def _guild_interaction(user_id, guild_id=1347393550865662003):
    return FakeInteraction(
        FakeUser(user_id, "Kumie" if user_id == OWNER_ID else "Mallory"),
        guild=SimpleNamespace(id=guild_id),
    )


async def test_namestyle_non_owner_refused(tmp_path):
    cog, store, http = _namestyle_cog(tmp_path)
    try:
        interaction = _guild_interaction(999)
        await cog.namestyle.callback(
            cog, interaction, font=3, effect=6, color="#FF69B4"
        )
        assert "Only Kumie" in interaction.response.sent[0]["args"][0]
        assert http.calls == []
        assert store.load_name_style(1347393550865662003) is None
    finally:
        store.close()


async def test_namestyle_dm_refused(tmp_path):
    cog, store, http = _namestyle_cog(tmp_path)
    try:
        interaction = FakeInteraction(FakeUser(OWNER_ID, "Kumie"), guild=None)
        await cog.namestyle.callback(
            cog, interaction, font=3, effect=6, color="#FF69B4"
        )
        assert "in a server" in interaction.response.sent[0]["args"][0]
        assert http.calls == []
    finally:
        store.close()


async def test_namestyle_gradient_needs_two_colors(tmp_path):
    cog, store, http = _namestyle_cog(tmp_path)
    try:
        interaction = _guild_interaction(OWNER_ID)
        await cog.namestyle.callback(
            cog, interaction, font=3, effect=2, color="#FF69B4"
        )
        assert "exactly two colors" in interaction.followup.sent[0]["args"][0]
        assert http.calls == []
    finally:
        store.close()


async def test_namestyle_bad_color_refused(tmp_path):
    cog, store, http = _namestyle_cog(tmp_path)
    try:
        interaction = _guild_interaction(OWNER_ID)
        await cog.namestyle.callback(
            cog, interaction, font=3, effect=6, color="nope"
        )
        assert "isn't a color" in interaction.followup.sent[0]["args"][0]
        assert http.calls == []
    finally:
        store.close()


async def test_namestyle_owner_applies_and_saves(tmp_path):
    cog, store, http = _namestyle_cog(tmp_path)
    try:
        interaction = _guild_interaction(OWNER_ID)
        await cog.namestyle.callback(
            cog, interaction, font=3, effect=6, color="#FF69B4"
        )
        assert interaction.response.deferred
        assert "Sakura + Glow" in interaction.followup.sent[0]["args"][0]
        method, url, body = http.calls[0]
        assert method == "PATCH"
        assert "1347393550865662003/members/@me" in url
        assert body == {
            "display_name_font_id": 3,
            "display_name_effect_id": 6,
            "display_name_colors": [16738740],
        }
        assert store.load_name_style(1347393550865662003) == {
            "font_id": 3,
            "effect_id": 6,
            "colors": [16738740],
        }
    finally:
        store.close()


async def test_namestyle_clear_resets(tmp_path):
    cog, store, http = _namestyle_cog(tmp_path)
    try:
        store.save_name_style(1347393550865662003, 3, 6, [16738740])
        interaction = _guild_interaction(OWNER_ID)
        await cog.namestyle_clear.callback(cog, interaction)
        assert "back to default" in interaction.followup.sent[0]["args"][0]
        _, _, body = http.calls[0]
        assert body == {
            "display_name_font_id": 11,
            "display_name_effect_id": 1,
            "display_name_colors": [],
        }
        assert store.load_name_style(1347393550865662003) is None
    finally:
        store.close()
