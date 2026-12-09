"""Tests for the persistent review view's Approve/Deny buttons."""
from __future__ import annotations

import pytest

from config import Config
from fakes import FakeBot, FakeChannel, FakeInteraction, FakeMessage, FakeUser
from review import create_submission
from storage import YuriStore, library_dir
from views import ReviewView


@pytest.fixture
def config(tmp_path):
    return Config(
        token="x",
        feed_channel_id=222,
        review_channel_id=111,
        data_dir=tmp_path / "data",
    )


@pytest.fixture
def store(config):
    db = YuriStore(config.data_dir / "yuri.sqlite3")
    yield db
    db.close()


@pytest.fixture
def channels():
    return {111: FakeChannel(111), 222: FakeChannel(222)}


async def _pending_with_card(store, config, bot, gif_bytes, message_id):
    submission = await create_submission(store, config, 7, "Carol", gif_bytes, None)
    store.set_review_message(submission["id"], 111, message_id)
    return store.get_submission(submission["id"])


async def test_approve_button_posts_feed_and_marks_card(
    store, config, channels, gif_bytes
):
    bot = FakeBot(channels)
    view = ReviewView(bot, config, store)
    message = FakeMessage()
    submission = await _pending_with_card(
        store, config, bot, gif_bytes, message.id
    )
    interaction = FakeInteraction(
        FakeUser(9, "Mod", manage_messages=True), message=message
    )
    approve_button = view.children[0]
    assert approve_button.custom_id == "yuri:approve"
    await approve_button.callback(interaction)
    assert store.get_submission(submission["id"])["status"] == "approved"
    assert store.library_count() == 1
    assert len(channels[222].sent) == 1
    assert len(message.edits) == 1
    assert message.edits[0]["view"] is None  # buttons removed after decision
    assert "approved" in interaction.followup.sent[0]["args"][0]


async def test_deny_button_removes_file_and_marks_card(
    store, config, channels, gif_bytes
):
    bot = FakeBot(channels)
    view = ReviewView(bot, config, store)
    message = FakeMessage()
    submission = await _pending_with_card(
        store, config, bot, gif_bytes, message.id
    )
    interaction = FakeInteraction(
        FakeUser(9, "Mod", manage_messages=True), message=message
    )
    deny_button = view.children[1]
    assert deny_button.custom_id == "yuri:deny"
    await deny_button.callback(interaction)
    assert store.get_submission(submission["id"])["status"] == "denied"
    assert store.library_count() == 0
    assert len(channels[222].sent) == 0
    assert len(message.edits) == 1
    assert "denied" in interaction.followup.sent[0]["args"][0]


async def test_non_staff_cannot_decide(store, config, channels, gif_bytes):
    bot = FakeBot(channels)
    view = ReviewView(bot, config, store)
    message = FakeMessage()
    submission = await _pending_with_card(
        store, config, bot, gif_bytes, message.id
    )
    interaction = FakeInteraction(
        FakeUser(5, "Member", manage_messages=False), message=message
    )
    await view.children[0].callback(interaction)
    assert store.get_submission(submission["id"])["status"] == "pending"
    assert "Only staff" in interaction.response.sent[0]["args"][0]
    assert len(channels[222].sent) == 0


async def test_button_on_unknown_card_is_rejected(store, config, channels):
    bot = FakeBot(channels)
    view = ReviewView(bot, config, store)
    message = FakeMessage()  # no submission points at this message id
    interaction = FakeInteraction(
        FakeUser(9, "Mod", manage_messages=True), message=message
    )
    await view.children[0].callback(interaction)
    assert "no longer tracked" in interaction.response.sent[0]["args"][0]
