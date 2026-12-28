"""Comment limits and likes."""

import asyncio

import pytest
from bson import ObjectId

from app.db.mongo import get_db
from app.repositories.comment_repository import toggle_like_comment
from app.services.rate_limit_service import COMMENTS_PER_USER

COMMENTS = "/content/anime/anime_x/comments"


@pytest.fixture
async def headers(client):
    await get_db()["anime"].insert_one({"_id": "anime_x"})
    response = await client.post(
        "/auth/register",
        json={"email": "fan@example.com", "username": "fan", "password": "password123"},
    )
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


async def _comment(**fields) -> ObjectId:
    return (await get_db()["comments"].insert_one(fields)).inserted_id


async def test_parallel_likes_are_all_counted():
    comment = await _comment(likes=[])

    await asyncio.gather(*(toggle_like_comment(ObjectId(), comment) for _ in range(20)))

    assert len((await get_db()["comments"].find_one({"_id": comment}))["likes"]) == 20


async def test_liking_twice_removes_only_your_like():
    me, other = ObjectId(), ObjectId()
    comment = await _comment(likes=[other])

    assert await toggle_like_comment(me, comment) == (2, True)
    assert await toggle_like_comment(me, comment) == (1, False)


@pytest.mark.parametrize("stored", [{}, {"likes": 3}, {"likes": None}])
async def test_old_comments_without_a_list_can_be_liked(stored):
    assert await toggle_like_comment(ObjectId(), await _comment(**stored)) == (1, True)


async def test_a_like_stored_as_text_is_removed():
    me = ObjectId()
    assert await toggle_like_comment(me, await _comment(likes=[str(me)])) == (0, False)


async def test_liking_a_missing_comment():
    assert await toggle_like_comment(ObjectId(), ObjectId()) is None


async def test_comment_length_is_limited(client, headers):
    ok = await client.post(COMMENTS, json={"text": "a" * 2000}, headers=headers)
    too_long = await client.post(COMMENTS, json={"text": "a" * 2001}, headers=headers)
    assert (ok.status_code, too_long.status_code) == (200, 422)


async def test_comments_are_rate_limited(client, headers):
    statuses = [
        (await client.post(COMMENTS, json={"text": "hi"}, headers=headers)).status_code
        for _ in range(COMMENTS_PER_USER.max_requests + 1)
    ]
    assert statuses == [200] * COMMENTS_PER_USER.max_requests + [429]
