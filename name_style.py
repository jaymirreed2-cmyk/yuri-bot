"""Per-server display name styles for Saphhime (no Nitro needed).

Same mechanism as the main bot's !namestyle: bots can wear a
Discord Display Name Style on their own per-guild profile for free —
Discord skips the entitlement checks for bot guild profiles.

    PATCH /guilds/{guild_id}/members/@me
    {display_name_font_id, display_name_effect_id, display_name_colors}

Verified live 2026-11-26 on the main bot in the Lair: fonts 1-12 and
effects 1-8 are ALL valid ids. Effect 0 and font 0 are NOT valid
(400 ENUM_TYPE_COERCE) — reset is font 11 (GG Sans) + effect 1
(SOLID) + colors []. Tempo is 12, not 1.

Names come from the discord-api-docs PR #8178 (fonts 3, 4, 6, 7, 8,
10, 11, 12; effects 1-5) and the community guide (Glow 6). The four
unnamed fonts (1, 2, 5, 9) are Monkey Bars / Mainframe / Headbang /
Journal in unknown order, and effects 7/8 are Gummy / Prism in
unknown order — the API only returns ids, so the toggle lists them
as "Font 1" etc. until someone eyeballs which is which in-client.

Caveat (Discord's own FAQ): in-server chat shows only the FONT.
Colors and effects show on the profile card and in DMs; the name
color in chat still comes from the bot's top role.

This command is owner-only (Kumie picks Saphhime's look) and
guild-only (a per-server profile needs a server).
"""
from __future__ import annotations

from typing import Any

import discord

# font_id -> display name (None = valid id, name unmapped).
FONTS: dict[int, str | None] = {
    1: None,
    2: None,
    3: "Sakura",
    4: "Jellybean",
    5: None,
    6: "Modern",
    7: "Medieval",
    8: "8Bit",
    9: None,
    10: "Vampyre",
    11: "GG Sans",
    12: "Tempo",
}

# effect_id -> display name (None = valid id, name unmapped).
EFFECTS: dict[int, str | None] = {
    1: "Solid",
    2: "Gradient",
    3: "Neon",
    4: "Toon",
    5: "Pop",
    6: "Glow",
    7: None,
    8: None,
}

DEFAULT_FONT_ID = 11  # GG Sans
DEFAULT_EFFECT_ID = 1  # Solid

NAMED_COLORS: dict[str, int] = {
    "pink": 0xFF69B4,
    "white": 0xFFFFFF,
    "black": 0x000000,
    "red": 0xFF0000,
    "blue": 0x0000FF,
    "purple": 0x9B59B6,
    "gold": 0xFFD700,
    "green": 0x00FF00,
}


def font_label(font_id: int) -> str:
    name = FONTS.get(font_id)
    return name if name else f"Font {font_id}"


def effect_label(effect_id: int) -> str:
    name = EFFECTS.get(effect_id)
    return name if name else f"Effect {effect_id}"


def font_choices() -> list[discord.app_commands.Choice[int]]:
    """Slash-command picker: every font, named ones first by id."""
    return [
        discord.app_commands.Choice(name=font_label(font_id), value=font_id)
        for font_id in sorted(FONTS)
    ]


def effect_choices() -> list[discord.app_commands.Choice[int]]:
    """Slash-command picker: every effect."""
    return [
        discord.app_commands.Choice(name=effect_label(effect_id), value=effect_id)
        for effect_id in sorted(EFFECTS)
    ]


def parse_color(text: str) -> int | None:
    """#RRGGBB or a named color -> int; None when unparsable."""
    cleaned = text.strip().lower()
    if cleaned in NAMED_COLORS:
        return NAMED_COLORS[cleaned]
    hexpart = cleaned[1:] if cleaned.startswith("#") else cleaned
    if len(hexpart) != 6:
        return None
    try:
        return int(hexpart, 16)
    except ValueError:
        return None


async def apply_name_style(
    http: Any, guild_id: Any, font_id: int, effect_id: int, colors: list[int],
) -> dict[str, Any]:
    """PATCH the bot's own profile in one guild. Returns the member
    object Discord sends back (its display_name_styles is the proof
    the style stuck)."""
    route = discord.http.Route(
        "PATCH", "/guilds/{guild_id}/members/@me", guild_id=int(guild_id),
    )
    member = await http.request(
        route,
        json={
            "display_name_font_id": font_id,
            "display_name_effect_id": effect_id,
            "display_name_colors": list(colors),
        },
    )
    return member if isinstance(member, dict) else {}


async def clear_name_style(http: Any, guild_id: Any) -> dict[str, Any]:
    """Reset to the default look: GG Sans + Solid + no colors."""
    return await apply_name_style(
        http, guild_id, DEFAULT_FONT_ID, DEFAULT_EFFECT_ID, [],
    )


def describe_style(font_id: int, effect_id: int, colors: list[int]) -> str:
    color_text = ", ".join(f"#{color:06X}" for color in colors) or "no colors"
    return f"{font_label(font_id)} + {effect_label(effect_id)} ({color_text})"


def validate_colors(effect_id: int, colors: list[int]) -> str | None:
    """The one user-facing rule: Gradient takes exactly two colors,
    every other effect takes exactly one. Returns the error, or None."""
    if effect_id == 2 and len(colors) != 2:
        return "Gradient needs exactly two colors."
    if effect_id != 2 and len(colors) != 1:
        return "That effect takes exactly one color — use Gradient for two."
    return None


async def sync_saved_styles(bot: Any) -> None:
    """Re-apply stored styles whose live style drifted (e.g. Discord
    dropped them). Runs once at startup; a guild with no stored style
    is left alone. Never raises — a sync failure must not kill startup."""
    store = bot.store
    for guild_id in store.all_name_style_guild_ids():
        saved = store.load_name_style(guild_id)
        if saved is None:
            continue
        guild = bot.get_guild(int(guild_id))
        if guild is None:
            continue
        try:
            member = await apply_name_style(
                bot.http, guild_id,
                saved["font_id"], saved["effect_id"], saved["colors"],
            )
            live = (member or {}).get("display_name_styles") or {}
            print(
                f"[name-style] synced guild={guild_id} "
                f"font={live.get('font_id')} effect={live.get('effect_id')}",
                flush=True,
            )
        except Exception as exc:  # noqa: BLE001 - sync must never kill startup
            print(
                f"[name-style] sync failed guild={guild_id} "
                f"({type(exc).__name__})",
                flush=True,
            )
