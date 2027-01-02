"""A grouped command index and on-demand command descriptions."""

from collections.abc import Iterable

import discord
from discord.ext import commands

from chuni_penguin.context import PenguinContext
from chuni_penguin.utils.chunithm_i18n import get_chunithm_language
from chuni_penguin.utils.localization import t

from ._base import PenguinView

_COMMAND_DESCRIPTIONS_ZH = {
    "help": "查看指令與用法。",
    "song": "查看歌曲、譜面和公開成績分佈，或私下查自己的 NET 成績。",
    "song_search": "搜尋曲名、別名與可選難度。",
    "rating_chart": "比較 Chunilib 和 Chunirec 的公開譜面統計與分組推估。",
    "account": "登入 CHUNITHM-NET、查看最後成功同步時間或調整隱私設定。",
    "b50": "查看自己的 NET Best 50。",
    "tags": "依社群標籤找譜。",
    "permissions": "管理指令權限。",
    "permissions list": "查看指令權限規則。",
    "permissions move": "調整規則順序。",
    "permissions delete": "移除一項規則。",
    "permissions reset": "重設指令權限。",
    "permissions server": "設定伺服器的指定指令權限。",
    "permissions serverall": "設定伺服器的全部指令權限。",
    "permissions channel": "設定頻道的指定指令權限。",
    "permissions channelall": "設定頻道的全部指令權限。",
    "permissions role": "設定身分組的指定指令權限。",
    "permissions roleall": "設定身分組的全部指令權限。",
    "permissions member": "設定成員的指定指令權限。",
    "permissions memberall": "設定成員的全部指令權限。",
    "alias add": "新增歌曲別名。",
    "alias remove": "移除歌曲別名。",
    "alias list": "查看歌曲別名。",
    "alias reload": "重新載入歌曲別名。",
    "dailyupdate": "查看自己的 NET 成績每日變化。",
    "join": "加入你所在的語音頻道，並朗讀該頻道的文字聊天。",
    "play": "播放 YouTube 影片或播放清單，也可輸入歌名搜尋。",
    "add": "把 YouTube 影片或播放清單加入待播清單。",
    "search": "搜尋 YouTube，並從選單挑選影片。",
    "control": "開啟語音播放控制面板。",
    "playmode": "切換順序播放、單曲重複和隨機播放。",
    "previous": "回到實際播放歷史中的上一首。",
    "next": "跳到下一首。隨機模式會從待播歌曲抽選。",
    "pause": "暫停或繼續播放音樂。",
    "queue": "查看目前歌曲與待播清單。",
    "nowplaying": "查看目前歌曲及播放進度。",
    "tts": "開啟或關閉語音頻道文字朗讀。",
    "ttslang": "查看或切換語音頻道的朗讀語言。",
    "leave": "退出語音頻道並清空本次待播清單。",
    "stop": "退出語音頻道，或停止舊電台與猜歌。",
    "fuckoff": "退出語音頻道並清空本次待播清單。",
    "ask": "提出問題，並按隨機成功率給出回答。",
    "pick": "從提供的選項中隨機選擇一個。",
    "rng": "在指定的最小值和最大值之間產生隨機數。",
    "rcg": "產生隨機顏色，並顯示十六進位色碼預覽。",
    "vto": "發起投票，決定是否暫時停權伺服器成員。",
    "setvote": "設定限時停權投票功能（僅管理員）。",
    "setperms": "授予指定角色在指定頻道中的權限（僅管理員）。",
    "autoreact": "設定或停用此頻道訊息的自動表情反應。",
    "autoban": "設定或停用此頻道的自動封鎖（僅管理員）。",
    "lang": "切換機械人說明頁的語言。",
    "keyword": "管理由關鍵字觸發的自動回覆組。",
    "keyword list": "瀏覽及搜尋所有關鍵字回覆組。",
    "keyword info": "查看一組關鍵字及其回覆。",
    "keyword create": "建立空白的關鍵字回覆組。",
    "keyword delete": "刪除整組關鍵字回覆。",
    "keyword enable": "啟用關鍵字回覆組。",
    "keyword disable": "停用關鍵字回覆組，但保留資料。",
    "keyword addkeyword": "在回覆組中新增觸發關鍵字。",
    "keyword removekeyword": "從回覆組移除觸發關鍵字。",
    "keyword addresponse": "在回覆組中新增候選回覆。",
    "keyword removeresponse": "按編號移除候選回覆。",
    "keyword rate": "設定回覆組各自的觸發機率。",
    "copypasta": "從指定類型的範本中隨機發送迷因文字。",
    "copypasta list": "瀏覽及搜尋所有迷因文字類型。",
    "copypasta info": "查看某類型中的所有範本。",
    "copypasta create": "建立空白的迷因文字類型。",
    "copypasta delete": "刪除迷因文字類型。",
    "copypasta enable": "啟用迷因文字類型。",
    "copypasta disable": "停用迷因文字類型，但保留範本。",
    "copypasta add": "在類型中新增迷因文字範本。",
    "copypasta remove": "按編號移除迷因文字範本。",
    "feed": "管理社交媒體帳號追蹤。",
    "feed add": "開始在指定頻道追蹤帳號。",
    "feed remove": "停止追蹤帳號。",
    "feed list": "列出正在追蹤的帳號。",
    "feed check": "立即檢查是否有新貼文。",
    "chat": "向本機 AI 模型提問。",
    "chatreset": "清除此頻道共用的 AI 對話。",
    "gacha": "開啟抽卡介面，進行單抽或十連抽。",
    "gacha pull": "開啟抽卡選單，進行單抽或十連抽。",
    "gacha target": "查看、設定或清除自己的保底目標。",
    "gacha stats": "查看抽卡次數及已獲得的二星、三星角色。",
    "gacha reset": "清除自己的抽卡記錄及收藏。",
    "gacha browse": "瀏覽三星角色名單及插圖。",
    "gacha pool": "查看目前抽卡機率及角色名單。",
    "gacha setfeatured": "設定沒有個人目標的使用者所使用的預設角色。",
    "gacha setimage": "設定角色插圖（僅管理員）。",
    "gacha removeimage": "移除角色插圖（僅管理員）。",
    "gacha setthumbnail": "設定角色縮圖（僅管理員）。",
    "gacha removethumbnail": "移除角色縮圖（僅管理員）。",
    "gacha reload": "從資料檔重新載入抽卡名單（僅管理員）。",
    "chart": "搜尋歌曲並查看譜面資料。",
    "scores": "查看指定歌曲的玩家成績。",
    "score": "私下查詢自己的 NET 單曲成績。",
    "compare": "比較玩家之間的 CHUNITHM 成績。",
    "find": "搜尋 CHUNITHM 歌曲及譜面。",
    "anmitsu": "計算 CHUNITHM 譜面的簡化打法。",
    "rating": "反推達到目標單曲 Rating 所需的分數。",
    "border": "計算 CHUNITHM 譜面分數門檻。",
    "calculate": "計算 CHUNITHM 譜面相關數值。",
    "const": "查詢 CHUNITHM 譜面定數。",
    "recent": "查看自己在 NET 的最近遊玩紀錄。",
    "sync": "手動同步自己的 NET 成績。",
    "statistics": "查看 CHUNITHM 遊玩統計。",
    "courses": "查看 CHUNITHM 課題曲資訊。",
    "jacket": "查看 CHUNITHM 歌曲封面。",
    "best50": "查看 Rating 前 50 名成績。",
    "b30": "使用指定版本的譜面定數重算你的 NET Best 30。預設使用最新版本。",
    "mateplusb30": "使用日本版 Mate+ 定數重算你的 NET Best 30。",
    "top": "查看指定等級的最佳成績。",
    "login": "連結 CHUNITHM-NET 帳號。",
    "logout": "登出 CHUNITHM-NET 帳號。",
    "token": "查看目前的登入權杖。",
    "team": "查看 CHUNITHM 隊伍資訊。",
    "ranking": "查看 CHUNITHM 排行榜。",
    "random": "隨機選擇一首 CHUNITHM 歌曲。",
    "recommend": "根據條件推薦 CHUNITHM 歌曲。",
    "avatar": "查看 CHUNITHM 玩家頭像。",
    "chunithm": "查看 CHUNITHM 玩家資料。",
    "config": "設定 CHUNITHM 玩家資料選項。",
    "alias": "管理 CHUNITHM 歌曲別名。",
    "catalog": "查詢 CHUNITHM 歌曲與譜面目錄。",
    "loginbonus": "查看 CHUNITHM 每日登入獎勵。",
    "codex": "查看 CHUNITHM 遊戲指南。",
    "how-to-improve": "查看提升 CHUNITHM 成績的建議。",
    "whatif": "試算不同成績對 Rating 的影響。",
    "reach": "查看達成指定 Rating 的目標成績。",
    "chartview": "查看 CHUNITHM 譜面圖表。",
    "ranking team": "查看 CHUNITHM 隊伍排名。",
    "ranking rating": "查看玩家 Rating 排名。",
    "ranking score": "查看玩家成績排名。",
    "linked-verse": "查看 CHUNITHM LINKED VERSE 活動進度。",
}

