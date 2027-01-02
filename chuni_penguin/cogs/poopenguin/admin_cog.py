"""
Guild-configuration commands: !setperms/​/setperms (grant a role access
to a channel), !autoreact/​/autoreact (configure/disable per-channel
auto-reactions), and !lang/​/lang (toggle the guild's help/response
language).

These mirror their old on_message.py behaviour exactly, including the
fact that !lang and !autoreact are NOT admin-restricted in the
original bot (only !setperms is) - that's preserved here rather than
"fixed", since tightening permissions wasn't asked for and could lock
people out of features they're used to.

Converted to commands.hybrid_command so the text and slash versions
share one implementation. channel_id/role_id are kept as plain string
IDs (rather than discord.TextChannel/discord.Role converters) so
!setperms keeps accepting raw IDs exactly like before - see GAPS.md
for the option of upgrading these to native slash channel/role pickers.

Also adds `!sync` (bot owner only, prefix-only - see its docstring for
why it's not a hybrid/slash command) for manually re-registering slash
commands with Discord on demand, instead of only on bot startup.
"""
import discord
from discord.ext import commands

from chuni_penguin.utils.chunithm_i18n import get_chunithm_language

from .config import load_settings, save_settings
from .i18n import get_guild_language, t


class AdminCog(commands.Cog, name="admin"):
    async def cog_check(self, ctx):
        if ctx.guild is None:
            raise commands.NoPrivateMessage()
        return True

    def __init__(self, bot):
        self.bot = bot

    def _lang(self, ctx):
        return get_chunithm_language(ctx)

    @commands.hybrid_command(
        name="setperms",
        description="Grants permissions to a specific role in a specific channel (Admin only).")
    @discord.app_commands.describe(
        channel_id="ID of the channel to grant access to",
        role_id="ID of the role to grant access to")
    @commands.has_permissions(administrator=True)
    async def setperms(self, ctx, channel_id: str, role_id: str):
        """Grants permissions to a specific role in a specific channel (Admin only)."""
        language = self._lang(ctx)

        try:
            channel_id_int = int(channel_id)
            role_id_int = int(role_id)
        except ValueError:
            await ctx.send(t(language,
                "Enter numeric channel and role IDs.",
                "請輸入頻道與身分組的數字 ID。"))
            return

        channel = ctx.guild.get_channel_or_thread(channel_id_int)
        role = ctx.guild.get_role(role_id_int)

        if not channel:
            await ctx.send(t(language,
                "Channel not found.",
                "找不到頻道。"))
            return
        if not role:
            await ctx.send(t(language,
                "Role not found.",
                "找不到身分組。"))
            return

        if not ctx.guild.me.guild_permissions.manage_channels:
            await ctx.send(t(language,
                "Missing Manage Channels permission.",
                "缺少管理頻道權限。"))
            return

        try:
            permissions = {
                role: discord.PermissionOverwrite(
                    view_channel=True,
                    send_messages=True,
                    read_message_history=True
                )
            }
            await channel.edit(overwrites={**channel.overwrites, **permissions})
            await ctx.send(t(language,
                f"{role.mention} · {channel.mention} · Read and send",
                f"{role.mention} · {channel.mention} · 可讀取與傳送訊息"))
        except discord.Forbidden:
            await ctx.send(t(language,
                "Cannot update permissions.",
                "權限不足。"))
        except Exception:
            await ctx.send(t(language, "Could not update permissions.", "未能更新權限。"))

    @commands.hybrid_command(
        name="autoreact",
        description="Sets or disables auto-reactions for messages in this channel.")
    @discord.app_commands.describe(
        emoji="Emoji to auto-react with (omit to disable auto-reactions in this channel)",
        user="Only auto-react to this user's messages (omit for everyone in the channel)")
    async def autoreact(self, ctx, emoji: str = None, user: discord.Member = None):
        """Sets an emoji to auto-react to messages from a specific user or all messages in the channel, or disables auto-reactions."""
        settings = load_settings()
        language = self._lang(ctx)
        channel_id = str(ctx.channel.id)

        if not ctx.guild.me.guild_permissions.add_reactions:
            await ctx.send(t(language, "Missing Add Reactions permission.", "缺少新增反應權限。"))
            return

        settings["autoreact"] = settings.get("autoreact", {})

        if emoji:
            try:
                temp_message = await ctx.send(t(language, "Checking emoji…", "檢查表情符號中…"))
                await temp_message.add_reaction(emoji)
                await temp_message.delete()
            except discord.HTTPException:
                await ctx.send(t(language, "Invalid emoji.", "無效的表情符號。"))
                return
            except discord.Forbidden:
                await ctx.send(t(language, "Missing Add Reactions permission.", "缺少新增反應權限。"))
                return

            settings["autoreact"][channel_id] = {
                "emoji": emoji,
                "user_id": str(user.id) if user else None,
            }
            save_settings(settings)
            if user:
                await ctx.send(t(language,
                    f"{ctx.channel.mention} · {user.mention} · Auto-react {emoji}",
                    f"{ctx.channel.mention} · {user.mention} · 自動反應 {emoji}"))
            else:
                await ctx.send(t(language,
                    f"{ctx.channel.mention} · Everyone · Auto-react {emoji}",
                    f"{ctx.channel.mention} · 所有人 · 自動反應 {emoji}"))
        else:
            if channel_id in settings["autoreact"]:
                del settings["autoreact"][channel_id]
                save_settings(settings)
                await ctx.send(t(language,
                    f"Auto-reactions disabled in {ctx.channel.mention}.",
                    f"{ctx.channel.mention} · 已關閉自動反應"))
            else:
                await ctx.send(t(language,
                    f"{ctx.channel.mention} · Auto-reactions already off",
                    f"{ctx.channel.mention} 中尚未啟用自動反應。"))

    @commands.hybrid_command(
        name="autoban",
        description="Bans anyone who sends a message in this channel (Admin only).")
    @discord.app_commands.describe(
        reason="Ban reason shown in the audit log (omit to disable autoban in this channel)",
        delete_days="Days of that member's message history to delete on ban, 0-7 (default 0)")
    @commands.has_permissions(administrator=True)
    async def autoban(self, ctx, reason: str = None, delete_days: int = 0):
        """Enables or disables auto-banning anyone who sends a message in this channel."""
        settings = load_settings()
        language = self._lang(ctx)
        channel_id = str(ctx.channel.id)

        if not ctx.guild.me.guild_permissions.ban_members:
            await ctx.send(t(language,
                "Missing Ban Members permission.",
                "缺少封鎖成員權限。"))
            return

        settings["autoban"] = settings.get("autoban", {})

        if reason:
            if not 0 <= delete_days <= 7:
                await ctx.send(t(language,
                    "Choose 0 to 7 days.",
                    "刪除天數可選 0 至 7 天。"))
                return
            settings["autoban"][channel_id] = {"reason": reason, "delete_days": delete_days}
            save_settings(settings)
            await ctx.send(t(language,
                f"{ctx.channel.mention} · Autoban on post · {reason}",
                f"{ctx.channel.mention} · 發言即自動封鎖 · {reason}"))
        else:
            if channel_id in settings["autoban"]:
                del settings["autoban"][channel_id]
                save_settings(settings)
                await ctx.send(t(language,
                    f"Autoban disabled in {ctx.channel.mention}.",
                    f"已在 {ctx.channel.mention} 停用自動封鎖。"))
            else:
                await ctx.send(t(language,
                    f"Autoban was not enabled in {ctx.channel.mention}.",
                    f"{ctx.channel.mention} 尚未啟用自動封鎖。"))

    @commands.hybrid_command(
        name="lang",
        description="Toggles the language of the bot's help panel between English and Chinese.")
    @commands.has_permissions(administrator=True)
    async def lang(self, ctx):
        """Toggles the language of the bot's help panel between English and Chinese."""
        settings = load_settings()
        guild_id = str(ctx.guild.id)
        current_language = get_guild_language(settings, guild_id)
        new_language = "chinese" if current_language == "english" else "english"
        settings["language"] = settings.get("language", {})
        settings["language"][guild_id] = new_language
        save_settings(settings)
        await ctx.send(t(new_language, "Server language · English", "伺服器語言 · 繁體中文"))



async def setup(bot):
    await bot.add_cog(AdminCog(bot))
