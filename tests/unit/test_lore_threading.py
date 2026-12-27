"""Embedding is CPU-bound and must never run on the event loop."""

import asyncio
import io
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import UploadFile

from app.api.routes import admin_lore
from app.services import lore_service
from app.services.lore_service import LoreEmbedder


async def _ticks_while(work):
    """Run `work` and count how often the event loop got to do something else."""
    ticks = 0

    async def tick():
        nonlocal ticks
        while True:
            await asyncio.sleep(0.01)
            ticks += 1

    ticker = asyncio.create_task(tick())
    try:
        await work
    finally:
        ticker.cancel()
    return ticks


def _slow(result, threads):
    def run(*args, **kwargs):
        threads.append(threading.current_thread())
        time.sleep(0.3)
        return result

    return run


async def test_query_embedding_does_not_block_the_loop():
    threads = []
    with (
        patch.object(lore_service, "lore_embedder") as embedder,
        patch.object(lore_service, "resolve_series_id", new=AsyncMock(return_value="s")),
        patch.object(
            lore_service.lore_repository, "vector_search", new=AsyncMock(return_value=[])
        ) as search,
    ):
        embedder.embed_query.side_effect = _slow([0.5], threads)
        ticks = await _ticks_while(lore_service.query_lore("question", "s"))

    assert threads[0] is not threading.main_thread()
    assert ticks >= 3
    assert search.await_args.kwargs["query_embedding"] == [0.5]


async def test_pdf_upload_embedding_does_not_block_the_loop():
    threads = []
    sections = [{"section_title": "Chapter 1", "text": "Some lore."}]
    with (
        patch.object(lore_service, "lore_embedder") as embedder,
        patch.object(lore_service, "extract_text_from_pdf", return_value=sections),
        patch.object(admin_lore, "lore_repository", new=AsyncMock()) as repository,
    ):
        embedder.embed_chunks.side_effect = _slow([[0.5]], threads)
        upload = UploadFile(io.BytesIO(b"%PDF"), filename="lore.pdf")
        ticks = await _ticks_while(
            admin_lore.upload_lore_pdf(upload, "anime_x", None, {"is_admin": True})
        )

    assert threads[0] is not threading.main_thread()
    assert ticks >= 3
    assert len(repository.insert_chunks.await_args.args[0]) == 1


async def test_parallel_first_calls_load_the_model_once(monkeypatch):
    loads = []

    def load(name, **kwargs):
        loads.append(name)
        time.sleep(0.05)
        return SimpleNamespace()

    monkeypatch.setitem(
        sys.modules, "sentence_transformers", SimpleNamespace(SentenceTransformer=load)
    )
    embedder = LoreEmbedder("some-model")
    models = await asyncio.gather(
        *(asyncio.to_thread(lambda: embedder.model) for _ in range(5))
    )
    assert loads == ["some-model"]
    assert all(model is models[0] for model in models)
