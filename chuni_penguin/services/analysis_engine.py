"""Rating Bot population-band estimates for normalized public chart statistics."""

from .analysis_data import BANDS, MIN_PLAYERS, ChartSample, Model, ModelPoint


def analyze(
    sample: ChartSample, constant: float | None, *, minimum: int = MIN_PLAYERS
) -> Model:
    """Fit complete buckets only. The local chart constant owns the Rating axis."""
    if type(minimum) is not int or minimum < 1:
        raise ValueError("invalid_minimum")
    if sample.model_blocked:
        return Model(reason="model_blocked", minimum=minimum)
    if not sample.bands:
        return Model(reason="missing_bands", minimum=minimum)

    # Load optional numerical dependencies only when a chart needs them.
    from . import analysis_runtime as runtime

    groups = []
    for row in sample.bands:
        counts = row.exclusive
        if counts is None or row.cls is None:
            continue
        groups.append(
            {
                "cls": row.cls,
                "rating": row.cls / 10,
                "label": f"{row.cls / 10:.1f}",
                "players": row.players,
                "average_score": row.average,
                "rank": dict(zip(runtime.core.HIGH_TO_LOW, counts, strict=True)),
                "source_locator": str(row.cls),
            }
        )
    if not groups:
        return Model(reason="missing_counts", minimum=minimum)

    groups.sort(key=lambda group: group["cls"])
    raw, bands, trends, dense, _ = runtime.preview.build_data(
        groups, runtime.intervals, minimum, None, None, 0.65, 2
    )
    estimates = {g["cls"]: {} for g in raw if g["eligible"]}
    if not estimates:
        reasons = {reason for g in raw for reason in g["exclusion_reasons"]}
        reason = next(iter(reasons)) if len(reasons) == 1 else "insufficient_data"
        return Model(reason=reason, minimum=minimum)

    analysis_bands = runtime.preview.build_analysis_bands(raw, bands, runtime.intervals)
    for band in analysis_bands:
        if band["eligible"]:
            estimates[band["cls"]][band["line_id"]] = band["estimated_band_mean_score"]
    points = tuple(
        ModelPoint(
            g["cls"],
            g["players"],
            g["average_score"],
            {name: estimates[g["cls"]][name] for name in BANDS},
        )
        for g in raw
        if g["eligible"]
    )
    domain = (points[0].cls / 10, points[-1].cls / 10)
    if constant is None:
        return Model(points, reason="missing_constant", domain=domain, minimum=minimum)
    if type(constant) not in (int, float) or not 5 < constant < 20:
        return Model(
            points, reason="unsupported_constant", domain=domain, minimum=minimum
        )

    # The original focus limits judgments only. No smoothed or interpolated
    # value enters ModelPoint or the persistence tests.
    focus, _ = runtime.focus.calculate_focus(trends, dense, constant, mode="focus")
    signals = runtime.signals.analyze(
        raw, analysis_bands, constant, focus["reference_domain"], minimum=minimum
    )
    reason = None
    if sample.constant is not None and sample.constant != constant:
        reason = "constant_conflict"
    elif not signals["personal_spread"]["coverage_intervals"]:
        reason = "insufficient_data"
    return Model(points, signals, reason, domain, minimum)
