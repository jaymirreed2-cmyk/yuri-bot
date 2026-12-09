"""Shared test helpers for the Yuri bot suite (offline, no Discord)."""
from __future__ import annotations

import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest
from PIL import Image


def make_gif_bytes(frames: int = 2, size: tuple[int, int] = (16, 16)) -> bytes:
    """Build a small animated GIF in memory (frames of solid color)."""
    images = []
    for index in range(frames):
        images.append(
            Image.new("RGB", size, (index * 40 % 256, 80, 160))
        )
    out = io.BytesIO()
    images[0].save(
        out,
        format="GIF",
        save_all=True,
        append_images=images[1:],
        duration=100,
        loop=0,
    )
    return out.getvalue()


def make_png_bytes(size: tuple[int, int] = (16, 16)) -> bytes:
    """Build a small PNG in memory."""
    out = io.BytesIO()
    Image.new("RGB", size, (200, 40, 90)).save(out, format="PNG")
    return out.getvalue()


def make_bmp_bytes(size: tuple[int, int] = (16, 16)) -> bytes:
    """Build a small BMP in memory (convertible, not a kept format)."""
    out = io.BytesIO()
    Image.new("RGB", size, (10, 200, 60)).save(out, format="BMP")
    return out.getvalue()


@pytest.fixture
def gif_bytes() -> bytes:
    """A valid 2-frame animated GIF."""
    return make_gif_bytes()
