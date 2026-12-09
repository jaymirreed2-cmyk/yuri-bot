"""Fake Discord objects for offline tests (no gateway, no HTTP)."""
from __future__ import annotations

import itertools
from types import SimpleNamespace
from typing import Any


_message_ids = itertools.count(1000)


class FakeMessage:
    """A stand-in for discord.Message, with an incrementing id."""

    def __init__(self) -> None:
        self.id = next(_message_ids)
        self.edits: list[dict[str, Any]] = []

    async def edit(self, **kwargs: Any) -> None:
        self.edits.append(kwargs)


class FakeChannel:
    """A stand-in for a text channel; records every send."""

    def __init__(self, channel_id: int) -> None:
        self.id = channel_id
        self.sent: list[tuple[dict[str, Any], FakeMessage]] = []

    async def send(self, **kwargs: Any) -> FakeMessage:
        message = FakeMessage()
        self.sent.append((kwargs, message))
        return message


class FakeBot:
    """A stand-in for the bot; fetch_channel resolves from a map."""

    def __init__(self, channels: dict[int, FakeChannel]) -> None:
        self._channels = channels

    async def fetch_channel(self, channel_id: int) -> FakeChannel:
        return self._channels[channel_id]


class FakeUser:
    """A stand-in for a member/user."""

    def __init__(
        self,
        user_id: int,
        name: str = "Tester",
        manage_messages: bool = False,
    ) -> None:
        self.id = user_id
        self.name = name
        self.display_name = name
        self.guild_permissions = SimpleNamespace(manage_messages=manage_messages)


class FakeResponse:
    """Records interaction.response calls."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.deferred = False

    def is_done(self) -> bool:
        return bool(self.sent) or self.deferred

    async def send_message(self, *args: Any, **kwargs: Any) -> None:
        self.sent.append({"args": args, "kwargs": kwargs})

    async def defer(self, ephemeral: bool = False) -> None:
        self.deferred = True


class FakeFollowup:
    """Records interaction.followup calls."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send(self, *args: Any, **kwargs: Any) -> None:
        self.sent.append({"args": args, "kwargs": kwargs})


class FakeInteraction:
    """A stand-in for discord.Interaction."""

    def __init__(
        self,
        user: FakeUser,
        guild: Any = None,
        channel: Any = None,
        message: FakeMessage | None = None,
    ) -> None:
        self.user = user
        self.guild = guild
        self.channel = channel
        self.message = message
        self.response = FakeResponse()
        self.followup = FakeFollowup()


class FakeAttachment:
    """A stand-in for discord.Attachment."""

    def __init__(
        self,
        data: bytes,
        content_type: str = "image/gif",
        size: int | None = None,
    ) -> None:
        self._data = data
        self.content_type = content_type
        self.size = len(data) if size is None else size

    async def read(self) -> bytes:
        return self._data
