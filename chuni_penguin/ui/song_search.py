# ruff: noqa: RUF001
"""Same-message song selection and a separate owner-only alias confirmation."""

from contextlib import suppress

import discord
from discord.ext import commands

from chuni_penguin.services.song_discovery import SongDiscoveryService, search_key
from chuni_penguin.types import Difficulty
from chuni_penguin.ui.owner_view import bind_owner_view, edit_view_message
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, t, ui_text

from ._base import PenguinView
from .dismiss import CloseView, dismiss_message
from .song_labels import record_label


def candidate_description(candidate, ctx=None):
    song = candidate.song
    detail = (
        f"#{song.id} · {song.artist[:36]} · {record_label(song, song.charts, ctx=ctx)}"
    )
    if candidate.variants:
        detail += ui_text(ctx, " · 另有 {0} 個版本", len(candidate.variants))
    return detail[:100]


class SongCandidateSelect(discord.ui.Select):
    def __init__(self, result, ctx=None):
        super().__init__(
            placeholder=ui_text(ctx, "選擇你要找的歌曲"),
            row=0,
            options=[
                discord.SelectOption(
                    label=c.song.title[:100],
                    value=str(index),
                    description=candidate_description(c, ctx),
                )
                for index, c in enumerate(result.candidates[:25])
            ],
        )

    async def callback(self, interaction):
        if len(self.values) != 1 or self.values[0] not in {
            o.value for o in self.options
        }:
            await interaction.response.send_message(
                ui_text(self.view.ctx, "搜尋結果已更新，請使用目前的歌曲面板。"),
                ephemeral=True,
            )
            return
        await self.view.open_candidate(interaction, int(self.values[0]))


class SongSearchView(PenguinView):
    _panel_own_navigation = True
    _standalone_ui = True

    def __init__(self, ctx, result, *, tab="overview", query=None):
        super().__init__(ctx, timeout=600)
        self.result, self.tab = result, tab
        self._opening = False
        self.query = result.query if query is None else query
        self.retry.label = ui_text(ctx, "重新輸入")
        if result.candidates:
            self.add_item(SongCandidateSelect(result, ctx))

    async def _before_start(self, **kwargs):
        from .panel import session_for

        session_for(self.ctx).active_view = self
        return {
            "content": ui_text(
                self.ctx, "搜尋：{0}", discord.utils.escape_markdown(self.query)
            )
            if self.result.candidates
            else ui_text(self.ctx, "找不到這首歌。"),
            "embeds": [],
            "files": [],
        }

    async def open_candidate(self, interaction, index):
        from .panel import component_context, defer_panel, sensitive_context

        if not await self.interaction_check(interaction):
            return
        if self._opening or not 0 <= index < min(25, len(self.result.candidates)):
            await interaction.response.send_message(
                ui_text(self.ctx, "正在開啟歌曲，請稍候。"), ephemeral=True
            )
            return
        self._opening = True
        try:
            context = sensitive_context if self.tab == "scores" else component_context
            updated = context(self.ctx, interaction)
            await defer_panel(updated, interaction)
            if not self._current():
                return
            await open_song_candidate(updated, self.result, index, tab=self.tab)
            if updated.panel_session is self.ctx.panel_session:
                self.stop()
        finally:
            self._opening = False

    def _current(self):
        from .panel import session_for

        session = session_for(self.ctx)
        return (
            not self.is_finished()
            and not session.closed
            and not getattr(self, "_panel_inactive", False)
            and (self.message is None or session.active_view is self)
        )

    async def interaction_check(self, interaction):
        if not self._current():
            await interaction.response.send_message(
                ui_text(self.ctx, "搜尋結果已更新，請使用目前的歌曲面板。"),
                ephemeral=True,
            )
            return False
        return await super().interaction_check(interaction)

    @discord.ui.button(label="重新輸入", row=1)
    async def retry(self, interaction, button):
        if not await self.interaction_check(interaction):
            return
        await interaction.response.send_modal(
            song_query_modal(self.ctx, self.tab, self.query)
        )


def song_query_modal(ctx, tab, query: str | None):
    from .panel import PanelModal

    modal = PanelModal(
        ctx,
        "score" if tab == "scores" else "chart",
        t(get_chunithm_language(ctx), "Another song", "查下一首")
        if query is None
        else ui_text(ctx, "重新搜尋歌曲"),
        (("query", ui_text(ctx, "歌曲名稱或簡寫"), True),),
        song_tab=tab,
    )
    field = modal.inputs["query"]
    field.max_length = 100
    field.default = query if query and len(query) <= 100 else None
    return modal