_PARAMETER_DESCRIPTIONS_ZH = {
    "permissions source": "原規則位置。",
    "permissions destination": "新規則位置。",
    "permissions channel": "要設定的頻道。",
    "position": "規則位置。",
    "command_or_group": "指令或指令群組。",
    "is_allowed": "允許使用該指令。",
    "role": "身分組。",
    "version": "收錄版本。",
    "song_title_or_alias": "曲名或別名。",
    "added_alias": "要新增的別名。",
    "global_alias": "設為全域別名。",
    "removed_alias": "要移除的別名。",
    "note_density": "音符密度。",
    "bpm": "歌曲 BPM。",
    "mode": "試算模式。",
    "difficulty_or_notecount": "難度或總物量。",
    "character": "角色名稱。",
    "url": "圖片網址。",
    "search": "搜尋關鍵字。",
    "copypasta type": "迷因類型。",
    "template": "範本內容。",
    "index": "編號。",
    "set_id": "關鍵字組名稱。",
    "keyword": "觸發詞。",
    "response": "回覆內容。",
    "rate": "觸發機率。",
    "compare user": "要比較的玩家。",
    "search query": "YouTube 搜尋關鍵字。",
    "song_search query": "曲名、別名或片段。",
    "song query": "曲名、別名或遊戲曲號，例如 id:2888。",
    "rating_chart song": "曲名、別名或遊戲曲號，例如 id:2888。",
    "rating_chart source": "分析來源預設兩站比較（mixed），也可單選 Chunilib（lib）或 Chunirec（rec）。",
    "rating_chart difficulty": "譜面難度。預設 MASTER。",
    "rating_chart detailed": "預設聚焦 SS 到 MAX。開啟後顯示完整圖。",
    "tag": "社群標籤。",
    "level": "等級、定數或範圍。",
    "score": "分數。",
    "chart_constant": "譜面定數。",
    "rating": "單曲 Rating。",
    "date": "日期 YYYY-MM-DD。",
    "question": "要詢問的問題。",
    "choices": "以空格分隔的選項；多字選項請使用引號。",
    "min_val": "最小值。",
    "max_val": "最大值。",
    "type": "數值類型：整數或小數。",
    "member": "要進行操作的成員。",
    "time_str": "停權時間。",
    "arg": "要設定的值。",
    "emoji": "要使用的表情符號。",
    "user": "要套用設定的使用者。",
    "reason": "操作原因。",
    "delete_days": "封鎖時刪除訊息的天數。",
    "channel_id": "頻道 ID。",
    "role_id": "身份組 ID。",
    "account": "要追蹤或管理的帳號。",
    "channel": "要發布內容的頻道。",
    "platform": "帳號所屬平台。",
    "query": "歌曲名稱或搜尋文字。",
    "difficulty": "譜面難度。",
    "detailed": "是否顯示詳細資料。",
    "command": "要查看說明的指令。",
    "play query": "YouTube 影片連結、播放清單連結或搜尋關鍵字。",
    "add link": "YouTube 影片或播放清單連結。",
    "tts enabled": "填入 true 開啟，或填入 false 關閉。省略時切換開關。",
    "ttslang language": "填入 auto、zh-tw、zh-hk、en、ja 或 ko。省略時查看目前設定。",
}

