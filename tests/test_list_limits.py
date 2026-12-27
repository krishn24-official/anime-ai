import pytest

from app.db.mongo import get_db


@pytest.mark.parametrize("path, collection", [("/movies", "movies"), ("/tv-series", "tv_series")])
async def test_at_most_100_per_page_and_paging_reaches_everything(client, path, collection):
    await get_db()[collection].insert_many(
        [{"_id": f"x{n:03}", "title": f"Title {n:03}", "year": 2000} for n in range(120)]
    )

    assert (await client.get(path, params={"limit": 101})).status_code == 422
    first = (await client.get(path, params={"limit": 100})).json()
    second = (await client.get(path, params={"limit": 100, "page": 2})).json()

    assert first["total"] == 120
    assert (len(first["items"]), len(second["items"])) == (100, 20)
    assert len({item["id"] for item in first["items"] + second["items"]}) == 120
