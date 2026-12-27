"""Checks shared by the AI routes, made before any model is called.

Errors use a plain-text `detail`: the apps show it to the user as is.
"""

import base64
import binascii

from fastapi import Depends, HTTPException

from app.api.deps import get_current_user
from app.services.rate_limit_service import CHAT_PER_USER

MAX_MESSAGE_CHARS = 1000
MAX_IMAGE_BYTES = 5 * 1024 * 1024
# Base64 turns every 3 bytes into 4 characters.
_MAX_IMAGE_CHARS = (MAX_IMAGE_BYTES + 2) // 3 * 4

ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}


async def chat_user(current_user: dict = Depends(get_current_user)) -> dict:
    """The logged-in user, within their /agent + /chat budget."""
    await CHAT_PER_USER.hit(str(current_user["_id"]))
    return current_user


def check_message(message: str) -> None:
    if len(message) > MAX_MESSAGE_CHARS:
        raise HTTPException(
            400, f"Message is too long (maximum {MAX_MESSAGE_CHARS} characters)"
        )


def check_image(image_base64: str, declared_type: str | None) -> str:
    """Validate an image and return its real media type, read from its content."""
    unsupported = HTTPException(415, "Only JPEG, PNG and WebP images are supported")
    too_large = HTTPException(413, "Image is too large (maximum 5 MB)")

    if declared_type and _normalize(declared_type) not in ALLOWED_IMAGE_TYPES:
        raise unsupported
    if len(image_base64) > _MAX_IMAGE_CHARS:
        raise too_large  # before spending memory on decoding it

    try:
        data = base64.b64decode(image_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(400, "Image data is not valid") from None

    if len(data) > MAX_IMAGE_BYTES:
        raise too_large
    actual_type = _detect_type(data)
    if actual_type is None:
        raise unsupported
    return actual_type


def _normalize(media_type: str) -> str:
    media_type = media_type.strip().lower()
    return "image/jpeg" if media_type == "image/jpg" else media_type


def _detect_type(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None
