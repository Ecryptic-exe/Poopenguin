"""Owner-scoped NET account display data. No credentials or profile payloads."""

from collections import OrderedDict
from dataclasses import dataclass, field
from hashlib import sha256
from math import isfinite
from time import monotonic
from uuid import uuid4

from chuni_penguin.types import RatingType

_TTL = 3 * 60 * 60
_LIMIT = 512
_HEADER = "#LWP-Cookies-2.0"


@dataclass(slots=True, repr=False)
class NetSession:
    identity: bytes | None = None
    username: str | None = None
    rating: float | None = None
    expires: float = 0
    rejected: bool = False
    just_linked: bool = False
    marker: object = field(default_factory=object)
    # Only an explicit verified login starts a new daily baseline.
    daily_login: str | None = None

    def forget_profile(self) -> None:
        self.username = self.rating = None


def net_identity(cookie: str | None) -> bytes | None:
    if not isinstance(cookie, str) or not cookie.startswith(_HEADER):
        return None
    if not cookie[len(_HEADER) :].strip():
        return None
    return sha256(cookie.encode()).digest()


def clear_net_session(database, user_id: int) -> None:
    getattr(database, "_net_sessions", {}).pop(user_id, None)


def _store(database, user_id: int, entry: NetSession) -> NetSession:
    if not hasattr(database, "_net_sessions"):
        database._net_sessions = OrderedDict()
    sessions = database._net_sessions
    sessions[user_id] = entry
    sessions.move_to_end(user_id)
    if len(sessions) > _LIMIT:
        sessions.popitem(last=False)
    return entry


def current_net_session(database, user_id: int) -> NetSession | None:
    entry = getattr(database, "_net_sessions", {}).get(user_id)
    if entry and monotonic() >= entry.expires:
        entry.forget_profile()
    return entry


def active_net_identity(database, user_id: int, cookie: str | None) -> bytes | None:
    identity = net_identity(cookie)
    entry = current_net_session(database, user_id)
    if entry and entry.rejected and entry.identity == identity:
        return None
    return identity


def reject_net_session(database, user_id: int, cookie: str | None) -> None:
    """Mark the NET session that the owner actually used, never an unrelated account."""
    identity = net_identity(cookie)
    if identity is not None:
        _store(database, user_id, NetSession(identity, rejected=True))


def begin_net_sync(database, user_id: int) -> NetSession:
    # Hold this object's identity across awaits. A replacement login with even
    # the same cookie must not receive a late result from the previous session.
    return current_net_session(database, user_id) or _store(
        database, user_id, NetSession()
    )


def verified_net_profile(
    identity: bytes, profile, *, just_linked: bool = False
) -> NetSession:
    username = getattr(profile, "username", None)
    username = (username.strip() or None) if isinstance(username, str) else None
    systems = getattr(profile, "rating_systems", None)
    rating = None
    if isinstance(systems, (tuple, list)):
        for item in systems:
            if getattr(item, "type", None) == RatingType.in_game:
                value = getattr(item, "value", None)
                if (
                    isinstance(value, (float, int))
                    and not isinstance(value, bool)
                    and value >= 0
                    and isfinite(value)
                ):
                    rating = value
                break
    return NetSession(
        identity, username, rating, monotonic() + _TTL, just_linked=just_linked
    )


def record_net_login(database, user_id: int, cookie: str, profile) -> NetSession | None:
    identity = net_identity(cookie)
    if identity is None:
        clear_net_session(database, user_id)
        return None
    entry = verified_net_profile(identity, profile, just_linked=True)
    entry.daily_login = uuid4().hex
    return _store(database, user_id, entry)


def finish_net_sync(
    database,
    user_id: int,
    ticket: NetSession,
    identity: bytes | None,
    *,
    rejected: bool,
    completed: bool,
    profile,
) -> None:
    if current_net_session(database, user_id) is not ticket:
        return
    if identity is None:
        clear_net_session(database, user_id)
    elif rejected:
        _store(database, user_id, NetSession(identity, rejected=True))
    elif completed:
        entry = verified_net_profile(identity, profile)
        entry.daily_login = ticket.daily_login
        _store(database, user_id, entry)
    else:
        ticket.just_linked = False
