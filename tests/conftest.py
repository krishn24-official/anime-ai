import os
import asyncio
import pytest

from tests.db_guard import require_local_mongo

# Ensure we use an isolated test database and test JWT secret
os.environ["MONGO_DB_NAME"] = "anime_ai_test"
os.environ["JWT_SECRET_KEY"] = "test-jwt-secret-key-32-chars-long-for-testing"

# Load .env the same way app.config does, then refuse anything but a local server.
# The tests write to and drop a database, so this must run before the first connection.
from app.config import MONGO_URI

require_local_mongo(MONGO_URI)

from app.main import app
from app.db.mongo import connect_db, close_db, get_db
from app.db.indexes import create_indexes
from httpx import AsyncClient, ASGITransport
from pymongo import MongoClient


# Building ~70 indexes takes longer than most tests, so it happens once per run; between
# tests only the documents are removed.
_database_ready = False


@pytest.fixture(scope="session", autouse=True)
def drop_test_database_at_the_end():
    yield
    if _database_ready:  # stays False when only unit tests ran (they need no MongoDB)
        with MongoClient(MONGO_URI) as client:
            client.drop_database(os.environ["MONGO_DB_NAME"])


def _test_db():
    db = get_db()
    if "test" not in db.name:
        raise RuntimeError(
            f"SAFETY GUARD: Refusing to run tests against non-test database '{db.name}'!"
        )
    return db


@pytest.fixture(autouse=True)
async def db_setup():
    import app.db.mongo as mongo_module

    global _database_ready
    # A new client per test: it belongs to the test's event loop.
    await connect_db()
    db = _test_db()
    if not _database_ready:
        await db.client.drop_database(db.name)  # leftovers of an interrupted run
        await create_indexes()
        _database_ready = True

    yield

    for name in await db.list_collection_names(filter={"type": "collection"}):
        await db[name].delete_many({})
    await close_db()
    mongo_module.client = None


@pytest.fixture
async def rebuild_indexes_after(db_setup):
    """For tests that drop indexes: the next test starts from a fresh database."""
    global _database_ready
    yield
    _database_ready = False


@pytest.fixture(scope="function")
async def client():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac
