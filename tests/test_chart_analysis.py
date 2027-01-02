"""Exercise unmixed, mixed and cancelled requests without a bot or live transport."""

import asyncio
import sys
import threading
from dataclasses import replace
from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock, Mock

import pytest

from chuni_penguin.services.analysis_data import (
    AnalysisUnavailable,
    ChartSample,
    Comparison,
    Mode,
    Model,
    Sample,
)
from chuni_penguin.services.chart_analysis import analyze_chart

pytestmark = pytest.mark.asyncio


@pytest.fixture
def chart():
    song = SimpleNamespace(
        id=2888, title="hyperreality", artist="tn-shi", chunirec_id="54d0313d8b11d3bc"
    )
    return SimpleNamespace(song_id=song.id, song=song, difficulty="MAS", const=15.2)


@pytest.fixture
def sites(monkeypatch):
    # The same local chart has different native IDs, dates and populations.
    lib = ChartSample(
        "lib",
        2888,
        "MAS",
        "2888",
        "2026-10-30",
        Sample(1650),
        bands=(Sample(129, 1007173, cls=170),),
        constant=15.1,
    )
    rec = ChartSample(
        "rec",
        2888,
        "MAS",
        "54d0313d8b11d3bc",
        "2026-10-04",
        Sample(7569),
        bands=(Sample(568, 1006484, cls=170),),
        constant=15.3,
    )
    loaders = SimpleNamespace(
        lib=AsyncMock(return_value=lib),
        rec=Mock(return_value=rec),
        model=Mock(return_value=Model()),
        compare=Mock(return_value=(Comparison(170),)),
        bot=SimpleNamespace(tsaibee_statistics=SimpleNamespace(offline=True)),
    )
    for name, implementation in (
        ("analysis_lib", {"load_lib": loaders.lib}),
        ("analysis_rec", {"load_rec": loaders.rec}),
        ("analysis_engine", {"analyze": loaders.model}),
        ("analysis_mix", {"compare": loaders.compare}),
    ):
        monkeypatch.setitem(
            sys.modules,
            "chuni_penguin.services." + name,
            SimpleNamespace(**implementation),
        )
    return loaders


@pytest.mark.parametrize("mode", ["lib", "rec"])
async def test_single_source_cannot_contact_the_other_site(sites, chart, mode):
    early = AsyncMock()
    result = await analyze_chart(sites.bot, chart, mode=mode, on_partial=early)
    assert [part.sample.provider for part in result.parts] == [mode]
    assert result.mode == mode and not result.unavailable and not result.paired
    assert sites.lib.await_count == (mode == "lib")
    assert sites.rec.call_count == (mode == "rec")
    sites.compare.assert_not_called()
    sites.model.assert_called_once_with(result.parts[0].sample, 15.2)
    early.assert_not_awaited()


async def test_unknown_mode_is_not_silently_mixed(sites, chart):
    with pytest.raises(ValueError):
        await analyze_chart(sites.bot, chart, mode=cast(Mode, "legacy"))
    sites.lib.assert_not_awaited()
    sites.rec.assert_not_called()


