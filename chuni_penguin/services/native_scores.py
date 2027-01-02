"""Native sync reads share the adapters' cache writes and their completion boundaries."""

from collections.abc import Awaitable, Callable
from contextlib import contextmanager
from http.cookiejar import LoadError
from typing import Literal

from chuni_penguin.adapters.chunithm_net import ChuniNetError, ChunithmNetAdapter
from chuni_penguin.adapters.errors import AuthenticationError
from chuni_penguin.logging import logger
from chuni_penguin.types import Profile

type Progress = Callable[
    [Literal["recent", "details", "bests"], int, int], Awaitable[None]
]


class AccountChanged(AuthenticationError):
    """A pending lookup lost its account binding. The new login is unaffected."""


def session_rejected(error: BaseException | None) -> bool:
    if isinstance(error, AccountChanged):
        return False
    return isinstance(error, (AuthenticationError, LoadError)) or (
        isinstance(error, ChuniNetError)
        and error.code
        in {
            ChuniNetError.LOGIN_FAILURE,
            ChuniNetError.CONNECTION_EXPIRED,
            ChuniNetError.INVALID_SESSION,
            ChuniNetError.INVALID_ACCESS,
        }
    )


class PartialScoreSync(Exception):
    def __init__(self, source: str, recent: int, detail_count: int | None):
        self.source = source
        self.recent = recent
        self.detail_count = detail_count


@contextmanager
def _partial_on_failure(source: str, recent: int, detail_count: int | None):
    try:
        yield
    except Exception as error:
        logger.warning(
            "Native sync interrupted",
            source=source,
            recent=recent,
            detail_count=detail_count,
            error_type=type(error).__name__,
        )
        raise PartialScoreSync(source, recent, detail_count) from error


async def read_native_scores(
    client: ChunithmNetAdapter,
    progress: Progress | None = None,
) -> tuple[Profile, int, int]:
    if not isinstance(client, ChunithmNetAdapter):
        raise ValueError("CHUNITHM-NET is required.")
    profile = await client.get_minimal_profile()
    if progress:
        await progress("recent", 0, 0)
    recent = await client.get_recent_scores()
    if client.SUPPORTS_DETAILED_RECENT_SCORE:
        for done, play in enumerate(recent):
            with _partial_on_failure(client.NAME, len(recent), done):
                await client.get_detailed_recent_score(play)
            if progress and ((done + 1) % 10 == 0 or done + 1 == len(recent)):
                await progress("details", done + 1, len(recent))
    if progress:
        await progress("bests", 0, 0)
    with _partial_on_failure(client.NAME, len(recent), None):
        records = await client.get_all_personal_bests(validate_pages=True)
        if recent and not records:
            raise ValueError("Missing best scores for existing plays.")
    return profile, len(recent), len(records)
