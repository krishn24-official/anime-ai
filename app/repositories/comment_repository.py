from datetime import datetime, timezone

from bson import ObjectId
from pymongo import ReturnDocument

from app.db.mongo import get_db


async def create_comment(
    user_id,
    content_type: str,
    content_id,
    text: str,
    parent_id=None,
    is_spoiler: bool = False,
):
    db = get_db()

    doc = {
        "user_id": user_id,
        "content_type": content_type,
        "content_id": content_id,
        "text": text,
        "parent_id": parent_id,
        "is_public": True,  # all comments are public by default
        "is_spoiler": is_spoiler,
        "likes": [],
        "created_at": datetime.now(timezone.utc),
    }

    result = await db["comments"].insert_one(doc)
    doc["_id"] = result.inserted_id
    return doc


async def get_comments_for_content(content_type: str, content_id):
    """Get all public comments for a content item, sorted by likes then chronologically."""
    db = get_db()

    pipeline = [
        {
            "$match": {
                "content_type": content_type,
                "content_id": content_id,
                "is_public": True,
            }
        },
        {
            "$addFields": {
                "like_count": {
                    "$cond": {
                        "if": {"$isArray": "$likes"},
                        "then": {"$size": "$likes"},
                        "else": 0,
                    }
                }
            }
        },
        {"$sort": {"like_count": -1, "created_at": -1}},
    ]

    cursor = await db["comments"].aggregate(pipeline)
    return await cursor.to_list(length=None)


async def toggle_like_comment(user_id: ObjectId, comment_id: ObjectId):
    """Toggles a like by the user. Returns (new_like_count, is_liked).

    MongoDB computes the new list from the current one, so parallel likes are all kept.
    """
    uid = str(user_id)
    likes = {"$cond": [{"$isArray": "$likes"}, "$likes", []]}
    # Compared as text: old likes may be stored as strings.
    others = {
        "$filter": {"input": likes, "cond": {"$ne": [{"$toString": "$$this"}, uid]}}
    }
    comment = await get_db()["comments"].find_one_and_update(
        {"_id": comment_id},
        [
            {
                "$set": {
                    "likes": {
                        "$cond": [
                            {"$eq": [{"$size": others}, {"$size": likes}]},
                            {"$concatArrays": [likes, [user_id]]},
                            others,
                        ]
                    }
                }
            }
        ],
        return_document=ReturnDocument.AFTER,
    )
    if not comment:
        return None
    return len(comment["likes"]), any(str(liker) == uid for liker in comment["likes"])


async def get_comment_by_id(comment_id: ObjectId):
    db = get_db()
    return await db["comments"].find_one({"_id": comment_id})


async def delete_comment(comment_id: ObjectId):
    db = get_db()
    result = await db["comments"].delete_one({"_id": comment_id})
    return result.deleted_count > 0
