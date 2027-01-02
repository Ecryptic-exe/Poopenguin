"""Chunirec ends service at 00:00 JST on 2027-01-13 (https://chunirec.net/)."""

from datetime import UTC, datetime
from time import time

SHUTDOWN = datetime(2027, 1, 12, 15, tzinfo=UTC).timestamp()


def ended() -> bool:
    return time() >= SHUTDOWN
