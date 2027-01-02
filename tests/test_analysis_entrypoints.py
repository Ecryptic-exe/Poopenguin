"""Registered /song and /rating_chart callbacks with local public observations."""

import asyncio
from io import BytesIO
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import discord
import pytest
import pytest_asyncio
from PIL import Image

from chuni_penguin.cogs.chunithm.rating_analysis import RatingAnalysisCog
from chuni_penguin.cogs.chunithm.rating_search import RatingSearchCog
from chuni_penguin.cogs.chunithm.search import SearchCog
from chuni_penguin.config import Config
from chuni_penguin.context import PenguinContext
from chuni_penguin.database import Alias, Chart, Song
from chuni_penguin.services.chart_identity import load_catalog
from chuni_penguin.services.tsaibee_statistics import TsaibeeStatistics
from chuni_penguin.ui.entrypoints import configure_entrypoints
from chuni_penguin.ui.panel import session_for
from chuni_penguin.ui.song_details import SongDetailsView
from tests.test_explicit_song_id import ctx as context_fixture
from tests.test_panels import Message, TestContext, assert_rows, interaction
from tests.test_song_variant_discovery import song

base = context_fixture
pytestmark = pytest.mark.asyncio


class Delivery(Message):
    """Collect uploads while the streams are still open."""

    def __init__(self):
        super().__init__(private=False)
        self.uploads = []

    async def edit(self, **payload):
        files = payload.get("attachments", payload.get("files", ()))
        self.uploads.append([(file.filename, file.fp.getvalue()) for file in files])
        return await super().edit(**payload)


@pytest_asyncio.fixture
async def commands(base, monkeypatch):
    bot = base.bot
    bot.http = None
    bot._connection = SimpleNamespace(_command_tree=None)
    bot.tree = discord.app_commands.CommandTree(bot)
    bot.offline = True
    bot.settings = Config.from_mapping({})
    bot.services.utils = bot.utils
    bot.tsaibee_statistics = TsaibeeStatistics(offline=True)
    bot.can_run = AsyncMock(return_value=True)
    bot._before_invoke = bot._after_invoke = None
    prefixes = {}
    bot.get_command = prefixes.get
    bot.add_command = lambda cmd: prefixes.update({cmd.name: cmd})
    catalog = await asyncio.to_thread(load_catalog)
    async with bot.database.read_sessionmaker.begin() as db:
        for song_id in (3, 50, 2880, 2888, 2966):
            raw, _ = catalog.songs[song_id, "MAS"]
            metadata = {
                k: v
                for k, v in raw.items()
                if k not in ("charts", "aliases", "jackets", "release")
            }
            charts = [
                Chart(**{k: v for k, v in row.items() if k != "sdvxin"})
                for row in raw["charts"]
            ]
            db.add(Song(**metadata, charts=charts))
        for song_id in (3, 2888):
            db.add(Alias(alias="same search", song_id=song_id, guild_id=0, owner_id=11))
    await bot.utils.reload_alias_cache()
    cogs = [bot.get_cog("V2Players"), SearchCog(bot), RatingSearchCog(bot)]
    lookup = {cog.qualified_name: cog for cog in cogs}
    bot.get_cog = lookup.get
    rating = RatingAnalysisCog(bot)
    lookup[rating.qualified_name] = rating
    for cog in (*cogs, rating):
        for cmd in cog.get_app_commands():
            bot.tree.add_command(cmd)
        for cmd in cog.get_commands():
            cmd.cog = cog
            bot.add_command(cmd)
            if app_command := getattr(cmd, "app_command", None):
                bot.tree.add_command(app_command, override=True)
    configure_entrypoints(bot)
    monkeypatch.setattr(
        PenguinContext,
        "from_interaction",
        AsyncMock(side_effect=lambda event: event.context),
    )
    opened = []

    async def invoke(name, query, *, locale="zh-TW", **options):
        ctx = TestContext(bot)
        ctx.message = ctx.response = Delivery()
        ctx.command = bot.tree.get_command(name)
        monkeypatch.setattr(ctx, "user_config", base.user_config, raising=False)
        ctx.interaction = click(ctx, locale=locale)
        ctx.interaction.command = ctx.command
        field = "song" if name == "rating_chart" else "query"
        ctx.interaction.namespace = SimpleNamespace(**{field: query, **options})
        opened.append(ctx)
        args = (ctx.command.binding,) if ctx.command.binding is not None else ()
        await ctx.command.callback(*args, ctx.interaction, query, **options)
        return ctx

    yield SimpleNamespace(invoke=invoke, tree=bot.tree, bot=bot)
    for ctx in opened:
        view = session_for(ctx).active_view
        if isinstance(view, SongDetailsView):
            await view.deactivate()
        elif view:
            view.stop()
    base.net.get_personal_bests_on_song.assert_not_awaited()
    bot.database.cookies.get_by_discord_id.assert_not_awaited()


