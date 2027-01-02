"""Compatibility imports for callers of the original LB song card."""

from chuni_penguin.services.chart_locator import sdvxin_link
from chuni_penguin.services.chart_view import fetch_chart_view
from chuni_penguin.services.song_details import SongDetailsData

__all__ = ("SongDetailsData", "fetch_chart_view", "sdvxin_link")
