"""LEGACY helper for modules not yet migrated to clean architecture.

New code should depend on the ContentCatalog port (app.domain.shared.ports) and get
it from app.container.content_catalog(). Delete this file once its callers migrate.
"""

from app.container import content_catalog
from app.domain.shared.content import ContentRef
from app.infrastructure.mongo.collections import (
    CONTENT_COLLECTIONS as CONTENT_COLLECTION_MAP,  # noqa: F401  (legacy re-export)
)


async def resolve_content_title(content_type: str, content_id: str) -> dict | None:
    """Returns {'title', 'poster_image'} for a catalog item, or None if not found."""
    key = (content_type, content_id)
    return (await resolve_content_titles([key])).get(key)


async def resolve_content_titles(
    items: list[tuple[str, str]],
) -> dict[tuple[str, str], dict]:
    """The same for many (content_type, content_id) pairs, with one query per type."""
    refs = {ContentRef(content_type, content_id) for content_type, content_id in items}
    summaries = await content_catalog().get_summaries(list(refs))
    return {
        (ref.content_type, ref.content_id): {
            "title": summary.title or ref.content_id,
            "poster_image": summary.poster_image,
        }
        for ref, summary in summaries.items()
    }
