"""Imported anime/manga dates: every reader finds them, and old records can be migrated."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from app.backend.transformers.anime_transformer import transform_anime
from app.backend.transformers.manga_transformer import transform_manga
from app.db.mongo import get_db
from app.repositories.content_repository import get_announced_releases_range, get_dated_releases_range
from app.repositories.home_repository import get_today_anime_anniversaries, get_today_manga_anniversaries
from app.services.agent_tools import tool_get_today_events
from app.services.release_status_sync import sync_anime_release_status


def fuzzy(year, month=None, day=None):
    return {"year": year, "month": month, "day": day}


def anilist(id, title, start, end=None, status="FINISHED"):
    return {
        "id": id,
        "title": {"english": title, "romaji": title, "native": None},
        "status": status,
        "season": "SPRING",
        "startDate": start,
        "endDate": end or fuzzy(None),
        "averageScore": id,
    }


def stored(year, month=None, day=None):
    precision = "day" if day else "month" if month else "year"
    return {"day": day, "month": month, "year": year, "precision": precision}


# --- newly imported titles ---


async def test_imported_anime_is_on_the_calendar():
    db = get_db()
    await db.anime.insert_many([
        transform_anime(anilist(1, "Exact", fuzzy(2021, 4, 9), fuzzy(2021, 6, 25))),
        transform_anime(anilist(2, "Month Only", fuzzy(2021, 4))),
    ])

    dated = await get_dated_releases_range("2021-04-01", "2021-06-30")
    assert sorted(r["date"] for r in dated) == ["2021-04-09", "2021-06-25"]

    announced = await get_announced_releases_range("2021-04-01", "2021-04-30")
    assert "Month Only" in json.dumps(announced, default=str)


async def test_imported_titles_have_anniversaries():
    db = get_db()
    today = datetime.now(timezone.utc)
    if (today.month, today.day) == (2, 29):
        pytest.skip("no 29 February five years ago")
    start = fuzzy(today.year - 5, today.month, today.day)
    await db.anime.insert_many([
        transform_anime(anilist(60, "Lower Rated", start)),
        transform_anime(anilist(90, "Top Rated", start)),
        transform_anime(anilist(3, "This Year", fuzzy(today.year, today.month, today.day))),
        transform_anime(anilist(4, "Month Only", fuzzy(today.year - 5, today.month))),
        {**transform_anime(anilist(5, "Adult", start)), "is_adult": True},
        {**transform_anime(anilist(6, "Deleted", start)), "is_deleted": True},
    ])
    await db.manga.insert_one(transform_manga(anilist(7, "Some Manga", start)))

    anime = await get_today_anime_anniversaries()
    assert [(a["title"]["english"], a["years_ago"]) for a in anime] == [("Top Rated", 5), ("Lower Rated", 5)]
    assert "genres" not in anime[0]  # only what a card needs

    manga = await get_today_manga_anniversaries()
    assert [(m["name"], m["years_ago"]) for m in manga] == [("Some Manga", 5)]

    events = json.loads(await tool_get_today_events())
    assert events["anime_anniversaries"][0] == {"title": "Top Rated", "years_ago": 5}


async def test_status_sync_handles_imported_anime():
    db = get_db()
    past = datetime.now(timezone.utc) - timedelta(days=5)
    day = fuzzy(past.year, past.month, past.day)
    await db.anime.insert_many([
        transform_anime(anilist(1, "Series", day, status="NOT_YET_RELEASED")),
        transform_anime(anilist(2, "Film", day, day, status="NOT_YET_RELEASED")),
    ])

    assert (await sync_anime_release_status())["auto_released"] == 2
    statuses = {a["_id"]: a["status"] async for a in db.anime.find()}
    assert statuses == {"anime_series": "ongoing", "anime_film": "completed"}


def test_a_date_that_does_not_exist_does_not_stop_an_import():
    assert transform_anime(anilist(1, "Bad", fuzzy(2021, 2, 30)))["release_date"] is None


@pytest.mark.parametrize("value, expected", [
    (None, None),
    ("", None),
    (fuzzy(None), None),
    ("1999", stored(1999)),
    ("1999-09", stored(1999, 9)),
    ("1999-09-21", stored(1999, 9, 21)),
    (fuzzy(1999, None, 21), stored(1999)),
    (stored(1999, 9, 21), stored(1999, 9, 21)),
])
def test_normalize_date(value, expected):
    from app.services.release_date_utils import normalize_date

    assert normalize_date(value) == expected


@pytest.mark.parametrize("value", ["TBA", "2021-02-30", "2021-13", fuzzy(None, 4, 1), fuzzy("2021"), 2021])
def test_normalize_date_rejects_what_it_cannot_read(value):
    from app.services.release_date_utils import normalize_date

    with pytest.raises(ValueError):
        normalize_date(value)


# --- migrating stored records ---


@pytest.fixture
async def old_records(tmp_path, monkeypatch):
    from app.scripts import migrate_anime_dates as script

    monkeypatch.setattr(script, "BACKUP_DIR", str(tmp_path / "backups"))
    db = get_db()
    await db.anime.insert_many([
        {"_id": "anime_imported", "start_date": stored(2021, 4, 9), "end_date": stored(2021, 6, 25), "year": 2021},
        {"_id": "anime_admin", "release_date": stored(2024, 1), "end_date": None},
        {"_id": "anime_both", "start_date": stored(2020, 1, 1), "release_date": stored(2020, 2, 2)},
        {"_id": "anime_text", "start_date": "2019-07-06"},
        {"_id": "anime_null", "start_date": None},
        {"_id": "anime_no_date", "year": 2002},
        {"_id": "anime_unreadable", "start_date": "TBA"},
        {"_id": "anime_bad_release", "start_date": stored(2018), "release_date": "soon"},
        {"_id": "anime_stale", "status": "upcoming", "start_date": stored(2022, 5, 5)},
    ])
    await db.manga.insert_many([
        {"_id": "manga_text", "start_date": "1999-09-21"},
        {"_id": "manga_imported", "start_date": stored(1997, 7, 22)},
    ])
    return script, tmp_path / "backups"


async def snapshot():
    db = get_db()
    return {d["_id"]: d for c in ("anime", "manga") async for d in db[c].find()}


async def test_dry_run_writes_nothing(old_records, capsys):
    script, backups = old_records
    before = await snapshot()

    await script.run(apply=False)

    assert await snapshot() == before
    assert not backups.exists()
    out = capsys.readouterr().out
    assert "DRY RUN" in out
    assert "anime: 9 records checked, 5 to change" in out
    assert "manga: 2 records checked, 1 to change" in out
    assert "anime_unreadable: start_date = 'TBA'" in out
    assert "anime_stale" in out.split("'upcoming' with a date already past")[1]


async def test_apply_migrates_once_and_keeps_a_backup(old_records, capsys):
    script, backups = old_records
    before = await snapshot()

    await script.run(apply=True)

    after = await snapshot()
    assert after["anime_imported"] == {
        "_id": "anime_imported", "release_date": stored(2021, 4, 9), "end_date": stored(2021, 6, 25), "year": 2021,
    }
    assert after["anime_both"] == {"_id": "anime_both", "release_date": stored(2020, 2, 2)}  # the set date wins
    assert after["anime_text"] == {"_id": "anime_text", "release_date": stored(2019, 7, 6)}
    assert after["anime_null"] == {"_id": "anime_null"}
    assert after["manga_text"] == {"_id": "manga_text", "start_date": stored(1999, 9, 21)}
    for untouched in ("anime_admin", "anime_no_date", "anime_unreadable", "anime_bad_release", "manga_imported"):
        assert after[untouched] == before[untouched]

    [backup] = backups.iterdir()
    saved = {d["_id"]: d for docs in json.loads(backup.read_text("utf-8")).values() for d in docs}
    assert len(saved) == 6
    assert saved["anime_both"] == before["anime_both"]

    # Second run: nothing left to do, no second backup.
    capsys.readouterr()
    await script.run(apply=True)
    assert "Nothing to change." in capsys.readouterr().out
    assert await snapshot() == after
    assert len(list(backups.iterdir())) == 1


async def test_an_edit_made_during_the_migration_wins(old_records, capsys, monkeypatch):
    script, _ = old_records
    db = get_db()
    real_open = open

    def edit_then_open(*args, **kwargs):  # the backup is written between reading and updating
        from pymongo import MongoClient

        from app.config import MONGO_URI

        with MongoClient(MONGO_URI) as other:
            other[db.name].anime.update_one(
                {"_id": "anime_imported"}, {"$set": {"release_date": stored(2030)}}
            )
        return real_open(*args, **kwargs)

    monkeypatch.setattr(script, "open", edit_then_open, raising=False)
    await script.run(apply=True)

    assert (await db.anime.find_one({"_id": "anime_imported"}))["release_date"] == stored(2030)
    assert "1 were edited while this ran" in capsys.readouterr().out
