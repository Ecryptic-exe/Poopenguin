# ruff: noqa: RUF001
"""Discord localizes commands. Replies follow the interaction or guild language."""

import discord
from discord import app_commands
from discord.app_commands import TranslationContextLocation as Location

from chuni_penguin.utils.chunithm_i18n import get_chunithm_language
from chuni_penguin.utils.localization import t

_MESSAGES = {
    "join_first": ("Join a server voice channel first.", "請先進入伺服器的語音頻道。"),
    "no_session": (
        "Join voice with `/join` or `/play`.",
        "請用 `/join` 或 `/play` 加入語音。",
    ),
    "same_channel": (
        "Join the bot's voice channel first.",
        "請先加入糞企鵝所在的語音頻道。",
    ),
    "changed": ("Voice channel changed.", "語音頻道已變更。"),
    "ended": ("The call has ended.", "通話已結束。"),
    "other_channel": ("Join the same voice channel.", "請先加入同一個語音頻道。"),
    "denied": ("You can't use this bot's commands.", "你目前無法使用糞企鵝的指令。"),
    "disabled": ("Voice controls are disabled here.", "此處未開放語音操作。"),
    "busy": (
        "The bot is already in another voice activity.",
        "糞企鵝正在進行另一個語音活動。",
    ),
    "missing_bot": (
        "Add the bot to this server first.",
        "糞企鵝必須先加入這個伺服器。",
    ),
    "ffmpeg": ("Voice playback unavailable.", "語音播放暫時無法使用。"),
    "encryption_timeout": ("Voice connection timed out.", "語音連線逾時。"),
    "join_dns": (
        "Discord voice couldn't resolve the server address.",
        "無法解析語音伺服器位址。",
    ),
    "join_timeout": ("Joining voice timed out.", "加入語音頻道逾時。"),
    "connect_failed": ("Could not join voice.", "無法加入語音頻道。"),
    "joined": ("Joined {channel} · {notice}", "已加入 {channel} · {notice}"),
    "notice": ("Edge TTS on · {language}", "Edge 朗讀開啟 · {language}"),
    "tts_on": ("TTS on · {language}", "朗讀開啟 · {language}"),
    "tts_off": ("TTS off", "朗讀關閉"),
    "tts_language_set": ("TTS · {language}", "朗讀 · {language}"),
    "tts_language_list": (
        "TTS · {language}\n{options}",
        "朗讀 · {language}\n{options}",
    ),
    "tts_language_invalid": (
        "Choose a TTS language from {options}.",
        "請從 {options} 選擇朗讀語言。",
    ),
    "voice_auto": ("Automatic", "自動辨識"),
    "voice_zh-tw": ("Mandarin (Taiwan)", "台灣華語"),
    "voice_zh-hk": ("Cantonese", "粵語"),
    "voice_en": ("English", "英文"),
    "voice_ja": ("Japanese", "日文"),
    "voice_ko": ("Korean", "韓文"),
    "left": ("Left the voice channel.", "已退出語音頻道。"),
    "nothing_to_stop": (
        "There is no voice playback to stop.",
        "目前沒有可停止的語音播放。",
    ),
    "started": ("Playing “{title}”.", "開始播放〈{title}〉。"),
    "starting": ("Loading “{title}”.", "正在載入〈{title}〉。"),
    "queued": (
        "Queued “{title}” · {count} pending",
        "已加入播放清單〈{title}〉· 待播 {count} 首",
    ),
    "playlist_added": (
        "Added {added} tracks from “{title}”. Pending: {pending}.",
        "已從〈{title}〉加入 {added} 首，目前待播 {pending} 首。",
    ),
    "playlist_skipped": (
        "Skipped {count} unavailable entries.",
        "已略過 {count} 筆無法播放的項目。",
    ),
    "playlist_limit": (
        "Only the first {limit} entries are read. Tracks beyond that can't be added.",
        "每次只讀取播放清單前 {limit} 筆，超出的歌曲無法加入。",
    ),
    "playlist_overflow": (
        "The queue holds up to {limit} pending tracks. {count} tracks couldn't be added.",
        "待播上限為 {limit} 首，有 {count} 首因超過上限而無法加入。",
    ),
    "reconnecting": ("Reconnecting to voice…", "語音正在重新連線…"),
    "bad_query": (
        "Enter a link or search term between 1 and 500 characters.",
        "請輸入 1 到 500 個字元的連結或搜尋關鍵字。",
    ),
    "keyword_only": (
        "Enter search terms. For links, use `/play` or Add.",
        "請輸入搜尋關鍵字。影片連結可用 `/play` 或「加歌」。",
    ),
    "youtube_link": (
        "Paste a YouTube video or playlist link.",
        "請貼上 YouTube 影片或播放清單連結。",
    ),
    "lookup_failed": ("YouTube unavailable.", "暫時無法取得 YouTube 資料。"),
    "playlist_lookup_failed": ("Playlist unavailable.", "無法讀取播放清單。"),
    "playlist_empty": (
        "No playable entries found in this YouTube playlist.",
        "這份 YouTube 播放清單沒有可加入的歌曲。",
    ),
    "no_audio": (
        "No playable YouTube audio track found.",
        "找不到可播放的 YouTube 音軌。",
    ),
    "no_results": ("No matching YouTube videos found.", "找不到符合的 YouTube 影片。"),
    "choose": ("YouTube", "YouTube"),
    "select": ("Choose a video to play", "選擇要播放的影片"),
    "owner_only": ("Only the requester can choose.", "僅限搜尋者選歌。"),
    "selecting": ("Adding…", "加入中…"),
    "queue_full": (
        "Can't add tracks. The queue already has {limit} pending tracks.",
        "待播歌曲已達 {limit} 首上限，無法再加入。",
    ),
    "failed": ("Couldn't play “{title}”.", "無法播放〈{title}〉。"),
    "no_previous": ("No previous track.", "目前沒有上一首。"),
    "went_back": ("Switched to the previous track.", "已切換到上一首。"),
    "nothing_playing": ("Nothing is playing.", "目前沒有播放中的歌曲。"),
    "music_paused": ("Music paused.", "音樂已暫停。"),
    "music_resumed": ("Music resumed.", "音樂已繼續播放。"),
    "no_skip": ("No track to skip.", "目前沒有可跳過的歌曲。"),
    "skipped": ("Skipped the current track.", "已跳過目前的歌曲。"),
    "mode_off": ("In order", "順序播放"),
    "mode_one": ("Repeat one", "單曲重複"),
    "mode_shuffle": ("Shuffle", "隨機播放"),
    "mode_changed": ("Playback mode is now {mode}.", "已切換為「{mode}」。"),
    "playing": ("Playing", "播放中"),
    "loading": ("Loading", "載入中"),
    "paused": ("Paused", "已暫停"),
    "error": ("Voice control failed.", "語音操作失敗。"),
    "footer": (
        "{count} queued · TTS {state} · {language}",
        "待播 {count} 首 · 朗讀{state} · {language}",
    ),
    "on": ("on", "開啟"),
    "off": ("off", "關閉"),
    "pause": ("Pause", "暫停"),
    "resume": ("Resume", "播放"),
    "leave": ("Leave", "退出通話"),
    "queue": ("Queue", "播放清單"),
    "add": ("Add", "加歌"),
    "search_title": ("Search YouTube", "搜尋 YouTube"),
    "link": ("YouTube video or playlist link", "YouTube 影片或播放清單連結"),
    "keywords": ("Search terms", "搜尋關鍵字"),
}


