"""Read explicit song references without changing a provider's ID namespace."""

import unicodedata

from chuni_penguin.database.base import INT64_MAX


def explicit_song_id(query: str) -> str | None:
    """Return None for text, an empty string for invalid IDs, or the source digits."""
    prefix, separator, digits = unicodedata.normalize("NFKC", query).partition(":")
    if not separator or prefix.strip().casefold() != "id":
        return None
    digits = digits.strip()
    if len(digits) > 100 or not digits.isascii() or not digits.isdecimal():
        return ""
    return digits


def local_song_id(identifier: str) -> int | None:
    """Convert an explicit ID only for PP's integer song catalog."""
    if not identifier:
        return None
    value = int(identifier)
    return value if value <= INT64_MAX else None
