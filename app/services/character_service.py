from app.repositories.character_repository import (
    get_all_characters,
    get_character_by_id,
    get_characters_basic,
    get_birthdays_by_date_range,
)

from app.repositories.relationship_repository import get_relationships_by_types

from app.repositories.organization_repository import find_organizations_by_names

from app.repositories.anime_repository import find_anime_by_ids
from app.services.search_listing import ranked_documents


async def fetch_all_characters(skip: int = 0, limit: int = 50):
    return await get_all_characters(skip=skip, limit=limit)


async def fetch_birthdays_by_date_range(start_date: str, end_date: str):
    return await get_birthdays_by_date_range(start_date, end_date)


async def fetch_character(character_id: str):
    character = await get_character_by_id(character_id)
    if not character:
        return None

    anime_ids = character.get("anime_ids", [])
    anime_details = []
    if anime_ids:
        animes = await find_anime_by_ids(anime_ids)
        for a in animes:
            title = a.get("title", {})
            title_str = title.get("english") or title.get("romaji", "")
            anime_details.append(
                {
                    "id": a["_id"],
                    "title": title_str,
                    "poster": a.get("images", {}).get("poster", ""),
                    "year": a.get("year", ""),
                }
            )
    character["anime_details"] = anime_details
    return character


async def search_character(query: str):

    items, _ = await ranked_documents("characters", query, limit=20)
    return items


def _related(relationship: dict, character: dict | None) -> dict:
    return {
        "relationship": relationship["relationship"],
        "type": relationship["type"],
        "target": character,
    }


async def enrich_relationships_by_source(relationships):
    characters = await get_characters_basic([r["source_id"] for r in relationships])
    return [_related(r, characters.get(r["source_id"])) for r in relationships]


def deduplicate_by_target(relationships):
    seen = set()
    unique = []
    for r in relationships:
        target_id = r.get("target_id")
        if target_id not in seen:
            seen.add(target_id)
            unique.append(r)
    return unique


# Name in the API response -> relationship type in the database.
RELATIONSHIP_GROUPS = {
    "family": "family",
    "friends": "friendship",
    "team": "team",
    "mentors": "mentor",
    "combat": "combat",
}


async def _relationship_groups(character_id: str) -> dict[str, list[dict]]:
    """The character's relationships per group, each related character once per group."""
    relationships = await get_relationships_by_types(
        character_id, list(RELATIONSHIP_GROUPS.values())
    )
    return {
        group: deduplicate_by_target([r for r in relationships if r["type"] == type_])
        for group, type_ in RELATIONSHIP_GROUPS.items()
    }


async def fetch_character_details(character_id: str):

    character = await get_character_by_id(character_id)

    if not character:
        return None

    groups = await _relationship_groups(character_id)

    characters = await get_characters_basic(
        [r["target_id"] for relationships in groups.values() for r in relationships]
    )
    enriched = {
        group: [_related(r, characters.get(r["target_id"])) for r in relationships]
        for group, relationships in groups.items()
    }

    affiliations = character.get("affiliations", [])
    organizations = []
    if affiliations:
        org_docs = await find_organizations_by_names(affiliations)
        organizations = [
            {
                "id": str(org["_id"]),
                "name": org.get("name"),
                "type": org.get("type"),
                "images": org.get("images", {"logo": "", "banner": ""}),
                "status": org.get("status"),
            }
            for org in org_docs
        ]

    return {
        "character": character,
        **enriched,
        "organizations": organizations,
    }


async def fetch_character_summary(character_id: str):

    character = await get_character_by_id(character_id)

    if not character:
        return None

    groups = await _relationship_groups(character_id)

    return {
        "_id": character["_id"],
        "name": character["name"],
        "native_name": character.get("native_name"),
        "image": (character.get("images", {}).get("profile")),
        "role": character.get("role"),
        "gender": character.get("gender"),
        "anime_count": len(character.get("anime_ids", [])),
        "family_count": len(groups["family"]),
        "friend_count": len(groups["friends"]),
        "team_count": len(groups["team"]),
        "mentor_count": len(groups["mentors"]),
        "combat_count": len(groups["combat"]),
    }
