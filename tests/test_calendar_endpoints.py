"""Release calendar, weekly suggestions and trending: input checks and collections."""

import pytest

from app.db.mongo import get_db

RANGES = ["/content/releases-range", "/content/announced-range"]


@pytest.mark.parametrize("url", RANGES)
@pytest.mark.parametrize(
    "start, end, status",
    [
        ("2026-01-01", "2026-01-31", 200),
        ("2026-01-01", "2027-01-02", 200),  # 366 days
        ("2026-01-01", "2027-01-03", 400),
        ("2026-02-01", "2026-01-01", 400),
        ("", "2026-01-01", 422),
        ("2026-02-30", "2026-03-01", 422),
    ],
)
async def test_date_ranges_are_checked(client, url, start, end, status):
    response = await client.get(url, params={"start_date": start, "end_date": end})
    assert response.status_code == status


async def test_suggestions_include_movies(client):
    await get_db()["movies"].insert_one({"_id": "movie_a", "title": "A", "is_deleted": False})

    response = await client.get("/content/weekly-suggestions")

    assert [(s["content_type"], s["content_id"]) for s in response.json()] == [("movie", "movie_a")]


@pytest.mark.parametrize(
    "url",
    [
        "/content/weekly-suggestions?picks_per_type=-1",
        "/content/weekly-suggestions?picks_per_type=11",
        "/content/trending?limit=-5",
        "/content/trending?limit=0",
        "/content/trending?limit=51",
    ],
)
async def test_out_of_range_sizes_are_rejected(client, url):
    assert (await client.get(url)).status_code == 422
