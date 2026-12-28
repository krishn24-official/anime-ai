from pymongo import AsyncMongoClient
from app.config import MONGO_URI, MONGO_DB_NAME

client = None


async def connect_db():
    global client

    if not MONGO_URI:
        raise RuntimeError("MONGO_URI is not set")

    client = AsyncMongoClient(MONGO_URI)

    print("MongoDB Connected")


async def close_db():
    global client

    if client:
        await client.close()
        print("MongoDB Disconnected")


def get_db():
    if client is None:
        raise RuntimeError("MongoDB client is not connected")

    return client[MONGO_DB_NAME]


def get_anime_collection():
    db = get_db()
    return db["anime"]


def get_relationship_collection():
    db = get_db()
    return db["relationships"]
