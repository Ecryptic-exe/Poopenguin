"""Exercise the player-facing local catalog and public archives without a bot."""

from types import SimpleNamespace

import discord
import pytest
import pytest_asyncio

from chuni_penguin.cogs.chunithm.rating_analysis import RatingAnalysisCog
from chuni_penguin.cogs.chunithm.rating_search import RatingSearchCog
from chuni_penguin.database import Chart, Song
from chuni_penguin.services.catalog import CachedAlias
from chuni_penguin.services.chart_identity import load_catalog
from chuni_penguin.services.tsaibee_statistics import TsaibeeStatistics
from chuni_penguin.ui.song_details import SongDetailsView
from tests.test_explicit_song_id import ctx as memory_fixture
from tests.test_panels import Message, assert_rows, interaction

memory_ctx = memory_fixture


class Reply(Message):
    async def edit(self, content=None, **kwargs):
        # Discord closes the file on return. Capture the delivered bytes here.
        files = kwargs.get("attachments") or kwargs.get("files") or []
        self.uploads = [(f.filename, f.fp.getvalue()) for f in files]
        return await super().edit(content=content, **kwargs)


@pytest_asyncio.fixture
async def ctx(memory_ctx):
    context = memory_ctx
    bot = context.bot

    async def add(item):
        async with bot.database.read_sessionmaker.begin() as db:
            db.add(item)
        await bot.utils.reload_alias_cache()

    bot.database.writer = SimpleNamespace(add=add)
    bot.tsaibee_statistics = TsaibeeStatistics(offline=True)
    await add(
        Song(
            id=900000001,
            title="Offline fixture",
            artist="Fixture",
            genre="ORIGINAL",
            version="X-VERSE-X",
            chunithm_catcode=0,
            available=True,
            removed=False,
            charts=[
                Chart(difficulty="MAS", level="14", const=14, available=True),
                Chart(difficulty="ULT", level="14+", const=14.5, available=True),
            ],
        )
    )
    context.response = context.message = Reply()
    context.rating = RatingAnalysisCog(bot)
    context.command = context.rating.rating_chart
    yield context
    context.net.get_personal_bests_on_song.assert_not_awaited()


def click_for(ctx, locale="en-US", *, user_id=11):
    click = interaction(ctx, user_id=user_id)
    click.locale = locale
    click.command = ctx.command
    click.response.send_message.side_effect = ctx.message.edit
    click.followup.send.side_effect = ctx.message.edit
    return click


async def request_chart(ctx, query, difficulty="MASTER", *, locale="en-US", **options):
    click = ctx.interaction = click_for(ctx, locale)
    await ctx.rating.rating_chart.callback(
        ctx.rating, click, query, difficulty, **options
    )
    click.response.defer.assert_awaited_once()
    return ctx.message.payloads[-1]


def assert_card(reply, song_id, difficulty, source, *, detailed=False):
    view = reply["view"]
    assert isinstance(view, SongDetailsView)
    assert view.songs[view.state.song_index].id == song_id
    assert view.state.difficulty == difficulty
    assert view.state.tab == ("rating_model" if detailed else "rating")
    assert view.state.analysis_source == source
    assert view.state.analysis_section == "summary"
    select = next(
        item
        for item in view.children
        if item.custom_id == "song_details:analysis_source"
    )
    assert {o.value for o in select.options} == {"mixed", "lib", "rec"}
    assert [o.value for o in select.options if o.default] == [source]
    assert_rows(view)
    return reply["embeds"][0]


@pytest.mark.asyncio
async def test_rating_search_works_from_local_catalog_without_a_provider(ctx):
    search = RatingSearchCog(ctx.bot)
    click = click_for(ctx)
    await search.song_search.callback(search, click, "fixture")
    reply = click.response.send_message.call_args
    assert "Offline fixture" in reply.args[0]
    assert "MASTER" in reply.args[0] and "ULTIMA" in reply.args[0]
    assert "BASIC" not in reply.args[0]
    assert "id:900000001" in reply.args[0]
    assert reply.kwargs["ephemeral"]
    assert (
        reply.kwargs["allowed_mentions"].to_dict()
        == discord.AllowedMentions.none().to_dict()
    )
    view = reply.kwargs["view"]
    assert_rows(view)
    choices = next(c for c in view.children if c.custom_id == "song_lookup:select")
    assert choices.options[0].value == "900000001"
    view.stop()