@pytest.mark.parametrize("slow", ["lib", "rec"])
async def test_fast_part_arrives_before_slow_site_and_final_order_is_stable(
    sites, chart, slow
):
    gate, release_lib = threading.Event(), asyncio.Event()
    first = []
    loop_thread = threading.get_ident()
    model_threads = []

    def delayed_rec(*args):
        if not gate.wait(10):
            raise TimeoutError
        return sites.rec.return_value

    async def delayed_lib(*args):
        async with asyncio.timeout(10):
            await release_lib.wait()
        return sites.lib.return_value

    def model(sample, constant):
        model_threads.append(threading.get_ident())
        return Model(signals={"group": sample.provider, "constant": constant})

    async def partial(result):
        first.append(result)
        gate.set()
        release_lib.set()

    if slow == "rec":
        sites.rec.side_effect = delayed_rec
    else:
        sites.lib.side_effect = delayed_lib
    sites.model.side_effect = model
    result = await analyze_chart(sites.bot, chart, on_partial=partial)
    assert len(first) == 1 and first[0].mode == "mixed"
    assert len(first[0].parts) == 1 and first[0].parts[0].sample.provider != slow
    assert not first[0].paired and not first[0].unavailable
    assert [p.sample.provider for p in result.parts] == ["lib", "rec"]
    assert [p.sample.overall.players for p in result.parts] == [1650, 7569]
    assert [p.sample.observed_at for p in result.parts] == ["2026-10-30", "2026-10-04"]
    assert [p.model.signals["constant"] for p in result.parts] == [15.2, 15.2]
    assert len(model_threads) == 2 and loop_thread not in model_threads
    assert result.paired == (Comparison(170),)
    sites.compare.assert_called_once_with(result.parts)


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (AnalysisUnavailable("missing"), "missing"),
        (AnalysisUnavailable("conflict"), "conflict"),
        (AnalysisUnavailable("prefix-private-detail"), "unavailable"),
        (ValueError("prefix-private-detail"), "invalid"),
        (TimeoutError("prefix-private-detail"), "timeout"),
        (RuntimeError("prefix-private-detail"), "unavailable"),
    ],
)
async def test_failure_is_local_and_safe(sites, chart, failure, reason):
    sites.rec.side_effect = failure
    result = await analyze_chart(sites.bot, chart)
    assert result.unavailable == {"rec": reason}
    assert [p.sample.provider for p in result.parts] == ["lib"]
    assert "private-detail" not in repr(result)
    sites.compare.assert_not_called()


@pytest.mark.parametrize(
    "mismatch",
    [
        {"song_id": 120},
        {"difficulty": "EXP"},
        {"native_id": "2888"},
        {"provider": "lib"},
    ],
)
async def test_wrong_chart_or_namespace_never_reaches_the_model(sites, chart, mismatch):
    sites.rec.return_value = replace(sites.rec.return_value, **mismatch)
    result = await analyze_chart(sites.bot, chart)
    assert result.unavailable == {"rec": "conflict"}
    sites.model.assert_called_once_with(sites.lib.return_value, 15.2)
    sites.compare.assert_not_called()


async def test_historical_chart_cannot_borrow_new_lib_identity(sites, chart):
    chart.song_id = chart.song.id = 3038
    chart.song.title, chart.song.artist = "On And On!!", "ETIA. feat. Jenga"
    chart.const = 14.8
    sites.lib.return_value = replace(
        sites.lib.return_value, song_id=3038, native_id="3038"
    )
    result = await analyze_chart(sites.bot, chart, mode="lib")
    assert not result.parts and result.unavailable == {"lib": "conflict"}
    sites.model.assert_not_called()


async def test_empty_and_model_failure_keep_distinct_outcomes(sites, chart):
    sites.lib.side_effect = AnalysisUnavailable("invalid")
    sites.rec.side_effect = AnalysisUnavailable("missing")
    partial = AsyncMock()
    result = await analyze_chart(sites.bot, chart, on_partial=partial)
    assert not result.parts and result.unavailable == {
        "lib": "invalid",
        "rec": "missing",
    }
    partial.assert_not_awaited()
    sites.rec.side_effect = None
    sites.model.side_effect = RuntimeError("private-detail")
    result = await analyze_chart(sites.bot, chart)
    assert result.unavailable == {"lib": "invalid"}
    assert result.parts[0].sample.overall.players == 7569
    assert result.parts[0].model.reason == "model_unavailable"


async def test_cancelled_request_drains_both_providers(sites, chart):
    loop = asyncio.get_running_loop()
    started, closed = asyncio.Event(), asyncio.Event()
    worker_started, worker_finished = asyncio.Event(), threading.Event()
    release = threading.Event()

    async def loading(*args):
        try:
            started.set()
            await asyncio.Event().wait()
        finally:
            closed.set()

    def reading(*args):
        loop.call_soon_threadsafe(worker_started.set)
        try:
            release.wait(10)
            return sites.rec.return_value
        finally:
            worker_finished.set()

    sites.lib.side_effect, sites.rec.side_effect = loading, reading
    job = asyncio.create_task(analyze_chart(sites.bot, chart))
    try:
        async with asyncio.timeout(10):
            await started.wait()
            await worker_started.wait()
            job.cancel()
            await closed.wait()
            assert not job.done()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await job
    assert worker_finished.is_set()
    sites.model.assert_not_called()
    sites.compare.assert_not_called()


