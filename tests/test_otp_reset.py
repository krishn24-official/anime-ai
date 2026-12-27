import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest

from app import config
from app.db.mongo import get_db
from app.services import auth_service, email_service, rate_limit_service, user_service

EMAIL = "reset@example.com"
CODE = "123456"
WRONG = "654321"
ERROR = {"detail": "Invalid or expired code"}


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(rate_limit_service.time, "time", lambda: 1_800_000_000.0)


@pytest.fixture
async def user_with_code(client):
    await client.post(
        "/auth/register",
        json={"email": EMAIL, "username": "resetuser", "password": "password123"},
    )
    await _request_code(client)


async def _request_code(client, email=EMAIL, code=CODE):
    with (
        patch.object(user_service, "generate_otp", return_value=code),
        patch.object(user_service, "send_otp_email", new=AsyncMock()) as send,
    ):
        response = await client.post("/auth/forgot-password", json={"email": email})
    return response, send


async def _verify(client, code, email=EMAIL):
    return await client.post("/auth/verify-otp", json={"email": email, "otp": code})


async def _reset(client, code, email=EMAIL, password="newpassword1"):
    return await client.post(
        "/auth/reset-password",
        json={
            "email": email,
            "otp": code,
            "new_password": password,
            "confirm_password": password,
        },
    )


def test_codes_come_from_the_secrets_module():
    with patch.object(email_service.secrets, "choice", return_value="7") as choice:
        assert email_service.generate_otp() == "777777"
    assert choice.call_count == 6


def test_codes_are_compared_in_constant_time():
    stored = auth_service.hash_otp(CODE)
    with patch.object(
        auth_service.hmac, "compare_digest", return_value=True
    ) as compare:
        assert auth_service.verify_otp_hash(WRONG, stored)
    compare.assert_called_once_with(auth_service.hash_otp(WRONG), stored)


async def test_five_wrong_codes_across_both_endpoints_kill_the_code(
    client, user_with_code
):
    for attempt in (_verify, _reset, _verify, _reset, _verify):
        assert (await attempt(client, WRONG)).status_code == 400
    assert (await _verify(client, CODE)).status_code == 400
    assert (await _reset(client, CODE)).status_code == 400
    assert "otp_hash" not in await get_db()["users"].find_one({"email": EMAIL})


async def test_code_still_works_after_four_wrong_ones(client, user_with_code):
    for _ in range(4):
        await _verify(client, WRONG)
    # Correct checks don't use up attempts.
    for _ in range(3):
        assert (await _verify(client, CODE)).status_code == 200
    assert (await _reset(client, CODE)).status_code == 200


async def test_parallel_guesses_get_only_five_comparisons(client, user_with_code):
    with patch.object(
        user_service, "verify_otp_hash", wraps=user_service.verify_otp_hash
    ) as compare:
        await asyncio.gather(
            *((_verify if n % 2 else _reset)(client, f"{n:06}") for n in range(30))
        )
    assert compare.call_count == 5
    assert (await _verify(client, CODE)).status_code == 400


async def test_a_code_resets_the_password_only_once(client, user_with_code):
    results = await asyncio.gather(
        *(_reset(client, CODE, password=f"newpassword{n}") for n in range(4))
    )
    assert sorted(r.status_code for r in results) == [200, 400, 400, 400]


async def test_new_code_gets_a_fresh_set_of_attempts(client, user_with_code):
    for _ in range(5):
        await _verify(client, WRONG)
    await _request_code(client, code="222222")
    assert (await _verify(client, "222222")).status_code == 200


async def test_same_error_for_unknown_email_wrong_and_expired_code(
    client, user_with_code
):
    for attempt in (_verify, _reset):
        unknown = await attempt(client, CODE, email="nobody@example.com")
        wrong = await attempt(client, WRONG)
        assert (unknown.status_code, unknown.json()) == (400, ERROR)
        assert (wrong.status_code, wrong.json()) == (400, ERROR)

    past = datetime.now(timezone.utc) - timedelta(seconds=1)
    await get_db()["users"].update_one(
        {"email": EMAIL}, {"$set": {"otp_expires_at": past}}
    )
    expired = await _verify(client, CODE)
    assert (expired.status_code, expired.json()) == (400, ERROR)


async def test_requests_look_the_same_for_unknown_emails(client, user_with_code):
    known, sent = await _request_code(client)
    unknown, not_sent = await _request_code(client, email="nobody@example.com")
    assert (known.status_code, known.json()) == (unknown.status_code, unknown.json())
    sent.assert_called_once()
    not_sent.assert_not_called()


@pytest.mark.parametrize("email", [EMAIL, "nobody@example.com"])
async def test_three_requests_per_email(client, email):
    await client.post(
        "/auth/register",
        json={"email": EMAIL, "username": "resetuser", "password": "password123"},
    )
    for _ in range(3):
        assert (await _request_code(client, email))[0].status_code == 200
    blocked, send = await _request_code(client, email.upper())
    assert blocked.status_code == 429
    send.assert_not_called()


async def test_ten_requests_per_ip(client):
    for n in range(10):
        response, _ = await _request_code(client, f"nobody{n}@example.com")
        assert response.status_code == 200
    assert (await _request_code(client, "last@example.com"))[0].status_code == 429


@pytest.mark.parametrize("production", [True, False])
@pytest.mark.parametrize("configured", [True, False])
async def test_code_is_never_logged_in_production(
    monkeypatch, capfd, caplog, production, configured
):
    monkeypatch.setattr(config, "IS_PRODUCTION", production)
    monkeypatch.setattr(email_service, "GMAIL_SENDER", "s@x.com" if configured else "")
    monkeypatch.setattr(email_service, "GMAIL_APP_PASSWORD", "pw" if configured else "")
    # Whatever the mail server says must not leak the code either.
    failure = OSError(f"rejected message containing {CODE}")
    with (
        caplog.at_level("DEBUG"),
        patch.object(email_service.smtplib, "SMTP_SSL", side_effect=failure),
    ):
        assert await email_service.send_otp_email(EMAIL, CODE) is False
    out, err = capfd.readouterr()
    if production:
        assert CODE not in out + err + caplog.text
    elif not configured:
        assert CODE in out  # local development without Gmail still works
