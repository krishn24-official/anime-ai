from datetime import datetime

from app.db.mongo import get_db


def get_years_ago(start_date: str):

    if not start_date:
        return None

    try:

        year, month, day = map(int, start_date.split("-"))

        today = datetime.utcnow()

        if month == today.month and day == today.day:

            return today.year - year

    except Exception:

        return None

    return None


async def get_today_birthdays():

    db = get_db()

    today = datetime.utcnow()

    return await (
        db["characters"]
        .find(
            {"birth_month": today.month, "birth_day": today.day, "is_deleted": False},
            {"_id": 1, "name": 1, "images.profile": 1, "role": 1},
        )
        .to_list(None)
    )


async def get_today_actor_birthdays():
    db = get_db()
    today = datetime.utcnow()

    # Standard TMDB format
    regex_pattern = f"-{today.month:02d}-{today.day:02d}$"
    # Manual entry format
    month_name = today.strftime("%B")
    manual_regex_pattern = f"^{month_name} {today.day},"

    return await (
        db["actors"]
        .find(
            {
                "$or": [
                    {"birthdate": {"$regex": regex_pattern}},
                    {"birthdate": {"$regex": manual_regex_pattern}},
                ],
                "is_deleted": False,
            },
            {"_id": 1, "name": 1, "images.profile": 1, "role": 1},
        )
        .to_list(None)
    )


async def _get_today_start_anniversaries(collection: str, date_field: str, fields: list[str]):
    """Titles that started on this calendar date in an earlier year (dates are
    {day, month, year, precision}), with only the fields a card needs."""
    today = datetime.utcnow()

    docs = await (
        get_db()[collection]
        .find(
            {
                f"{date_field}.precision": "day",
                f"{date_field}.month": today.month,
                f"{date_field}.day": today.day,
                f"{date_field}.year": {"$lt": today.year},
                "is_deleted": False,
                "is_adult": {"$ne": True},
            },
            dict.fromkeys([date_field, *fields], 1),
        )
        .to_list(None)
    )

    for doc in docs:
        doc["years_ago"] = today.year - doc[date_field]["year"]
    return docs


async def get_today_anime_anniversaries():
    anime = await _get_today_start_anniversaries(
        "anime", "release_date", ["title", "images.poster", "rating.anilist"]
    )
    # Best rated first: popular start days (1 April, 1 October) have many titles.
    anime.sort(key=lambda a: (a.get("rating") or {}).get("anilist") or 0, reverse=True)
    return anime


async def get_today_manga_anniversaries():
    manga = await _get_today_start_anniversaries("manga", "start_date", ["name", "cover_image"])
    manga.sort(key=lambda m: m["years_ago"], reverse=True)
    return manga


async def get_today_movie_anniversaries():
    db = get_db()
    today = datetime.utcnow()
    regex_pattern = f"-{today.month:02d}-{today.day:02d}$"

    movie_list = await (
        db["movies"]
        .find(
            {
                "release_date": {"$regex": regex_pattern},
                "is_deleted": False,
                "is_adult": {"$ne": True},
            }
        )
        .to_list(None)
    )

    result = []
    for movie in movie_list:
        years_ago = get_years_ago(movie.get("release_date"))
        if years_ago is not None and years_ago > 0:
            movie["years_ago"] = years_ago
            result.append(movie)

    return result


async def get_today_tv_series_anniversaries():
    db = get_db()
    today = datetime.utcnow()
    regex_pattern = f"-{today.month:02d}-{today.day:02d}$"

    tv_list = await (
        db["tv_series"]
        .find(
            {
                "first_air_date": {"$regex": regex_pattern},
                "is_deleted": False,
                "is_adult": {"$ne": True},
            }
        )
        .to_list(None)
    )

    result = []
    for tv in tv_list:
        years_ago = get_years_ago(tv.get("first_air_date"))
        if years_ago is not None and years_ago > 0:
            tv["years_ago"] = years_ago
            result.append(tv)

    return result


async def get_today_episode_anniversaries():
    """Episodes released on this calendar date in previous years."""
    from app.services.content_lookup import resolve_content_title

    db = get_db()
    today = datetime.utcnow()
    current_year = today.year

    # Match episodes whose release_date ends with today's MM-DD
    regex_pattern = f"-{today.month:02d}-{today.day:02d}$"

    episodes = await (
        db["episodes"]
        .find(
            {
                "release_date": {"$regex": regex_pattern},
                "is_deleted": {"$ne": True},
                "is_adult": {"$ne": True},
            }
        )
        .to_list(None)
    )

    result = []
    for ep in episodes:
        years_ago = get_years_ago(ep.get("release_date"))
        if years_ago is None or years_ago == 0:
            continue  # Skip current year (belongs in Today's Releases)

        parent_type = "anime" if ep.get("anime_id") else "tv_series"
        parent_id = ep.get("anime_id") or ep.get("tv_series_id")
        doc_info = (
            await resolve_content_title(parent_type, parent_id) if parent_id else None
        )

        ep_num = ep.get("episode_number")
        ep_title = ep.get("title")
        name_label = (
            f"Episode {ep_num}: {ep_title}" if ep_title else f"Episode {ep_num}"
        )

        result.append(
            {
                "content_id": str(ep["_id"]),
                "content_type": "episode",
                "title": name_label,
                "parent_type": parent_type,
                "parent_id": parent_id,
                "parent_title": doc_info["title"] if doc_info else None,
                "poster_image": doc_info["poster_image"] if doc_info else None,
                "release_date": ep.get("release_date"),
                "years_ago": years_ago,
                "summary": ep.get("summary"),
            }
        )

    return result


async def get_today_chapter_anniversaries():
    """Chapters released on this calendar date in previous years."""
    from app.services.content_lookup import resolve_content_title

    db = get_db()
    today = datetime.utcnow()

    regex_pattern = f"-{today.month:02d}-{today.day:02d}$"

    chapters = await (
        db["chapters"]
        .find({"release_date": {"$regex": regex_pattern}, "is_deleted": {"$ne": True}})
        .to_list(None)
    )

    result = []
    for ch in chapters:
        years_ago = get_years_ago(ch.get("release_date"))
        if years_ago is None or years_ago == 0:
            continue

        manga_id = ch.get("manga_id")
        doc_info = await resolve_content_title("manga", manga_id) if manga_id else None

        ch_num = ch.get("chapter_number")

        result.append(
            {
                "content_id": str(ch["_id"]),
                "content_type": "chapter",
                "title": f"Chapter {ch_num}",
                "parent_id": manga_id,
                "parent_title": doc_info["title"] if doc_info else None,
                "poster_image": doc_info["poster_image"] if doc_info else None,
                "release_date": ch.get("release_date"),
                "years_ago": years_ago,
                "summary": ch.get("summary"),
            }
        )

    return result