_PARAMETER_DESCRIPTIONS_EN = {
    "song query": "Song title, alias or game song ID such as id:2888",
    "rating_chart song": "Song title, alias or game song ID such as id:2888",
    "rating_chart difficulty": "Chart difficulty. Defaults to MASTER.",
    "rating_chart source": (
        "Compare both sources (mixed) by default or select only Chunilib (lib) or Chunirec (rec)."
    ),
    "rating_chart detailed": "Show the full chart. The default focuses on SS through MAX.",
    "permissions source": "Current rule position",
    "permissions destination": "New rule position",
    "position": "Rule position",
    "command_or_group": "Command or command group",
    "is_allowed": "Allow this command",
    "role": "Target role",
    "channel": "Target channel",
    "member": "Target member",
    "difficulty": "Chart difficulty",
    "version": "Release version",
    "tag": "Community tag",
    "removed_alias": "Alias to remove",
    "search": "Search term",
    "set_id": "Keyword set",
    "keyword": "Trigger word",
    "response": "Reply text",
    "index": "Entry number",
    "rate": "Trigger probability",
    "query": "Song title or alias",
    "user": "Player to compare",
}

_COMMAND_NOTES = {
    "song": (
        "Choose **Score distribution** for the same public analysis as `/rating_chart`. "
        "Use `/score` for a private reply with your own NET score.",
        "按 **成績分佈** 開啟與 `/rating_chart` 相同的公開分析。"
        "用 `/score` 私下查自己的 NET 成績。",
    ),
    "rating_chart": (
        "Try `id:2888` on MASTER. Each site shows its own date and player count. "
        "Both can show rates and estimates when enough data is available.\n"
        "For `id:3` on MASTER, choose Chunilib. If a site has no data, switch "
        "**Analysis source**. On `id:2966` EXPERT, Chunirec has rates but lacks "
        "a group count for estimates.\n"
        "Your private `/score` results always come from NET.",
        "用 `id:2888` 的 MASTER 比較兩站。各站分列日期和人數，資料足夠時都能看達成率與推估分。\n"
        "`id:3` 的 MASTER 選 Chunilib。單站沒資料時，請切換 **分析來源**。"
        "`id:2966` 的 EXPERT 在 Chunirec 可看達成率，但缺分組人數，無法推估。\n"
        "`/score` 仍只私下查自己的 NET 成績。",
    ),
    "play": (
        "Up to 200 tracks per playlist and 200 tracks in the queue.",
        "每份播放清單最多取前 200 首，待播上限 200 首。",
    ),
    "add": (
        "Add a video or playlist to the queue, up to 200 tracks.",
        "加入影片或播放清單，待播上限 200 首。",
    ),
    "playmode": (
        "In order · Repeat one · Shuffle",
        "順序播放 · 單曲重複 · 隨機播放",
    ),
    "tts": (
        "Reads voice channel chat over music. `$PREFIXttslang` changes language.",
        "朗讀語音頻道內的文字，音樂繼續播放。用 `$PREFIXttslang` 切換語言。",
    ),
    "ttslang": (
        "Each call starts with automatic detection. `$PREFIXttslang auto` restores it.\n"
        "`zh-tw` Mandarin · `zh-hk` Cantonese · `en` English · `ja` Japanese · `ko` Korean",
        "每次通話預設啟用自動辨識。用 `$PREFIXttslang auto` 還原。\n"
        "`zh-tw` 台灣華語 · `zh-hk` 粵語 · `en` 英文 · `ja` 日文 · `ko` 韓文",
    ),
    "pick": (
        'Quote multiword options, e.g. `$PREFIXpick "New York" Tokyo`.',
        '含空格的選項請用引號包住，例如 `$PREFIXpick "New York" Tokyo`。',
    ),
    "rng": (
        "Defaults to integers from 1 to 100. Choose `float` for decimals.",
        "預設 1 到 100 的整數，選 `float` 產生小數。",
    ),
    "copypasta": (
        "Templates insert your text at `{text}`.",
        "範本會將輸入的文字填入 `{text}`。",
    ),
    "account": (
        "After signing in, sync your scores or check Best 50, recent plays, "
        "a single song or daily changes.",
        "登入後可手動同步成績，或查看 B50、最近遊玩、單曲成績與每日變化。",
    ),
    "score": (
        "Sign in via `/account`. Results for the same song may be reused for up to 3 hours.",
        "請先用 `/account` 登入。查同一首歌時，可能會沿用 3 小時內的結果。",
    ),
    "dailyupdate": (
        "Days start at 04:00 UTC+8. For an earlier day use `YYYY-MM-DD`.",
        "每日凌晨 4 點換日（UTC+8）。查歷史紀錄請填 `YYYY-MM-DD`。",
    ),
}

