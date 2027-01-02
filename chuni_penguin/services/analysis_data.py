"""Source-neutral chart statistics. Grouped estimates never replace published totals."""

from __future__ import annotations

from dataclasses import dataclass, field
from math import isfinite
from typing import Any, Literal

type Provider = Literal["lib", "rec"]
type Mode = Literal["mixed", "lib", "rec"]
GRADES = ("MAX", "SSS+", "SSS", "SS+", "SS", "S")
BANDS = ("P5", "P10", "P30", "P50", "P70")
MIN_PLAYERS = 100


class AnalysisUnavailable(Exception):
    """Single-source failure. Only expose a known reason code to the UI."""


def _count(n: int, limit: int) -> bool:
    return type(n) is int and 0 <= n <= limit


@dataclass(frozen=True, slots=True)
class Sample:
    """Cumulative MAX through S counts. FC includes AJ. cls is Rating times ten."""

    players: int
    average: int | float | None = None
    counts: tuple[int, ...] | None = None
    aj: int | None = None
    fc: int | None = None
    cls: int | None = None

    def __post_init__(self):
        n = self.players
        if type(n) is not int or n <= 0:
            raise ValueError("empty_sample")
        if self.cls is not None and not _count(self.cls, 300):
            raise ValueError("invalid_class")
        if self.average is not None and (
            type(self.average) not in (int, float)
            or not isfinite(self.average)
            or not 0 <= self.average <= 1_010_000
        ):
            raise ValueError("invalid_average")
        if self.counts is not None and (
            len(self.counts) != len(GRADES)
            or not all(_count(v, n) for v in self.counts)
            or tuple(sorted(self.counts)) != self.counts
        ):
            raise ValueError("invalid_cumulative_counts")
        if any(v is not None and not _count(v, n) for v in (self.aj, self.fc)):
            raise ValueError("invalid_lamps")
        if self.aj is not None and self.fc is not None and self.aj > self.fc:
            raise ValueError("invalid_lamps")

    @property
    def exclusive(self) -> tuple[int, ...] | None:
        if self.counts is None:
            return None
        return tuple(
            v - previous
            for v, previous in zip(self.counts, (0, *self.counts[:-1]), strict=True)
        )

    def rate(self, grade: str) -> float | None:
        """Decimal fraction of the sample, or None if the source does not say."""
        if grade in GRADES:
            n = self.counts[GRADES.index(grade)] if self.counts is not None else None
        else:
            n = {"AJ": self.aj, "FC": self.fc}[grade]
        return n / self.players if n is not None else None


@dataclass(frozen=True, slots=True)
class ChartSample:
    provider: Provider
    song_id: int
    difficulty: str
    native_id: str
    observed_at: str
    overall: Sample
    bands: tuple[Sample, ...] = ()
    constant: float | None = None
    constant_verified: bool = False
    issues: tuple[str, ...] = ()
    model_blocked: bool = False
    band_date: str | None = None
    origin: str = ""
    archived: bool = True

    def __post_init__(self):
        if (
            self.provider not in ("lib", "rec")
            or type(self.song_id) is not int
            or self.song_id < 0
        ):
            raise ValueError("invalid_chart")
        if self.difficulty not in ("BAS", "ADV", "EXP", "MAS", "ULT"):
            raise ValueError("invalid_difficulty")
        if not self.native_id or not self.observed_at or self.overall.cls is not None:
            raise ValueError("incomplete_origin")
        classes = [group.cls for group in self.bands]
        if None in classes or len(set(classes)) != len(classes):
            raise ValueError("ambiguous_class")
        if self.constant is not None and (
            type(self.constant) not in (float, int) or not 0 < self.constant < 20
        ):
            raise ValueError("invalid_constant")


@dataclass(frozen=True, slots=True)
class ModelPoint:
    """Scores of the model's population bands. These are not individual percentiles."""

    cls: int
    players: int
    average: float
    estimates: dict[str, float]


@dataclass(frozen=True, slots=True)
class Model:
    points: tuple[ModelPoint, ...] = ()
    signals: dict[str, Any] = field(default_factory=dict)
    reason: str | None = None
    domain: tuple[float, float] | None = None
    minimum: int = MIN_PLAYERS


@dataclass(frozen=True, slots=True)
class SourceAnalysis:
    sample: ChartSample
    model: Model


@dataclass(frozen=True, slots=True)
class Comparison:
    """Matched buckets only. No combined population or implied unique player count."""

    cls: int
    averages: tuple[float, float] | None = None
    sss_rates: tuple[float, float] | None = None
    reference: dict[str, float] = field(default_factory=dict)
    ranges: dict[str, tuple[float, float]] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    song_id: int
    difficulty: str
    mode: Mode
    parts: tuple[SourceAnalysis, ...] = ()
    unavailable: dict[str, str] = field(default_factory=dict)
    paired: tuple[Comparison, ...] = ()
