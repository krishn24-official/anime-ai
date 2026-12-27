from datetime import datetime

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from app.db.mongo import get_db


async def increment(counter_id: str, expires_at: datetime) -> int:
    """Atomically add one to a counter (created on first use) and return the new count."""
    counters = get_db()["rate_limits"]

    async def _increment():
        return await counters.find_one_and_update(
            {"_id": counter_id},
            {"$inc": {"count": 1}, "$setOnInsert": {"expires_at": expires_at}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )

    try:
        doc = await _increment()
    except DuplicateKeyError:
        # Two first requests raced to create the counter; it exists now.
        doc = await _increment()
    return doc["count"]


async def decrement(counter_id: str) -> None:
    await get_db()["rate_limits"].update_one(
        {"_id": counter_id, "count": {"$gt": 0}}, {"$inc": {"count": -1}}
    )
