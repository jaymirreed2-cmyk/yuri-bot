"""Tests for the review service: cards, approve, deny (offline fakes)."""
from __future__ import annotations

import pytest

import review
from config import Config
from fakes import FakeBot, FakeChannel, FakeUser
from intake import IntakeError
from review import (
    MAX_SEND_BYTES,
    ReviewError,
    add_direct_to_library,
    approve_submission,
    create_submission,
    deny_submission,
    post_review_card,
)
from storage import YuriStore, library_dir, pending_dir


@pytest.fixture
def config(tmp_path):
    """Config pointing at a temp data dir, review=111, feed=222."""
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


@pytest.fixture
def bot(channels):
    return FakeBot(channels)


async def _pending_submission(store, config, gif_bytes):
    return await create_submission(
        store, config, 7, "Carol", gif_bytes, None
    )


async def test_create_submission_stores_pending_file(
    store, config, gif_bytes
):
    submission = await _pending_submission(store, config, gif_bytes)
    assert submission["status"] == "pending"
    assert submission["submitter_id"] == 7
    assert (pending_dir(config.data_dir) / submission["file_name"]).is_file()


async def test_create_submission_refuses_garbage(store, config):
    with pytest.raises(Exception, match="refused"):
        await create_submission(store, config, 7, "Carol", b"nope", None)
    assert store.pending_count() == 0


async def test_review_card_posts_and_records_message(
    store, config, bot, channels, gif_bytes
):
    submission = await _pending_submission(store, config, gif_bytes)
    message = await post_review_card(bot, config, store, submission)
    review_channel = channels[111]
    assert len(review_channel.sent) == 1
    kwargs, sent_message = review_channel.sent[0]
    assert sent_message is message
    assert kwargs["embed"].title == "New Yuri submission"
    assert kwargs["view"] is not None
    assert kwargs["file"] is not None
    fresh = store.get_submission(submission["id"])
    assert fresh is not None
    assert fresh["review_message_id"] == message.id
    assert fresh["review_channel_id"] == 111


async def test_approve_posts_to_feed_and_promotes_file(
    store, config, bot, channels, gif_bytes
):
    submission = await _pending_submission(store, config, gif_bytes)
    await post_review_card(bot, config, store, submission)
    entry = await approve_submission(
        bot, config, store, submission, approver_id=9
    )
    assert entry["submitter_name"] == "Carol"
    assert (library_dir(config.data_dir) / entry["file_name"]).is_file()
    assert not (pending_dir(config.data_dir) / entry["file_name"]).exists()
    feed_channel = channels[222]
    assert len(feed_channel.sent) == 1
    kwargs, _message = feed_channel.sent[0]
    assert kwargs["embed"].title == "Yuri 💕"
    assert kwargs["file"] is not None
    fresh = store.get_submission(submission["id"])
    assert fresh is not None
    assert fresh["status"] == "approved"
    assert fresh["library_id"] == entry["id"]
    assert store.library_count() == 1
    # A second approve is refused, not double-posted.
    with pytest.raises(ReviewError, match="already decided"):
        await approve_submission(bot, config, store, fresh, approver_id=9)
    assert len(feed_channel.sent) == 1


async def test_deny_removes_file_and_leaves_no_trace(
    store, config, gif_bytes
):
    submission = await _pending_submission(store, config, gif_bytes)
    file_name = submission["file_name"]
    await deny_submission(store, submission, denier_id=9)
    fresh = store.get_submission(submission["id"])
    assert fresh is not None
    assert fresh["status"] == "denied"
    assert fresh["decided_by_id"] == 9
    assert not (pending_dir(config.data_dir) / file_name).exists()
    assert store.library_count() == 0
    with pytest.raises(ReviewError, match="already decided"):
        await deny_submission(store, fresh, denier_id=9)


async def test_approve_missing_file_is_refused(store, config, bot, gif_bytes):
    submission = await _pending_submission(store, config, gif_bytes)
    (pending_dir(config.data_dir) / submission["file_name"]).unlink()
    with pytest.raises(ReviewError, match="no stored file"):
        await approve_submission(bot, config, store, submission, approver_id=9)


def test_staff_check():
    from views import _is_staff

    assert _is_staff(type("I", (), {"user": FakeUser(1, manage_messages=True)})())
    assert not _is_staff(
        type("I", (), {"user": FakeUser(1, manage_messages=False)})()
    )


async def test_add_direct_adds_and_dedupes(store, config, gif_bytes):
    entry, existed = await add_direct_to_library(
        store, config, 7, "Carol", gif_bytes, None, "kiss"
    )
    assert existed is False
    assert entry["category"] == "kiss"
    assert entry["approved_by_id"] == 7
    assert (library_dir(config.data_dir) / entry["file_name"]).is_file()
    assert store.library_count() == 1
    same, existed_again = await add_direct_to_library(
        store, config, 7, "Carol", gif_bytes, None, "kiss"
    )
    assert existed_again is True
    assert same["id"] == entry["id"]
    assert store.library_count() == 1


async def test_add_direct_refuses_garbage(store, config):
    with pytest.raises(IntakeError, match="refused"):
        await add_direct_to_library(store, config, 7, "Carol", b"nope", None)
    assert store.library_count() == 0


async def test_add_direct_refuses_over_send_cap(
    store, config, monkeypatch: pytest.MonkeyPatch
):
    """A valid GIF over 20 MiB can never be posted by the bot."""
    huge = b"x" * (MAX_SEND_BYTES + 1)
    monkeypatch.setattr(review, "normalize_image", lambda data: (huge, ".gif"))
    with pytest.raises(IntakeError, match="20 MB"):
        await add_direct_to_library(store, config, 7, "Carol", b"tiny", None)
    assert store.library_count() == 0
