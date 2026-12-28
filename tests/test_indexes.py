"""Startup index creation (app/db/indexes.py)."""

import pytest
from pymongo import AsyncMongoClient, monitoring

from app.config import MONGO_URI
from app.db import indexes
from app.db.mongo import get_db


class IndexCommands(monitoring.CommandListener):
    def __init__(self):
        self.names = []

    def started(self, event):
        if "ndexes" in event.command_name:
            self.names.append(event.command_name)

    def succeeded(self, event):
        pass

    def failed(self, event):
        pass


@pytest.fixture
async def commands(monkeypatch):
    """Index commands sent by create_indexes()."""
    listener = IndexCommands()
    client = AsyncMongoClient(MONGO_URI, event_listeners=[listener])
    monkeypatch.setattr(indexes, "get_db", lambda: client[get_db().name])
    yield listener.names
    await client.close()


async def test_a_second_boot_reads_each_collection_once_and_changes_nothing(commands):
    await indexes.create_indexes()
    commands.clear()

    await indexes.create_indexes()

    assert commands == ["listIndexes"] * len(indexes.INDEXES)


async def test_obsolete_indexes_are_removed(commands):
    characters = get_db()["characters"]
    await characters.create_index([("name", "text")])

    await indexes.create_indexes()

    assert "name_text" not in await characters.index_information()


async def test_an_index_that_should_expire_documents_at_once_is_repaired(commands):
    tokens = get_db()["refresh_tokens"]
    await tokens.drop_index("expires_at_1")
    await tokens.create_index("expires_at")

    await indexes.create_indexes()

    assert (await tokens.index_information())["expires_at_1"]["expireAfterSeconds"] == 0


@pytest.mark.parametrize("path, collection", [("/movies", "movies"), ("/tv-series", "tv_series")])
async def test_catalog_pages_are_sorted_by_the_index(path, collection):
    plan = await get_db()[collection].find({"is_deleted": {"$ne": True}}).sort(
        [("year", -1), ("title", 1)]
    ).limit(100).explain()
    assert "'SORT'" not in str(plan["queryPlanner"]["winningPlan"])
