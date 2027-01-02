import asyncio
from collections.abc import Callable, Coroutine, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import joinedload
from sqlalchemy.orm.attributes import set_committed_value

from chuni_penguin.adapters.chunithm_net import ChunithmNetAdapter
from chuni_penguin.database import Chart, SdvxinChartView, Song
from chuni_penguin.types import Difficulty, Leaderboard, PersonalBest

from .card_cache import CardDataCache
from .chart_identity import resolve_chart
from .chart_view import ChartLayers, fetch_chart_layers, fetch_chart_view

if TYPE_CHECKING:
    from chuni_penguin.context import PenguinContext

NetworkChoice = Literal[
    "default",
    "chunithm_net",
    "kamaitachi",
    "chunirec:jp2",
    "chunirec:jp",
    "chunilib:export",
    "mixed",
]


class MissingScoreSnapshot(Exception):
    """There is no local sync or import for this account and source."""


@dataclass(frozen=True)
class SongScores:
    network: str
    records: Sequence[PersonalBest]
    # Normalized DB rows cannot distinguish an absent imported clear flag from FAILED.
    reported_clear: frozenset[str] | None = None
    saved_at: datetime | None = None
    has_unmapped: bool = False
    # Short difficulty -> (Chunilib, Chunirec), only for scores on both sites.
    score_pairs: dict[str, tuple[int, int]] = field(default_factory=dict)


@dataclass(frozen=True)
class SongLeaderboard:
    network: str
    leaderboard: Leaderboard


def _bind_chart_views(charts: Sequence[Chart]) -> None:
    """Project trusted views onto this card's detached rows without ORM writes."""
    for chart in charts:
        source = resolve_chart(chart).sdvx
        view = None
        if source.confirmed:
            if chart.sdvxin_chart_view is not None:
                continue
            view = SdvxinChartView(
                song_id=chart.song_id,
                difficulty=chart.difficulty,
                id=source.id,
                end_index=source.end_index,
            )
        elif chart.sdvxin_chart_view is None:
            continue
        else:
            # A rejected mapping must not turn into a recoverable gap on the next lookup.
            vars(chart)["_rejected_sdvxin"] = source
        set_committed_value(chart, "sdvxin_chart_view", view)


class SongDetailsData(CardDataCache):
    """Lazy, per-message cache. No account credentials or failures are cached here."""

    def __init__(self, ctx: "PenguinContext", *, timeout: float = 20):
        super().__init__(timeout=timeout)
        self.ctx = ctx

    async def charts(self, song: Song) -> Sequence[Chart]:
        async def load():
            async with self.ctx.bot.begin_db_read() as session:
                stmt = (
                    select(Chart)
                    .where(Chart.song_id == song.id)
                    .options(
                        joinedload(Chart.song), joinedload(Chart.sdvxin_chart_view)
                    )
                )
                charts = (await session.execute(stmt)).scalars().all()

            await asyncio.to_thread(_bind_chart_views, charts)
            return tuple(sorted(charts, key=lambda c: Difficulty(c.difficulty).value))

        return await self._cached(("charts", song.id), load)

    def cached_charts(self, song: Song) -> Sequence[Chart]:
        return self._cache.get(("charts", song.id), ())

    async def scores(
        self, song: Song, network: NetworkChoice = "chunithm_net"
    ) -> SongScores:
        from .net_scores import song_scores

        if self._closed:
            msg = "This information card has expired."
            raise RuntimeError(msg)
        if network != "chunithm_net":
            raise MissingScoreSnapshot
        # Track this card's waiter for close(), never cache a result on the card.
        task = asyncio.create_task(song_scores(self.ctx, song))
        key = ("scores", task)
        self._pending[key] = task
        try:
            async with asyncio.timeout(self.timeout):
                return await task
        finally:
            self._pending.pop(key, None)

    async def leaderboard(
        self, chart: Chart, network: NetworkChoice
    ) -> SongLeaderboard:
        async def load():
            async with self.ctx.bot.chunithm_networks.bot_network(
                kamaitachi=network == "kamaitachi"
            ) as client:
                if isinstance(client, ChunithmNetAdapter):
                    chart.song.raise_if_not_available()
                board = await client.get_chart_leaderboard(
                    chart.song_id, Difficulty(chart.difficulty)
                )
                return SongLeaderboard(client.NAME, board)

        return await self._cached(
            ("leaderboard", chart.song_id, chart.difficulty, network), load
        )

    async def _chart_request[T](
        self,
        fetch: Callable[..., Coroutine[Any, Any, T]],
        chart: Chart,
        *,
        mirror: bool,
    ) -> T:
        """Track only this card's waiter. The shared service owns image caching."""
        if self._closed:
            msg = "This information card has expired."
            raise RuntimeError(msg)
        task = asyncio.create_task(
            fetch(self.ctx.bot.caching_http_client, chart, mirror=mirror)
        )
        key = ("chart", task)
        self._pending[key] = task
        try:
            async with asyncio.timeout(self.timeout):
                return await task
        finally:
            self._pending.pop(key, None)

    async def chart_image(self, chart: Chart, *, mirror: bool = False) -> bytes:
        with await self._chart_request(fetch_chart_view, chart, mirror=mirror) as image:
            return image.getvalue()

    async def chart_layers(self, chart: Chart, *, mirror: bool = False) -> ChartLayers:
        return await self._chart_request(fetch_chart_layers, chart, mirror=mirror)

    @staticmethod
    async def save_chart_layers(layers: ChartLayers, directory: Path) -> Path:
        """Export the exact selected bytes on request, without another download."""
        from .chart_archive import save_layers

        return await asyncio.to_thread(save_layers, layers, directory)
