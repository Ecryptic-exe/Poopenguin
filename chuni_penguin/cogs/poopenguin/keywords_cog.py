"""
!keyword command group - runtime management of the global keyword sets
that the bot scans every message against (see keyword_manager.py and
messages_cog.py for the matching side).

This is the new feature: previously, adding/removing/editing a keyword
trigger meant editing copypasta.py and vto.py directly and redeploying
the bot. Now it's data-driven and can be managed live with these
commands.

All commands here require administrator permission in the guild they're
run from. The keyword sets themselves are global (shared across every
server the bot is in, see keyword_manager.py docstring), so this is a
deliberately coarse permission check - anyone who can !keyword edit on
one server is editing what every other server sees too.

Converted to commands.hybrid_group / hybrid_command: every subcommand
(list, info, create, delete, enable, disable, addkeyword, removekeyword,
addresponse, removeresponse, rate) runs from one implementation whether it's
invoked as "!keyword <sub>" or "/keyword <sub>". The bare "!keyword"
(no subcommand) usage text stays prefix-only, since Discord doesn't
allow invoking a slash command group directly - see GAPS.md.
"""
import math

import discord
from discord.ext import commands

from chuni_penguin.ui.dismiss import dismiss_message
from chuni_penguin.ui.owner_view import bind_owner_view
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language

from .i18n import t
from .keyword_manager import KeywordError, KeywordManager

# How many keyword sets are shown per page in the `!keyword list` menu.
KEYWORD_PAGE_SIZE = 5


class KeywordJumpModal(discord.ui.Modal):
    """Popup asking for a page number, used by the Jump button on both
    KeywordMenu and KeywordShowMenu. Only needs `menu.current_page`,
    `menu._total_pages()`, `menu.get_embed()` and `menu.language` on the
    menu it's attached to, so one modal class covers both."""

    def __init__(self, menu, language: str):
        total = menu._total_pages()
        super().__init__(title=t(language, "Jump to Page", "跳至頁面"))
        self.menu = menu
        self.total = total
        self.page_input = discord.ui.TextInput(
            label=t(language, f"Page number (1-{total})", f"頁碼（1-{total}）"),
            placeholder="1",
            required=True,
            max_length=10,
        )
        self.add_item(self.page_input)

    async def on_submit(self, interaction: discord.Interaction):
        language = self.menu.language
        raw = self.page_input.value.strip()
        if not raw.isdigit() or not (1 <= int(raw) <= self.total):
            await interaction.response.send_message(
                t(language, f"Please enter a page number between 1 and {self.total}.",
                  f"請輸入介於 1 到 {self.total} 之間的頁碼。"),
                ephemeral=True)
            return
        self.menu.current_page = int(raw) - 1
        await interaction.response.edit_message(embed=self.menu.get_embed(), view=self.menu)


class KeywordSearchModal(discord.ui.Modal):
    """Popup text box used by the Search button on KeywordMenu."""

    def __init__(self, menu: "KeywordMenu", language: str):
        super().__init__(title=t(language, "Search Keyword Sets", "搜尋關鍵詞組"))
        self.menu = menu
        self.term = discord.ui.TextInput(
            label=t(language, "Set name or keyword", "組名或關鍵詞"),
            placeholder=t(language, "e.g. cry", "例如：cry"),
            required=True,
            max_length=100,
        )
        self.add_item(self.term)

    async def on_submit(self, interaction: discord.Interaction):
        await self.menu.apply_search(interaction, self.term.value)


