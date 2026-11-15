from __future__ import annotations

import secrets
import time
from collections import defaultdict, deque
from typing import Deque, Dict, Optional

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.config import get_settings

_ph = PasswordHasher()
# Used to equalise timing when the account does not exist.
_DUMMY_HASH = _ph.hash("dummy-password-for-timing")
ALGO = "HS256"


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(pw: str, hashed: Optional[str]) -> bool:
    try:
        return _ph.verify(hashed or _DUMMY_HASH, pw) and hashed is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def validate_password_strength(pw: str) -> Optional[str]:
    if len(pw) < 10:
        return "Password must be at least 10 characters"
    if pw.lower() == pw or pw.upper() == pw or not any(c.isdigit() for c in pw):
        return "Password needs upper and lower case letters and a digit"
    return None


def make_session_token(user_id: int, tenant_id: int, session_version: int) -> str:
    s = get_settings()
    now = int(time.time())
    return jwt.encode({"sub": str(user_id), "tid": tenant_id, "sv": session_version,
                       "iat": now, "exp": now + s.session_hours * 3600, "typ": "session"},
                      s.secret_key, algorithm=ALGO)


def read_session_token(token: str) -> Optional[dict]:
    try:
        data = jwt.decode(token, get_settings().secret_key, algorithms=[ALGO],
                          options={"require": ["exp", "sub", "tid", "sv"]})
        return data if data.get("typ") == "session" else None
    except jwt.PyJWTError:
        return None


def new_csrf_token() -> str:
    return secrets.token_urlsafe(32)


class RateLimiter:
    """In-process sliding window. Swap for Redis when running >1 web instance."""

    def __init__(self) -> None:
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)

    def check(self, key: str, limit: int, window_s: int) -> bool:
        now = time.monotonic()
        q = self._hits[key]
        while q and now - q[0] > window_s:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(now)
        return True

    def reset(self) -> None:
        self._hits.clear()


limiter = RateLimiter()
