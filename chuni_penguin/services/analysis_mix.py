"""Compare matching Lib and Rec groups without pooling their populations."""

from collections import Counter
from collections.abc import Sequence

from .analysis_data import BANDS, MIN_PLAYERS, Comparison, Sample, SourceAnalysis


def _points(
    part: SourceAnalysis, groups: dict[int, Sample]
) -> dict[int, dict[str, float]]:
    """Use only estimates traceable to one published group in this source."""
    if part.sample.model_blocked:
        return {}
    occurrences = Counter(p.cls for p in part.model.points)
    points = {}
    for point in part.model.points:
        row = groups.get(point.cls)
        if (
            row is None
            or occurrences[point.cls] != 1
            or row.players < part.model.minimum
            or row.players != point.players
            or row.average is None
            or row.average != point.average
            or row.counts is None
        ):
            continue
        points[point.cls] = {
            band: score
            for band, score in point.estimates.items()
            if band in BANDS and type(score) in (float, int) and 0 <= score <= 1_010_000
        }
    return points


def _pair(a: float | None, b: float | None) -> tuple[float, float] | None:
    return (a, b) if a is not None and b is not None else None


def _reference_constant(part: SourceAnalysis) -> float | None:
    # "insufficient_data" can refer to a break in a sustained trend. The
    # engine's individual fitted points still have their own evidence.
    constant = part.sample.constant
    if constant is None or part.model.reason not in (None, "insufficient_data"):
        return None
    try:
        fitted = float(part.model.signals.get("chart_constant", constant))
    except (TypeError, ValueError, OverflowError):
        return None
    return constant if fitted == constant else None


def compare(parts: Sequence[SourceAnalysis]) -> tuple[Comparison, ...]:
    """Return common Rating classes in ascending order, with observations Lib first."""
    if len(parts) != 2:
        return ()
    sources = {part.sample.provider: part for part in parts}
    if "lib" not in sources or "rec" not in sources:
        return ()
    lib, rec = sources["lib"], sources["rec"]
    a, b = lib.sample, rec.sample
    if a.song_id != b.song_id or a.difficulty != b.difficulty:
        return ()

    left = {row.cls: row for row in a.bands if row.cls is not None}
    right = {row.cls: row for row in b.bands if row.cls is not None}
    lib_points, rec_points = _points(lib, left), _points(rec, right)
    constant = _reference_constant(lib)
    compatible = constant is not None and constant == _reference_constant(rec)
    pairs = []
    for cls in sorted(left.keys() & right.keys()):
        x, y = left[cls], right[cls]
        first, second = lib_points.get(cls, {}), rec_points.get(cls, {})
        ranges = {}
        reference = {}
        # Saturating the two weights keeps each source between 1/3 and 2/3.
        can_blend = compatible and min(x.players, y.players) >= MIN_PLAYERS
        wx = x.players / (x.players + MIN_PLAYERS)
        wy = y.players / (y.players + MIN_PLAYERS)
        for band in BANDS:
            if band not in first or band not in second:
                continue
            lib_score, rec_score = first[band], second[band]
            ranges[band] = (min(lib_score, rec_score), max(lib_score, rec_score))
            if can_blend:
                reference[band] = lib_score + (rec_score - lib_score) * (wy / (wx + wy))
        pairs.append(
            Comparison(
                cls,
                averages=_pair(x.average, y.average),
                sss_rates=_pair(x.rate("SSS"), y.rate("SSS")),
                reference=reference,
                ranges=ranges,
            )
        )
    return tuple(pairs)
