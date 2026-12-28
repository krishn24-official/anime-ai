"""Every MongoDB index the app needs, created on startup.

Existing indexes are read once per collection, so a normal boot costs one round trip per
collection and changes nothing.
"""

import asyncio

from app.db.index_utils import create_index_safely
from app.db.mongo import get_db

UNIQUE = {"unique": True}
UNIQUE_SPARSE = {"unique": True, "sparse": True}


def _ttl(seconds: int) -> dict:
    """MongoDB deletes each document this long after the date in the indexed field."""
    return {"expireAfterSeconds": seconds}


def _unique_when_string(field: str) -> dict:
    return {"unique": True, "partialFilterExpression": {field: {"$type": "string"}}}


# collection -> [(keys, options)]
INDEXES: dict[str, list[tuple]] = {
    "characters": [
        ("name", {}),
        ("anime_ids", {}),
        ("tags", {}),
        ("gender", {}),
        ("role", {}),
        ("game_properties", {}),
        ([("birth_month", 1), ("birth_day", 1)], {}),
    ],
    "relationships": [
        ("source_id", {}),
        ("target_id", {}),
        ("relationship", {}),
        ("type", {}),
    ],
    "manga": [("name", {})],
    "chapters": [
        ([("manga_id", 1), ("chapter_number", 1)], UNIQUE),
        ("release_date", {}),
    ],
    "anime": [
        ("title.english", {}),
        ("title.romaji", {}),
        ("genres", {}),
        ("tags", {}),
        ("year", {}),
    ],
    "episodes": [
        ([("anime_id", 1), ("episode_number", 1)], _unique_when_string("anime_id")),
        ([("tv_series_id", 1), ("episode_number", 1)], _unique_when_string("tv_series_id")),
        ("release_date", {}),
    ],
    "events": [
        ([("month", 1), ("day", 1)], {}),
        ("event_type", {}),
        ("anime_id", {}),
        ("manga_id", {}),
    ],
    "voice_actors": [("name", {})],
    "actors": [("name", {})],
    "movies": [
        ("title", {}),
        ([("year", -1), ("title", 1)], {}),  # order of GET /movies
        ("release_date", {}),
    ],
    "tv_series": [
        ("title", {}),
        ([("year", -1), ("title", 1)], {}),  # order of GET /tv-series
        ("first_air_date", {}),
        ("last_air_date", {}),
    ],
    "news": [
        ("url", UNIQUE_SPARSE),
        ("category", {}),
        ("published_at", {}),
        ([("category", 1), ("published_at", -1)], {}),
        ("source", {}),
    ],
    "organizations": [
        ("name", {}),
        ("type", {}),
        ("anime_ids", {}),
        ("manga_id", {}),
    ],
    "users": [("email", UNIQUE), ("username", UNIQUE_SPARSE), ("is_admin", {})],
    "refresh_tokens": [("token", UNIQUE), ("user_id", {}), ("expires_at", _ttl(0))],
    "rate_limits": [("expires_at", _ttl(0))],
    "ratings": [
        ([("user_id", 1), ("content_type", 1), ("content_id", 1)], UNIQUE),
        ([("content_type", 1), ("content_id", 1)], {}),
    ],
    "watchlist": [([("user_id", 1), ("content_type", 1), ("content_id", 1)], UNIQUE)],
    "comments": [([("content_type", 1), ("content_id", 1)], {}), ("parent_id", {})],
    "tier_lists": [
        ("user_id", {}),
        ("is_public", {}),
        ([("is_public", 1), ("updated_at", -1)], {}),
    ],
    "trending": [
        ([("content_type", 1), ("content_id", 1)], UNIQUE),
        ([("pinned", -1), ("score", -1)], {}),
        ("expires_at", _ttl(0)),
    ],
    "trending_mentions": [
        ([("content_id", 1), ("matched_at", -1)], {}),
        ([("content_id", 1), ("news_id", 1)], UNIQUE),
        ("matched_at", _ttl(48 * 60 * 60)),
    ],
    "search_logs": [
        ([("content_id", 1), ("searched_at", -1)], {}),
        ("searched_at", _ttl(3 * 60 * 60)),
    ],
    "lore_chunks": [("series_id", {}), ("character_ids", {})],
}

# One record per external id. These stop concurrent importers from inserting the same
# AniList/TMDb record twice (the cause of "char_x_40" / "actor_x_2" copies). Partial: only
# enforced where the id is a number, so manual records without one are unaffected.
EXTERNAL_IDS: dict[str, str] = {
    "characters": "source_metadata.anilist.id",
    "actors": "tmdb_id",
    "movies": "source_metadata.tmdb_id",
    "tv_series": "source_metadata.tmdb_id",
    "voice_actors": "source_metadata.anilist.id",
}

# Indexes of older versions, removed if still present.
OBSOLETE: dict[str, list[str]] = {
    "episodes": ["anime_id_1", "episode_number_1"],
    "characters": ["name_text"],  # no query uses $text
}

# ── Atlas Vector Search Index (Manual Setup Required in MongoDB Atlas) ──
# Note: Atlas Vector Search indexes cannot be created via standard PyMongo create_index calls.
# Define this vector search index in Atlas UI or Atlas CLI on collection "lore_chunks":
#
# Index Name: lore_vector_index (matches config LORE_VECTOR_INDEX_NAME)
# Definition (JSON):
# {
#   "fields": [
#     {
#       "type": "vector",
#       "path": "embedding_vector",
#       "numDimensions": 384,
#       "similarity": "cosine"
#     },
#     {
#       "type": "filter",
#       "path": "series_id"
#     },
#     {
#       "type": "filter",
#       "path": "character_ids"
#     }
#   ]
# }


async def create_indexes():
    db = get_db()
    # Collections in parallel; within one, in order.
    await asyncio.gather(*(_create_collection_indexes(db[name]) for name in INDEXES))
    print("Indexes created")


async def _create_collection_indexes(collection):
    existing = await collection.index_information()

    for name in OBSOLETE.get(collection.name, []):
        if name in existing:
            await collection.drop_index(name)

    for keys, options in INDEXES[collection.name]:
        await create_index_safely(collection, keys, existing=existing, **options)

    if collection.name in EXTERNAL_IDS:
        await _create_external_id_index(collection, EXTERNAL_IDS[collection.name], existing)


async def _create_external_id_index(collection, field, existing):
    """Unique index on an external id; never blocks startup.

    Fails while duplicates exist: run `python -m app.scripts.merge_duplicates --apply`
    once, then restart.
    """
    try:
        await create_index_safely(
            collection,
            field,
            existing=existing,
            name=f"unique_{field.replace('.', '_')}",
            unique=True,
            partialFilterExpression={field: {"$type": "number"}},
        )
    except Exception as exc:
        print(
            f"[indexes] unique index on {collection.name}.{field} not created "
            f"(duplicates present? run app/scripts/merge_duplicates.py): {str(exc)[:120]}"
        )
