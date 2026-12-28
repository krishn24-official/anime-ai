import re
from datetime import date

_TEXT_DATE = re.compile(r"(\d{4})(?:-(\d{1,2})(?:-(\d{1,2})(?:T.*)?)?)?")


def parse_release_date(
    day: int | None, month: int | None, year: int | None, precision: str
) -> dict:
    if precision not in ("day", "month", "year"):
        raise ValueError("precision must be 'day', 'month', or 'year'")

    if precision == "day":
        if day is None or month is None or year is None:
            raise ValueError("day precision requires day, month, and year")
    elif precision == "month":
        if month is None or year is None:
            raise ValueError("month precision requires month and year")
        if day is not None:
            raise ValueError("month precision should not have a day")
    elif precision == "year":
        if year is None:
            raise ValueError("year precision requires year")
        if month is not None or day is not None:
            raise ValueError("year precision should not have month or day")

    return {"day": day, "month": month, "year": year, "precision": precision}


def normalize_date(value) -> dict | None:
    """The stored {day, month, year, precision} shape, from a dict (AniList's or ours)
    or "YYYY[-MM[-DD]]" text. None when there is no date; ValueError when it can't be read."""
    if not value:
        return None
    if isinstance(value, str):
        match = _TEXT_DATE.fullmatch(value.strip())
        if not match:
            raise ValueError(f"unreadable date: {value!r}")
        year, month, day = (int(p) if p else None for p in match.groups())
    elif isinstance(value, dict):
        year, month, day = (value.get(k) or None for k in ("year", "month", "day"))
        if year is None and month is None and day is None:
            return None
        if not all(p is None or isinstance(p, int) for p in (year, month, day)):
            raise ValueError(f"unreadable date: {value!r}")
    else:
        raise ValueError(f"unreadable date: {value!r}")

    if year is None:
        raise ValueError(f"date without a year: {value!r}")
    if month is None:
        day = None
    date(year, month or 1, day or 1)  # ValueError for days that don't exist
    precision = "day" if day else "month" if month else "year"
    return parse_release_date(day, month, year, precision)


def date_from_anilist(value) -> dict | None:
    """Like normalize_date, but a bad date must not stop the title from being imported."""
    try:
        return normalize_date(value)
    except ValueError:
        return None
