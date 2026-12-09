"""Image intake for Yuri GIF submissions.

Safety pattern ported from the main Femboy Order bot's meme intake
(``meme_submission_store._prepare_image_submission``): Pillow validates
the bytes, known image formats are preserved (so GIFs keep their
animation), anything else Pillow can read is converted to PNG, and
video/document containers are rejected even when Pillow has a decoder.
The encoded bytes — never the caller-supplied extension or MIME type —
decide whether an attachment is an image.

URL submissions are fetched through the DNS-pinned request path in
``url_pins`` (same module the main bot uses), with a streaming size cap
and redirect re-pinning, so a submission URL can never make the bot
talk to a private address.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import ssl
import warnings
from urllib.parse import urljoin, urlsplit

import aiohttp
from PIL import Image, ImageOps, UnidentifiedImageError

try:
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:  # pragma: no cover - optional decoder on older installations
    pass

from url_pins import PinnedURL, pin_public_url

MAX_SUBMISSION_BYTES = 20 * 1024 * 1024
MAX_DECODED_IMAGE_PIXELS = 60_000_000
# Tenor/Giphy meme GIFs commonly run 200-400 frames. Validation decodes
# frames sequentially (bounded by the per-frame pixel cap and the 20 MB
# input), so 500 stays cheap while covering real GIFs; longer files are
# still rejected rather than decoded unboundedly.
MAX_IMAGE_FRAMES = 500
_NON_IMAGE_CONTAINERS = frozenset({"FLI", "MPEG", "PDF"})
_MAX_REDIRECTS = 3
_FETCH_TIMEOUT_SECONDS = 30.0


class IntakeError(ValueError):
    """A submission was refused; the message is safe to show the submitter."""


def _prepare_image(data: bytes) -> tuple[tuple[bytes, str] | None, str | None]:
    """Validate image bytes, returning (prepared, reason).

    ``prepared`` is the ``(bytes, suffix)`` pair, or None when the bytes
    are rejected; ``reason`` is None on success and a specific
    human-readable explanation otherwise, so callers can tell the
    submitter exactly why their GIF was refused.
    """
    if not isinstance(data, bytes) or not data:
        return None, "the file is empty"
    if len(data) > MAX_SUBMISSION_BYTES:
        return None, "the file exceeds the 20 MB limit"
    extensions = {"PNG": ".png", "JPEG": ".jpg", "GIF": ".gif", "WEBP": ".webp"}
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as image:
                image_format = str(image.format or "").upper()
                if image_format in _NON_IMAGE_CONTAINERS:
                    return None, "the file is a video or document, not an image"
                frame_count = int(getattr(image, "n_frames", 1))
                if frame_count < 1 or frame_count > MAX_IMAGE_FRAMES:
                    return None, (
                        f"the image has {frame_count} frames "
                        f"(limit {MAX_IMAGE_FRAMES})"
                    )
                for frame_index in range(frame_count):
                    image.seek(frame_index)
                    width, height = image.size
                    if (
                        width <= 0
                        or height <= 0
                        or width * height > MAX_DECODED_IMAGE_PIXELS
                    ):
                        return None, (
                            f"the image is {width}x{height} pixels "
                            f"(limit {MAX_DECODED_IMAGE_PIXELS:,} per frame)"
                        )
                    image.load()
                if image_format in extensions:
                    return (data, extensions[image_format]), None

                image.seek(0)
                first_frame = ImageOps.exif_transpose(image)
                has_alpha = (
                    "A" in first_frame.getbands()
                    or "transparency" in first_frame.info
                )
                normalized_image = first_frame.convert(
                    "RGBA" if has_alpha else "RGB"
                )
                output = io.BytesIO()
                normalized_image.save(output, format="PNG")
        normalized = output.getvalue()
        if not normalized:
            return None, "the image could not be converted"
        if len(normalized) > MAX_SUBMISSION_BYTES:
            return None, "the converted image exceeds the 20 MB limit"
        return (normalized, ".png"), None
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        return None, "the image dimensions are unsafe to decode"
    except UnidentifiedImageError:
        return None, "the file is not a readable image"
    except (OSError, ValueError, EOFError, SyntaxError, IndexError):
        return None, "the file is corrupt or truncated"


def normalize_image(data: bytes) -> tuple[bytes, str] | None:
    """Validate image bytes and return pool-compatible bytes plus a suffix.

    Known formats are preserved so GIF, APNG/PNG, and animated WebP keep
    their animation. Other Pillow-readable image formats are converted to
    PNG. Known video and document containers are rejected even when
    Pillow has a decoder. The encoded bytes, not the caller-supplied
    extension or MIME type, determine whether an attachment is an image.
    """
    prepared, _reason = _prepare_image(data)
    return prepared


def explain_rejection(data: bytes) -> str | None:
    """Return None when the bytes normalize, else the rejection reason."""
    _prepared, reason = _prepare_image(data)
    return reason


def sha256_hex(data: bytes) -> str:
    """Content hash used as the on-disk file name (dedupe + safe names)."""
    return hashlib.sha256(data).hexdigest()


def file_name_for(data: bytes, suffix: str) -> str:
    """Deterministic media file name for normalized bytes."""
    return f"{sha256_hex(data)}{suffix}"


async def _fetch_pinned(
    session: aiohttp.ClientSession, pinned: PinnedURL
) -> bytes:
    """Fetch one pinned URL with a streaming size cap.

    Redirects are NOT followed by the client: the caller re-pins each
    ``Location`` hop so every hop is validated again.
    """
    ssl_context = ssl.create_default_context()
    try:
        async with session.get(
            pinned.request_url,
            headers={
                "Host": pinned.host_header,
                # Some hosts (notably Wikimedia) 403 requests with no
                # User-Agent at all; identify the bot plainly.
                "User-Agent": "YuriBot/1.0 (Discord bot; Femboy Order)",
            },
            server_hostname=pinned.server_hostname,
            ssl=ssl_context,
            allow_redirects=False,
            timeout=aiohttp.ClientTimeout(total=_FETCH_TIMEOUT_SECONDS),
        ) as resp:
            if resp.status in (301, 302, 303, 307, 308):
                location = resp.headers.get("Location")
                raise _Redirect(location)
            if resp.status != 200:
                raise IntakeError(f"the link returned HTTP {resp.status}")
            chunks: list[bytes] = []
            total = 0
            async for chunk in resp.content.iter_chunked(64 * 1024):
                total += len(chunk)
                if total > MAX_SUBMISSION_BYTES:
                    raise IntakeError("the file exceeds the 20 MB limit")
                chunks.append(chunk)
            return b"".join(chunks)
    except IntakeError:
        raise
    except _Redirect:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        raise IntakeError(f"could not fetch the link ({exc})") from exc


class _Redirect(Exception):
    """Internal: a redirect hop; carries the raw Location value."""

    def __init__(self, location: str | None) -> None:
        super().__init__(location or "")
        self.location = location


async def fetch_url_image(url: str) -> bytes:
    """Fetch an image URL the safe way: DNS-pinned, size-capped, re-pinned.

    Returns raw bytes (still to be validated by :func:`normalize_image`).
    Raises :class:`IntakeError` with a submitter-safe reason on any
    failure: bad URL, private destination, fetch error, redirect loop,
    or an over-limit file.
    """
    current = url
    for _hop in range(_MAX_REDIRECTS + 1):
        pinned = await pin_public_url(current)
        if pinned is None:
            raise IntakeError("that link is not a valid public image URL")
        timeout = aiohttp.ClientTimeout(total=_FETCH_TIMEOUT_SECONDS)
        try:
            async with aiohttp.ClientSession(
                trust_env=True, timeout=timeout
            ) as session:
                try:
                    return await _fetch_pinned(session, pinned)
                except _Redirect as redirect:
                    if not redirect.location:
                        raise IntakeError("the link redirects nowhere usable")
                    current = urljoin(pinned.url, redirect.location)
                    continue
        except IntakeError:
            raise
        except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
            raise IntakeError(f"could not fetch the link ({exc})") from exc
    raise IntakeError("the link redirects too many times")