async def test_slow_failure_cannot_erase_an_already_published_source(sites, chart):
    pending = asyncio.Event()
    outputs = []

    async def fail_later(*args):
        async with asyncio.timeout(10):
            await pending.wait()
        reason = "conflict"
        raise AnalysisUnavailable(reason)

    async def preview(result):
        outputs.append(result)
        pending.set()

    sites.lib.side_effect = fail_later
    result = await analyze_chart(sites.bot, chart, on_partial=preview)
    assert len(outputs) == 1 and outputs[0].parts == result.parts
    assert outputs[0].unavailable == {} and result.unavailable == {"lib": "conflict"}
    assert [p.sample.provider for p in result.parts] == ["rec"]


async def test_observer_failure_does_not_destroy_the_completed_result(sites, chart):
    pending = asyncio.Event()

    async def later(*args):
        async with asyncio.timeout(10):
            await pending.wait()
        return sites.lib.return_value

    async def failed_edit(result):
        pending.set()
        msg = "private message details"
        raise TimeoutError(msg)

    sites.lib.side_effect = later
    result = await analyze_chart(sites.bot, chart, on_partial=failed_edit)
    assert [p.sample.provider for p in result.parts] == ["lib", "rec"]
    assert result.paired and not result.unavailable


async def test_comparison_failure_never_discards_either_source(sites, chart):
    sites.compare.side_effect = ValueError("private details")
    result = await analyze_chart(sites.bot, chart)
    assert [p.sample.provider for p in result.parts] == ["lib", "rec"]
    assert not result.paired and "private details" not in repr(result)


@pytest.mark.parametrize("status", [403, 503])
async def test_unreachable_lib_keeps_dated_local_statistics_without_live_rec(
    status, chart
):
    import httpx

    from chuni_penguin.application.offline import deny_network
    from chuni_penguin.services.tsaibee_statistics import TsaibeeStatistics

    attempts = []
    requested = []

    def unavailable(request):
        requested.append(request.url.path)
        return httpx.Response(status)

    service = TsaibeeStatistics(transport=httpx.MockTransport(unavailable))
    with deny_network(attempts):
        result = await analyze_chart(SimpleNamespace(tsaibee_statistics=service), chart)
    assert not attempts and requested == ["/lib-stat-song", "/lib-stat-songr"]
    assert [p.sample.provider for p in result.parts] == ["lib", "rec"]
    assert [p.sample.overall.players for p in result.parts] == [1650, 7569]
    assert [p.sample.observed_at[:10] for p in result.parts] == [
        "2026-10-30",
        "2026-10-04",
    ]
    assert all(p.sample.archived for p in result.parts)
    assert next(row for row in result.paired if row.cls == 170).averages == (
        1007173,
        1006484,
    )


async def test_second_cancel_still_waits_for_running_comparison(sites, chart):
    loop = asyncio.get_running_loop()
    started, finished = asyncio.Event(), threading.Event()
    release = threading.Event()

    def comparing(parts):
        loop.call_soon_threadsafe(started.set)
        try:
            release.wait(10)
            return ()
        finally:
            finished.set()

    sites.compare.side_effect = comparing
    job = asyncio.create_task(analyze_chart(sites.bot, chart))
    try:
        await asyncio.wait_for(started.wait(), timeout=10)
        for _ in range(2):
            job.cancel()
            await asyncio.sleep(0)
        done, _ = await asyncio.wait({job}, timeout=0.03)
        completed_early = bool(done) and not finished.is_set()
    finally:
        release.set()
    with pytest.raises(asyncio.CancelledError):
        await job
    assert not completed_early and finished.is_set()