_COMMAND_DESCRIPTIONS_EN = {
    "alias": "Manage song aliases.",
    "b50": "View your NET Best 50.",
    "rating_chart": "Compare public chart statistics and group estimates from Chunilib and Chunirec.",
    "tags": "Find charts by community tag.",
    "song": "View song details and public chart statistics or check your own NET scores privately.",
    "sync": "Manually sync your NET scores.",
    "recent": "View your recent plays on NET.",
    "score": "Check your NET scores for one song privately.",
    "compare": "Compare scores from recent messages.",
    "dailyupdate": "View daily changes in your NET scores.",
    "login": "Link your CHUNITHM-NET account.",
    "account": "Sign in to CHUNITHM-NET, check the last successful sync or change privacy settings.",
}


def get_manual_language(ctx: PenguinContext) -> str:
    return get_chunithm_language(ctx)


def localize_command_description(
    name: str, description: str | None, language: str
) -> str:
    if language == "chinese":
        return _COMMAND_DESCRIPTIONS_ZH.get(
            name, _COMMAND_DESCRIPTIONS_ZH.get(name.split(" ", 1)[0], "")
        )
    if name in _COMMAND_DESCRIPTIONS_EN:
        return _COMMAND_DESCRIPTIONS_EN[name]
    # Voice commands include both languages on a single docstring line.
    if not description or description == "…":
        return ""
    return description.partition("\n")[0].partition(". ")[0].rstrip(".")


