from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ReturnDocument

from app.db.mongo import get_db


async def get_user_by_email(email: str):
    db = get_db()
    return await db["users"].find_one({"email": email.lower()})


async def get_user_by_username(username: str):
    db = get_db()
    return await db["users"].find_one({"username": username.lower()})


async def get_user_by_email_or_username(identifier: str):
    """Login by email or username."""
    db = get_db()
    identifier = identifier.lower()
    return await db["users"].find_one(
        {
            "$or": [
                {"email": identifier},
                {"username": identifier},
            ]
        }
    )


async def get_user_by_id(user_id: str):
    db = get_db()
    try:
        oid = ObjectId(user_id)
    except InvalidId:
        return None
    return await db["users"].find_one({"_id": oid})


async def create_user(email: str, hashed_password: str, username: str):
    db = get_db()

    doc = {
        "email": email.lower(),
        "username": username.lower(),
        "password_hash": hashed_password,
        "display_name": username,  # defaults to username
        "created_at": datetime.now(timezone.utc),
        "is_active": True,
        "is_admin": False,
    }

    result = await db["users"].insert_one(doc)
    doc["_id"] = result.inserted_id
    return doc


async def set_otp(email: str, otp_hash: str, expires_at: datetime):
    db = get_db()
    await db["users"].update_one(
        {"email": email.lower()},
        {
            "$set": {
                "otp_hash": otp_hash,
                "otp_expires_at": expires_at,
                "otp_attempts": 0,
            }
        },
    )


async def claim_otp_attempt(email: str, max_attempts: int) -> dict | None:
    """Atomically use up one attempt at the user's OTP, before it is compared.

    Returns the user, or None when there is no usable code (unknown email, none
    requested, expired, or out of attempts). Parallel guesses can't share an attempt.
    """
    db = get_db()
    return await db["users"].find_one_and_update(
        {
            "email": email.lower(),
            "otp_hash": {"$type": "string"},
            "otp_expires_at": {"$gt": datetime.now(timezone.utc)},
            # $not also matches codes issued before attempts were counted
            "otp_attempts": {"$not": {"$gte": max_attempts}},
        },
        {"$inc": {"otp_attempts": 1}},
        return_document=ReturnDocument.AFTER,
    )


async def release_otp_attempt(user_id: ObjectId, otp_hash: str):
    """Give an attempt back: the code was right, and only wrong ones count."""
    db = get_db()
    await db["users"].update_one(
        {"_id": user_id, "otp_hash": otp_hash}, {"$inc": {"otp_attempts": -1}}
    )


async def clear_otp(user_id: ObjectId, otp_hash: str):
    """Remove this code, but not a newer one requested in the meantime."""
    db = get_db()
    await db["users"].update_one({"_id": user_id, "otp_hash": otp_hash}, _UNSET_OTP)


async def consume_otp_and_set_password(
    user_id: ObjectId, otp_hash: str, hashed_password: str
) -> bool:
    """Change the password and remove the code in one step, so it works only once."""
    db = get_db()
    result = await db["users"].update_one(
        {"_id": user_id, "otp_hash": otp_hash},
        {"$set": {"password_hash": hashed_password}, **_UNSET_OTP},
    )
    return result.modified_count == 1


_UNSET_OTP = {"$unset": {"otp_hash": "", "otp_expires_at": "", "otp_attempts": ""}}