class KeywordMenu(discord.ui.View):
    """Paginated, searchable browser for keyword sets, in the same style
    as HelpMenu in help_cog.py (Previous/Next/Close buttons), plus a
    Search button that filters by set name or keyword substring."""

    def __init__(self, ctx, sets: dict, language: str, page_size: int = KEYWORD_PAGE_SIZE, timeout: int = 180):
        super().__init__(timeout=timeout)
        self.ctx = ctx
        self.language = language
        self.page_size = page_size
        self.all_items = sorted(sets.items())
        self.filtered_items = self.all_items
        self.search_term = None
        self.current_page = 0

        self.previous_button.label = t(language, "Previous", "上一頁")
        self.next_button.label = t(language, "Next", "下一頁")
        self.jump_button.label = t(language, "Jump", "跳頁")
        self.search_button.label = t(language, "Search", "搜尋")
        self.clear_button.label = t(language, "Clear", "清除搜尋")
        self.close_button.label = t(language, "Close", "關閉")

        bind_owner_view(self, ctx.author.id, ctx=ctx)

    def _total_pages(self):
        return max(1, math.ceil(len(self.filtered_items) / self.page_size))

    def get_embed(self):
        total_pages = self._total_pages()
        self.current_page = max(0, min(self.current_page, total_pages - 1))
        start = self.current_page * self.page_size
        page_items = self.filtered_items[start:start + self.page_size]

        self.clear_items()
        if total_pages > 1:
            for button in (self.previous_button, self.next_button, self.jump_button):
                self.add_item(button)
        self.add_item(self.search_button)
        if self.search_term:
            self.add_item(self.clear_button)
        self.add_item(self.close_button)

        title = t(self.language, "Keyword Sets", "關鍵詞組")
        if self.search_term:
            title += f" · {self.search_term[:100]}"

        embed = discord.Embed(title=title, color=discord.Color.blue())

        if not page_items:
            embed.description = t(self.language,
                "No keyword sets match that search.", "沒有符合搜尋條件的關鍵詞組。")
        else:
            for set_id, s in page_items:
                enabled = s.get("enabled", True)
                status = t(self.language, "On", "啟用") if enabled else t(self.language, "Off", "停用")
                keywords = s.get("keywords", [])
                kw_preview = ", ".join(f"`{k}`" for k in keywords[:8])
                if len(keywords) > 8:
                    kw_preview += t(self.language, f" (+{len(keywords) - 8} more)", f"（還有 {len(keywords) - 8} 個）")
                if not kw_preview:
                    kw_preview = t(self.language, "(no keywords)", "（無關鍵詞）")
                rate = s.get("trigger_rate", 100)
                embed.add_field(
                    name=set_id,
                    value=t(self.language,
                        f"{status} · {rate}% · Keywords {len(keywords)} · Replies {len(s.get('responses', []))}\n{kw_preview}",
                        f"{status} · 觸發 {rate}% · 關鍵詞 {len(keywords)} · 回應 {len(s.get('responses', []))}\n{kw_preview}"),
                    inline=False
                )

        if total_pages > 1:
            embed.set_footer(text=f"{self.current_page + 1}/{total_pages}")
        return embed

    async def apply_search(self, interaction: discord.Interaction, term: str):
        term = term.strip().lower()
        self.search_term = term
        self.filtered_items = [
            (set_id, s) for set_id, s in self.all_items
            if term in set_id.lower() or any(term in kw.lower() for kw in s.get("keywords", []))
        ]
        self.current_page = 0
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message(
                t(self.language, "This isn't your menu to control.", "這不是您可以操作的選單。"),
                ephemeral=True)
            return False
        return True

    @discord.ui.button(style=discord.ButtonStyle.grey, row=0)
    async def previous_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.current_page = (self.current_page - 1) % self._total_pages()
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(style=discord.ButtonStyle.grey, row=0)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.current_page = (self.current_page + 1) % self._total_pages()
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(style=discord.ButtonStyle.grey, row=0)
    async def jump_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(KeywordJumpModal(self, self.language))

    @discord.ui.button(style=discord.ButtonStyle.blurple, row=1)
    async def search_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(KeywordSearchModal(self, self.language))

    @discord.ui.button(style=discord.ButtonStyle.grey, row=1)
    async def clear_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.search_term = None
        self.filtered_items = self.all_items
        self.current_page = 0
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(style=discord.ButtonStyle.red, row=1)
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await dismiss_message(interaction, self, self.ctx.author.id, ctx=self.ctx)


