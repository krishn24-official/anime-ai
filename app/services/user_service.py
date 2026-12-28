import asyncio
import os
from datetime import datetime, timedelta, timezone

from email_validator import validate_email, EmailNotValidError

from app.repositories.user_repository import (
    get_user_by_email,
    get_user_by_username,
    get_user_by_email_or_username,
    get_user_by_id,
    create_user,
    set_otp,
    claim_otp_attempt,
    release_otp_attempt,
    clear_otp,
    consume_otp_and_set_password,
)
from app.repositories.refresh_token_repository import (
    save_refresh_token,
    claim_refresh_token,
    revoke_refresh_token,
    revoke_all_user_tokens,
)
from app.services.auth_service import (
    hash_password,
    verify_password,
    create_access_token,
    create_refresh_token,
    hash_otp,
    verify_otp_hash,
)
from app.services.email_service import generate_otp, send_otp_email
from app.config import OTP_EXPIRE_MINUTES, OTP_MAX_ATTEMPTS

# One message for unknown email, wrong, expired and used-up codes, so the response
# never reveals whether an account exists.
OTP_ERROR = "Invalid or expired code"

TEST_DOMAINS = {"example.com", "example.org", "example.net", "test.com", "localhost"}


def validate_email_address(email: str) -> tuple[str | None, str | None]:
    """Validate email syntax and DNS deliverability (MX records).

    Returns (normalized_email, None) if valid, or (None, error_message) if invalid.
    """
    if not email or not isinstance(email, str):
        return None, "Email address is required"

    clean_email = email.strip()
    if not clean_email:
        return None, "Email address cannot be empty"

    try:
        domain = clean_email.rsplit("@", 1)[-1].lower() if "@" in clean_email else ""
        check_dns = (
            domain not in TEST_DOMAINS and os.getenv("TESTING_SKIP_DNS") != "true"
        )
        valid_info = validate_email(clean_email, check_deliverability=check_dns)
        return valid_info.normalized, None
    except EmailNotValidError as e:
        return None, str(e)
    except Exception:
        return None, "Invalid email address"


def _serialize_user(user: dict) -> dict:
    return {
        "id": str(user["_id"]),
        "email": user["email"],
        "username": user.get("username"),
        "display_name": user.get("display_name"),
        "is_admin": user.get("is_admin", False),
    }


def _auth_response(user: dict, access_token: str, refresh_token: str) -> dict:
    return {
        "user": _serialize_user(user),
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        "expires_in": 900,  # 15 minutes in seconds
    }


async def _issue_tokens(user: dict) -> tuple[str, str]:
    """Issue access + refresh token pair for a user."""
    access_token = create_access_token(str(user["_id"]), user["email"])
    refresh_token, expires_at = create_refresh_token()
    await save_refresh_token(user["_id"], refresh_token, expires_at)
    return access_token, refresh_token


async def register_user(email: str, password: str, username: str):
    # Does blocking DNS lookups. Like the password hashing below (~0.2 s of CPU), it runs
    # in a thread so other requests keep being served.
    normalized_email, email_error = await asyncio.to_thread(validate_email_address, email)
    if email_error:
        return None, email_error

    email = normalized_email

    if await get_user_by_email(email):
        return None, "Email already registered"

    if await get_user_by_username(username):
        return None, "Username already taken"

    if len(password) < 6:
        return None, "Password must be at least 6 characters"

    if len(username) < 3:
        return None, "Username must be at least 3 characters"

    if not username.replace("_", "").replace(".", "").isalnum():
        return None, "Username can only contain letters, numbers, underscores and dots"

    user = await create_user(
        email=email,
        hashed_password=await asyncio.to_thread(hash_password, password),
        username=username,
    )

    access_token, refresh_token = await _issue_tokens(user)

    return _auth_response(user, access_token, refresh_token), None


async def login_user(identifier: str, password: str):
    user = await get_user_by_email_or_username(identifier)

    if not user or not await asyncio.to_thread(
        verify_password, password, user["password_hash"]
    ):
        return None, "Invalid email/username or password"

    access_token, refresh_token = await _issue_tokens(user)

    return _auth_response(user, access_token, refresh_token), None


async def refresh_access_token(refresh_token_str: str):
    """Exchange a refresh token for a new access + refresh token. Each works only once."""

    token_doc = await claim_refresh_token(refresh_token_str)

    if not token_doc:
        return None, "Invalid or revoked refresh token"

    # Check expiry
    expires_at = token_doc["expires_at"]
    if isinstance(expires_at, datetime) and expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)

    if datetime.now(timezone.utc) > expires_at:
        return None, "Refresh token expired. Please log in again"

    # Fetch user
    user = await get_user_by_id(str(token_doc["user_id"]))
    if not user:
        return None, "User not found"

    access_token, new_refresh_token = await _issue_tokens(user)

    return _auth_response(user, access_token, new_refresh_token), None


async def logout_user(refresh_token_str: str):
    """Revoke the specific refresh token (single device logout)."""
    await revoke_refresh_token(refresh_token_str)


async def logout_all_devices(user_id):
    """Revoke all refresh tokens for the user."""
    await revoke_all_user_tokens(user_id)


async def get_user_profile(user: dict) -> dict:
    return _serialize_user(user)


async def request_password_reset(email: str) -> None:
    """Email a reset code if the account exists. Run it after responding: it takes
    longer for real accounts, which would otherwise reveal them."""
    user = await get_user_by_email(email)

    if not user:
        return

    otp = generate_otp()
    otp_hash = hash_otp(otp)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=OTP_EXPIRE_MINUTES)

    await set_otp(email, otp_hash, expires_at)
    await send_otp_email(
        to_email=email,
        otp=otp,
        display_name=user.get("display_name", ""),
    )


async def _check_otp(email: str, otp: str) -> dict | None:
    """The user if the code is right, else None. Wrong codes use up an attempt."""
    user = await claim_otp_attempt(email, OTP_MAX_ATTEMPTS)
    if not user:
        return None

    if not verify_otp_hash(otp, user["otp_hash"]):
        if user["otp_attempts"] >= OTP_MAX_ATTEMPTS:
            await clear_otp(user["_id"], user["otp_hash"])
        return None

    await release_otp_attempt(user["_id"], user["otp_hash"])
    return user


async def verify_otp(email: str, otp: str):
    if not await _check_otp(email, otp):
        return False, OTP_ERROR

    return True, None


async def reset_password(email: str, otp: str, new_password: str):
    if len(new_password) < 6:
        return False, "Password must be at least 6 characters"

    user = await _check_otp(email, otp)
    if not user:
        return False, OTP_ERROR

    if not await consume_otp_and_set_password(
        user["_id"],
        user["otp_hash"],
        await asyncio.to_thread(hash_password, new_password),
    ):
        return False, OTP_ERROR  # another request used the code first

    # Revoke all existing refresh tokens after password reset
    await revoke_all_user_tokens(user["_id"])

    return True, None
