"""Offline checks of the command cards and the two player quick guides."""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from chuni_penguin.ui.help_manual import app_command_page


def _manual(name, language, options=()):
    command = SimpleNamespace(
        name=name,
        parameters=[
            SimpleNamespace(
                name=key, display_name=key, required=key == "song", description="…"
            )
            for key in options
        ],
    )
    page = app_command_page(SimpleNamespace(clean_prefix="!"), command, language)
    return "\n".join([page.description or "", *(f.value for f in page.fields)])


@pytest.mark.parametrize("language", ["chinese", "english"])
def test_analysis_options_do_not_change_personal_score_help(language):
    analysis = _manual(
        "rating_chart", language, ("song", "difficulty", "detailed", "source")
    )
    assert "source" in analysis
    for mode in ("mixed", "lib", "rec"):
        assert re.search(rf"(?<![a-z]){mode}(?![a-z])", analysis, re.I)
    assert bool(re.search(r"[\u4e00-\u9fff]", analysis)) == (language == "chinese")
    assert "NET" in _manual("song", language)
    for name in ("score", "b50"):
        personal = _manual(name, language)
        assert "NET" in personal
        assert not re.search(r"\b(?:mixed|chunilib|chunirec)\b", personal, re.I)


@pytest.mark.parametrize("heading", ["繁體中文", "English"])
def test_quick_guide_has_chart_examples_and_net_scores(heading):
    path = Path(__file__).resolve().parents[1] / "preview/changes.md"
    guide = path.read_text(encoding="utf-8").split(f"## {heading}\n", 1)[1]
    guide = guide.split("\n## ", 1)[0]
    for command in ("/rating_chart", "/song", "/score", "CHUNITHM-NET"):
        assert command in guide
    for song_id in (2888, 3, 2966):
        assert re.search(rf"(?:id:\s*|#){song_id}(?!\d)", guide, re.I)
    assert "3346" in guide.replace(",", "")
    for mode in ("mixed", "lib", "rec"):
        assert re.search(rf"(?<![a-z]){mode}(?![a-z])", guide, re.I)
    assert not re.search(r"/(?:score|b50)\s+source\s*:", guide, re.I)
