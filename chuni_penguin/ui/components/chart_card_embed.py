from typing import TYPE_CHECKING, Optional

import discord
from discord.utils import escape_markdown

from chuni_penguin.calculation import (
    calculate_border,
    calculate_rating,
    calculate_score_deduction_per_judgement,
)
from chuni_penguin.config import config
from chuni_penguin.services import chart_locator
from chuni_penguin.types import Difficulty
from chuni_penguin.utils import (
    floor_to_ndp,
    get_jacket_url,
    yt_search_link,
)
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, ui_text
from chuni_penguin.utils.formatting import card_jacket_url

if TYPE_CHECKING:
    from chuni_penguin.database import Chart


class ChartCardEmbed(discord.Embed):
    def __init__(
        self,
        chart: "Chart",
        *,
        target_score: Optional[int] = None,
        border: bool = False,
        show_chart_fields: bool = True,
        synthesis_alt_jacket: str | None = None,
        language: str | None = None,
    ) -> None:
        language = language or get_chunithm_language()
        difficulty = Difficulty(chart.difficulty)

        super().__init__(
            title=chart.song.title,
            color=difficulty.color(),
            description=escape_markdown(chart.song.artist),
        )

        self.set_thumbnail(
            url=card_jacket_url(
                chart.song.id, get_jacket_url(chart.song), synthesis_alt_jacket
            )
        )

        if show_chart_fields:
            self.add_field(
                name=ui_text(language, "Category"),
                value=chart.song.genre,
            )

            difficulty_display = chart.level
            if chart.const is not None and difficulty != Difficulty.worlds_end:
                difficulty_display += f" ({chart.const})"

            difficulty_link = chart_locator.chart_viewer_url(chart) or yt_search_link(
                chart.song.title, chart.difficulty
            )

            self.add_field(
                name=str(difficulty), value=f"[{difficulty_display}]({difficulty_link})"
            )

        if target_score is not None:
            field_value = f"{target_score:,}"

            if chart.const is not None and difficulty != Difficulty.worlds_end:
                target_rating = calculate_rating(target_score, chart.const)
                field_value += f" ({floor_to_ndp(target_rating, 2)})"

            self.add_field(
                name=ui_text(language, "Target Score"),
                value=field_value,
            )

        if border and chart.maxcombo is not None and chart.maxcombo > 0:
            self.add_field(
                name=ui_text(language, "Note Count"),
                value=str(chart.maxcombo),
            )

            borders = calculate_border(chart.maxcombo)
            field_value = ""

            for rank, judgements in borders.items():
                field_value += f"▸ {config.icons.rank_icon(rank)} ▸ {judgements.justice}-{judgements.attack}-{judgements.miss}\n"

            self.add_field(
                name=ui_text(language, "Borders (JUSTICE-ATTACK-MISS)"),
                value=field_value.strip(),
            )

            deductions = calculate_score_deduction_per_judgement(chart.maxcombo)

            self.add_field(
                name=ui_text(language, "Score Deduction"),
                value=(
                    f"▸ JUSTICE: -{deductions['justice']:.2f}\n"
                    f"▸ ATTACK: -{deductions['attack']:.2f}\n"
                    f"▸ MISS: -{deductions['miss']:.2f}"
                ),
            )
