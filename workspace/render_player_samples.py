"""Refresh the gallery from local component code and wholly fictional account data."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from chuni_penguin.config import Config, use_config

ROOT = Path(__file__).resolve().parents[1]
PAGE = ROOT / "preview/index.html"


def context(bot, language, command, *, private=False):
    locale = "zh-TW" if language == "chinese" else "en-US"
    person = SimpleNamespace(id=11, display_name="Mira")
    message = SimpleNamespace(id=1, flags=SimpleNamespace(ephemeral=private))
    return SimpleNamespace(
        bot=bot,
        guild=None,
        author=person,
        user=person,
        command=SimpleNamespace(qualified_name=command),
        interaction=SimpleNamespace(locale=locale, user=person, message=message),
        _panel_private=private,
        response=message,
        message=message,
        user_config=SimpleNamespace(privacy_mode=True, synthesis_alt_jacket=None),
        respond_or_edit=AsyncMock(return_value=message),
    )


def visible_time(match):
    when = datetime.fromtimestamp(int(match.group(1)), UTC)
    return when.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")


def capture(view, payload, *, private=False, file=None):
    seen = []
    for row in view.to_components():
        for item in row["components"]:
            code = item.get("custom_id", "")
            if code and code == getattr(
                getattr(view, "mirror_button", None), "custom_id", None
            ):
                item["preview_action"] = "action:mirror"
            elif code and code == getattr(
                getattr(view, "correct_song", None), "custom_id", None
            ):
                item["preview_action"] = "action:correct"
            if re.fullmatch("[a-f0-9]{32}", code):
                item.pop("custom_id")
        seen.append(row)
    embeds = []
    for card in payload.get("embeds") or (
        [payload["embed"]] if "embed" in payload else []
    ):
        raw = card.to_dict()
        # Preview artwork is a local illustration, never a borrowed chart URL.
        raw.pop("url", None)
        raw.pop("thumbnail", None)
        raw.pop("timestamp", None)
        for key in ("author", "footer"):
            if key in raw:
                raw[key].pop("icon_url", None)
        for part in raw.get("fields", []):
            part["value"] = re.sub(
                r"<t:([0-9]+):[a-zA-Z]>", visible_time, part["value"]
            )
        embeds.append(raw)
    return {
        "embeds": embeds,
        "content": payload.get("content") or "",
        "components": seen,
        "private": private,
        "file": file,
    }


def field_preview(modal, field, label):
    try:
        return {
            "title": modal.title,
            "label": label,
            "default": field.default or "",
            "limit": field.max_length,
        }
    finally:
        modal.stop()


async def requery(view):
    source = view.ctx.interaction
    source.response = SimpleNamespace(send_modal=AsyncMock())
    await view.correct_song.callback(source)
    modal = source.response.send_modal.await_args.args[0]
    field = modal.inputs["query"]
    return field_preview(modal, field, field.to_component_dict()["label"])


async def accounts(samples):
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from chuni_penguin.database import Cookie, PlayerSource
    from chuni_penguin.services.net_session import record_net_login
    from chuni_penguin.types import RatingSystem, RatingType
    from chuni_penguin.ui.panel import show_account, show_panel

    session = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with session.begin() as db:
            for model in (Cookie, PlayerSource):
                await db.run_sync(model.__table__.create)
        read = async_sessionmaker(session)
        users = SimpleNamespace(
            fetch_user_config=AsyncMock(return_value=SimpleNamespace(privacy_mode=True))
        )
        bot = SimpleNamespace(
            begin_db_read=read,
            database=SimpleNamespace(),
            services=SimpleNamespace(users=users),
        )
        for connected in (False, True):
            if connected:
                dummy = "#LWP-Cookies-2.0 preview-only"
                async with read.begin() as db:
                    db.add(Cookie(discord_id=11, cookie=dummy))
                    db.add(
                        PlayerSource(
                            discord_id=11,
                            source="net",
                            status="synced",
                            synced_at="2027-01-02T13:20:00+08:00",
                        )
                    )
                record_net_login(
                    bot.database,
                    11,
                    dummy,
                    SimpleNamespace(
                        username="Mira",
                        rating_systems=[
                            RatingSystem(type=RatingType.in_game, value=16.7)
                        ],
                    ),
                )
            for language, archive in samples.items():
                ctx = context(bot, language, "account", private=True)
                card = await show_account(ctx)
                key = "account-linked" if connected else "account"
                archive[key] = capture(
                    card, ctx.respond_or_edit.await_args.kwargs, private=True
                )
                card.stop()
                if connected:
                    panel = await show_panel(ctx, "account_settings")
                    archive["account-settings"] = capture(
                        panel, ctx.respond_or_edit.await_args.kwargs, private=True
                    )
                    panel.stop()
    finally:
        await session.dispose()


async def songs(samples):
    import discord

    from chuni_penguin.database import Alias, Chart, Song
    from chuni_penguin.services.song_details import SongScores
    from chuni_penguin.services.tsaibee_statistics import TsaibeeStatistics
    from chuni_penguin.types import Chart as PlayedChart
    from chuni_penguin.types import ClearLamp, ComboLamp, Difficulty, PersonalBest
    from chuni_penguin.types import Song as PlayedSong
    from chuni_penguin.ui.song_details import (
        SongDetailsPage,
        SongDetailsState,
        SongDetailsView,
    )

    song = Song(
        id=900000001,
        title="Skyline Arcade",
        artist="Aster Vale",
        version="X-VERSE",
        bpm=180,
        genre="ORIGINAL",
        release="2026-10-08",
        duration=123000,
        available=True,
        removed=False,
        aliases=[Alias(alias="Skyarc", guild_id=0, owner_id=11)],
    )
    difficulties = (
        ("BAS", "4", 4.0),
        ("ADV", "8", 8.2),
        ("EXP", "12+", 12.6),
        ("MAS", "14+", 14.7),
        ("ULT", "15", 15.0),
    )
    song.charts = [
        Chart(
            song_id=song.id,
            difficulty=d,
            level=level,
            const=value,
            maxcombo=1200,
            available=True,
            tap=660,
            hold=120,
            slide=220,
            air=170,
            flick=30,
            charter="Aster",
            sdvxin_chart_view=None,
        )
        for d, level, value in difficulties
    ]
    records = [
        PersonalBest(
            song=PlayedSong(id=song.id, title=song.title, jacket_url=""),
            chart=PlayedChart(
                difficulty=Difficulty(d),
                level=level,
                internal_level=value,
                max_combo=1200,
            ),
            score=1007500,
            clear_lamp=ClearLamp.clear,
            combo_lamp=ComboLamp.full_combo,
            max_combo=1200,
            rating=Decimal(str(value)) + 2,
            overpower=Decimal("84.00"),
        )
        for d, level, value in difficulties
    ]
    bot = SimpleNamespace(tsaibee_statistics=TsaibeeStatistics(offline=True))
    for language, archive in samples.items():
        for stale in list(archive):
            if (
                stale.startswith(("song_search", "result-", "rating-", "mixed"))
                or stale == "rating"
            ):
                del archive[stale]
        for d, _, _ in difficulties:
            suffix = "" if d == "MAS" else "-" + d
            for key, tab in (
                ("song", "overview"),
                ("notes", "chart"),
                ("scores", "scores"),
                ("borders", "borders"),
                ("chart-song", "view"),
                ("mirror", "view"),
                ("chart", "view"),
                ("direct-mirror", "view"),
                ("score", "scores"),
                ("score-song", "overview"),
            ):
                if suffix and key in ("chart", "direct-mirror"):
                    continue
                mirrored = key in ("mirror", "direct-mirror")
                personal = key in ("scores", "score", "score-song")
                ctx = context(
                    bot, language, "score" if personal else "song", private=personal
                )
                ctx._song_mode = (
                    "direct" if key in ("chart", "direct-mirror", "score") else "browse"
                )
                view = SongDetailsView(
                    ctx, [song], initial_tab=tab, difficulty=d, mirror=mirrored
                )
                view.search_query = song.title
                view.data.charts = AsyncMock(return_value=song.charts)
                view.data.scores = AsyncMock(return_value=SongScores("NET", records))
                file = None
                try:
                    if tab == "view":
                        # Fictional artwork is retained from the original demo only.
                        file = "mirror.jpg" if mirrored else "chart.jpg"
                        embed = discord.Embed(title=song.title)
                        if mirrored:
                            embed.set_footer(text="MIRROR")
                        embed.set_image(url="attachment://chart.jpg")
                        rendered = SongDetailsPage(
                            SongDetailsState(tab="view", difficulty=d, mirror=mirrored),
                            song.charts,
                            [[embed]],
                            can_mirror=True,
                        )
                    else:
                        rendered = await view.render(view.state)
                    payload = view._kwargs(rendered, editing=False)
                    archive[key + suffix] = capture(
                        view, payload, private=personal, file=file
                    )
                    archive[key + suffix]["form"] = await requery(view)
                finally:
                    await view.deactivate()
        for key in ("compare", "dailyupdate", "login", "b50", "recent"):
            if key in archive:
                archive[key]["private"] = True


async def search_pages(samples):
    """Exercise the real select, pager and detail view with a small public index."""
    from chuni_penguin.services.chart_identity import load_catalog
    from chuni_penguin.services.rating_search import DIFF_CODES
    from chuni_penguin.services.tsaibee_statistics import TsaibeeStatistics
    from chuni_penguin.ui.song_lookup import (
        LookupDetails,
        LookupModal,
        SongLookup,
        lookup,
    )
    from vendor.rating_bot.ratingbot.catalog import Catalog
    from workspace.render_analysis_preview import make_song

    catalog = load_catalog()
    entries = []
    for (sid, diff), (seed, _) in sorted(catalog.songs.items()):
        if diff != "MAS" or "ず" not in seed["title"]:
            continue
        available = {row["difficulty"] for row in seed["charts"]}
        entries.append(
            {
                "song_id": str(sid),
                "title": seed["title"],
                "difficulties": [
                    name for code, name in DIFF_CODES.items() if code in available
                ],
                "aliases": seed.get("aliases") or [],
            }
        )
    index = Catalog({"schema_version": 1, "songs": entries}, {})
    local = SimpleNamespace(index=AsyncMock(return_value=index))
    bot = SimpleNamespace(tsaibee_statistics=TsaibeeStatistics(offline=True))
    for language, archive in samples.items():
        origin = context(bot, language, "song_search", private=True).interaction
        origin.guild_id = None
        first = await lookup(local, origin, "ず")
        results = first.results
        if len(results.songs) <= 5 or not any(
            s.song_id == "2765" for s in results.songs
        ):
            message = "Expected a second page and the #2765 example"
            raise ValueError(message)
        number = 0
        shown = 0
        while shown < len(results.songs):
            screen = first if not number else SongLookup(results, number)
            name = "song_search" if not number else f"song_search-{number}"
            page = capture(screen, {"content": screen.content}, private=True)
            archive[name] = page
            page["links"] = {}
            modal = LookupModal(screen)
            page["form"] = field_preview(modal, modal.query, modal.children[0].text)
            if number:
                page["links"]["song_lookup:prev"] = (
                    "song_search" if number == 1 else f"song_search-{number - 1}"
                )
            if not screen.visible:
                message = "Empty intermediate search page"
                raise ValueError(message)
            shown += len(screen.visible)
            if shown < len(results.songs):
                page["links"]["song_lookup:next"] = f"song_search-{number + 1}"
            for candidate in screen.visible:
                song = make_song(catalog, int(candidate.song_id))
                ctx = context(bot, language, "song_search", private=True)
                detail = LookupDetails(ctx, song, results, number)
                detail.data.charts = AsyncMock(return_value=song.charts)
                try:
                    rendered = await detail.render(detail.state)
                    body = detail._kwargs(rendered, editing=False)
                    key = "result-" + candidate.song_id
                    page["links"][candidate.song_id] = key
                    archive[key] = capture(detail, body, private=True)
                    archive[key]["links"] = {"song_lookup:back": name}
                    archive[key]["form"] = await requery(detail)
                finally:
                    await detail.deactivate()
            screen.stop()
            number += 1


async def render():
    from chuni_penguin.application.offline import deny_network

    text = PAGE.read_text(encoding="utf-8")
    stored = re.search(r"^const samples=(.+);$", text, re.M)
    if not stored:
        message = "Expected the gallery's sample table"
        raise ValueError(message)
    samples = json.loads(stored.group(1))
    if set(samples) != {"chinese", "english"}:
        message = "Expected both languages"
        raise ValueError(message)
    attempts = []
    with deny_network(attempts):
        await accounts(samples)
        await songs(samples)
        await search_pages(samples)
    if attempts:
        message = "Preview attempted a network call"
        raise ValueError(message)
    block = json.dumps(samples, ensure_ascii=False, separators=(",", ":")).replace(
        "<", "\\u003c"
    )
    if "preview-only" in block:
        message = "An internal fixture was exposed"
        raise ValueError(message)
    return text[: stored.start(1)] + block + text[stored.end(1) :]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    with use_config(Config.from_mapping({})):
        output = asyncio.run(render())
    if parser.parse_args().write:
        PAGE.write_text(output, encoding="utf-8", newline="\n")
    elif PAGE.read_text(encoding="utf-8") != output:
        message = "Gallery does not match this release."
        raise SystemExit(message)
    print("Offline player cards verified")