def click(ctx, *, locale=None, owner=11) -> Any:
    event = interaction(ctx, user_id=owner)
    event.locale = locale or ctx.interaction.locale
    event.context = ctx

    async def send(content=None, **payload):
        if payload.get("ephemeral"):
            return None
        return await ctx.message.edit(content=content, **payload)

    event.followup.send = AsyncMock(side_effect=send)
    event.response.send_message = AsyncMock(side_effect=send)
    event.response.edit_message = AsyncMock(side_effect=ctx.message.edit)
    return event


def current(ctx):
    card = ctx.message.payloads[-1]["view"]
    assert isinstance(card, SongDetailsView)
    assert card.message is ctx.message
    assert_rows(card)
    return card


def select_for(view, value):
    return next(
        item
        for item in view.children
        if isinstance(item, discord.ui.Select)
        and value in [opt.value for opt in item.options]
    )


async def select(ctx, value):
    card = current(ctx)
    event = click(ctx)
    assert await card.interaction_check(event)
    control = select_for(card, value)
    assert not control.disabled
    control._values = [value]
    await control.callback(event)
    return event


def body(embed):
    return "\n".join([embed.description or "", *(f.value for f in embed.fields)])


def summary(ctx):
    card = current(ctx)
    payload = ctx.message.payloads[-1]
    embed = payload["embeds"][0]
    selected = [opt.value for opt in select_for(card, "mixed").options if opt.default]
    assert selected == [card.state.analysis_source]
    assert len(embed) <= 6000 and len(embed.fields) <= 25
    assert "song_details:network" not in str(card.to_components())
    return embed


async def test_actual_commands_expose_source_only_for_public_analysis(commands):
    rating = commands.tree.get_command("rating_chart")
    parameters = {p.name: p for p in rating.parameters}
    assert "source" in parameters
    source = parameters["source"]
    assert {option.value for option in source.choices} == {"mixed", "lib", "rec"}
    assert source.default == "mixed" and not source.required
    for name in ("score", "song", "recent", "b50"):
        assert "source" not in {
            p.name for p in commands.tree.get_command(name).parameters
        }


@pytest.mark.parametrize("name", ["song", "rating_chart"])
@pytest.mark.parametrize("present", [False, True])
async def test_explicit_1888_is_never_redirected_to_2888(commands, name, present):
    if present:
        record = song(1888, "Independent", "Fixture")
        record.charts = [Chart(difficulty="MAS", level="12", available=True)]
        async with commands.bot.database.read_sessionmaker.begin() as db:
            db.add(record)
        await commands.bot.utils.reload_alias_cache()
    ctx = await commands.invoke(name, "id:1888")
    payload = ctx.message.payloads[-1]
    if present:
        card = current(ctx)
        assert card.songs[card.state.song_index].id == 1888
        assert "Independent" in payload["embeds"][0].title
    else:
        assert payload.get("content") and not payload.get("embeds")
        assert not isinstance(payload.get("view"), SongDetailsView)
    assert "hyperreality" not in str(payload).casefold()


@pytest.mark.parametrize("locale", ["zh-TW", "en-US"])
async def test_same_chart_same_summary_and_real_png_from_both_entrypoints(
    commands, locale
):
    by_song = await commands.invoke("song", "id:2888", locale=locale)
    await select(by_song, "tab:rating")
    direct = await commands.invoke("rating_chart", "id:2888", locale=locale)
    for ctx in (by_song, direct):
        ctx.interaction.response.defer.assert_awaited_once()
        embed = summary(ctx)
        assert embed.title == "hyperreality · MASTER"
        assert current(ctx).state.analysis_source == "mixed"
        text = str(embed.to_dict()).replace(",", "")
        for needle in ("1650", "7569", "17.00", "17.20"):
            assert needle in text
        ((filename, data),) = ctx.message.uploads[-1]
        assert filename == "rating_2888_MASTER.png"
        assert embed.image.url == "attachment://" + filename
        with Image.open(BytesIO(data)) as image:
            assert image.format == "PNG" and image.width > 400
            image.verify()
    assert summary(by_song).to_dict() == summary(direct).to_dict()
    assert by_song.message.uploads[-1] == direct.message.uploads[-1]


