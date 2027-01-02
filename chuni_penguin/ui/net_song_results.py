"""Pagination for one private /account NET result."""

from chuni_penguin.database import Song
from chuni_penguin.services.net_scores import cached_song_result, song_result_current
from chuni_penguin.services.song_id import explicit_song_id, local_song_id
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language, t

from .embeds import EmbedPaginationView
from .panel import private_message, session_for


async def missing_song_id(ctx, query) -> bool | None:
    identifier = explicit_song_id(query)
    if identifier is None:
        return None
    song_id = local_song_id(identifier)
    if song_id is None:
        return True
    async with ctx.bot.begin_db_read() as db:
        return await db.get(Song, song_id) is None


class NetSongResults(EmbedPaginationView):
    def __init__(self, ctx, embeds, song_id):
        super().__init__(ctx, embeds)
        self.song_id = song_id
        self.result = cached_song_result(
            ctx.bot.services.database, ctx.author.id, song_id
        )
        self.page_buttons = tuple(self.children)

    async def show_page(self, interaction, page_index):
        # Jump modals also reach this method and may outlive the original card.
        message = interaction.message
        if interaction.user.id != self.ctx.author.id or (
            message is not None
            and (not private_message(message) or message.id != self.message.id)
        ):
            return
        current = await song_result_current(self.ctx, self.song_id, self.result)
        session = session_for(self.ctx)
        if self.is_finished() or session.closed or session.active_view is not self:
            return
        if current:
            await super().show_page(interaction, page_index)
            return

        self.result = None
        self.source.entries = []
        for button in self.page_buttons:
            self.remove_item(button)
        await self.edit_message(
            interaction,
            embeds=[],
            content=t(
                get_chunithm_language(self.ctx),
                "This result expired. Check your account and look up the song again.",
                "這份成績已失效。請確認登入帳號後重新查詢。",
            ),
        )
