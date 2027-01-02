"""Resolve sdvx.in chart layers without requesting them or loading ORM relations."""

from dataclasses import dataclass
from typing import TypeGuard

from .chart_identity import CODES, resolve_chart

_ROOT = "https://sdvx.in/chunithm"
_UNAVAILABLE = "Chart view is not available for this chart."


@dataclass(frozen=True, slots=True)
class ChartLocator:
    song_id: int
    id: str
    difficulty: str
    end_index: str
    mirror: bool
    viewer: str | None
    background_url: str
    objects_url: str
    bars_url: str


def _digits(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and value.isascii() and value.isdecimal()


def sdvxin_link(view, *, mirror: bool = False) -> str | None:
    """Format a viewer key. Only locate_chart authorizes fetching image layers."""
    if getattr(view, "status", "confirmed") != "confirmed" or type(mirror) is not bool:
        return None
    # An expired ORM field must not trigger a database read to format a link.
    if hasattr(view, "_sa_instance_state"):
        fields = vars(view)
        key = fields.get("id")
        difficulty = fields.get("difficulty")
        end = fields.get("end_index")
    else:
        key = getattr(view, "id", None)
        difficulty = getattr(view, "difficulty", None)
        end = getattr(view, "end_index", "")
    if not _digits(key) or end != "":
        return None
    if difficulty == "WE" and len(key) == 3:
        code = "we"
    elif isinstance(difficulty, str) and difficulty in CODES and len(key) == 5:
        code = CODES[difficulty]
    else:
        return None
    suffix = "&mrr=1" if mirror else ""
    return f"{_ROOT}/_/viewer.php?id={key}&diff={code}{suffix}"


def locate_chart(chart, *, mirror: bool = False) -> ChartLocator:
    """Use only the confirmed Phase 1 binding, including its exact archive suffix."""
    fields = getattr(chart, "__dict__", {})
    if not isinstance(fields.get("difficulty"), str):
        raise NotImplementedError(_UNAVAILABLE)
    identity = resolve_chart(chart)
    match = identity.sdvx
    song_id, difficulty = identity.song_id, identity.difficulty
    key, end = match.id, match.end_index
    if (
        type(mirror) is not bool
        or type(song_id) is not int
        or song_id < 0
        or song_id != fields.get("song_id", song_id)
        or difficulty != fields.get("difficulty")
        or match.difficulty != difficulty
        or match.status != "confirmed"
        or not _digits(key)
    ):
        raise NotImplementedError(_UNAVAILABLE)

    viewer = sdvxin_link(match, mirror=mirror)
    if difficulty == "WE":
        # A five-digit archive key is not interchangeable with a current WE ID.
        archived = len(key) == 5 and (end == "" or _digits(end))
        if not archived and viewer is None:
            raise NotImplementedError(_UNAVAILABLE)
        directory = "end"
        suffix = f"end{end}"
    else:
        if viewer is None:
            raise NotImplementedError(_UNAVAILABLE)
        directory = key[:2]
        suffix = CODES[difficulty]

    base = f"{_ROOT}/{directory}"
    prefix = "mrr" if mirror else "data"
    return ChartLocator(
        song_id=song_id,
        id=key,
        difficulty=difficulty,
        end_index=end,
        mirror=mirror,
        viewer=viewer,
        background_url=f"{base}/bg/{key}bg.webp",
        objects_url=f"{base}/obj/{prefix}{key}{suffix}.webp",
        bars_url=f"{base}/bg/{key}bar.webp",
    )


def chart_viewer_url(chart, *, mirror: bool = False) -> str | None:
    """Return the public viewer only when this specific local chart is verified."""
    try:
        return locate_chart(chart, mirror=mirror).viewer
    except NotImplementedError:
        return None
