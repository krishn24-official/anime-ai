import hashlib
from datetime import datetime, timezone

from bson import ObjectId

from app.db.mongo import get_db

# Only a hash is stored, so a leaked database holds no usable sessions.
_HASH_PREFIX = "sha256:"


def _hashed(token: str) -> str:
    return _HASH_PREFIX + hashlib.sha256(token.encode()).hexdigest()


def _stored_forms(token: str) -> dict:
    """Matches the token as stored now, or in plain text as before hashing was added.

    Real tokens never contain ":", so a stolen hash can't be used as a token. The plain
    form can go once every token from before has expired (REFRESH_TOKEN_EXPIRE_DAYS).
    """
    forms = [_hashed(token)]
    if not token.startswith(_HASH_PREFIX):
        forms.append(token)
    return {"$in": forms}


async def save_refresh_token(user_id: ObjectId, token: str, expires_at: datetime):
    db = get_db()
    await db["refresh_tokens"].insert_one(
        {
            "user_id": user_id,
            "token": _hashed(token),
            "expires_at": expires_at,
            "created_at": datetime.now(timezone.utc),
            "is_revoked": False,
        }
    )


async def claim_refresh_token(token: str) -> dict | None:
    """Revoke a token and return it, or None if it is unknown or already used.

    One atomic step, so of several requests sending the same token only one gets it.
    """
    db = get_db()
    return await db["refresh_tokens"].find_one_and_update(
        {"token": _stored_forms(token), "is_revoked": False},
        {"$set": {"is_revoked": True}},
    )


async def revoke_refresh_token(token: str):
    db = get_db()
    await db["refresh_tokens"].update_one(
        {"token": _stored_forms(token)}, {"$set": {"is_revoked": True}}
    )


async def revoke_all_user_tokens(user_id: ObjectId):
    """Revoke all refresh tokens for a user — use for 'logout all devices'."""
    db = get_db()
    await db["refresh_tokens"].update_many(
        {"user_id": user_id, "is_revoked": False}, {"$set": {"is_revoked": True}}
    )


async def delete_expired_tokens():
    """Cleanup job — remove expired tokens. Call periodically."""
    db = get_db()
    now = datetime.now(timezone.utc)
    result = await db["refresh_tokens"].delete_many({"expires_at": {"$lt": now}})
    return result.deleted_count
