"""Tests for the embed builders (pure functions, no Discord I/O)."""
from __future__ import annotations

from feed import (
    PINK,
    build_decided_embed,
    build_feed_embed,
    build_kiss_embed,
    build_review_embed,
)


def test_feed_embed_credits_submitter() -> None:
    embed = build_feed_embed(
        {"submitter_name": "Alice", "file_name": "x.gif"}
    )
    assert embed.title == "Yuri 💕"
    assert embed.colour.value == PINK
    assert embed.footer.text == "Submitted by Alice"


def test_feed_embed_without_submitter() -> None:
    embed = build_feed_embed({"submitter_name": None, "file_name": "x.gif"})
    assert embed.footer.text == "From the Yuri library"


def test_review_embed_shows_source_and_submitter() -> None:
    embed = build_review_embed(
        {
            "id": 3,
            "submitter_id": 42,
            "submitter_name": "Bob",
            "source_url": "https://cdn.example.com/a.gif",
        }
    )
    assert embed.title == "New Yuri submission"
    assert "<@42>" in (embed.description or "")
    assert "Submission #3" in (embed.footer.text or "")
    fields = {field.name: field.value for field in embed.fields}
    assert fields["Source"] == "https://cdn.example.com/a.gif"


def test_review_embed_attachment_source() -> None:
    embed = build_review_embed(
        {
            "id": 4,
            "submitter_id": 43,
            "submitter_name": "Carol",
            "source_url": None,
        }
    )
    fields = {field.name: field.value for field in embed.fields}
    assert fields["Source"] == "Attachment upload"


def test_decided_embed_colours() -> None:
    submission = {
        "id": 5,
        "submitter_id": 44,
        "submitter_name": "Dan",
        "source_url": None,
    }
    approved = build_decided_embed(submission, "approved", 9)
    assert approved.colour.value == 0x2ECC71  # discord green
    assert "approved by <@9>" in (approved.footer.text or "")
    denied = build_decided_embed(submission, "denied", 9)
    assert denied.colour.value == 0xE74C3C  # discord red
    assert "denied by <@9>" in (denied.footer.text or "")


def test_kiss_embed_names_invoker_and_target() -> None:
    embed = build_kiss_embed(111, 222)
    assert embed.title == "Yuri Kiss 💕"
    assert embed.description == "<@111> kissed <@222> 💕"
    assert embed.colour.value == PINK