def localize_parameter_description(
    name: str, description: str | None, language: str, *, command: str = ""
) -> str:
    if (
        language != "chinese"
        and command in ("rating_chart", "song")
        and (localized := _PARAMETER_DESCRIPTIONS_EN.get(f"{command} {name}"))
    ):
        return localized
    if language == "chinese" or not description or description == "…":
        table = (
            _PARAMETER_DESCRIPTIONS_ZH
            if language == "chinese"
            else _PARAMETER_DESCRIPTIONS_EN
        )
        root = command.partition(" ")[0]
        return table.get(f"{root} {name}", table.get(name, ""))
    # Hybrid voice parameters share an English / Chinese description.
    if command in ("play", "add", "search", "tts", "ttslang"):
        description = description.partition(" / ")[0]
    return description.partition(". ")[0].rstrip(".")


def command_notes(name: str, language: str, prefix: str) -> str:
    notes = _COMMAND_NOTES.get(name)
    if notes is None:
        return ""
    return t(language, notes[0], notes[1]).replace("$PREFIX", prefix)


def manual_prefix(ctx: PenguinContext) -> str:
    """Return the configured prefix even when help was opened by slash command."""
    prefix = getattr(ctx, "clean_prefix", "")
    if prefix:
        return prefix

    guild_id = getattr(getattr(ctx, "guild", None), "id", None)
    prefixes = getattr(ctx.bot, "prefixes", {})
    if guild_id is not None and (prefix := prefixes.get(guild_id)):
        return prefix

    settings = getattr(ctx.bot, "settings", None)
    bot_settings = getattr(settings, "bot", None)
    return getattr(bot_settings, "default_prefix", "!")


def _add_field(embed: discord.Embed, name: str, value: str, limit: int = 1024):
    """Split long help fields on line boundaries to preserve their content."""
    chunks = []
    current = ""
    for line in value.split("\n"):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if current and len(current) + 1 + len(line) > limit:
            chunks.append(current)
            current = line
        else:
            current = line if not current else current + "\n" + line
    chunks.append(current)
    for index, chunk in enumerate(chunks):
        embed.add_field(
            name=name if index == 0 else "\u200b",
            value=chunk or "\u200b",
            inline=False,
        )


class HelpManualView(PenguinView):
    _panel_own_navigation = True

    def __init__(self, ctx: PenguinContext, index: discord.Embed):
        super().__init__(ctx, timeout=600)
        self.index = index

    async def _before_start(self, *, content: str | None = None):
        return {
            "content": content,
            "embed": self.index,
            "allowed_mentions": discord.AllowedMentions.none(),
        }


def _clip(value: str, limit: int = 1024) -> str:
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _command_usage(
    ctx: PenguinContext, command: commands.Command, language: str
) -> str:
    prefix = manual_prefix(ctx)
    arguments = command.signature.strip() if command.name != "login" else ""
    prefix_usage = f"{prefix}{command.qualified_name}"
    if arguments:
        prefix_usage += f" {arguments}"

    usage = [f"`{prefix_usage}`"]
    slash_usage = _slash_usage(ctx, command)
    if slash_usage is not None:
        usage.append(f"`{slash_usage}`")
    return t(language, " or ", " 或 ").join(usage)


