"""Fixed-window rate limits, counted in MongoDB so they survive restarts and are
shared by every server process."""

import hashlib
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from app.repositories import rate_limit_repository


class RateLimitExceeded(Exception):
    def __init__(self, retry_after: int):
        super().__init__("rate limit exceeded")
        self.retry_after = retry_after


@dataclass(frozen=True)
class RateLimit:
    name: str
    max_requests: int
    window_seconds: int

    def _counter_id(self, subject: str, window: int) -> str:
        # Hashed: subjects can be emails, and can be any length.
        digest = hashlib.sha256(subject.strip().lower().encode()).hexdigest()
        return f"{self.name}:{digest}:{window}"

    async def hit(self, subject: str) -> str:
        """Count one request. Raises RateLimitExceeded once over the limit.

        Returns the counter id, which `refund` accepts.
        """
        now = time.time()
        window = int(now // self.window_seconds)
        window_end = (window + 1) * self.window_seconds
        counter_id = self._counter_id(subject, window)

        count = await rate_limit_repository.increment(
            counter_id,
            datetime.fromtimestamp(window_end, timezone.utc) + timedelta(minutes=1),
        )
        if count > self.max_requests:
            raise RateLimitExceeded(retry_after=max(1, int(window_end - now)))
        return counter_id


async def refund(counter_id: str) -> None:
    """Give back a counted request that turned out not to deserve counting."""
    await rate_limit_repository.decrement(counter_id)


MINUTE = 60
HOUR = 60 * MINUTE

# Per client IP. Login and the Swagger token form share one budget.
LOGIN_PER_IP = RateLimit("login-ip", 10, MINUTE)
REGISTER_ATTEMPTS_PER_IP = RateLimit("register-attempt-ip", 20, HOUR)
CHAT_PER_IP = RateLimit("chat-ip", 60, MINUTE)

# Per logged-in user, /agent and /chat together.
CHAT_PER_USER = RateLimit("chat-user", 20, MINUTE)

COMMENTS_PER_USER = RateLimit("comment-user", 10, MINUTE)

# Reset codes requested, whether or not the email has an account.
OTP_PER_EMAIL = RateLimit("otp-email", 3, 15 * MINUTE)
OTP_PER_IP = RateLimit("otp-ip", 10, 15 * MINUTE)

# Failed logins per account, whichever IPs they come from.
FAILED_LOGIN_PER_ACCOUNT = RateLimit("login-account", 10, 15 * MINUTE)
# Accounts actually created. Rejected forms (typos) only use up the attempts above.
REGISTRATIONS_PER_IP = RateLimit("register-ip", 5, HOUR)