async def press(ctx, action):
    view = current(ctx)
    button = next(
        item
        for item in view.children
        if isinstance(item, discord.ui.Button)
        and item.custom_id == f"song_details:{action}"
    )
    event = click(ctx)
    assert not button.disabled and await view.interaction_check(event)
    await button.callback(event)


async def test_candidate_keeps_english_source_detail_and_difficulty(commands):
    ctx = await commands.invoke(
        "rating_chart",
        "same search",
        source="rec",
        difficulty="EXPERT",
        detailed=True,
        locale="en-US",
    )
    candidates = ctx.message.payloads[-1]["view"]
    menu = select_for(candidates, "2888")
    assert {opt.value for opt in menu.options} == {"3", "2888"}
    before = len(ctx.message.payloads)
    intruder = click(ctx, owner=22)
    assert not await candidates.interaction_check(intruder)
    assert intruder.response.send_message.await_args.kwargs["ephemeral"]
    assert len(ctx.message.payloads) == before
    event = click(ctx, locale="zh-TW")
    menu._values = ["2888"]
    await menu.callback(event)
    event.response.defer.assert_awaited_once()
    assert summary(ctx).title == "hyperreality · EXPERT"
    assert "Chunirec" in summary(ctx).fields[0].name
    assert "Chunilib" not in str(summary(ctx).to_dict())
    assert "1,900" in summary(ctx).fields[0].name
    assert "Focus chart" in [
        getattr(item, "label", None) for item in current(ctx).children
    ]
    await select(ctx, "MAS")
    assert current(ctx).state.tab == "rating_model"
    assert "7,569" in summary(ctx).fields[0].name
    await select(ctx, "lib")
    assert summary(ctx).title == "hyperreality · MASTER"
    assert "1,650" in summary(ctx).fields[0].name
    assert "Chunirec" not in str(summary(ctx).to_dict())
    assert current(ctx).state.tab == "rating_model"
    await press(ctx, "tab:rating")
    await press(ctx, "tab:overview")
    assert current(ctx).state.tab == "overview"
    assert not ctx.message.uploads[-1]
    await select(ctx, "tab:rating")
    assert "Chunilib" in summary(ctx).fields[0].name
    assert current(ctx).state.analysis_source == "lib"
    assert (
        session_for(ctx).route.source == "net" and not session_for(ctx).obsolete_source
    )


async def test_source_choice_has_no_fallback_and_no_data_is_recoverable(commands):
    ctx = await commands.invoke("rating_chart", "id:3", source="rec")
    assert summary(ctx).title.endswith(" · MASTER")
    assert not summary(ctx).fields and not ctx.message.uploads[-1]
    assert "Chunilib" not in str(summary(ctx).to_dict())
    await select(ctx, "lib")
    assert "1,267" in summary(ctx).fields[0].name
    assert ctx.message.uploads[-1][0][0] == "rating_3_MASTER.png"
    await select(ctx, "mixed")
    assert [f.name.split()[0] for f in summary(ctx).fields if "n=" in f.name] == [
        "Chunilib"
    ]
    assert "Chunirec" in body(summary(ctx))
    assert session_for(ctx).route.source == "net"
    empty = await commands.invoke("rating_chart", "id:50")
    assert summary(empty).title.startswith("Sinfonie")
    assert not summary(empty).fields and not empty.message.uploads[-1]
    await select(empty, "rec")
    assert not summary(empty).fields and not empty.message.uploads[-1]
    await press(empty, "tab:overview")
    assert current(empty).state.tab == "overview"
    assert current(empty).songs[0].id == 50


@pytest.mark.parametrize(
    ("key", "expected", "detail"),
    [
        (2966, "2,012", "缺人數"),
        (2880, "5,264", "14.3"),
    ],
)
async def test_expert_limitations_survive_switch_from_master(
    commands, key, expected, detail
):
    ctx = await commands.invoke("song", f"id:{key}")
    await select(ctx, "tab:rating")
    await select(ctx, "rec")
    await select(ctx, "EXP")
    result = summary(ctx)
    assert result.title.endswith(" · EXPERT")
    assert expected in result.fields[0].name
    assert detail in body(result)
    assert "Chunilib" not in str(result.to_dict())
    if key == 2880:
        assert "14.4" in body(result)
    else:
        assert "不提供推估" in body(result)


