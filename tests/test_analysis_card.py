"""Verify public analysis cards offline without a Discord client."""

import re
from dataclasses import replace
from threading import get_ident
from types import SimpleNamespace

import pytest

from chuni_penguin.services.analysis_data import AnalysisResult
from chuni_penguin.services.chart_analysis import analyze_chart
from chuni_penguin.services.chart_identity import load_catalog
from chuni_penguin.services.tsaibee_statistics import TsaibeeStatistics
from chuni_penguin.ui import analysis_card
from chuni_penguin.ui.analysis_card import build_analysis_card

pytestmark = pytest.mark.asyncio


@pytest.fixture(scope="module")
def archive():
    return SimpleNamespace(tsaibee_statistics=TsaibeeStatistics(offline=True))


def target(song_id=2888, difficulty="MAS"):
    song, row = load_catalog().songs[song_id, difficulty]
    return SimpleNamespace(song_id=song_id, song=SimpleNamespace(**song), **row)


def visible(card):
    lines = []
    assert card.pages
    for page in card.pages:
        assert 1 <= len(page) <= 10 and sum(map(len, page)) <= 6000
        for embed in page:
            assert len(embed.title or "") <= 256
            assert len(embed.description or "") <= 4096
            assert len(embed.fields) <= 25
            lines.extend([embed.title or "", embed.description or ""])
            for field in embed.fields:
                assert 0 < len(field.name) <= 256 and 0 < len(field.value) <= 1024
                lines.extend([field.name, field.value])
            lines.extend([embed.footer.text or "", embed.author.name or ""])
    return "\n".join(lines).replace(",", "")


@pytest.fixture
def no_image(monkeypatch):
    monkeypatch.setattr(analysis_card, "render_analysis", lambda *args, **kwargs: None)


async def test_summary_and_rates_render_off_thread_with_selected_language(
    archive, monkeypatch
):
    chart = target()
    result = await analyze_chart(archive, chart)
    calls = []

    def render(data, *, language, detailed, kind):
        calls.append((get_ident(), data.mode, language, detailed, kind))
        return b"test-image"

    monkeypatch.setattr(analysis_card, "render_analysis", render)
    for section, kind in (("summary", "auto"), ("rates", "rates")):
        card = await build_analysis_card(
            result, chart, section=section, language="english", detailed=True
        )
        assert card.sections == ("summary", "rates", "groups", "estimates")
        assert len(card.pages) == 1
        assert card.pages[0][0].title == "hyperreality · MASTER"
        assert card.filename == "rating_2888_MASTER.png" and card.image == b"test-image"
        thread, *options = calls.pop()
        assert thread != get_ident() and options == ["mixed", "english", True, kind]
        text = visible(card)
        assert not re.search(r"[\u3400-\u9fff]", text)
        if section == "summary":
            assert all(value in text for value in ("1650", "7569", "17.0", "17.2"))
            assert text.count("2026") >= 2
        else:
            assert all(value in text for value in ("SSS", "AJ", "FC", "%"))


async def test_paged_groups_and_balanced_band_estimates(archive):
    chart = target()
    result = await analyze_chart(archive, chart)
    for section in ("groups", "estimates"):
        card = await build_analysis_card(result, chart, section=section)
        assert card.image is None and len(card.pages) > 1
        text = visible(card)
        assert "17.0" in text and re.search(r"[\u3400-\u9fff]", text)
        (row,) = [
            field.value.replace(",", "")
            for page in card.pages
            for embed in page
            for field in embed.fields
            if "17.0" in field.name
        ]
        if section == "groups":
            for value in (
                "129",
                "568",
                "1007173",
                "1006484",
                "SSS",
                "47.29%",
                "35.39%",
            ):
                assert value in row
        else:
            for value in ("P5", "P10", "P30", "P50", "P70", "1007093"):
                assert value in row


