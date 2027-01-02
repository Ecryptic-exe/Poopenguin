"""Convert public Chunilib observations without crossing catalog revisions."""

from datetime import datetime
from decimal import Decimal, InvalidOperation

from chuni_penguin.database import Chart

from .analysis_data import AnalysisUnavailable, ChartSample, Sample
from .chart_identity import ChartIdentity, SourceMatch
from .tsaibee_statistics import (
    DIFFICULTIES,
    ChartStatistics,
    SongStatistics,
    StatisticsSource,
    StatisticsUnavailable,
    TsaibeeStatistics,
)

_CONFLICT = "conflict"
_MISSING = "missing"
_INVALID = "invalid"
_ARCHIVE_DATE = "2026-10-30"
_ARCHIVE_VERSION = "20261022v3"
_CURRENT_VERSION = "20261224v1"


def _match(identity: ChartIdentity, *, saved: bool) -> SourceMatch:
    match = identity.lib_statistics if saved else identity.lib
    if not match.confirmed:
        reason = "conflict" if match.status == "conflict" else "missing"
        raise AnalysisUnavailable(reason)
    if (
        match.id != str(identity.song_id)
        or match.difficulty != identity.difficulty
        or match.version != (_ARCHIVE_VERSION if saved else _CURRENT_VERSION)
    ):
        raise AnalysisUnavailable(_CONFLICT)
    return match


def _day(source: StatisticsSource):
    if type(source.saved) is not bool or not isinstance(source.observed_at, str):
        msg = "invalid_source"
        raise ValueError(msg)
    day = datetime.fromisoformat(source.observed_at).date()
    if source.saved and day.isoformat() != _ARCHIVE_DATE:
        msg = "wrong_archive"
        raise ValueError(msg)
    return day


def _sample(
    row: SongStatistics, issues: list[str], *, cls: int | None = None
) -> Sample:
    # Keep independent measurements when just one column family is damaged.
    n = row.players
    if type(n) is not int or n <= 0:
        msg = "invalid_population"
        raise ValueError(msg)
    average = row.average
    counts = row.counts
    aj, fc = row.aj, row.fc
    if (
        average is not None
        and counts is not None
        and (cls is not None or (aj is not None and fc is not None))
    ):
        try:
            return Sample(n, average, counts, aj, fc, cls)
        except (TypeError, ValueError, OverflowError):
            pass
    try:
        Sample(n, average=average)
    except (ValueError, OverflowError):
        average = None
    if average is None:
        issues.append("missing_average")
    try:
        Sample(n, counts=counts)
    except (TypeError, ValueError):
        counts = None
    if counts is None:
        issues.append("missing_counts")
    try:
        Sample(n, aj=aj, fc=fc)
    except ValueError:
        aj = fc = None
    if cls is None and (aj is None or fc is None):
        issues.append("missing_lamps")
    return Sample(n, average, counts, aj, fc, cls)


def _groups(
    data: ChartStatistics, key: tuple[str, int], overall: Sample, issues: list[str]
) -> tuple[Sample, ...]:
    source = data.band_source
    if not data.bands:
        issues.append("missing_bands")
        return ()
    if (
        source is None
        or source.rows.get(key) != data.bands
        or source.saved != data.source.saved
        or source.stale != data.source.stale
        or _day(source) != _day(data.source)
    ):
        issues.append("band_source_mismatch")
        return ()

    groups = {}
    for row in data.bands:
        bucket = Decimal(str(row.best30))
        if not bucket.is_finite() or not 16 <= bucket <= Decimal("17.7"):
            msg = "invalid_class"
            raise ValueError(msg)
        scaled = bucket * 10
        if scaled != int(scaled) or scaled in groups:
            msg = "ambiguous_class"
            raise ValueError(msg)
        cls = int(scaled)
        groups[cls] = _sample(row, issues, cls=cls)
    if sum(group.players for group in groups.values()) > overall.players:
        msg = "excess_population"
        raise ValueError(msg)
    if overall.counts is not None:
        for i, total in enumerate(overall.counts):
            if (
                sum(g.counts[i] for g in groups.values() if g.counts is not None)
                > total
            ):
                msg = "excess_grade"
                raise ValueError(msg)
    return tuple(groups[k] for k in sorted(groups))


def _convert(
    chart: Chart, identity: ChartIdentity, data: ChartStatistics
) -> ChartSample:
    source = data.source
    _day(source)
    match = _match(identity, saved=source.saved)
    key = (identity.difficulty, chart.song_id)
    if source.rows.get(key) != data.overall:
        raise AnalysisUnavailable(_CONFLICT)
    issues = []
    if source.stale and not source.saved:
        issues.append("stale")
    if data.overall.best30 is not None:
        msg = "group_instead_of_overall"
        raise ValueError(msg)
    overall = _sample(data.overall, issues)
    try:
        bands = _groups(data, key, overall, issues)
    except (AttributeError, InvalidOperation, TypeError, ValueError, OverflowError):
        issues.append("invalid_bands")
        bands = ()
    constant = match.constant
    if type(constant) not in (int, float) or not 0 < constant < 20:
        constant = None
        issues.append("missing_constant")
    elif vars(chart).get("const") not in (None, constant):
        issues.append("constant_mismatch")
    return ChartSample(
        provider="lib",
        song_id=chart.song_id,
        difficulty=identity.difficulty,
        native_id=str(chart.song_id),
        observed_at=source.observed_at,
        overall=overall,
        bands=bands,
        constant=constant,
        constant_verified=constant is not None,
        issues=tuple(dict.fromkeys(issues)),
        model_blocked=not any(
            b.average is not None and b.counts is not None for b in bands
        ),
        band_date=data.band_source.observed_at if bands and data.band_source else None,
        origin=f"Chunilib {match.version}",
        archived=source.saved,
    )


async def load_lib(
    service: TsaibeeStatistics, chart: Chart, identity: ChartIdentity
) -> ChartSample:
    """Use the actual response provenance, including a live service's fallback."""
    song = vars(chart).get("song")
    if (
        type(identity.song_id) is not int
        or type(chart.song_id) is not int
        or (song is not None and vars(song).get("id", chart.song_id) != chart.song_id)
        or chart.song_id != identity.song_id
        or chart.difficulty != identity.difficulty
    ):
        raise AnalysisUnavailable(_CONFLICT)
    if chart.song_id <= 0 or chart.difficulty not in DIFFICULTIES:
        raise AnalysisUnavailable(_MISSING)
    if service.offline:
        _match(identity, saved=True)
    elif not identity.lib.confirmed and not identity.lib_statistics.confirmed:
        _match(identity, saved=False)
    try:
        data = await service.chart(chart.song_id, chart.difficulty)
        return _convert(chart, identity, data)
    except StatisticsUnavailable as exc:
        reason = "invalid" if isinstance(exc.__cause__, ValueError) else "missing"
        raise AnalysisUnavailable(reason) from exc
    except (AttributeError, TypeError, ValueError, OverflowError) as exc:
        raise AnalysisUnavailable(_INVALID) from exc