def text(source: object, key: str, **values: object) -> str:
    """Translate the template before substituting titles and other user data."""
    language = source if isinstance(source, str) else get_chunithm_language(source)
    return t(language, *_MESSAGES[key]).format(**values)


# The English defaults come from the hybrid commands. Each pair is zh-TW, zh-CN.
_COMMANDS = {
    "join": ("加入你的語音頻道並朗讀文字聊天。", "加入你的语音频道并朗读文字聊天。"),
    "play": (
        "播放 YouTube 影片或播放清單，也可輸入歌名搜尋。",
        "播放 YouTube 视频或播放列表，也可输入歌名搜索。",
    ),
    "add": (
        "將 YouTube 影片或播放清單加入待播清單。",
        "将 YouTube 视频或播放列表加入待播队列。",
    ),
    "search": ("搜尋 YouTube 並從結果中選歌。", "搜索 YouTube 并从结果中选歌。"),
    "control": ("開啟播放控制面板。", "打开播放控制面板。"),
    "previous": ("播放上一首。", "播放上一首。"),
    "pause": ("暫停或繼續播放音樂。", "暂停或继续播放音乐。"),
    "next": ("跳到下一首。", "跳到下一首。"),
    "playmode": (
        "切換順序播放、單曲重複和隨機播放。",
        "切换顺序播放、单曲循环和随机播放。",
    ),
    "queue": ("查看待播清單。", "查看待播队列。"),
    "nowplaying": ("查看目前播放的歌曲和進度。", "查看当前播放的歌曲和进度。"),
    "tts": ("開啟或關閉語音頻道的文字朗讀。", "开启或关闭语音频道的文字朗读。"),
    "ttslang": ("查看或切換朗讀語言。", "查看或切换朗读语言。"),
    "leave": ("退出語音頻道。", "退出语音频道。"),
    "stop": ("退出語音頻道，或停止電台與猜歌。", "退出语音频道，或停止电台与猜歌。"),
}
_COMMANDS["fuckoff"] = _COMMANDS["leave"]