async def test_mixed_groups_and_estimates_agree_on_the_same_bucket(commands):
    ctx = await commands.invoke("rating_chart", "id:2888")
    await press(ctx, "section:groups")
    assert not ctx.message.uploads[-1]
    await select(ctx, "next_page")
    field = next(f for f in summary(ctx).fields if f.name == "Rating 17.0")
    assert all(
        text in field.value
        for text in ("129", "568", "1,007,173", "1,006,484", "47.29%", "35.39%")
    )
    await press(ctx, "section:estimates")
    await select(ctx, "next_page")
    field = next(f for f in summary(ctx).fields if f.name == "Rating 17.0")
    assert all(text in field.value for text in ("1,007,416", "1,006,879", "1,007,093"))
    assert not ctx.message.uploads[-1]
    await press(ctx, "section:estimates")
    assert current(ctx).state.analysis_section == "summary"
    assert ctx.message.uploads[-1][0][0] == "rating_2888_MASTER.png"


@pytest.mark.parametrize("target", ["difficulty", "song", "timeout"])
async def test_late_master_result_cannot_replace_a_newer_selection(
    commands, monkeypatch, target
):
    from dataclasses import replace

    from chuni_penguin.ui import song_details

    normal = song_details.analyze_chart
    ready, resume = asyncio.Event(), asyncio.Event()

    async def delayed(bot, chart, *, mode, on_partial):
        if (chart.song_id, chart.difficulty) != (2888, "MAS"):
            return await normal(bot, chart, mode=mode, on_partial=on_partial)
        full = await normal(bot, chart, mode=mode)
        await on_partial(replace(full, parts=(full.parts[1],), paired=()))
        ready.set()
        # Some completed work can still return after the user navigates away.
        try:
            await resume.wait()
        except asyncio.CancelledError:
            await resume.wait()
        return full

    monkeypatch.setattr(song_details, "analyze_chart", delayed)
    ctx = await commands.invoke("song", "id:2888")
    pending = asyncio.create_task(select(ctx, "tab:rating"))
    try:
        await asyncio.wait_for(ready.wait(), timeout=12)
        assert "讀取中" in body(summary(ctx))
        assert "Chunirec" in summary(ctx).fields[0].name
        if target == "difficulty":
            await select(ctx, "EXP")
            assert summary(ctx).title == "hyperreality · EXPERT"
            assert ctx.message.uploads[-1][0][0] == "rating_2888_EXPERT.png"
        elif target == "song":
            await change_song(ctx, "id:3")
            assert current(ctx).songs[0].id == 3
            assert "1,267" in summary(ctx).fields[0].name
        else:
            await current(ctx).on_timeout()
            assert ctx.message.payloads[-1]["view"] is None
        count = len(ctx.message.payloads)
    finally:
        resume.set()
        await pending
    assert len(ctx.message.payloads) == count


async def change_song(ctx, query):
    event = await select(ctx, "action:correct")
    if not event.response.send_modal.await_count:
        search = ctx.message.payloads[-1]["view"]
        event = click(ctx)
        await search.retry.callback(event)
    modal = event.response.send_modal.await_args.args[0]
    modal.inputs["query"]._value = query
    try:
        await modal.on_submit(click(ctx))
    finally:
        modal.stop()


async def test_explicit_analysis_source_is_not_an_obsolete_score_filter(commands):
    ctx = await commands.invoke("rating_chart", "id:2888", source="rec", detailed=True)
    assert "7,569" in summary(ctx).fields[0].name
    await change_song(ctx, "id:3")
    assert current(ctx).songs[0].id == 3
    assert current(ctx).state.analysis_source == "rec"
    assert current(ctx).state.tab == "rating_model"
    assert "Chunilib" not in str(summary(ctx).to_dict())
    assert not ctx.message.uploads[-1]
    await select(ctx, "lib")
    assert "1,267" in summary(ctx).fields[0].name


async def test_retry_keeps_selected_source_and_does_not_reuse_timeout(
    commands, monkeypatch
):
    service = commands.bot.tsaibee_statistics
    normal = service.chart
    queries = []

    async def delayed(song_id, difficulty):
        queries.append((song_id, difficulty))
        if len(queries) == 1:
            raise TimeoutError
        return await normal(song_id, difficulty)

    monkeypatch.setattr(service, "chart", delayed)
    ctx = await commands.invoke("rating_chart", "id:3", source="lib")
    card = current(ctx)
    assert "讀取逾時" in body(summary(ctx))
    assert not ctx.message.uploads[-1] and card.retry_page in card.children
    await card.retry_page.callback(click(ctx))
    assert queries == [(3, "MAS"), (3, "MAS")]
    assert "1,267" in summary(ctx).fields[0].name
    assert "Chunirec" not in str(summary(ctx).to_dict())
    assert ctx.message.uploads[-1][0][0] == "rating_3_MASTER.png"