def _slash_usage(ctx: PenguinContext, command: commands.Command) -> str | None:
    app_command = ctx.bot.tree.get_command(command.qualified_name.split()[0])
    if command.parent is not None and isinstance(
        app_command, discord.app_commands.Group
    ):
        app_command = app_command.get_command(command.name)
    if app_command is None:
        return None
    arguments = []
    for parameter in getattr(app_command, "parameters", ()):
        name = parameter.display_name
        arguments.append(f"<{name}>" if parameter.required else f"[{name}]")
    suffix = f" {' '.join(arguments)}" if arguments else ""
    return f"/{app_command.qualified_name}{suffix}"


def _parameter_lines(command: commands.Command, language: str) -> str:
    lines = []
    for parameter in command.clean_params.values():
        if command.name == "login":
            continue
        detail = localize_parameter_description(
            parameter.name,
            getattr(parameter, "description", None),
            language,
            command=command.qualified_name,
        )
        optional = parameter.default is not parameter.empty
        required = (
            t(language, "optional", "選填")
            if optional
            else t(language, "required", "必填")
        )
        line = f"**{parameter.name}** ({required})"
        if optional and parameter.default is not None and parameter.default != "":
            line += t(
                language,
                f" · default `{parameter.default}`",
                f" · 預設 `{parameter.default}`",
            )
        if language == "chinese":
            detail = (
                _PARAMETER_DESCRIPTIONS_ZH.get(
                    f"{command.qualified_name} {parameter.name}"
                )
                or detail
            )
        if detail:
            line += f" · {detail}"
        lines.append(line)
    return "\n".join(lines)


def _group_lines(
    ctx: PenguinContext,
    children: Iterable[commands.Command],
    language: str,
) -> str:
    prefix = manual_prefix(ctx)
    lines = []
    for child in children:
        usage = f"{prefix}{child.qualified_name}"
        if child.signature:
            usage += f" {child.signature}"
        if (slash_usage := _slash_usage(ctx, child)) is not None:
            usage += t(language, f" or {slash_usage}", f" 或 {slash_usage}")
        detail = localize_command_description(
            child.qualified_name, child.help or child.short_doc, language
        )
        lines.append(f"`{usage}`" + (f" · {detail}" if detail else ""))
    return "\n".join(lines)


def build_command_page(
    ctx: PenguinContext,
    command: commands.Command,
    language: str,
    children: list[commands.Command] | None = None,
) -> discord.Embed:
    prefix = manual_prefix(ctx)
    prefix_usage = f"{prefix}{command.qualified_name}"
    description = localize_command_description(
        command.qualified_name,
        (command.help or command.short_doc or "Command details.").replace(
            "$PREFIX", prefix
        ),
        language,
    )
    embed = discord.Embed(
        title=t(language, f"Command · {prefix_usage}", f"指令 · {prefix_usage}"),
        description=_clip(description, 4096),
        color=0x3498DB,
    )
    _add_field(
        embed,
        t(language, "Usage", "使用方式"),
        _command_usage(ctx, command, language),
    )

    if isinstance(command, commands.Group) and children:
        _add_field(
            embed,
            t(language, "Subcommands", "子指令"),
            _group_lines(ctx, children, language),
        )

    parameters = _parameter_lines(command, language)
    if parameters:
        _add_field(embed, t(language, "Arguments", "參數"), parameters)
    aliases = [alias for alias in command.aliases if alias != command.name]
    if aliases:
        _add_field(
            embed,
            t(language, "Aliases", "別名"),
            ", ".join(f"`{alias}`" for alias in aliases),
        )

    if notes := command_notes(command.qualified_name, language, prefix):
        _add_field(embed, t(language, "Details", "補充"), notes)
    return embed