class KeywordShowMenu(discord.ui.View):
    """Shows one keyword set's full detail, with its responses paginated
    5 at a time (flip buttons only appear if there's more than one page,
    so a set with few responses doesn't show useless buttons)."""

    RESPONSE_PAGE_SIZE = 5

    def __init__(self, ctx, set_id: str, s: dict, language: str, timeout: int = 180):
        super().__init__(timeout=timeout)
        self.ctx = ctx
        self.set_id = set_id
        self.s = s
        self.language = language
        self.responses = s.get("responses", [])
        self.current_page = 0

        self.previous_button.label = t(language, "Previous", "上一頁")
        self.next_button.label = t(language, "Next", "下一頁")
        self.jump_button.label = t(language, "Jump", "跳頁")
        self.close_button.label = t(language, "Close", "關閉")

        if self._total_pages() <= 1:
            self.remove_item(self.previous_button)
            self.remove_item(self.next_button)
            self.remove_item(self.jump_button)

        bind_owner_view(self, ctx.author.id, ctx=ctx)

    def _total_pages(self):
        return max(1, math.ceil(len(self.responses) / self.RESPONSE_PAGE_SIZE))

    def get_embed(self):
        total_pages = self._total_pages()
        self.current_page = max(0, min(self.current_page, total_pages - 1))
        start = self.current_page * self.RESPONSE_PAGE_SIZE
        page_responses = self.responses[start:start + self.RESPONSE_PAGE_SIZE]

        embed = discord.Embed(
            title=self.set_id,
            description=t(self.language, "Enabled", "已啟用") if self.s.get("enabled", True)
                else t(self.language, "Disabled", "已停用"),
            color=discord.Color.blue()
        )
        embed.description += f" · {self.s.get('trigger_rate', 100)}%"
        keywords = self.s.get("keywords", [])
        embed.add_field(
            name=t(self.language, "Keywords", "關鍵詞"),
            value=", ".join(f"`{k}`" for k in keywords) if keywords else t(self.language, "(none)", "（無）"),
            inline=False
        )
        if page_responses:
            responses_value = "\n".join(
                f"[{start + i}] {r[:80]}{'…' if len(r) > 80 else ''}" for i, r in enumerate(page_responses)
            )
        else:
            responses_value = t(self.language, "(none)", "（無）")
        embed.add_field(
            name=t(self.language, "Responses", "回應"),
            value=responses_value,
            inline=False
        )
        if total_pages > 1:
            embed.set_footer(text=f"{self.current_page + 1}/{total_pages}")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.ctx.author.id:
            await interaction.response.send_message(
                t(self.language, "This isn't your menu to control.", "這不是您可以操作的選單。"),
                ephemeral=True)
            return False
        return True

    @discord.ui.button(style=discord.ButtonStyle.grey, row=0)
    async def previous_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.current_page = (self.current_page - 1) % self._total_pages()
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(style=discord.ButtonStyle.grey, row=0)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.current_page = (self.current_page + 1) % self._total_pages()
        await interaction.response.edit_message(embed=self.get_embed(), view=self)

    @discord.ui.button(style=discord.ButtonStyle.grey, row=0)
    async def jump_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(KeywordJumpModal(self, self.language))

    @discord.ui.button(style=discord.ButtonStyle.red, row=0)
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await dismiss_message(interaction, self, self.ctx.author.id, ctx=self.ctx)