async def test_no_data_and_partial_reply_are_distinct(archive, no_image):
    chart = target()
    empty = AnalysisResult(2888, "MAS", "rec", unavailable={"rec": "missing"})
    card = await build_analysis_card(empty, chart, section="estimates")
    assert card.sections == ("summary",) and len(card.pages) == 1
    assert card.pages[0][0].title == "hyperreality · MASTER"
    assert card.image is None and "1650" not in visible(card)
    result = await analyze_chart(archive, chart, mode="rec")
    partial = replace(result, mode="mixed")
    waiting = await build_analysis_card(partial, chart, pending=True)
    final = await build_analysis_card(
        replace(partial, unavailable={"lib": "timeout"}), chart
    )
    assert visible(waiting) != visible(final)
    for state in (waiting, final):
        assert "7569" in visible(state) and "1650" not in visible(state)


@pytest.mark.parametrize(
    ("mode", "own", "other"), [("lib", "1650", "7569"), ("rec", "7569", "1650")]
)
async def test_image_failure_keeps_single_source_data(
    archive, monkeypatch, mode, own, other
):
    def failed(*args, **kwargs):
        msg = "synthetic renderer failure"
        raise OSError(msg)

    monkeypatch.setattr(analysis_card, "render_analysis", failed)
    chart = target()
    # A cached mixed response must not leak the other provider on a switch.
    result = replace(await analyze_chart(archive, chart), mode=mode)
    summary = await build_analysis_card(result, chart, language="english")
    text = visible(summary)
    assert summary.image is None and own in text and other not in text
    assert "synthetic renderer failure" not in text
    if mode == "rec":
        assert re.search(
            r"(average|mean|avg).{0,12}(unavailable|missing|—)", text, re.I
        )
    estimates = await build_analysis_card(
        result, chart, section="estimates", language="english"
    )
    text = visible(estimates)
    assert "P50" in text and "1007093" not in text
    assert ("Chunirec" if mode == "lib" else "Chunilib") not in text
    assert not re.search(r"[\u3400-\u9fff]", text)


@pytest.mark.parametrize(
    ("song_id", "diff", "mode", "notice"),
    [
        (2765, "MAS", "lib", r"insufficient|not enough|too few|limited"),
        (2880, "EXP", "rec", r"14\.3.*14\.4|14\.4.*14\.3"),
        (
            2966,
            "EXP",
            "rec",
            r"(missing|unknown|unavailable).{0,15}(player|population|count|size)",
        ),
    ],
)
async def test_public_chart_limitations(archive, no_image, song_id, diff, mode, notice):
    chart = target(song_id, diff)
    result = await analyze_chart(archive, chart, mode=mode)
    card = await build_analysis_card(result, chart, language="english")
    text = visible(card)
    assert re.search(notice, text, re.I | re.S)
    if song_id == 2765:
        assert "no personal spread" not in text.lower()
    if diff == "EXP":
        assert card.pages[0][0].title.endswith(" · EXPERT")
        assert card.filename == f"rating_{song_id}_EXPERT.png"
    if song_id == 2966:
        assert "2012" in text and "estimates" not in card.sections


@pytest.mark.parametrize(
    ("song_id", "diff"),
    [
        (2035, "BAS"),
        (2660, "BAS"),
        (2799, "BAS"),
        (2888, "BAS"),
        (2892, "ADV"),
        (2892, "BAS"),
        (2966, "BAS"),
    ],
)
async def test_rec_grade_conflicts_keep_observed_totals(
    archive, no_image, song_id, diff
):
    chart = target(song_id, diff)
    result = await analyze_chart(archive, chart, mode="rec")
    (part,) = result.parts
    assert "mismatched_rank_groups" in part.sample.issues
    card = await build_analysis_card(result, chart, language="english")
    text = visible(card)
    assert str(part.sample.overall.players) in text and "estimates" not in card.sections
    assert re.search(r"grade|rank|tier", text, re.I)
    assert re.search(
        r"conflict|mismatch|inconsisten|disagree|exceed|do not match", text, re.I
    )