@pytest.mark.asyncio
async def test_second_page_ids_are_stable_when_copied_to_analysis(ctx):
    keys = {str(i) for i in range(4810, 4818)}
    async with ctx.bot.database.read_sessionmaker.begin() as db:
        for key in sorted(keys):
            db.add(
                Song(
                    id=int(key),
                    title="Paired tracks",
                    artist=f"Artist {key}",
                    genre="ORIGINAL",
                    version="X-VERSE",
                    chunithm_catcode=0,
                    available=True,
                    removed=False,
                    charts=[
                        Chart(difficulty="MAS", level="13", const=13.0, available=True)
                    ],
                )
            )
    await ctx.bot.utils.reload_alias_cache()
    search = RatingSearchCog(ctx.bot)
    first = click_for(ctx)
    first.command = search.song_search
    await search.song_search.callback(search, first, "Paired tracks")
    reply = first.response.send_message.await_args
    assert reply.kwargs["ephemeral"]
    view = reply.kwargs["view"]
    assert_rows(view)
    menu = next(c for c in view.children if c.custom_id == "song_lookup:select")
    shown = {option.value for option in menu.options}
    assert 1 <= len(shown) <= 5 and shown < keys
    assert all(f"`id:{key}`" in reply.args[0] for key in shown)

    event = click_for(ctx)
    await next(c for c in view.children if c.custom_id == "song_lookup:next").callback(
        event
    )
    changed = event.response.edit_message.await_args.kwargs
    page = changed["view"]
    assert_rows(page)
    select = next(c for c in page.children if c.custom_id == "song_lookup:select")
    remaining = {o.value for o in select.options}
    assert shown.isdisjoint(remaining) and shown | remaining == keys
    for key in remaining:
        assert f"`id:{key}`" in changed["content"]
    page.stop()
    key = select.options[-1].value
    result = await request_chart(ctx, f"id:{key}", source="rec")
    assert_card(result, int(key), "MAS", "rec")
    await result["view"].deactivate()


@pytest.mark.asyncio
async def test_autocomplete_picks_only_that_guilds_aliases_and_difficulties(ctx):
    click = click_for(ctx)
    click.namespace = SimpleNamespace(difficulty="MASTER")
    click.guild_id = 314
    alias = CachedAlias(7, "東京遊戲", "Offline fixture", 900000001, 314)
    ctx.bot.utils.alias_cache[314] = [alias]
    choices = await ctx.rating.complete_song(click, "東京遊")
    assert [(c.name, c.value) for c in choices] == [("Offline fixture", "id:900000001")]
    click.guild_id = 315
    assert not await ctx.rating.complete_song(click, "東京遊")
    click.guild_id = 314
    click.namespace.difficulty = "EXPERT"
    assert not await ctx.rating.complete_song(click, "東京遊")
    assert not ctx.message.payloads
    click = ctx.interaction = click_for(ctx, "zh-TW")
    click.guild_id = 314
    await ctx.rating.rating_chart.callback(ctx.rating, click, "東京遊戲", source="rec")
    result = ctx.message.payloads[-1]
    assert_card(result, 900000001, "MAS", "rec")
    await result["view"].deactivate()