class KeywordsCog(commands.Cog, name="keywords"):
    def __init__(self, bot):
        self.bot = bot
        self.manager = KeywordManager()

    def _lang(self, ctx):
        return get_chunithm_language(ctx)

    async def cog_check(self, ctx):
        # Usable by anyone, but only in a server (not DMs), since ctx.guild
        # is needed for language lookup. Admin permission is now enforced
        # per-command below, only on subcommands that change data - `list`
        # and `show` are read-only and open to everyone.
        return ctx.guild is not None

    async def cog_command_error(self, ctx, error):
        language = self._lang(ctx)
        if isinstance(error, commands.CheckFailure):
            await ctx.send(t(language,
                "You need administrator permissions to manage keyword sets.",
                "您需要管理員權限才能管理關鍵詞組。"))
            return
        if isinstance(error, commands.MissingRequiredArgument):
            await ctx.send(t(language,
                f"Missing `{error.param.name}`.", f"缺少 `{error.param.name}`。"))
            return
        if isinstance(error.__cause__, KeywordError) or isinstance(error, KeywordError):
            msg = str(error.__cause__ or error)
            await ctx.send(msg)
            return
        raise error

    @commands.hybrid_group(name="keyword", invoke_without_command=True,
                            description="Manage global keyword-triggered response sets.")
    async def keyword(self, ctx):
        """Manage global keyword-triggered response sets."""
        language = self._lang(ctx)
        await ctx.send(t(language,
            f"`{ctx.clean_prefix}keyword list` · `{ctx.clean_prefix}keyword info <id>`",
            f"`{ctx.clean_prefix}keyword list` · `{ctx.clean_prefix}keyword info <組名>`"))

    @keyword.command(name="list", description="Lists all keyword sets in a browsable, searchable menu.")
    async def keyword_list(self, ctx, *, search: str = None):
        """Lists all keyword sets in a browsable, searchable menu.

        Optionally pass a search term (e.g. `!keyword list cry`) to jump
        straight into a filtered view; use the Search button in the menu
        itself to change or clear the filter afterwards."""
        language = self._lang(ctx)
        sets = self.manager.list_sets()
        if not sets:
            await ctx.send(t(language, "No keyword sets exist yet.", "尚未建立任何關鍵詞組。"))
            return

        menu = KeywordMenu(ctx, sets, language)
        if search:
            term = search.strip().lower()
            menu.search_term = term
            menu.filtered_items = [
                (set_id, s) for set_id, s in menu.all_items
                if term in set_id.lower() or any(term in kw.lower() for kw in s.get("keywords", []))
            ]
        await ctx.send(embed=menu.get_embed(), view=menu)

    @keyword.command(name="info", aliases=["show"], description="Shows the keywords and responses for one set.")
    async def keyword_info(self, ctx, set_id: str):
        """Shows the keywords and responses for one set (alias: `!keyword show <id>`).

        Responses are paginated 5 at a time, with Previous/Next buttons
        that only appear when there's more than one page."""
        language = self._lang(ctx)
        s = self.manager.get_set(set_id)
        menu = KeywordShowMenu(ctx, set_id, s, language)
        await ctx.send(embed=menu.get_embed(), view=menu)

    @keyword.command(name="create", description="Creates a new, empty keyword set.")
    @commands.has_guild_permissions(administrator=True)
    async def keyword_create(self, ctx, set_id: str):
        """Creates a new, empty keyword set."""
        language = self._lang(ctx)
        self.manager.create_set(set_id)
        await ctx.send(t(language,
            f"Created `{set_id}`.", f"已建立關鍵詞組 `{set_id}`。"))

    @keyword.command(name="delete", description="Deletes a keyword set entirely.")
    @commands.has_guild_permissions(administrator=True)
    async def keyword_delete(self, ctx, set_id: str):
        """Deletes a keyword set entirely."""
        language = self._lang(ctx)
        self.manager.delete_set(set_id)
        await ctx.send(t(language, f"Deleted keyword set `{set_id}`.", f"已刪除關鍵詞組 `{set_id}`。"))

    @keyword.command(name="enable", description="Enables a keyword set so it starts matching messages again.")
    @commands.has_guild_permissions(administrator=True)
    async def keyword_enable(self, ctx, set_id: str):
        """Enables a keyword set so it starts matching messages again."""
        language = self._lang(ctx)
        self.manager.set_enabled(set_id, True)
        await ctx.send(t(language, f"Enabled keyword set `{set_id}`.", f"已啟用關鍵詞組 `{set_id}`。"))

    @keyword.command(name="disable", description="Disables a keyword set without deleting it.")
    @commands.has_guild_permissions(administrator=True)
    async def keyword_disable(self, ctx, set_id: str):
        """Disables a keyword set without deleting it."""
        language = self._lang(ctx)
        self.manager.set_enabled(set_id, False)
        await ctx.send(t(language, f"Disabled keyword set `{set_id}`.", f"已停用關鍵詞組 `{set_id}`。"))

    @keyword.command(name="addkeyword", description="Adds a trigger keyword to a set.")
    @commands.has_guild_permissions(administrator=True)
    async def keyword_addkeyword(self, ctx, set_id: str, *, keyword: str):
        """Adds a trigger keyword to a set."""
        language = self._lang(ctx)
        self.manager.add_keyword(set_id, keyword)
        await ctx.send(t(language,
            f"Added trigger `{keyword}` to `{set_id}`.",
            f"已將觸發詞 `{keyword}` 加入 `{set_id}`。"))

    @keyword.command(name="removekeyword", description="Removes a trigger keyword from a set.")
    @commands.has_guild_permissions(administrator=True)
    async def keyword_removekeyword(self, ctx, set_id: str, *, keyword: str):
        """Removes a trigger keyword from a set."""
        language = self._lang(ctx)
        self.manager.remove_keyword(set_id, keyword)
        await ctx.send(t(language,
            f"Removed trigger `{keyword}` from `{set_id}`.",
            f"已將觸發詞 `{keyword}` 從 `{set_id}` 移除。"))

    @keyword.command(name="addresponse", description="Adds a candidate response text to a set.")
    @commands.has_guild_permissions(administrator=True)
    async def keyword_addresponse(self, ctx, set_id: str, *, response: str):
        """Adds a candidate response text to a set."""
        language = self._lang(ctx)
        self.manager.add_response(set_id, response)
        s = self.manager.get_set(set_id)
        index = len(s["responses"]) - 1
        await ctx.send(t(language,
            f"Added response #{index} to `{set_id}`.",
            f"已將回應 #{index} 加入 `{set_id}`。"))

    @keyword.command(name="removeresponse", description="Removes a response by its index.")
    @commands.has_guild_permissions(administrator=True)
    async def keyword_removeresponse(self, ctx, set_id: str, index: int):
        """Removes a response by its index (see `!keyword info <id>`)."""
        language = self._lang(ctx)
        self.manager.remove_response(set_id, index)
        await ctx.send(t(language,
            f"Removed response #{index} from `{set_id}`.",
            f"已將回應 #{index} 從 `{set_id}` 移除。"))

    @keyword.command(name="rate", description="Sets a set's pseudo-random trigger rate (0-100%).")
    @commands.has_guild_permissions(administrator=True)
    async def keyword_rate(self, ctx, set_id: str, rate: float):
        """Sets how often a set fires once its keyword matches a message.

        `rate` is the target average percentage from 0 (never fires) to
        100 (always fires, the default for newly-created sets). The
        soft pseudo-random distribution increases the chance after each
        miss, up to three times the configured rate (maximum 100%), and
        resets it after a trigger. It reduces long streaks without
        forcing a trigger at a fixed attempt count."""
        language = self._lang(ctx)
        self.manager.set_trigger_rate(set_id, rate)
        await ctx.send(t(language,
            f"Set trigger rate for `{set_id}` to {rate}%.",
            f"已將 `{set_id}` 的觸發機率設為 {rate}%。"))


async def setup(bot):
    await bot.add_cog(KeywordsCog(bot))
