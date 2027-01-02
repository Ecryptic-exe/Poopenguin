"""Run one selected chart through either or both public statistics providers."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import TYPE_CHECKING

from .analysis_data import (
    AnalysisResult,
    AnalysisUnavailable,
    ChartSample,
    Mode,
    Model,
    Provider,
    SourceAnalysis,
)
from .chart_identity import ChartIdentity, resolve_chart

if TYPE_CHECKING:
    from chuni_penguin.database import Chart

logger = logging.getLogger(__name__)


async def _worker[T](function: Callable[..., T], *args) -> T:
    """Keep the owner alive until already-running synchronous work has drained."""
    task = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        drain = asyncio.gather(task, return_exceptions=True)
        while not drain.done():
            with suppress(asyncio.CancelledError):
                await asyncio.shield(drain)
        raise


def _check_sample(
    sample: ChartSample, provider: Provider, identity: ChartIdentity
) -> None:
    if not isinstance(sample, ChartSample):
        msg = "invalid"
        raise AnalysisUnavailable(msg)
    if provider == "rec":
        reference = identity.rec
    else:
        reference = identity.lib_statistics if sample.archived else identity.lib
    if (
        not reference.confirmed
        or sample.provider != provider
        or sample.song_id != identity.song_id
        or sample.difficulty != identity.difficulty
        or sample.difficulty != reference.difficulty
        or sample.native_id != reference.id
    ):
        msg = "conflict"
        raise AnalysisUnavailable(msg)


async def _source(
    provider: Provider,
    bot,
    chart: "Chart",
    identity: ChartIdentity,
    constant: float | None,
) -> SourceAnalysis | str:
    try:
        if provider == "lib":
            from .analysis_lib import load_lib
            from .tsaibee_statistics import statistics_for

            sample = await load_lib(statistics_for(bot), chart, identity)
        else:
            from .analysis_rec import load_rec

            sample = await _worker(load_rec, chart, identity)
        _check_sample(sample, provider, identity)
    except AnalysisUnavailable as error:
        reason = error.args[0] if error.args else None
        if isinstance(reason, str) and reason in (
            "missing",
            "conflict",
            "invalid",
            "timeout",
        ):
            return reason
        return "unavailable"
    except TimeoutError:
        return "timeout"
    except FileNotFoundError:
        return "missing"
    except (ValueError, TypeError, KeyError):
        return "invalid"
    except Exception:  # noqa: BLE001 - isolate one source, never echo a provider response.
        return "unavailable"

    try:
        from .analysis_engine import analyze

        model = await _worker(analyze, sample, constant)
    except Exception:  # noqa: BLE001 - observed totals are independent of model availability.
        logger.warning("Chart model unavailable for %s", provider)
        model = Model(reason="model_unavailable")
    return SourceAnalysis(sample, model)


async def analyze_chart(
    bot,
    chart: "Chart",
    *,
    mode: Mode = "mixed",
    on_partial: Callable[[AnalysisResult], Awaitable[None]] | None = None,
) -> AnalysisResult:
    """Publish an early usable source while the other runs, then return stable order."""
    if mode not in ("mixed", "lib", "rec"):
        msg = "invalid_analysis_mode"
        raise ValueError(msg)
    providers: tuple[Provider, ...] = ("lib", "rec") if mode == "mixed" else (mode,)
    song_id, difficulty = chart.song_id, chart.difficulty
    constant = getattr(chart, "const", None)
    if (
        not isinstance(constant, (int, float))
        or isinstance(constant, bool)
        or not 0 < constant < 20
    ):
        constant = None
    identity = await _worker(resolve_chart, chart)
    if (identity.song_id, identity.difficulty) != (song_id, difficulty):
        return AnalysisResult(
            song_id, difficulty, mode, unavailable=dict.fromkeys(providers, "conflict")
        )

    async with asyncio.TaskGroup() as group:
        sources = {
            name: group.create_task(_source(name, bot, chart, identity, constant))
            for name in providers
        }
        if mode == "mixed" and on_partial is not None:
            done, pending = await asyncio.wait(
                sources.values(), return_when=asyncio.FIRST_COMPLETED
            )
            if pending and isinstance(
                first := next(iter(done)).result(), SourceAnalysis
            ):
                try:
                    await on_partial(
                        AnalysisResult(song_id, difficulty, mode, (first,))
                    )
                except Exception:  # noqa: BLE001 - a failed preview must not cancel the final update.
                    logger.warning("Could not publish partial chart analysis")

    parts = []
    unavailable = {}
    for name, task in sources.items():
        item = task.result()
        if isinstance(item, SourceAnalysis):
            parts.append(item)
        else:
            unavailable[name] = item
    paired = ()
    if len(parts) == 2:
        try:
            from .analysis_mix import compare

            paired = await _worker(compare, tuple(parts))
        except Exception:  # noqa: BLE001 - keep both independent results if comparison failed.
            logger.warning("Chart comparison unavailable")
    return AnalysisResult(song_id, difficulty, mode, tuple(parts), unavailable, paired)
