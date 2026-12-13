from datetime import datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from discord.utils import escape_markdown

from chuni_penguin.constants import INTERNATIONAL_JACKET_BASE, JACKET_BASE

if TYPE_CHECKING:
    from chuni_penguin.database import Alias, SdvxinChartView, Song


def did_you_mean_text(
    prefix: str | None, result: "Song | None", alias: "Alias | None"
) -> str:
    from chuni_penguin.config import config

    did_you_mean = ""

    if result is not None:
        did_you_mean = f"Did you mean **{escape_markdown(result.title)}**?"
        if alias is not None:
            did_you_mean = f"Did you mean **{escape_markdown(alias.alias)}** (for **{escape_markdown(result.title)}**)?"

    reply = f"No songs found. {did_you_mean}".strip()

    if did_you_mean:
        reply += f"\n(You can also use `{prefix or config.bot.default_prefix}alias add <title> <alias>` to add the alias for this server.)"

    return reply


def yt_search_link(title: str, difficulty: str) -> str:
    from chuni_penguin.types import Difficulty

    try:
        diff = Difficulty(difficulty)
        difficulty = str(diff)
    except ValueError:
        pass

    return "https://www.youtube.com/results?search_query=" + quote(
        f"CHUNITHM {title} {difficulty}"
    )


def card_jacket_url(
    song_id: int, default_url: str | None, alternate: str | None
) -> str | None:
    from chuni_penguin.config import config

    if song_id != 2698 or alternate in (None, "default"):
        return default_url
    if alternate == "none":
        return None
    if config.web.serve_assets and config.web.is_accessible:
        return f"{config.web.base_url}/assets/jackets/{song_id}_{alternate}.webp"
    return default_url


def get_jacket_url(song: "Song") -> str | None:
    from chuni_penguin.config import config

    current_time = datetime.now(ZoneInfo("Asia/Tokyo"))
    is_maintenance = 4 <= current_time.hour <= 7

    if song.jacket:
        if song.jacket.startswith(("https://", "http://")):
            return song.jacket
        if song.available and not is_maintenance:
            return f"{INTERNATIONAL_JACKET_BASE}/{song.jacket}"

        if not song.removed:
            return f"{JACKET_BASE}/{song.jacket}"

    if config.web.serve_assets and config.web.is_accessible:
        return f"{config.web.base_url}/assets/jackets/{song.id}.webp"

    return None


def sdvxin_link(view: "SdvxinChartView") -> str:
    id = str(view.id)
    difficulty = view.difficulty

    if "ULT" not in difficulty and "WE" not in difficulty:
        if difficulty == "MAS":
            difficulty = "MST"
        elif difficulty == "BAS":
            difficulty = "BSC"
        return f"https://sdvx.in/chunithm/{id[:2]}/{id}{difficulty.lower()}.htm"

    difficulty = difficulty.replace("WE", "end").lower()
    return f"https://sdvx.in/chunithm/{difficulty[:3]}/{id}{difficulty}{view.end_index or ''}.htm"


def bold(content: Any) -> str:
    return f"**{content}**"


def bold_if(condition: bool, content: Any) -> str | Any:  # noqa: FBT001
    return f"**{content}**" if condition else content
