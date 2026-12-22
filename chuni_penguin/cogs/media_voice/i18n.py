# ruff: noqa: RUF001
"""Voice UI strings. Follow the bot's guild override and configured fallback."""

from chuni_penguin.utils.chunithm_i18n import get_chunithm_language
from chuni_penguin.utils.localization import t

_MESSAGES = {
    "join_first": ("Join a server voice channel first.", "請先進入伺服器的語音頻道。"),
    "no_session": (
        "Use `/join` or `/play` to start a voice session.",
        "目前沒有可操作的語音播放。請用 `/join` 或 `/play` 加入。",
    ),
    "same_channel": (
        "Join the bot's voice channel first.",
        "請先加入糞企鵝所在的語音頻道。",
    ),
    "changed": (
        "Your voice channel changed. Run the command again.",
        "語音頻道已變更，請重新執行指令。",
    ),
    "ended": (
        "The original call ended. Run the command again.",
        "原本的通話已結束，請重新執行指令。",
    ),
    "other_channel": (
        "The bot is in another voice channel. Join it to use these controls.",
        "糞企鵝正在另一個語音頻道。請加入同一個頻道後再操作。",
    ),
    "denied": ("You can't use this bot's commands.", "你目前無法使用糞企鵝的指令。"),
    "disabled": (
        "This voice command is disabled for this channel or your role.",
        "這個語音指令在此頻道或對你的身分組停用。",
    ),
    "busy": (
        "The bot is already in another voice activity.",
        "糞企鵝正在進行另一個語音活動。",
    ),
    "missing_bot": (
        "Add the bot to this server first.",
        "糞企鵝必須先加入這個伺服器。",
    ),
    "ffmpeg": (
        "Voice playback requires FFmpeg on the bot's PATH.",
        "語音播放需要 FFmpeg。請讓機器人的執行環境能從 PATH 找到 ffmpeg。",
    ),
    "encryption_timeout": (
        "Discord voice encryption timed out. Try `/join` again.",
        "Discord 語音加密連線逾時，請重新執行 `/join`。",
    ),
    "join_dns": (
        "The bot couldn't resolve the Discord voice server. Check its DNS or VPN connection and try `/join` again.",
        "機器人無法解析 Discord 語音伺服器的網址。請檢查機器人的 DNS 或 VPN 連線後再試一次 `/join`。",
    ),
    "join_timeout": (
        "Joining Discord voice timed out. Check the bot's network and DNS, then try `/join` again.",
        "加入 Discord 語音頻道逾時。請檢查機器人的網路和 DNS 後再試一次 `/join`。",
    ),
    "connect_failed": (
        "Couldn't join. Check voice permissions, the channel limit, and the bot's voice dependencies.",
        "無法加入語音頻道。請確認語音權限、頻道人數及機器人的語音依賴。",
    ),
    "joined": (
        "Joined {channel}.\n{notice} Use `/tts` to toggle it.",
        "已加入 {channel}。\n{notice} 使用 `/tts` 切換。",
    ),
    "notice": (
        "TTS is on ({language}). Voice channel chat is sent to Microsoft Edge TTS for speech synthesis.",
        "朗讀已開啟（{language}）。語音頻道的文字聊天會送到 Microsoft Edge TTS 合成。",
    ),
    "tts_on": ("TTS is on ({language}).", "朗讀已開啟（{language}）。"),
    "tts_off": ("TTS is off.", "朗讀已關閉。"),
    "tts_language_set": (
        "New chat messages will use {language} for TTS.",
        "接下來的訊息會使用「{language}」朗讀。",
    ),
    "tts_language_list": (
        "Current TTS language is {language}.\nUse `!ttslang` followed by one of {options}.",
        "目前朗讀語言為「{language}」。\n用 `!ttslang` 搭配 {options} 即可切換。",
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
        "Added “{title}” to the queue. Pending: {count}.",
        "已加入播放清單〈{title}〉，目前待播 {count} 首。",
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
    "pending": ("Up next ({count})", "待播歌曲（{count} 首）"),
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
    "lookup_failed": (
        "Couldn't reach YouTube. Try again later or choose another public video.",
        "暫時無法取得 YouTube 資料。請稍後重試，或換一個公開影片。",
    ),
    "playlist_lookup_failed": (
        "Couldn't read that YouTube playlist. Check that it's public or unlisted, then try again.",
        "無法讀取該 YouTube 播放清單。請確認清單為公開或不公開（知道連結即可觀看），再試一次。",
    ),
    "playlist_empty": (
        "No playable entries found in this YouTube playlist.",
        "這份 YouTube 播放清單沒有可加入的歌曲。",
    ),
    "no_audio": (
        "No playable YouTube audio track found.",
        "找不到可播放的 YouTube 音軌。",
    ),
    "no_results": ("No matching YouTube videos found.", "找不到符合的 YouTube 影片。"),
    "choose": ("Choose a YouTube video to play.", "請選擇要播放的 YouTube 影片。"),
    "select": ("Choose a video to play", "選擇要播放的影片"),
    "owner_only": (
        "Only the person who searched can choose a video.",
        "請由發起搜尋的人選擇歌曲。",
    ),
    "selecting": ("Still processing the previous selection.", "正在處理上一次選擇。"),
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
    "empty": ("The queue is empty.", "目前沒有待播歌曲。"),
    "error": ("Voice control failed. Please try again.", "語音操作失敗，請稍後再試。"),
    "controls": ("Playback", "語音播放"),
    "footer": (
        "{count} queued · TTS {state} ({language}) · {mode}",
        "待播 {count} 首 · 朗讀{state}（{language}） · {mode}",
    ),
    "on": ("on", "開啟"),
    "off": ("off", "關閉"),
    "previous": ("Previous", "前一首"),
    "pause": ("Pause", "暫停"),
    "resume": ("Resume", "播放"),
    "next": ("Next", "下一首"),
    "leave": ("Leave", "退出通話"),
    "queue": ("Queue", "播放清單"),
    "now": ("Now playing", "正在播放"),
    "add": ("Add", "加歌"),
    "search": ("Search", "搜尋歌曲"),
    "search_title": ("Search YouTube", "搜尋 YouTube"),
    "link": ("YouTube video or playlist link", "YouTube 影片或播放清單連結"),
    "keywords": ("Search terms", "搜尋關鍵字"),
}


def text(source: object, key: str, **values: object) -> str:
    """Translate the template before substituting titles and other user data."""
    language = source if isinstance(source, str) else get_chunithm_language(source)
    return t(language, *_MESSAGES[key]).format(**values)
