"""Configuration for the Yuri bot, loaded from the environment.

No secrets are ever logged. DISCORD_TOKEN is required at runtime; the
channel IDs are required for the review/feed flow. YURI_TAG_ROLE_ID is a
config hook only — the tag perk is undecided and has no behavior in v1.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    """Runtime configuration for the Yuri bot."""

    token: str
    feed_channel_id: int
    review_channel_id: int
    guild_id: int | None = None
    submissions_channel_id: int | None = None
    yuri_tag_role_id: int | None = None
    approval_required: bool = True
    # Who may use /addkiss (direct library adds, no review queue).
    # Defaults to Kumie; override with YURI_OWNER_ID.
    owner_id: int = 935389751488430120
    data_dir: Path = Path("data")
    seed_file: Path = Path("seed_library.json")

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Config":
        """Build a Config from environment variables.

        Raises ValueError listing every missing required variable, so a
        misconfigured deploy fails loudly at startup instead of halfway
        through a submission.
        """
        source = os.environ if env is None else env

        def _int(name: str) -> int | None:
            raw = (source.get(name) or "").strip()
            if not raw:
                return None
            try:
                return int(raw)
            except ValueError as exc:
                raise ValueError(f"{name} must be an integer, got {raw!r}") from exc

        missing: list[str] = []
        token = (source.get("DISCORD_TOKEN") or "").strip()
        if not token:
            missing.append("DISCORD_TOKEN")
        feed_channel_id = _int("FEED_CHANNEL_ID")
        if feed_channel_id is None:
            missing.append("FEED_CHANNEL_ID")
        review_channel_id = _int("REVIEW_CHANNEL_ID")
        if review_channel_id is None:
            missing.append("REVIEW_CHANNEL_ID")
        if missing:
            raise ValueError(
                "Missing required environment variables: " + ", ".join(missing)
            )

        approval_raw = (source.get("APPROVAL_REQUIRED") or "true").strip().lower()
        approval_required = approval_raw not in {"0", "false", "no", "off"}

        data_dir = Path((source.get("YURI_DATA_DIR") or "data").strip() or "data")
        seed_file = Path(
            (source.get("YURI_SEED_FILE") or "seed_library.json").strip()
            or "seed_library.json"
        )
        return cls(
            token=token,
            feed_channel_id=feed_channel_id,
            review_channel_id=review_channel_id,
            guild_id=_int("GUILD_ID"),
            submissions_channel_id=_int("SUBMISSIONS_CHANNEL_ID"),
            yuri_tag_role_id=_int("YURI_TAG_ROLE_ID"),
            approval_required=approval_required,
            owner_id=_int("YURI_OWNER_ID") or 935389751488430120,
            data_dir=data_dir,
            seed_file=seed_file,
        )
