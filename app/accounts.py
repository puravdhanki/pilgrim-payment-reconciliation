"""People who can log in, what each may do, and a record of what they did."""
import base64
import hashlib
import hmac
import os
from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import required, setting
from app.models import Activity, User

ROLES = {  # weakest first; each role can do everything the ones before it can
    "viewer": "Can look at everything and download the list of problems",
    "finance": "Can also upload files, fetch payments and resolve problems",
    "admin": "Can also manage logins, change limits and clear data",
}
SHARED = "finance@example.com"  # example.com is reserved, so this is nobody's real address
ADMIN = "admin"


def allows(role: str, needed: str) -> bool:
    order = list(ROLES)
    return role in ROLES and order.index(role) >= order.index(needed)


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    return base64.b64encode(salt + _scrypt(password, salt)).decode()


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)


def password_ok(password: str, stored: str) -> bool:
    raw = base64.b64decode(stored)
    return hmac.compare_digest(_scrypt(password, raw[:16]), raw[16:])


@lru_cache
def _nobody() -> str:
    return hash_password(os.urandom(16).hex())


def find(session: Session, username: str, password: str) -> User | None:
    user = session.scalar(select(User).where(User.username == username.strip().lower()))
    # Check a password even for an unknown name, so the reply time does not reveal which names exist.
    correct = password_ok(password, user.password_hash if user else _nobody())
    return user if user and correct and user.active else None


def ensure_server_accounts(session: Session) -> None:
    """The shared and admin logins follow the server's environment variables."""
    for username, name, role, password in ((ADMIN, "Admin", "admin", required("APP_PASSWORD")),
                                           (SHARED, "Finance team", "finance", setting("SHARED_PASSWORD"))):
        user = session.scalar(select(User).where(User.username == username))
        if not password:
            if user:
                user.active = False
            continue
        if user is None:
            user = User(username=username)
            session.add(user)
        user.name, user.role, user.active, user.from_server = name, role, True, True
        if not user.password_hash or not password_ok(password, user.password_hash):
            user.password_hash = hash_password(password)
    session.commit()


def record(session: Session, user: User, action: str, detail: str = "") -> None:
    """Add to the activity list. The caller commits it together with the change itself."""
    session.add(Activity(username=user.username, name=user.name, action=action, detail=detail[:500]))