async def add_bbk(ctx, *, artist="nora2r"):
    await ctx.bot.database.writer.add(
        Song(
            id=3,
            title="B.B.K.K.B.K.K.",
            artist=artist,
            genre="VARIETY",
            version="CHUNITHM",
            chunithm_catcode=3,
            available=True,
            removed=False,
            charts=[
                Chart(difficulty="MAS", level="13", available=True),
                Chart(difficulty="EXP", level="10", available=True),
            ],
        )
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("difficulty", "short", "locale", "population"),
    [("MASTER", "MAS", "zh-TW", "1,267"), ("EXPERT", "EXP", "en-US", "820")],
)
async def test_lib_rates_use_the_exact_difficulty_and_localized_controls(
    ctx, difficulty, short, locale, population
):
    await add_bbk(ctx)
    reply = await request_chart(ctx, "id:3", difficulty, locale=locale, source="lib")
    embed = assert_card(reply, 3, short, "lib")
    assert embed.title == f"B.B.K.K.B.K.K. · {difficulty}"
    assert population in str(embed.to_dict())
    source_menu = next(
        item
        for item in reply["view"].children
        if item.custom_id == "song_details:analysis_source"
    )
    mixed = next(o for o in source_menu.options if o.value == "mixed")
    assert mixed.label == ("Both sources" if locale == "en-US" else "兩站比較")
    assert embed.image.url == f"attachment://rating_3_{difficulty}.png"
    name, image = ctx.message.uploads[0]
    assert name == f"rating_3_{difficulty}.png" and image.startswith(b"\x89PNG")
    await reply["view"].deactivate()


@pytest.mark.asyncio
@pytest.mark.parametrize("source", ["mixed", "lib", "rec"])
async def test_actual_analysis_uses_selected_archive_and_original_sample_sizes(
    ctx, source
):
    raw, chart = load_catalog().songs[2888, "MAS"]
    song = Song(
        **{
            k: raw[k]
            for k in (
                "id",
                "title",
                "artist",
                "genre",
                "version",
                "chunithm_catcode",
                "chunirec_id",
                "available",
                "removed",
            )
        }
    )
    song.charts = [Chart(**{k: v for k, v in chart.items() if k != "sdvxin"})]
    await ctx.bot.database.writer.add(song)
    options = {} if source == "mixed" else {"source": source}
    reply = await request_chart(ctx, "id:2888", **options)
    embed = assert_card(reply, 2888, "MAS", source)
    assert embed.title == "hyperreality · MASTER"
    samples = [field.name for field in embed.fields if "n=" in field.name]
    names = {
        "lib": "Chunilib · n=1,650 · 2026-10-30",
        "rec": "Chunirec · n=7,569 · 2026-10-04",
    }
    assert samples == (list(names.values()) if source == "mixed" else [names[source]])
    assert embed.image.url == "attachment://rating_2888_MASTER.png"
    assert ctx.message.uploads[0][1].startswith(b"\x89PNG")
    await reply["view"].deactivate()


@pytest.mark.asyncio
async def test_rating_never_uses_statistics_for_a_different_artist(ctx):
    await add_bbk(ctx, artist="Another artist")
    reply = await request_chart(ctx, "id:3", locale="zh-TW", source="lib")
    embed = assert_card(reply, 3, "MAS", "lib")
    assert "1,267" not in str(embed.to_dict())
    assert "譜面對應不符" in embed.description
    assert not ctx.message.uploads and not embed.image.url
    await reply["view"].deactivate()


