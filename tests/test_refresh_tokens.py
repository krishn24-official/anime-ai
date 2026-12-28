"""Refresh tokens are stored hashed and work once."""

import asyncio
from datetime import datetime, timedelta, timezone

from app.db.mongo import get_db


async def _register(client) -> dict:
    response = await client.post(
        "/auth/register",
        json={"email": "tokens@example.com", "username": "tokens", "password": "password123"},
    )
    return response.json()


def _refresh(client, token):
    return client.post("/auth/refresh", json={"refresh_token": token})


async def test_only_one_of_many_parallel_refreshes_succeeds(client):
    token = (await _register(client))["refresh_token"]

    responses = await asyncio.gather(*(_refresh(client, token) for _ in range(10)))

    assert sorted(r.status_code for r in responses) == [200] + [401] * 9


async def test_a_stored_token_cannot_be_used(client):
    token = (await _register(client))["refresh_token"]
    stored = (await get_db()["refresh_tokens"].find_one({}))["token"]

    assert token not in stored
    assert (await _refresh(client, stored)).status_code == 401
    assert (await _refresh(client, token)).status_code == 200


async def test_tokens_from_before_hashing_still_work_once(client):
    user = await get_db()["users"].insert_one({"email": "old@example.com"})
    await get_db()["refresh_tokens"].insert_one(
        {
            "user_id": user.inserted_id,
            "token": "old-plain-token",
            "expires_at": datetime.now(timezone.utc) + timedelta(days=1),
            "is_revoked": False,
        }
    )

    assert (await _refresh(client, "old-plain-token")).status_code == 200
    assert (await _refresh(client, "old-plain-token")).status_code == 401


async def test_expired_tokens_are_refused(client):
    token = (await _register(client))["refresh_token"]
    past = datetime.now(timezone.utc) - timedelta(seconds=1)
    await get_db()["refresh_tokens"].update_many({}, {"$set": {"expires_at": past}})

    assert (await _refresh(client, token)).status_code == 401
