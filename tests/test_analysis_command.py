"""Exercise /rating_chart through the real local index without a running bot."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from chuni_penguin.cogs.chunithm.rating_analysis import RatingAnalysisCog
from chuni_penguin.context import PenguinContext
from chuni_penguin.database import Chart, Song
from chuni_penguin.database.base import Base
from chuni_penguin.ui import rating_chart
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language

pytestmark = pytest.mark.asyncio


def interaction(bot, *, owner=11, locale="en-US"):
    message = SimpleNamespace(edit=AsyncMock(), flags=SimpleNamespace(ephemeral=False))
    response = SimpleNamespace(defer=AsyncMock(), send_message=AsyncMock())
    response.is_done = lambda: bool(
        response.defer.await_count or response.send_message.await_count
    )
    return SimpleNamespace(
        user=SimpleNamespace(id=owner),
        client=bot,
        locale=locale,
        guild_id=33,
        namespace=SimpleNamespace(difficulty="MASTER"),
        message=message,
        response=response,
        followup=SimpleNamespace(send=AsyncMock()),
        edit_original_response=AsyncMock(return_value=message),
    )


@pytest_asyncio.fixture
async def command(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with sessions.begin() as db:
            for sid, title, codes in (
                (2888, "hyperreality", ("EXP", "MAS")),
                (2765, "2888", ("MAS",)),
                (301, "Twins", ("EXP", "MAS")),
                (302, "Twins", ("EXP", "MAS")),
                (303, "Twins", ("MAS",)),
            ):
                db.add(
                    Song(
                        id=sid,
                        title=title,
                        artist=f"Artist {sid}",
                        version="Test",
                        genre="ORIGINAL",
                        chunithm_catcode=0,
                        available=True,
                        removed=False,
                        charts=[
                            Chart(difficulty=c, level="12", available=True)
                            for c in codes
                        ],
                    )
                )

        def external(*args, **kwargs):
            pytest.fail("The optional external catalog must not resolve local NET IDs")

        bot = SimpleNamespace(
            services=SimpleNamespace(
                available=lambda name: name == "rating_analysis",
                rating_analysis=SimpleNamespace(
                    search=SimpleNamespace(exact_matches=external, search=external),
                    get_chart=external,
                ),
            ),
            get_cog=lambda name: None,
            begin_db_read=sessions,
            utils=SimpleNamespace(
                alias_cache={
                    0: [SimpleNamespace(id=1, song_id=2765, alias="id:2888")],
                    33: [SimpleNamespace(id=2, song_id=2888, alias="needle")],
                }
            ),
        )
        starts = []

        async def context(original):
            original.response.defer.assert_awaited_once()
            return SimpleNamespace(bot=bot, author=original.user, interaction=original)

        class Card:
            def __init__(self, ctx, songs, *, initial_tab, difficulty, analysis_source):
                self.ctx = ctx
                self.ids = [s.id for s in songs]
                self.tab = initial_tab
                self.difficulty = difficulty
                self.source = analysis_source

            async def start_analysis(self, click):
                click.response.defer.assert_awaited_once()
                assert self.ctx._song_mode == "browse"
                assert self.search_query == f"id:{self.ids[0]}"
                starts.append((self, click))

        monkeypatch.setattr(PenguinContext, "from_interaction", staticmethod(context))
        monkeypatch.setattr(rating_chart, "SongDetailsView", Card)
        cog = RatingAnalysisCog(bot)
        yield SimpleNamespace(bot=bot, cog=cog, starts=starts, sessions=sessions)
    finally:
        await engine.dispose()


async def invoke(command, query, *, locale="en-US", **kwargs):
    original = interaction(command.bot, locale=locale)

    def checked_read():
        original.response.defer.assert_awaited_once()
        return command.sessions()

    command.bot.begin_db_read = checked_read
    await command.cog.rating_chart.callback(command.cog, original, query, **kwargs)
    original.response.defer.assert_awaited_once()
    return original


@pytest.mark.parametrize("source", ["mixed", "lib", "rec"])
async def test_exact_id_uses_local_catalog_and_chosen_source(command, source):
    original = await invoke(command, "id:2888", source=source)
    [(card, click)] = command.starts
    assert click is original
    assert (card.ids, card.source, card.difficulty, card.tab) == (
        [2888],
        source,
        "MAS",
        "rating",
    )


@pytest.mark.parametrize(("query", "expected"), [("2888", 2765), ("needle", 2888)])
async def test_numeric_title_and_visible_alias_are_text(command, query, expected):
    await invoke(command, query)
    [(card, _)] = command.starts
    assert card.ids == [expected] and card.source == "mixed"


@pytest.mark.parametrize(
    ("query", "options"),
    [
        ("id:2888", {"source": "unknown"}),
        ("id:2888", {"difficulty": "WRONG"}),
        ("id:2888", {"difficulty": "ULTIMA"}),
        ("id:99999", {}),
        ("id:bad", {}),
    ],
)
async def test_invalid_or_missing_target_does_not_open_another_chart(
    command, query, options
):
    original = await invoke(command, query, **options)
    assert not command.starts
    payload = original.edit_original_response.await_args.kwargs
    assert payload.get("content") and not payload.get("view")
    if options.get("difficulty") == "ULTIMA":
        assert "EXPERT" in payload["content"] and "MASTER" in payload["content"]


@pytest.mark.parametrize(
    ("locale", "language"), [("en-US", "english"), ("zh-TW", "chinese")]
)
async def test_candidate_preserves_filters_and_original_language(
    command, locale, language
):
    original = await invoke(
        command,
        "Twins",
        locale=locale,
        difficulty="EXPERT",
        source="rec",
        detailed=True,
    )
    chooser = original.edit_original_response.await_args.kwargs["view"]
    assert not command.starts
    assert {o.value for o in chooser.select.options} == {"301", "302"}
    assert any("\u4e00" <= c <= "\u9fff" for c in chooser.select.placeholder) == (
        language == "chinese"
    )
    stranger = interaction(command.bot, owner=12)
    assert not await chooser.interaction_check(stranger)
    assert stranger.response.send_message.await_args.kwargs["ephemeral"]
    assert not command.starts
    click = interaction(command.bot, locale="zh-TW" if locale == "en-US" else "en-US")
    assert await chooser.interaction_check(click)

    def after_defer():
        click.response.defer.assert_awaited_once()
        return command.sessions()

    command.bot.begin_db_read = after_defer
    chooser.select._values = ["302"]
    await chooser.select.callback(click)
    [(card, started)] = command.starts
    assert started is click
    assert get_chunithm_language(card.ctx) == language
    assert (card.ids, card.source, card.difficulty, card.tab) == (
        [302],
        "rec",
        "EXP",
        "rating_model",
    )


async def test_expired_candidate_cannot_start_analysis(command):
    original = await invoke(command, "Twins")
    chooser = original.edit_original_response.await_args.kwargs["view"]
    await chooser.on_timeout()
    click = interaction(command.bot)
    assert not await chooser.interaction_check(click)
    assert click.response.send_message.await_args.kwargs["ephemeral"]
    assert not command.starts


async def test_autocomplete_preserves_local_id_and_disambiguates_titles(command):
    click = interaction(command.bot)
    choices = await command.cog.complete_song(click, "id:02888")
    assert [choice.value for choice in choices] == ["id:2888"]
    click.namespace.difficulty = "EXPERT"
    choices = await command.cog.complete_song(click, "Twins")
    assert {choice.value for choice in choices} == {"id:301", "id:302"}
    assert len({choice.name for choice in choices}) == 2


async def test_chart_removed_after_choice_does_not_open_master_instead(command):
    original = await invoke(command, "Twins", difficulty="EXPERT")
    chooser = original.edit_original_response.await_args.kwargs["view"]
    async with command.sessions.begin() as db:
        await db.execute(
            delete(Chart).where(Chart.song_id == 302, Chart.difficulty == "EXP")
        )
    click = interaction(command.bot)
    assert await chooser.interaction_check(click)
    chooser.select._values = ["302"]
    await chooser.select.callback(click)
    click.response.defer.assert_awaited_once()
    assert not command.starts
    assert click.edit_original_response.await_args.kwargs.get("content")
