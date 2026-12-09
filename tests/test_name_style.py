"""Tests for Saphhime's /namestyle (offline fakes)."""
from __future__ import annotations

import asyncio

import name_style
from storage import YuriStore


def _run(coro):
    return asyncio.run(coro)


class FakeHTTP:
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


def test_tables_cover_every_id():
    assert sorted(name_style.FONTS) == list(range(1, 13))
    assert sorted(name_style.EFFECTS) == list(range(1, 9))
    assert name_style.FONTS[3] == "Sakura"
    assert name_style.FONTS[12] == "Tempo"
    assert name_style.FONTS[11] == "GG Sans"
    assert name_style.EFFECTS[6] == "Glow"
    assert name_style.EFFECTS[2] == "Gradient"


def test_choice_pickers_cover_every_id():
    fonts = name_style.font_choices()
    assert len(fonts) == 12
    assert [choice.value for choice in fonts] == list(range(1, 13))
    assert fonts[2].name == "Sakura"
    assert fonts[11].name == "Tempo"
    effects = name_style.effect_choices()
    assert len(effects) == 8
    assert [choice.value for choice in effects] == list(range(1, 9))
    assert effects[5].name == "Glow"


def test_parse_color():
    assert name_style.parse_color("#FF69B4") == 16738740
    assert name_style.parse_color("pink") == 16738740
    assert name_style.parse_color("FF69B4") == 16738740
    assert name_style.parse_color("notacolor") is None
    assert name_style.parse_color("#12345") is None


def test_validate_colors():
    assert name_style.validate_colors(1, [16738740]) is None
    assert name_style.validate_colors(2, [16738740, 255]) is None
    assert "two colors" in (name_style.validate_colors(2, [16738740]) or "")
    assert "one color" in (name_style.validate_colors(1, [16738740, 255]) or "")
    assert "one color" in (name_style.validate_colors(6, []) or "")


def test_apply_posts_the_right_patch():
    http = FakeHTTP()
    member = _run(
        name_style.apply_name_style(
            http, 1347393550865662003, 3, 6, [16738740]
        )
    )
    method, url, body = http.calls[0]
    assert method == "PATCH"
    assert "1347393550865662003/members/@me" in url
    assert body == {
        "display_name_font_id": 3,
        "display_name_effect_id": 6,
        "display_name_colors": [16738740],
    }
    assert member["display_name_styles"]["font_id"] == 3


def test_clear_uses_the_default():
    http = FakeHTTP()
    _run(name_style.clear_name_style(http, 1347393550865662003))
    _, _, body = http.calls[0]
    assert body == {
        "display_name_font_id": 11,
        "display_name_effect_id": 1,
        "display_name_colors": [],
    }


def test_store_round_trip(tmp_path):
    store = YuriStore(tmp_path / "yuri.sqlite3")
    try:
        assert store.load_name_style(123) is None
        store.save_name_style(123, 3, 6, [16738740])
        assert store.load_name_style(123) == {
            "font_id": 3,
            "effect_id": 6,
            "colors": [16738740],
        }
        assert store.all_name_style_guild_ids() == [123]
        store.clear_name_style(123)
        assert store.load_name_style(123) is None
    finally:
        store.close()