_OPTION_NAMES = {
    ("play", "query"): ("連結或關鍵字", "链接或关键词"),
    ("add", "link"): ("連結", "链接"),
    ("search", "query"): ("關鍵字", "关键词"),
    ("tts", "enabled"): ("開啟朗讀", "开启朗读"),
    ("ttslang", "language"): ("語言", "语言"),
}
_OPTION_DESCRIPTIONS = {
    ("play", "query"): (
        "YouTube 影片連結、播放清單連結或搜尋關鍵字",
        "YouTube 视频链接、播放列表链接或搜索关键词",
    ),
    ("add", "link"): ("YouTube 影片或播放清單連結", "YouTube 视频或播放列表链接"),
    ("search", "query"): ("輸入要搜尋的歌名或關鍵字", "输入要搜索的歌名或关键词"),
    ("tts", "enabled"): (
        "選擇是否開啟朗讀，留空即可切換",
        "选择是否开启朗读，留空即可切换",
    ),
    ("ttslang", "language"): (
        "選擇朗讀語言或自動辨識，留空可查看目前設定",
        "选择朗读语言或自动识别，留空可查看当前设置",
    ),
}
_VOICES_CN = {
    "auto": "自动识别",
    "zh-tw": "台湾普通话",
    "zh-hk": "粤语",
    "en": "英语",
    "ja": "日语",
    "ko": "韩语",
}


def voice_localizations(code: str) -> dict[discord.Locale, str]:
    """Use the same labels when another translator owns the command tree."""
    return {
        discord.Locale.taiwan_chinese: text("chinese", f"voice_{code}"),
        discord.Locale.chinese: _VOICES_CN[code],
    }


class VoiceTranslator(app_commands.Translator):
    """Translate only this extension's metadata, never input or track titles."""

    async def translate(self, string, locale, context):
        if locale not in (discord.Locale.taiwan_chinese, discord.Locale.chinese):
            return None
        location, data = context.location, context.data
        if location is Location.choice_name:
            # Discord supplies the choice without its parent command.
            code = string.extras.get("media_voice_code")
            if code not in _VOICES_CN:
                return None
            return voice_localizations(code)[locale]
        if location is Location.command_description and data.module == __package__:
            labels = _COMMANDS.get(data.name)
        elif (
            location in (Location.parameter_name, Location.parameter_description)
            and data.command.module == __package__
        ):
            table = (
                _OPTION_NAMES
                if location is Location.parameter_name
                else _OPTION_DESCRIPTIONS
            )
            labels = table.get((data.command.name, data.name))
        else:
            return None
        if labels is None:
            return None
        return labels[0] if locale is discord.Locale.taiwan_chinese else labels[1]