def app_command_page(ctx: PenguinContext, command, language: str) -> discord.Embed:
    prefix = manual_prefix(ctx)
    name = getattr(command, "qualified_name", command.name)
    description = localize_command_description(
        name, getattr(command, "description", None), language
    )
    parameters = getattr(command, "parameters", ())
    usage_arguments = [
        f"<{parameter.display_name}>"
        if parameter.required
        else f"[{parameter.display_name}]"
        for parameter in parameters
    ]
    usage = f"/{name}"
    if usage_arguments:
        usage += f" {' '.join(usage_arguments)}"
    embed = discord.Embed(
        title=usage,
        description=description,
        color=0x3498DB,
    )
    options = []
    for parameter in parameters:
        detail = f"**{parameter.display_name}**"
        detail += (
            t(language, " (required)", "（必填）")
            if parameter.required
            else t(language, " (optional)", "（選填）")
        )
        parameter_description = localize_parameter_description(
            parameter.name, parameter.description, language, command=name
        )
        if parameter_description:
            detail += f" · {parameter_description}"
        options.append(detail)
    if options:
        _add_field(embed, t(language, "Arguments", "參數"), "\n".join(options))
    children = getattr(command, "commands", ())
    if children:
        _add_field(
            embed,
            t(language, "Subcommands", "子指令"),
            "\n".join(f"`/{child.qualified_name}`" for child in children),
        )
    if notes := command_notes(name, language, prefix):
        _add_field(embed, t(language, "Details", "補充"), notes)
    return embed


async def _command_index(
    ctx: PenguinContext, commands_list: list[commands.Command] | None
) -> discord.Embed:
    bot = ctx.bot
    if commands_list is None:
        commands_list = []
        if bot.help_command is not None:
            manual = bot.help_command.copy()
            manual.context = ctx
            for group in manual.get_bot_mapping().values():
                commands_list.extend(await manual.filter_commands(group))

    visible = {
        command
        for command in commands_list
        if command.parent is None and not command.hidden and command.name != "help"
    }
    prefix = manual_prefix(ctx)
    entries = {}
    for app in bot.tree.get_commands(type=discord.AppCommandType.chat_input):
        if app.name == "help":
            continue
        command = bot.get_command(app.name)
        if (
            command is not None
            and command not in visible
            and getattr(command, "app_command", None) is app
        ):
            continue
        entries[app.name] = f"`/{app.name}`"
    if prefix != "/":
        entries.update({c.name: f"`{prefix}{c.name}`" for c in visible})

    language = get_manual_language(ctx)
    groups = [
        ("CHUNITHM", ("song", "chart", "score", "b50", "recent", "compare")),
        (
            t(language, "Catalog", "曲庫"),
            ("song_search", "find", "tags", "alias", "jacket", "courses"),
        ),
        (t(language, "Account", "帳號"), ("login", "account", "dailyupdate")),
        (
            t(language, "Tools", "試算"),
            ("calculate", "const", "rating", "rating_chart", "border", "anmitsu"),
        ),
        (
            t(language, "Fun", "娛樂"),
            ("ask", "pick", "rng", "rcg", "gacha", "copypasta"),
        ),
        ("YouTube", ("play", "add", "search", "control", "queue", "nowplaying")),
        (
            t(language, "Playback", "播放"),
            ("previous", "pause", "next", "playmode", "stop"),
        ),
        (t(language, "Voice", "語音"), ("join", "leave", "fuckoff")),
        (t(language, "Multilingual TTS", "多語朗讀"), ("tts", "ttslang")),
        (
            t(language, "Server", "伺服器"),
            ("keyword", "permissions", "lang", "feed", "vto"),
        ),
    ]
    lines = []
    for label, names in groups:
        row = [entries.pop(name) for name in names if name in entries]
        if row:
            lines.append(f"**{label}**  {' '.join(row)}")
    if entries:
        others = " ".join(entries[name] for name in sorted(entries))
        lines.append(f"**{t(language, 'Other', '其他')}**  {others}")
    embed = discord.Embed(
        title=t(language, "Commands", "指令"),
        description="\n".join(lines),
        color=0x3498DB,
    )
    if bot.tree.get_command("song") is not None:
        embed.set_footer(text=f"{prefix}help song")
    return embed


async def show_help_manual(
    ctx: PenguinContext,
    commands_list: list[commands.Command] | None = None,
):
    from .panel import retire_previous, session_for

    await retire_previous(ctx)
    session_for(ctx).move("help", remember=False)
    if getattr(ctx, "interaction", None) is not None:
        ctx.interaction._baton = ctx
    view = HelpManualView(ctx, await _command_index(ctx, commands_list))
    session_for(ctx).active_view = view
    await view.start()
    return view
