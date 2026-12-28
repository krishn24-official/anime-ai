"""Detail pages and the calendar load related documents together, not one by one."""

import pytest
from pymongo import AsyncMongoClient, monitoring

import app.db.mongo as mongo
from app.config import MONGO_URI
from app.db.mongo import get_db


class Finds(monitoring.CommandListener):
    def __init__(self):
        self.count = 0

    def started(self, event):
        self.count += event.command_name == "find"

    def succeeded(self, event):
        pass

    def failed(self, event):
        pass


@pytest.fixture
async def finds(monkeypatch):
    listener = Finds()
    counting = AsyncMongoClient(MONGO_URI, event_listeners=[listener])
    with monkeypatch.context() as patch:
        patch.setattr(mongo, "client", counting)
        yield listener
    await counting.close()


@pytest.fixture
async def characters():
    await get_db()["characters"].insert_many(
        {"_id": f"char_{i}", "name": f"C{i}", "role": "main", "is_deleted": False}
        for i in range(20)
    )


def _relationship(target: int, relationship: str, type_: str) -> dict:
    return {
        "source_id": "char_0",
        "target_id": f"char_{target}",
        "relationship": relationship,
        "type": type_,
        "is_deleted": False,
    }


async def test_character_details(client, characters, finds):
    await get_db()["relationships"].insert_many(
        [_relationship(i, "friend", "friendship") for i in range(1, 15)]
        + [_relationship(1, "best_friend", "friendship")]  # the same person again
        + [_relationship(1, "teammate", "team"), _relationship(99, "father", "family")]
    )
    finds.count = 0

    body = (await client.get("/characters/char_0/details")).json()

    assert finds.count == 3  # character, relationships, related characters
    assert [r["target"]["_id"] for r in body["friends"]] == [f"char_{i}" for i in range(1, 15)]
    assert body["team"] == [
        {
            "relationship": "teammate",
            "type": "team",
            "target": {"_id": "char_1", "name": "C1", "role": "main"},
        }
    ]
    assert body["family"] == [{"relationship": "father", "type": "family", "target": None}]
    assert body["mentors"] == body["combat"] == []


async def test_character_summary_counts(client, characters):
    await get_db()["relationships"].insert_many(
        [_relationship(1, "friend", "friendship"), _relationship(2, "rival", "combat")]
    )

    body = (await client.get("/characters/char_0/summary")).json()

    counts = {k: v for k, v in body.items() if k.endswith("_count") and v}
    assert counts == {"friend_count": 1, "combat_count": 1}


async def test_organization_details(client, characters, finds):
    await get_db()["organizations"].insert_one(
        {
            "_id": "org_a",
            "name": "A",
            "leader_id": "char_0",
            "members": [{"char_id": f"char_{i}"} for i in range(10)] + [{"char_id": "gone"}, {}],
            "affiliated_characters": [{"id": "char_11", "role": "ally"}],
            "is_deleted": False,
        }
    )
    finds.count = 0

    body = (await client.get("/organizations/org_a")).json()

    assert finds.count == 3  # organization, its characters, affiliated by name
    assert body["leader"]["name"] == "C0"
    assert [m["character"] and m["character"]["name"] for m in body["members"]] == [
        *(f"C{i}" for i in range(10)), None, None
    ]
    assert [(c["id"], c["role"]) for c in body["affiliated_characters"]] == [("char_11", "ally")]


async def test_release_calendar(client, finds):
    db = get_db()
    await db["anime"].insert_one({"_id": "anime_a", "title": {"english": "Anime A"}})
    await db["manga"].insert_one({"_id": "manga_a", "name": "Manga A"})
    released = {"release_date": "2026-05-01"}
    await db["episodes"].insert_many(
        [{"_id": f"ep_{i}", "anime_id": "anime_a", "episode_number": i, **released} for i in range(10)]
        + [{"_id": "ep_orphan", **released}]
    )
    await db["chapters"].insert_many(
        {"_id": f"ch_{i}", "manga_id": "manga_a", "chapter_number": i, **released} for i in range(10)
    )
    finds.count = 0

    body = (
        await client.get("/content/releases-range?start_date=2026-05-01&end_date=2026-05-02")
    ).json()

    assert finds.count <= 9  # one per collection and one per type of parent
    assert {(i["content_type"], i["parent_title"]) for i in body} == {
        ("episode", "Anime A"), ("chapter", "Manga A")
    }
    assert len(body) == 20
