import base64
from unittest.mock import AsyncMock, patch

import pytest

from app.api.chat_input import MAX_IMAGE_BYTES
from app.services import rate_limit_service

JPEG = b"\xff\xd8\xff\xe0"
PNG = b"\x89PNG\r\n\x1a\n"
WEBP = b"RIFF\x00\x00\x00\x00WEBP"


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(rate_limit_service.time, "time", lambda: 1_800_000_000.0)


@pytest.fixture(autouse=True)
def models():
    """Stand-ins for the AI, which must only ever see accepted requests."""
    answer = {"answer": "hi"}
    with (
        patch("app.api.routes.agent.run_agent", new=AsyncMock(return_value=answer)) as agent,
        patch(
            "app.api.routes.chat.process_chat_message", new=AsyncMock(return_value=answer)
        ) as chat,
    ):
        yield {"/agent": agent, "/chat": chat}


@pytest.fixture
async def auth(client):
    response = await client.post(
        "/auth/register",
        json={"email": "c@example.com", "username": "chatter", "password": "password1"},
    )
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _image(data, media_type="image/jpeg"):
    return {
        "message": "who is this?",
        "image_base64": base64.b64encode(data).decode(),
        "image_media_type": media_type,
    }


@pytest.mark.parametrize("path", ["/agent", "/chat"])
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer forged"}])
async def test_login_is_required(client, models, path, headers):
    response = await client.post(path, json={"message": "hi"}, headers=headers)
    assert response.status_code == 401
    models[path].assert_not_called()


@pytest.mark.parametrize("path", ["/agent", "/chat"])
async def test_message_length(client, auth, models, path):
    ok = await client.post(path, json={"message": "あ" * 1000}, headers=auth)
    assert ok.status_code == 200
    long = await client.post(path, json={"message": "a" * 1001}, headers=auth)
    assert long.status_code == 400
    assert long.json()["detail"] == "Message is too long (maximum 1000 characters)"
    assert models[path].await_count == 1


@pytest.mark.parametrize(
    "data, media_type",
    [(JPEG, "image/jpeg"), (PNG, "image/png"), (WEBP, "image/webp")],
)
async def test_supported_images(client, auth, models, data, media_type):
    response = await client.post("/chat", json=_image(data, media_type), headers=auth)
    assert response.status_code == 200
    assert models["/chat"].await_args.args[2] == media_type


async def test_real_type_is_used_when_mislabelled_or_missing(client, auth, models):
    for declared in ("image/jpg", "image/jpeg", None):
        response = await client.post("/chat", json=_image(PNG, declared), headers=auth)
        assert response.status_code == 200
        assert models["/chat"].await_args.args[2] == "image/png"


@pytest.mark.parametrize(
    "data, media_type",
    [
        (b"GIF89a", "image/gif"),
        (JPEG, "image/svg+xml"),
        (b"<svg onload=alert(1)>", "image/png"),  # lying about the content
    ],
)
async def test_other_types_are_rejected(client, auth, models, data, media_type):
    response = await client.post("/chat", json=_image(data, media_type), headers=auth)
    assert response.status_code == 415
    models["/chat"].assert_not_called()


async def test_image_size_is_measured_decoded(client, auth, models):
    largest = JPEG.ljust(MAX_IMAGE_BYTES, b"\0")
    assert (
        await client.post("/chat", json=_image(largest), headers=auth)
    ).status_code == 200
    for extra in (1, 2, 1000):
        response = await client.post(
            "/chat", json=_image(largest + b"\0" * extra), headers=auth
        )
        assert response.status_code == 413
    assert models["/chat"].await_count == 1


async def test_invalid_base64(client, auth):
    body = {**_image(JPEG), "image_base64": "not base64!"}
    response = await client.post("/chat", json=body, headers=auth)
    assert response.status_code == 400


async def test_agent_and_chat_share_a_per_user_budget(client, auth):
    for n in range(20):
        path = "/agent" if n % 2 else "/chat"
        response = await client.post(path, json={"message": "hi"}, headers=auth)
        assert response.status_code == 200
    for path in ("/agent", "/chat"):
        response = await client.post(path, json={"message": "hi"}, headers=auth)
        assert response.status_code == 429
