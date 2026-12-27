import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from app import config
from app.db.mongo import get_db
from app.services import rate_limit_service
from app.services.rate_limit_service import RateLimit, RateLimitExceeded

BAD_LOGIN = {"identifier": "nobody", "password": "wrong-password"}


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    """Keep every request of a test inside one window."""
    monkeypatch.setattr(rate_limit_service.time, "time", lambda: 1_800_000_000.0)


@pytest.fixture
def on_render(monkeypatch):
    monkeypatch.setattr(config, "ON_RENDER", True)


async def _login(client, headers=None, identifier="nobody"):
    return await client.post(
        "/auth/login", json={**BAD_LOGIN, "identifier": identifier}, headers=headers
    )


async def test_parallel_requests_cannot_exceed_the_limit():
    limit = RateLimit("test", 5, 60)
    results = await asyncio.gather(
        *(limit.hit("someone") for _ in range(25)), return_exceptions=True
    )
    assert sum(isinstance(r, str) for r in results) == 5
    assert sum(isinstance(r, RateLimitExceeded) for r in results) == 20


async def test_limit_resets_in_the_next_window(monkeypatch):
    limit = RateLimit("test", 1, 60)
    await limit.hit("someone")
    with pytest.raises(RateLimitExceeded):
        await limit.hit("someone")
    monkeypatch.setattr(rate_limit_service.time, "time", lambda: 1_800_000_060.0)
    await limit.hit("someone")


async def test_counters_expire_and_do_not_store_the_email():
    await RateLimit("test", 5, 60).hit("person@example.com")
    counter = await get_db()["rate_limits"].find_one({})
    assert "person" not in counter["_id"]
    indexes = await get_db()["rate_limits"].index_information()
    assert indexes["expires_at_1"]["expireAfterSeconds"] == 0


async def test_login_and_token_share_one_ip_budget(client):
    for n in range(5):
        assert (await _login(client, identifier=f"user{n}")).status_code == 401
        form = {"username": f"form{n}", "password": "wrong"}
        assert (await client.post("/auth/token", data=form)).status_code == 401

    blocked = await _login(client, identifier="another")
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) > 0
    assert "Too many requests" in blocked.json()["detail"]


async def test_failed_logins_are_limited_per_account_across_ips(client, on_render):
    for n in range(10):
        headers = {"CF-Connecting-IP": f"203.0.113.{n}"}
        assert (await _login(client, headers, "Victim")).status_code == 401
    headers = {"CF-Connecting-IP": "203.0.113.99"}
    assert (await _login(client, headers, " victim ")).status_code == 429
    assert (await _login(client, headers, "someone-else")).status_code == 401


async def test_successful_logins_do_not_use_up_the_account_limit(client, on_render):
    account = {"email": "ok@example.com", "username": "okuser", "password": "password1"}
    await client.post("/auth/register", json=account)
    for n in range(12):
        response = await client.post(
            "/auth/login",
            json={"identifier": "okuser", "password": "password1"},
            headers={"CF-Connecting-IP": f"203.0.113.{n}"},
        )
        assert response.status_code == 200


async def test_register_allows_five_accounts_and_forgives_typos(client):
    async def register(n, password="password1"):
        return await client.post(
            "/auth/register",
            json={
                "email": f"u{n}@example.com",
                "username": f"user{n}",
                "password": password,
            },
        )

    for n in range(6):
        assert (await register(n, password="123")).status_code == 400
    for n in range(5):
        assert (await register(n)).status_code == 200
    assert (await register(5)).status_code == 429


@pytest.mark.parametrize(
    "path, target",
    [
        ("/agent", "app.api.routes.agent.run_agent"),
        ("/chat", "app.api.routes.chat.process_chat_message"),
    ],
)
async def test_ai_routes_are_limited_by_ip(client, monkeypatch, path, target):
    from app.main import app
    from app.api.deps import get_current_user

    # A different user each time, so only the IP limit can apply.
    users = iter(range(1000))
    monkeypatch.setitem(
        app.dependency_overrides, get_current_user, lambda: {"_id": next(users)}
    )
    with patch(target, new=AsyncMock(return_value={"answer": "hi"})) as handler:
        for _ in range(60):
            assert (await client.post(path, json={"message": "hi"})).status_code == 200
        assert (await client.post(path, json={"message": "hi"})).status_code == 429
        assert handler.await_count == 60


async def test_forged_forwarded_headers_do_not_reset_the_limit(client, on_render):
    """X-Forwarded-For is client-controlled, so changing it must not help."""
    for n in range(10):
        headers = {
            "CF-Connecting-IP": "198.51.100.7",
            "X-Forwarded-For": f"10.0.0.{n}",
            "True-Client-IP": f"10.0.1.{n}",
        }
        assert (await _login(client, headers, f"user{n}")).status_code == 401
    headers["X-Forwarded-For"] = "10.9.9.9"
    assert (await _login(client, headers, "last")).status_code == 429

    # A different real client is unaffected.
    other = {"CF-Connecting-IP": "198.51.100.8"}
    assert (await _login(client, other, "other")).status_code == 401


async def test_cloudflare_header_is_ignored_outside_render(client):
    for n in range(10):
        headers = {"CF-Connecting-IP": f"198.51.100.{n}"}
        assert (await _login(client, headers, f"user{n}")).status_code == 401
    headers = {"CF-Connecting-IP": "198.51.100.200"}
    assert (await _login(client, headers, "last")).status_code == 429
