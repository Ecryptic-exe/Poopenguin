"""The same chart identity must back every public reference, including /songs."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from chuni_penguin.config import Config, use_config
from chuni_penguin.database import Chart, Course, CourseTrack, SdvxinChartView, Song
from chuni_penguin.database.base import Base
from chuni_penguin.services.chart_identity import load_catalog
from chuni_penguin.types import CourseClass
from chuni_penguin.ui.components.chart_card_embed import ChartCardEmbed
from chuni_penguin.ui.courses import CourseListView, CourseViewSongsButton, format_chart
from chuni_penguin.ui.song_info import SongInfoEmbed, SongInfoPageSource
from chuni_penguin.ui.songlist import SonglistPageSource
from chuni_penguin.web.routes import _get_songlist

ROOT = "https://sdvx.in/chunithm/_/viewer.php?id="
VIDEO = "https://www.youtube.com/results?"
pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def settings():
    with use_config(Config.from_mapping({})):
        yield


def chart_for(song_id, difficulty, view_id, end=""):
    song, raw = load_catalog().songs[song_id, difficulty]
    # Use independent ORM objects, never edit a shared catalog or a stored mapping.
    return Chart(
        song_id=song_id,
        song=Song(
            id=song_id,
            title=song["title"],
            artist=song["artist"],
            genre=song["genre"],
            version=song["version"],
            bpm=song["bpm"],
            available=True,
            removed=False,
            chunithm_catcode=1,
            aliases=[],
        ),
        sdvxin_chart_view=SdvxinChartView(
            song_id=song_id, difficulty=difficulty, id=view_id, end_index=end
        )
        if view_id is not None
        else None,
        **{key: value for key, value in raw.items() if key != "sdvxin"},
    )


async def references(chart):
    page = await SonglistPageSource([chart], per_page=15).format_page(
        SimpleNamespace(current_page=1), [chart]
    )
    assert isinstance(page, dict) and "16. " in page["embed"].description
    info = SongInfoEmbed(chart.song, [chart], detailed=True, language="english")
    card = ChartCardEmbed(chart, language="english")
    assert card.title == info.title == chart.song.title
    assert chart.level in info.description and chart.level in card.fields[1].value
    assert str(chart.maxcombo) in info.description
    course = format_chart(chart)
    assert f"BPM: {chart.song.bpm}" in course and f"CHAIN: {chart.maxcombo}" in course
    assert VIDEO in course
    return course, info.description, card.fields[1].value, page["embed"].description


@pytest.mark.parametrize(
    ("song_id", "difficulty", "view_id", "expected"),
    [
        (120, "MAS", "01105", "01105&diff=mst"),
        (2765, "MAS", None, "10071&diff=mst"),
        (3, "ULT", "01046", "01046&diff=ult"),
        (8000, "WE", "008", "008&diff=we"),
    ],
)
async def test_verified_links_survive_in_course_songlist_and_card(
    song_id, difficulty, view_id, expected
):
    for text in await references(chart_for(song_id, difficulty, view_id)):
        assert f"({ROOT}{expected})" in text
        assert ".htm)" not in text and "](None)" not in text


@pytest.mark.parametrize(
    "reason",
    ["wrong_song", "wrong_tier", "incomplete", "unpublished", "archive", "malformed"],
)
async def test_unverified_or_unrepresentable_views_never_make_a_link(reason):
    chart = chart_for(120, "MAS", "01105")
    assert chart.sdvxin_chart_view is not None
    if reason == "wrong_song":
        chart.sdvxin_chart_view.id = "01039"
    elif reason == "wrong_tier":
        chart.sdvxin_chart_view.difficulty = "EXP"
    elif reason == "incomplete":
        chart.song.artist = ""
    elif reason == "unpublished":
        chart = chart_for(2765, "BAS", "10071")
    elif reason == "archive":
        chart = chart_for(8306, "WE", "01052", "2")
    else:
        chart.sdvxin_chart_view.id = "01105&diff=exp"
    for text in await references(chart):
        assert "sdvx.in" not in text and "](None)" not in text
        assert VIDEO in text


async def test_song_info_does_not_link_a_different_parent_song():
    shown = chart_for(120, "MAS", "01105").song
    other = chart_for(2765, "MAS", "10071")
    body = SongInfoEmbed(shown, [other], language="english").description
    assert "sdvx.in" not in body and VIDEO in body
    assert shown.artist in body


async def test_random_course_validates_each_choice_and_keeps_video_fallbacks():
    good = chart_for(120, "MAS", "01105")
    archived = chart_for(8306, "WE", "01052", "2")
    wrong = chart_for(2765, "MAS", "01105")
    course = Course(
        id=1,
        name="Fixture",
        version="TEST",
        cls=CourseClass.i,
        life=100,
        recovery_life=0,
        damage_miss=1,
        damage_attack=0,
        damage_justice=0,
        damage_jcrit=0,
        is_duplicate_track_allowed=True,
        tracks={1: CourseTrack(track=1, charts=[good, archived, wrong])},
    )
    view = CourseListView(SimpleNamespace(), [["TEST"]], repository=Mock())
    view.edit_message = AsyncMock()
    try:
        await view._display_courses(Mock(), "TEST", course.cls, [course])
        button = next(
            c for c in view.walk_children() if isinstance(c, CourseViewSongsButton)
        )
        await button.callback(Mock())
        text = str(view.to_components())
        assert text.count(ROOT) == 1 and "01105&diff=mst" in text
        assert text.count(VIDEO) == 2 and "01052" not in text and "](None)" not in text
        for item in (good, archived, wrong):
            assert item.song.title in text
    finally:
        view.stop()


async def test_detached_pages_and_web_list_keep_verified_identity_and_unrelated_fields():
    rows = [
        chart_for(120, "MAS", "01105"),
        chart_for(2765, "MAS", "01105"),
        chart_for(3, "ULT", None),
        chart_for(8306, "WE", "01052", "2"),
    ]
    engine = create_async_engine("sqlite+aiosqlite://")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions.begin() as session:
            session.add_all(rows)
        bot = SimpleNamespace(begin_db_read=sessions)
        menu = SimpleNamespace(
            ctx=SimpleNamespace(bot=bot, locale="en-US"),
            clear_items=Mock(),
            fill_items=Mock(),
            add_item=Mock(),
        )
        _, songs = await _get_songlist(bot)
        exported = {s["id"]: s for s in songs}
        expected = {
            120: ROOT + "01105&diff=mst",
            3: ROOT + "01046&diff=ult",
            2765: None,
            8306: None,
        }
        assert set(exported) == expected.keys()
        for row in rows:
            song = row.song
            data = exported[row.song_id]
            (chart,) = data["charts"]
            assert data["title"] == song.title and data["artist"] == song.artist
            assert chart["difficulty"] == row.difficulty
            assert chart["notecounts"]["total"] == row.maxcombo
            assert chart["sdvxin_url"] == expected[row.song_id]
            result = await SongInfoPageSource([song], detailed=False).format_page(
                menu, [song]
            )
            assert isinstance(result, dict)
            text = result["embeds"][0].description
            assert (expected[row.song_id] or VIDEO) in text
            assert "](None)" not in text
            if expected[row.song_id] is None:
                assert "sdvx.in" not in text
    finally:
        await engine.dispose()