async def discover_song(
    ctx,
    query,
    *,
    tab="overview",
    correction=False,
    exclude_song_id=None,
    excluded_song_ids=(),
):
    from .panel import retire_previous, show_panel

    service = SongDiscoveryService(ctx.bot.database, ctx.bot.utils.aliases)
    result = await service.search(
        query,
        guild_id=ctx.guild.id if ctx.guild else None,
        ignore_exact=correction,
        exclude_song_id=exclude_song_id,
        excluded_song_ids=excluded_song_ids,
    )
    if not result.candidates:
        mode = getattr(ctx, "_song_mode", None)
        if mode not in ("direct", "browse"):
            return await show_panel(
                ctx,
                "score" if tab == "scores" else "chart",
                description=ui_text(
                    ctx, "沒有找到合適的歌曲，請換一個簡寫或輸入更多字。"
                ),
            )
    if not result.candidates or result.needs_choice:
        await retire_previous(ctx)
        return await SongSearchView(ctx, result, tab=tab, query=query).start(
            ephemeral=tab == "scores"
        )
    return await open_song_candidate(ctx, result, 0, tab=tab)


async def open_song_candidate(ctx, result, index, *, tab="overview"):
    from .panel import retire_previous, session_for
    from .song_details import SongDetailsState, SongDetailsView

    candidate = result.candidates[index]
    session = session_for(ctx)
    route = session.route
    prior = session.song_card.get("state") if session.song_card else None
    analysis_source = (
        prior.analysis_source
        if prior and tab in ("rating", "rating_model")
        else "mixed"
    )
    await retire_previous(ctx)
    view = SongDetailsView(
        ctx,
        candidate.songs,
        synthesis_alt_jacket=ctx.user_config.synthesis_alt_jacket,
        variant_charts=tuple(
            chart
            for song in sorted(
                candidate.songs,
                key=lambda song: (
                    song.genre == "WORLD'S END",
                    not song.available,
                    song.removed,
                    song.id,
                ),
            )
            for chart in sorted(
                song.charts, key=lambda chart: Difficulty(chart.difficulty).value
            )
        )
        if candidate.variants
        else (),
    )
    view.search_query = result.query
    view.state = SongDetailsState(
        tab=tab,
        other_artists=tuple(
            other.song.artist
            for other in result.candidates[:25]
            if other.song.id != candidate.song.id
            and other.song.title == candidate.song.title
        ),
        difficulty=route.difficulty,
        network="chunithm_net" if route.source == "net" else route.source,
        analysis_source=analysis_source,
    )
    await view.start()
    if (
        not getattr(ctx, "_song_mode", None)
        and candidate.method not in ("artist", "id")
        and result.query != search_key(candidate.song.title)
    ):
        # A private reminder must not replace a successful song result.
        with suppress(discord.HTTPException):
            await offer_alias(ctx, result.query, candidate.song)
    return view


class AliasOfferView(discord.ui.View):
    def __init__(self, ctx, alias, song, status):
        super().__init__(timeout=300)
        self.ctx, self.alias, self.song, self.status = ctx, alias, song, status
        self.saving = False

        for item in self.children:
            if isinstance(item, discord.ui.Button) and item.label:
                item.label = ui_text(ctx, item.label)
        if status.status != "available":
            self.remove_item(self.add_alias)

        bind_owner_view(self, ctx.author.id, ctx=ctx)

    async def interaction_check(self, interaction):
        if interaction.user.id == self.ctx.author.id:
            return True
        await interaction.response.send_message(
            ui_text(self.ctx, "此提醒只供原搜尋者操作。"), ephemeral=True
        )
        return False

    @discord.ui.button(label="加入這個別名", style=discord.ButtonStyle.primary)
    async def add_alias(self, interaction, button):
        from chuni_penguin.services.alias_learning import AliasLearningService

        from .panel import check_route, component_context

        if self.saving:
            await interaction.response.send_message(
                ui_text(self.ctx, "正在儲存，請稍候。"), ephemeral=True
            )
            return
        self.saving = True
        await interaction.response.defer()
        try:
            await check_route(component_context(self.ctx, interaction), "alias add")
            service = AliasLearningService(
                self.ctx.bot.database, self.ctx.bot.utils.aliases
            )
            result = await service.confirm(
                self.alias,
                guild_id=self.ctx.guild.id,
                song_id=self.song.id,
                owner_id=interaction.user.id,
            )
            if getattr(self, "_embed_closed", False):
                return
            text = {
                "added": ui_text(self.ctx, "已加入此伺服器的別名，下次可以直接使用。"),
                "already_exists": ui_text(
                    self.ctx, "這個別名已經指向此歌曲，不需要重複新增。"
                ),
                "conflict": ui_text(
                    self.ctx, "這個別名已指向其他歌曲，請換個別名。原有對應未被覆寫。"
                ),
                "title_conflict": ui_text(self.ctx, "這是既有歌曲名稱，請換個別名。"),
            }[result.status]
            await edit_view_message(
                interaction,
                embed=discord.Embed(
                    title=ui_text(self.ctx, "別名結果"), description=text
                ),
                view=CloseView(self.ctx.author.id, ctx=self.ctx),
            )
            self.stop()
        except (commands.CommandError, ValueError):
            if getattr(self, "_embed_closed", False):
                return
            await edit_view_message(
                interaction,
                embed=discord.Embed(
                    title=ui_text(self.ctx, "無法加入別名"),
                    description=ui_text(
                        self.ctx, "請確認此伺服器的別名權限，或換一個別名。"
                    ),
                ),
                view=self,
            )
        finally:
            self.saving = False

    @discord.ui.button(label="換個別名")
    async def rename(self, interaction, button):
        await interaction.response.send_modal(AliasRenameModal(self))

    @discord.ui.button(label="關閉")
    async def dismiss(self, interaction, button):
        await dismiss_message(interaction, self, self.ctx.author.id)


