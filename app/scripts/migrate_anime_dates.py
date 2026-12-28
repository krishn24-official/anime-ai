"""Give every stored anime and manga date the one shape the app reads.

    python -m app.scripts.migrate_anime_dates              # dry run: show what would change
    python -m app.scripts.migrate_anime_dates --apply      # write a backup, then change it

Imported anime were saved with `start_date`, while the calendar, the release-status
sync and the admin form read `release_date`. This moves the date across:

  anime  start_date -> release_date   (an existing release_date is always kept)
  manga  start_date stays start_date
  both   dates stored as text ("1999-09-21") become {day, month, year, precision}

Dates it can't read are listed and left alone. It is safe to run more than once.
Deploy the code that reads `release_date` first, then run this.

--apply first saves the old dates of every changed record to backups/.
"""

import argparse
import asyncio
import os
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import urlsplit

from bson import json_util
from pymongo import AsyncMongoClient, UpdateOne

import app.db.mongo as mongo
from app.config import MONGO_DB_NAME, MONGO_URI
from app.services.release_date_utils import normalize_date
from app.services.release_status_sync import has_release_day_passed

BACKUP_DIR = "backups"
DATE_FIELDS = ("start_date", "release_date", "end_date")
SAMPLES = 10
BATCH = 1000


def plan_changes(kind: str, doc: dict) -> tuple[dict, dict, list[str]]:
    """What to change in one record: ({field: new value}, {field: reason to remove}, unreadable fields)."""
    parsed, unreadable = {}, []
    for field in DATE_FIELDS:
        try:
            parsed[field] = normalize_date(doc.get(field))
        except ValueError:
            unreadable.append(field)

    # Text (or otherwise differently shaped) dates, in place.
    to_set = {f: v for f, v in parsed.items() if v is not None and v != doc[f]}
    to_unset = {}

    if kind == "anime" and "start_date" in doc:
        to_set.pop("start_date", None)
        if "release_date" in unreadable:
            pass  # someone has to look at it: keep both
        elif parsed["release_date"] is not None:
            to_unset["start_date"] = "release_date already set"
        elif "start_date" not in unreadable:
            if parsed["start_date"] is not None:
                to_set["release_date"] = parsed["start_date"]
                to_unset["start_date"] = "moved to release_date"
            else:
                to_unset["start_date"] = "empty"

    return to_set, to_unset, unreadable


def _unchanged_since_read(doc: dict) -> dict:
    """Matches the record only while its dates are what we read, so an edit made meanwhile wins."""
    return {
        "_id": doc["_id"],
        **{f: doc[f] if f in doc else {"$exists": False} for f in DATE_FIELDS},
    }


def _show(value) -> str:
    if isinstance(value, dict):
        parts = (value.get("year"), value.get("month"), value.get("day"))
        return "-".join(f"{p:02d}" if isinstance(p, int) else str(p) for p in parts if p)
    return repr(value)


async def run(apply: bool) -> None:
    db = mongo.client[MONGO_DB_NAME]
    today = datetime.now(timezone.utc).date()
    work, backup = {}, {}

    for kind in ("anime", "manga"):
        ops, old, counts, samples, problems, status_changes = [], [], Counter(), [], [], []
        projection = {**dict.fromkeys(DATE_FIELDS, 1), "status": 1, "is_deleted": 1}
        async for doc in db[kind].find({}, projection):
            counts["checked"] += 1
            to_set, to_unset, unreadable = plan_changes(kind, doc)
            for field in unreadable:
                problems.append(f"{doc['_id']}: {field} = {doc[field]!r}")
            if not to_set and not to_unset:
                continue

            update = {}
            if to_set:
                update["$set"] = to_set
            if to_unset:
                update["$unset"] = dict.fromkeys(to_unset, "")
            ops.append(UpdateOne(_unchanged_since_read(doc), update))
            old.append({"_id": doc["_id"], **{f: doc[f] for f in DATE_FIELDS if f in doc}})

            for field, reason in to_unset.items():
                counts[f"{field} removed: {reason}"] += 1
            for field, value in to_set.items():
                if field == "release_date" and to_unset.get("start_date") == "moved to release_date":
                    samples.append(f"{doc['_id']}: start_date -> release_date {_show(value)}")
                else:
                    counts[f"{field} rewritten in the standard shape"] += 1
                    samples.append(f"{doc['_id']}: {field} {_show(doc[field])} -> {_show(value)}")

            if (
                kind == "anime"
                and "release_date" in to_set
                and doc.get("status") == "upcoming"
                and not doc.get("is_deleted")
                and has_release_day_passed(to_set["release_date"], today)
            ):
                status_changes.append(doc["_id"])

        print(f"\n{kind}: {counts.pop('checked', 0)} records checked, {len(ops)} to change")
        for reason, n in sorted(counts.items()):
            print(f"  {n:6}  {reason}")
        for line in samples[:SAMPLES]:
            print(f"    e.g. {line}")
        if status_changes:
            print(
                f"  {len(status_changes)} of them are 'upcoming' with a date already past. The next "
                "release-status sync will mark them ongoing or completed:"
            )
            for _id in status_changes[:SAMPLES]:
                print(f"    e.g. {_id}")
        if problems:
            print(f"  {len(problems)} dates can't be read and stay as they are:")
            for line in problems:
                print(f"    {line}")

        work[kind], backup[kind] = ops, old

    if not apply:
        print("\nDRY RUN: nothing was written. Re-run with --apply.")
        return
    if not any(work.values()):
        print("\nNothing to change.")
        return

    os.makedirs(BACKUP_DIR, exist_ok=True)
    path = os.path.join(BACKUP_DIR, f"anime_dates_{datetime.now():%Y%m%d_%H%M%S_%f}.json")
    with open(path, "x", encoding="utf-8") as fh:
        fh.write(json_util.dumps(backup, indent=1))
    print(f"\nbackup written: {path}")

    for kind, ops in work.items():
        updated = 0
        for i in range(0, len(ops), BATCH):
            result = await db[kind].bulk_write(ops[i : i + BATCH], ordered=False)
            updated += result.matched_count
        print(f"{kind}: {updated} updated")
        if updated < len(ops):
            print(f"  {len(ops) - updated} were edited while this ran and were skipped: run it again")


async def main(apply: bool) -> None:
    # Plain client: no startup index maintenance, so a dry run changes nothing.
    mongo.client = AsyncMongoClient(MONGO_URI)
    try:
        print(f"database: {MONGO_DB_NAME} on {urlsplit(MONGO_URI).hostname}")
        await run(apply)
    finally:
        await mongo.client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write the changes (default is a dry run)")
    asyncio.run(main(parser.parse_args().apply))