@pytest.mark.asyncio
async def test_fuzzy_choice_waits_for_the_owner_and_keeps_the_requested_view(ctx):
    await add_bbk(ctx)
    initial = await request_chart(ctx, "id:3", "EXPERT", source="lib")
    focused = ctx.message.uploads[0][1]
    await initial["view"].deactivate()
    reply = await request_chart(ctx, "B.B.K", "EXPERT", source="lib", detailed=True)
    choice = reply["view"]
    assert not ctx.message.uploads
    select = next(
        item for item in choice.children if isinstance(item, discord.ui.Select)
    )
    assert select.options[0].label == "B.B.K.K.B.K.K."
    other = click_for(ctx, user_id=44)
    other.response.send_message.side_effect = None
    assert not await choice.interaction_check(other)
    assert other.response.send_message.call_args.kwargs["ephemeral"]
    selected = click_for(ctx, "zh-TW")
    assert await choice.interaction_check(selected)
    select._values = [select.options[0].value]
    await select.callback(selected)
    selected.response.defer.assert_awaited_once()
    result = ctx.message.payloads[-1]
    embed = assert_card(result, 3, "EXP", "lib", detailed=True)
    assert embed.title == "B.B.K.K.B.K.K. · EXPERT"
    assert "820" in str(embed.to_dict()) and "1,267" not in str(embed.to_dict())
    assert ctx.message.uploads[0][0] == "rating_3_EXPERT.png"
    assert ctx.message.uploads[0][1] != focused
    assert "Both sources" in str(result["view"].to_components())
    await result["view"].deactivate()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("locale", "label"), [("en-US", "Available difficulties"), ("zh-TW", "可選難度")]
)
async def test_explicit_unknown_chart_never_substitutes_other_difficulties(
    ctx, locale, label
):
    reply = await request_chart(ctx, "id:900000001", "EXPERT", locale=locale)
    text = reply["content"]
    assert label in text and "MASTER" in text and "ULTIMA" in text
    assert not ctx.message.uploads and not reply.get("view")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "key", "short"),
    [("1", 2254, "MAS"), ("id:0", 0, "MAS"), ("id:900000001", 900000001, "ULT")],
)
async def test_missing_archive_keeps_id_difficulty_and_source_controls(
    ctx, query, key, short
):
    reply = await request_chart(
        ctx, query, "MASTER" if short == "MAS" else "ULTIMA", source="rec"
    )
    embed = assert_card(reply, key, short, "rec")
    assert embed.title and not embed.image.url and not ctx.message.uploads
    assert "Chunirec" in embed.description and "Chunilib" not in embed.description
    await reply["view"].deactivate()


@pytest.mark.asyncio
async def test_same_title_and_expired_choice_do_not_change_song(ctx):
    await ctx.bot.database.writer.add(
        Song(
            id=900000002,
            title="Offline fixture",
            artist="Another artist",
            genre="ORIGINAL",
            version="X-VERSE-X",
            chunithm_catcode=0,
            available=True,
            removed=False,
            charts=[Chart(difficulty="MAS", level="13", const=13.0, available=True)],
        )
    )
    reply = await request_chart(ctx, "Offline fixture", source="rec")
    choice = reply["view"]
    selector = choice.select
    assert {option.value for option in selector.options} == {"900000001", "900000002"}
    assert all("#" + option.value in option.description for option in selector.options)
    selector._values = ["900000002"]
    await selector.callback(click_for(ctx))
    result = ctx.message.payloads[-1]
    assert_card(result, 900000002, "MAS", "rec")
    late = click_for(ctx)
    late.response.send_message.side_effect = None
    selector._values = ["900000001"]
    await selector.callback(late)
    assert late.response.send_message.call_args.kwargs["ephemeral"]
    assert ctx.message.payloads[-1] is result
    await result["view"].deactivate()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "source", "notice"),
    [
        ("id:1", "mixed", "No matches"),
        ("id:1bad", "lib", "No matches"),
        ("1", "net", "source"),
    ],
)
async def test_invalid_reference_or_source_never_opens_a_neighbour(
    ctx, query, source, notice
):
    reply = await request_chart(ctx, query, source=source)
    assert notice in reply["content"]
    assert not reply.get("view") and not ctx.message.uploads


def test_rating_signals_in_english_preserve_numeric_ranges():
    from chuni_penguin.ui.rating_chart import rating_summary

    # Keep the exact punctuation produced by the vendored compact_lines formatter.
    lines = [
        "個人差：大（明顯）13.12–13.50；相對特化：有傾向（估計）14.50–14.75",  # noqa: RUF001
        "吃分：P30（估計）14.00–14.25、15.00–15.50 等3段",  # noqa: RUF001
    ]
    summary = rating_summary("english", {"numeric_summary": {"compact_lines": lines}})
    assert summary == (
        "Player spread · large (clear) 13.12–13.50 · Specialization · moderate (estimated) 14.50–14.75\n"  # noqa: RUF001
        "Rating advantage · P30 (estimated) 14.00–14.25, 15.00–15.50 (3 intervals)"  # noqa: RUF001
    )