class AliasRenameModal(discord.ui.Modal):
    def __init__(self, offer):
        super().__init__(title=ui_text(offer.ctx, "換個歌曲別名"), timeout=300)
        self.offer = offer
        self.alias_input = discord.ui.TextInput(
            label=ui_text(offer.ctx, "新別名"), default=offer.alias, max_length=100
        )
        self.add_item(self.alias_input)

    async def on_submit(self, interaction):
        if getattr(self.offer, "_embed_closed", False):
            await interaction.response.send_message(
                ui_text(self.offer.ctx, "別名提醒已關閉，請重新操作。"), ephemeral=True
            )
            return
        if interaction.user.id != self.offer.ctx.author.id:
            await interaction.response.send_message(
                ui_text(self.offer.ctx, "只能修改自己的別名提議。"), ephemeral=True
            )
            return
        from chuni_penguin.services.alias_learning import AliasLearningService

        await interaction.response.defer()
        alias = self.alias_input.value
        try:
            status = await AliasLearningService(
                self.offer.ctx.bot.database, self.offer.ctx.bot.utils.aliases
            ).inspect(
                alias, guild_id=self.offer.ctx.guild.id, song_id=self.offer.song.id
            )
        except ValueError:
            if getattr(self.offer, "_embed_closed", False):
                return
            await edit_view_message(
                interaction,
                embed=discord.Embed(
                    title=ui_text(self.offer.ctx, "別名格式不合適"),
                    description=ui_text(self.offer.ctx, "請改用 1–100 字的一般文字。"),
                ),
                view=self.offer,
            )
            return
        if getattr(self.offer, "_embed_closed", False):
            return
        view = AliasOfferView(self.offer.ctx, alias, self.offer.song, status)
        await edit_view_message(
            interaction,
            embed=alias_offer_embed(alias, self.offer.song, status, self.offer.ctx),
            view=view,
        )
        self.offer.stop()


def alias_offer_embed(alias, song, status, ctx=None):
    text = ui_text(
        ctx,
        "要把 **{0}** 設為 **{1}** 的別名嗎？\n範圍：目前伺服器共用。",
        discord.utils.escape_markdown(alias),
        discord.utils.escape_markdown(song.title),
    )
    if status.status in ("conflict", "title_conflict"):
        titles = "、".join(
            dict.fromkeys(
                discord.utils.escape_markdown(c.title) for c in status.conflicts
            )
        )
        text += ui_text(ctx, "\n此名稱已有其他對應：{0}。請換個別名。", titles[:1200])
    return discord.Embed(title=ui_text(ctx, "記住這個簡寫？"), description=text[:3500])


async def offer_alias(ctx, query, song):
    # Prefix searches still get this private offer after a component selection.
    if ctx.guild is None or getattr(ctx, "interaction", None) is None:
        return
    from .dismiss import response_closed

    if response_closed(ctx):
        return
    from chuni_penguin.services.alias_learning import AliasLearningService

    from .panel import session_for

    session = session_for(ctx)
    offered = getattr(session, "alias_offers", set())
    key = query.casefold(), song.id
    if key in offered:
        return
    try:
        status = await AliasLearningService(
            ctx.bot.database, ctx.bot.utils.aliases
        ).inspect(query, guild_id=ctx.guild.id, song_id=song.id)
    except ValueError:
        return
    if status.status == "already_exists":
        return
    offered.add(key)
    session.alias_offers = offered
    await ctx.interaction.followup.send(
        embed=alias_offer_embed(query, song, status, ctx),
        view=AliasOfferView(ctx, query, song, status),
        ephemeral=True,
        allowed_mentions=discord.AllowedMentions.none(),
    )
