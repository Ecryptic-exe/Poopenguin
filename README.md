# Poopenguin 🐧 糞企鵝

Poopenguin 是一隻支援繁體中文和英文的 Discord 機器人。你可以用它查 CHUNITHM 譜面與成績、抽卡、在語音頻道點歌，或讓它用廣東話讀出聊天訊息。

**玩家介面 v2027.1**　[離線交付與重建](DELIVERY-2027.1.md)　[輸入檔與缺件處理](docs/OFFLINE_SOURCES-2027.1.md)

[繁中與英文速查](preview/changes.md)　[手機預覽](preview/index.html)　[互動分析卡](preview/analysis.html)　[指令與功能](#入口與功能路徑)　[2027.1 驗證進度](docs/PHASES-2027.1.md)　[曲庫與來源](docs/PUBLIC_SOURCES.md)

**想把機器人架到自己的伺服器？** 從 [首次安裝](#首次安裝) 開始。只需一個 Discord Bot Token 就能使用基本功能。音樂、語音朗讀和本機 AI 可以之後再設定。

**伺服器已經有機器人？** 在 Discord 輸入 `/menu`，或直接看 [玩家入門](#玩家入門) 和 [音樂與語音朗讀](#音樂與語音朗讀)。

[啟動與驗收](#啟動與驗收) · [選用模組](#選用模組) · [本機 AI](#本機-ai) · [常見問題](#常見問題) · [備份與更新](#備份與更新)

首次只想看操作效果，可直接下載整份專案後開啟 [手機預覽](preview/index.html)。預覽使用合成資料，不需設定 Token 或登入。

## 首次安裝

以下以 Windows PowerShell 為例。也可以在 PyCharm 的 Terminal 選用 PowerShell。請用有權管理目標 Discord 伺服器的帳號操作。

### 1. 建立 Discord 機器人

1. 開啟 [Discord Developer Portal](https://discord.com/developers/applications)，按 **New Application**，輸入名稱並建立應用程式。已有應用程式可以直接選取。
2. 進入 **Bot → Privileged Gateway Intents**，開啟 **Message Content Intent** 並儲存。Poopenguin 會向 Discord 要求這項權限，以便讀取文字指令和待朗讀訊息。
3. 在 **Installation** 啟用 **Guild Install**，將 **Install Link** 設為 **Discord Provided Link**。在 **Default Install Settings → Guild Install** 勾選 `bot` 和 `applications.commands`，再依下表選擇 Bot 權限並儲存。
4. 複製 **Install Link**，在瀏覽器開啟，選 **Add to Server**，選取伺服器並授權。確認成員名單中出現機器人。此時顯示離線是正常的。

| 用途 | Bot 需要的頻道權限 |
| --- | --- |
| 指令與互動面板 | 檢視頻道、傳送訊息、嵌入連結、讀取訊息歷史紀錄 |
| 成績圖與附件 | 附加檔案 |
| 播歌與朗讀 | 連線、說話，並允許機器人讀取語音頻道內的文字聊天 |

基本功能不需要授予 Bot **Administrator**。若頻道有個別權限設定，也請在該頻道確認。可參考 [Discord 官方安裝指南](https://docs.discord.com/developers/quick-start/getting-started) 和 [Message Content Intent 說明](https://docs.discord.com/developers/events/gateway#message-content-intent)。

### 2. 安裝工具並下載專案

已安裝 [Git](https://git-scm.com/install/windows) 和 [uv](https://docs.astral.sh/uv/getting-started/installation/) 可以跳過這兩行。uv 會管理 Python 和專案套件。

```powershell
winget install --id Git.Git --exact --source winget
winget install --id astral-sh.uv --exact
```

重開終端機，在想放置專案的目錄執行以下指令。若已下載 ZIP，請先解壓縮，直接進入含有 `launcher.py` 和 `pyproject.toml` 的資料夾，跳過這兩行。

```powershell
git clone https://github.com/Ecryptic-exe/Poopenguin.git
Set-Location Poopenguin
```

**後續指令都在專案根目錄執行。** 使用 uv 安裝 [Python 3.14](https://docs.astral.sh/uv/guides/install-python/) 和鎖定版本的套件，包含成績圖表所需的 `rating` 套件。

```powershell
uv python install 3.14
uv sync --locked --no-dev --extra rating --python 3.14
```

### 3. 填入 Token 並選擇介面語言

以下指令會從 [bot.example.ini](bot.example.ini) 和 [.env.example](.env.example) 建立缺少的設定檔，保留已有的內容。

```powershell
if (-not (Test-Path -LiteralPath 'bot.ini')) { Copy-Item -LiteralPath 'bot.example.ini' -Destination 'bot.ini' }
if (-not (Test-Path -LiteralPath '.env')) { Copy-Item -LiteralPath '.env.example' -Destination '.env' }
notepad .env
```

回到 Developer Portal 的 **Bot → Token**。新機器人可按 **Reset Token** 取得 Token。已有可用 Token 就沿用，重設會令舊 Token 立即失效。

在 `.env` 找到 `TOKEN=`，把等號右側換成剛取得的 Bot Token 並儲存。只貼上 Token 本身，省略 `Bot` 前綴。Application ID 和 Client Secret 都不能用來登入 Bot。

```dotenv
TOKEN=請換成你的機器人Token
```

> **保護你的 Token**　請勿上傳 `.env`、`bot.ini`、`data/` 或公開含有憑證的截圖。若 Token 外洩，立即在 Developer Portal 重設，更新 `.env` 後重啟。

預設文字指令前綴為 `!`，介面預設為英文。想用繁體中文，請用 `notepad bot.ini` 開啟設定檔，在檔案末尾加入以下兩行。已有 `[fun]` 時，只需修改該區的 `language`。`[bot]` 的 `token` 保持空白即可。

```ini
[fun]
language = chinese
```

改回英文用 `language = english`。要更換文字指令前綴，可在 `.env` 設定 `BOT_PREFIX`。下文範例都使用 `!`。

### 4. 建立曲庫並離線檢查

**只有全新安裝才執行這兩行。** 第一行會在 `data/penguin.sqlite3` 建立本機曲庫，第二行匯入隨專案提供的社群譜面標註。已有資料庫請跳過，改看 [備份與更新](#備份與更新)。

```powershell
uv run --no-sync python -X utf8 -m penguin init
uv run --no-sync python -X utf8 -m penguin import-annotations --apply
```

接著檢查預設模組能否載入。

```powershell
uv run --no-sync python -X utf8 -m penguin check
```

在 `reports/startup.json` 看到 `"complete": true` 和 `"network_attempts": 0` 就代表離線檢查通過。這項檢查使用暫存資料庫，正式資料庫、Token 和選用模組仍需在啟動時確認。

## 啟動與驗收

每次啟動只需在專案根目錄執行這一行。請保留 `--env-file .env`，啟動程式才會讀取剛才的設定。

> **沿用舊 Bot 的使用者請留意**　正常啟動會更新這個 Discord 應用程式的全域斜線指令。若只想確認 Token 有效，請先用 [常見問題](#常見問題) 中的 `discord-check`。

```powershell
uv run --no-sync python -X utf8 launcher.py --env-file .env
```

1. 在終端機確認出現 `Logged in as`，且 Discord 中的機器人已上線。
2. 正常啟動會自動同步全域斜線指令。看到 `Synced … slash commands globally on startup` 後，在伺服器輸入 `/menu`，確認可以打開主選單。
3. 輸入 `/chart` 並搜尋一首歌，測試曲庫。再輸入 `!help`，確認文字指令也能收到回覆。

運行期間請保持終端機開啟。按 `Ctrl+C` 停止。修改設定後，等原本的程序結束再啟動一次，以免機器人回覆兩次。

## 玩家入門

| 我想做什麼 | 在 Discord 操作 |
| --- | --- |
| 看功能與指令說明 | `/menu` 開啟主選單，`/help` 查閱說明 |
| 查歌、看譜面或成績分佈 | `/chart` 搜尋歌名，再從歌曲卡選擇難度與功能 |
| 管理帳號與同步 | 用 `/login` 登入 CHUNITHM-NET，再到 `/account` 選擇同步或檢視紀錄 |
| 查個人成績 | `/score` 找歌，或從自己的歌曲卡開啟「我的成績」 |
| 看國際版 Best 50 | `/b50` 或帳號面板的 Best 50，包含 Best 30 和 New 20 |
| 看日服 All 30 | 從帳號紀錄選 All 30，合併新舊譜面後取最高的 30 張 |
| 算 Rating、定數或容錯 | `/tools` 選擇計算工具 |
| 抽卡、抽籤或讓企鵝幫忙選 | `/gacha`、`/rng`、`/pick`、`/ask` |

**All 30** 預設可用。連結 NET 後，機器人會讀取你的全部最佳成績，按最新收錄的日服譜面定數（目前為 Mate+）重算。只計入曲目 ID、曲名、難度都符合且有定數的譜面。圖上的 Rating 以 30 格計算，未滿 30 張的空格按 0 分計。結果會標示使用的曲庫版本，並沿用 Best 50 的隱私設定。

請在私人表單提交登入資料，不要貼到公開頻道。個人成績使用 CHUNITHM-NET，Chunilib 和 Chunirec 的公開統計用於比較譜面。

## 入口與功能路徑

**2027.1 玩家速查**　[找歌與換歌](#找歌與換歌) · [查自己的 NET 成績](#查自己的-net-成績) · [成績分佈](#成績分佈) · [English guide](preview/changes.md#english)

Discord 互動依你的用戶端語言顯示，未支援的語言沿用伺服器偏好或預設值。離線手機預覽上方可切換 **繁中**／**English**，分析頁用 **繁中**／**EN**。這些按鈕只改預覽語言。

用 `/help` 查看目前可用的指令與工具。主選單與工具箱保留文字捷徑 `!menu`、`!tools`。前綴以伺服器設定為準。

| 入口 | 用法 |
| --- | --- |
| `/song_search` | 輸入曲名片段或別名。用 **選一首歌開啟** 查看單曲，在歌曲資訊頁按 **返回搜尋結果** 繼續選。 |
| `/song` | 依譜面提供最多六項功能，包括歌曲資訊、視譜、我的成績、音符明細、容錯／失分、成績分佈。下方選單切換難度或 WORLD’S END 版本。 |
| `/chart` | 有圖時可直接切換**鏡像視譜**。按 **Song** 展開同一張卡，保留難度與鏡像。取圖失敗可以重試或切回正譜。 |
| `/score` | 查看單曲成績。按 **Song** 回到同一張譜的歌曲資訊。 |
| `/rating_chart` | 比較兩站的公開譜面統計與推估分，或單看其中一站。 |
| `/rating` | 反推目標單曲 Rating 所需分數。 |
| `/find`、`/tags`、`/alias` | 找譜、依標籤篩選與管理別名。 |
| `/calculate`、`/const`、`/border`、`/anmitsu` | 試算 Rating、定數、容錯與餡蜜。 |
| `/login`、`/account` | 私下登入 CHUNITHM-NET，管理帳號、同步或查看自己的成績。 |
| `/b50`、`/recent`、`/dailyupdate` | 看 Best 50、最近遊玩與當日成績變化。 |
| `/compare` | 比較最近成績訊息對應的最佳成績。也可回覆訊息用 `!compare`，或右鍵選 **View your score**。 |
| `/permissions` | 管理者設定指令權限。 |

`/song`、`/chart`、`/score` 留空歌名會開啟搜尋表單。視譜連結只在 sdvx.in 能對應該難度和版本時顯示。缺圖時仍可從 **Song** 查看音符、成績與可用統計。開發者可參考[原始圖層保存方法](docs/CHART_LAYERS.md)。

### 找歌與換歌

- 已知曲號時，把 `/song_search` 顯示的 `id:2765` 原樣貼到 `/song`、`/chart` 或 `/score`。同名歌曲請核對曲號與版本。
- `/chart` 或 `/score` 找不到歌時按 **重新輸入** 修改原詞。看到候選清單時，即使只有一首也要選取確認。`/song_search` 的結果較多時可用 **下一頁**。
- 在單曲選單按 **重新搜尋** 可修改目前的搜尋詞，取消表單會保留原卡。直接用 `/chart` 或 `/score` 查到結果後，按 **查下一首** 會開啟空白表單。

- 從 `/song_search` 開啟後，若正在看分析，先按 **返回單曲**，再在歌曲資訊頁按 **返回搜尋結果**。表單過期時從目前的卡片再開一次。整張卡過期時重新執行原指令。
- 鏡像載入失敗可按 **重試** 或 **還原正譜**。若這個難度沒有圖，在 `/chart` 按 **Song** 展開功能，再選其他難度或 **音符明細**。舊版 WORLD’S END 有時只有圖片，沒有可開啟的外部連結。

[手機預覽](preview/index.html)使用既有合成示例，未示範的操作會停用。第五個分頁開啟[公開譜面分析](preview/analysis.html#2888)，也可直接看[達成率](preview/analysis.html#2765)。預覽不會登入或查詢個人成績。

### 查自己的 NET 成績

1. 用 `/login` 登入 CHUNITHM-NET。已登入可直接用 `/recent` 看最近遊玩。
2. 查單曲時，用 `/score` 輸入歌名。已開啟自己的 `/song` 歌曲卡時，按 **我的成績 · 僅本人**。個人成績會以只有你看得到的私密回覆顯示。
3. 如果缺少成績，在 `/account` 按 **同步成績**。等同步完成後再查一次。若登入已失效，先用 `/login` 重新登入。舊卡失效時，重新開啟 `/score`。

登入後也可在 `/account` 查看 **Best 50**、**最近遊玩**、**單曲查分**、**All 30** 和 **每日變化**。按 **查下一首** 開空白輸入框。若 MASTER 沒有紀錄，單曲卡會指出有成績的難度，選擇該難度即可查看。同一張卡可用 **Song** 返回歌曲資訊。要登出，開啟 **帳號設定**，按 **登出 NET** 並確認。

個人成績只查 CHUNITHM-NET，只有你主動查詢或同步時才抓取。`/dailyupdate` 用來查看當日變化，不會排程抓分。每天 04:00（UTC+8）起算。當天第一次手動查詢建立基準，再查才有可比較的變化。明確重新登入後，第一次成功查詢會建立新基準，避免混用不同帳號的分數。舊基準保留在原本的 30 天範圍內。一般同步與自動更新登入狀態不重設基準。單曲查詢結果最多快取 3 小時。舊資料仍保留，不會併入查分或 Best 50。

`/account` 的 **單曲查分** 有結果時可按 **查下一首** 或 **返回帳號**。查無歌曲或成績時，按 **查詢成績** 改用其他曲名或曲號。舊版個人混合查分、Chunirec 綁定及 Chunilib 匯入入口已退役。`mixed` 只用於公開譜面分析。

本版僅做離線核對，尚未在 Discord 實機驗證登入、查分與同步。

### 成績分佈

在 `/rating_chart` 的 `song` 填 `id:2888`，其餘留空，就能比較兩站的 MASTER。已用 `/song` 找到歌時，選好難度再按 **成績分佈**，會開啟同一套分析卡。

| 想看什麼 | `song` | `difficulty` | `source` | 怎麼讀 |
| --- | --- | --- | --- | --- |
| 比較兩站 | `id:2888` hyperreality | MASTER | 兩站比較（`mixed`） | Chunilib 在 2026-10-30 擷取到 1,650 人，Chunirec 在 2026-10-04 擷取到 7,569 人。玩家可能重疊，兩站人數不能相加。 |
| 查單站達成率 | `id:3` B.B.K.K.B.K.K. | MASTER | Chunilib（`lib`） | 隨附樣本有 1,267 人。若單選 Chunirec 看不到資料，在 **分析來源** 改選 Chunilib。 |
| 查有實測但無推估的譜面 | `id:2966` 月葬 | EXPERT | Chunirec（`rec`） | 可看 2,012 人的達成率。Rating 15.00 組有均分卻缺人數，該站無法推估這張譜。 |

兩站都能提供實測與推估。單選只查所選站，缺資料時可手動切回 **兩站比較**。分析來源只影響公開統計。`/score` 仍以私密回覆顯示你自己的 NET 成績。

預設開啟聚焦圖。`detailed` 設為 `true` 或按 **完整圖** 可看完整範圍。依資料選 **達成率**、**實力分組** 或 **推估分**，看完按 **返回總覽**。每組至少要有 100 人，且均分與評級資料相容，才會推估。推估分描述群體，無法保證你會拿到這個分數。

[試看 #2888](preview/analysis.html#2888) 時，卡片底部的按鈕表示切換後的圖。看到 **完整圖** 代表目前是聚焦圖，按下後改顯示 **聚焦圖**。只有附圖才有此按鈕。分組表用 **切換頁次／歌曲** 翻頁，按 **返回總覽** 回到圖表，按 **返回單曲** 回歌曲資訊。

[試看 #2966](preview/analysis.html#2966) 時，選 EXPERT 與 Chunirec，查看 **資料說明**。缺人數不等於零人。只剩一站有資料時可先看該站，或切換難度與來源。Discord 暫時讀取失敗時可按卡上出現的 **重試**。離線預覽不會重新抓取資料。

本版離線核對顯示，至少一站有整體統計的譜面共 **3,346 張**，其中 24 張兩站都有，12 張有共同分組可比較。至少有一個合格推估點的譜面，Chunilib 有 1,015 張，Chunirec 有 23 張。詳見[公開資料說明](docs/PUBLIC_SOURCES.md)及[模型覆蓋結果](docs/evidence/model-coverage.json)。

## 音樂與語音朗讀

語音模組 `media_voice` 預設啟用。請在執行 Bot 的電腦安裝 FFmpeg 來解碼音訊。YouTube 播放還需要 [Deno](https://docs.deno.com/runtime/getting_started/installation/) 供 [yt-dlp 解析影片](https://github.com/yt-dlp/yt-dlp/wiki/EJS#deno)。

```powershell
winget install --id Gyan.FFmpeg --exact
winget install --id DenoLand.Deno --exact
```

重開終端機或 PyCharm，確認 `ffmpeg -version` 和 `deno --version` 都能顯示版本，再啟動 Bot。

1. 先加入 Discord 語音頻道，輸入 `/join` 讓企鵝加入。**朗讀預設開啟，文字會送往 Microsoft Edge TTS 合成。** 不想朗讀時可立即輸入 `!tts false`。
2. 想聽廣東話，輸入 **`!ttslang zh-hk`**，或在 `/ttslang` 選「粵語」。打開 **同一個語音頻道內建的文字聊天**，傳送「今日食咩好？」試聽。
3. 在 `/play` 輸入 YouTube 連結或歌名。用 `/control` 控制播放、`/queue` 看清單、`/playmode` 切換順序、單曲重複或隨機播放。
4. 用 `/leave` 或 `/stop` 退出語音並清空本次清單。

`!tts true` 重新開啟朗讀。`!ttslang` 查看目前語言，`!ttslang auto` 恢復自動辨識。也可指定 `zh-tw`、`en`、`ja` 或 `ko`。每次新通話都從自動辨識開始。

**介面語言和朗讀語言分開設定。** `/play` 等語音指令的說明和選項跟隨 Discord 用戶端語言。面板和回覆優先使用伺服器的語言設定，未指定時沿用 `bot.ini`。更換朗讀聲音不會改變介面。

用 `/control` 開啟兩排按鈕。第二排最右邊顯示目前模式，按一下就會切換，依序為 **順序播放（預設）→ 單曲重複 → 隨機播放 → 順序播放**。也可用 `/playmode`、`!pmode` 或 `!loop`。 用 `/leave`、`/stop` 或 `/fuckoff` 退出並清空本次播放清單。

更多操作見 [語音指令、別名與播放規則](docs/POOPENGUIN_FEATURES.md#語音播放與中文朗讀)。

## 聊天與娛樂

預設載入經文辨識與聊天回覆。伺服器聊天中出現經文引文時，企鵝會回覆經文和出處。三位不同成員在同一頻道連續貼出相同文字時，企鵝會複讀一次。另支援提及回覆與已設定的頻道自動反應。

用 `/keyword list` 查現有關鍵字組。新安裝的清單為空。伺服器管理員可依序設定跨伺服器共用的回覆組。

1. 用 `/keyword create` 建立一組，例如 `hello`。
2. 用 `/keyword addkeyword` 選同一個 `set_id`，把 `keyword` 設為「早安」。
3. 用 `/keyword addresponse` 選同一個 `set_id`，把 `response` 設為「早安，企鵝！」。

新建組預設啟用，觸發率為 100%。用 `/keyword rate` 調整機率，`/keyword disable` 暫停該組。

預設提供 `/ask`、`/pick`、`/rng`、`/rcg`、`/gacha`、`/copypasta`（文字別名 `cp`）。模板與關鍵字共用資料放在 `data/poopenguin/`。修改模板需伺服器管理員權限，修改卡池需 Bot 擁有者權限。

預設關閉自動封禁、投票、額外管理指令、Bluesky 轉發與 LM Studio。經文與關鍵字回覆沿用預設設定即可。在 `[cogs]` 的 `enabled` 或 `extra` 明列 `poopenguin.messages_cog` 會一併啟用已設定的頻道自動封禁規則。

其他模組見 [Poopenguin 功能清單](docs/POOPENGUIN_FEATURES.md)。原功能盤點見 [B 功能對照](docs/B_FEATURES.md)。

## 社群標籤

社群標籤已掛到 834 張實際譜面；兩個額外未編號原列保留來源原文而不啟用，詳見 [資料整合說明](docs/DATA_INTEGRATION.md)。v3 沒有已產生的語義結果，UI 不顯示空白欄位，也不觸發 LLM 補造分析。

## 選用模組

在 `.env` **修改原有的 `BOT_COGS_EXTRA=` 那一行**，用半形逗號分隔需要的模組，儲存後重啟。下例同時啟用進階成績指令和伺服器管理。

```dotenv
BOT_COGS_EXTRA=chunithm.best_plays,poopenguin.admin_cog
```

| 模組 | 啟用後可使用 |
| --- | --- |
| `chunithm.best_plays` | `/best50`、`!b50` 和支援版本選擇的 `/b30` |
| `poopenguin.admin_cog` | 伺服器管理員用 `!lang` 或 `/lang` 切換中英文，另有自動反應與管理設定 |
| `poopenguin.messages_cog` | 聊天回覆預設啟用。明列此項還會啟用已設定的自動管理規則 |
| `poopenguin.ai_cog` | `/chat`、`/chatreset`，需先設定下方的本機模型 |
| `poopenguin.vote_cog` | 投票禁言和投票設定 |
| `poopenguin.feed_cog` | 追蹤 Bluesky 帳號並自動發文到指定頻道 |
| `poopenguin.scripture_cog` | 預設啟用，辨識聊天中的經文引述 |

每個設定鍵只寫一次。`BOT_COGS_EXTRA` 有值時會取代 `bot.ini` 的 `[cogs] extra`。若同時列入 `BOT_COGS_DISABLED`，停用優先。使用 `[cogs] enabled` 白名單時，記得納入需要的預設模組，例如 `media_voice`。

**指定曲庫版本**　啟用 `chunithm.best_plays` 後，`/b30` 的 `version` 欄位會提示可選版本，留空和面板的 All 30 採用相同曲庫。也可用 `!mateplusb30` 或 `!mpb30` 指定 TSAIBEE 日本版 Mate+。

## 本機 AI

想讓企鵝聊天或看圖，可以在同一台電腦使用 Bionic／LM Studio。一般查歌、播放和朗讀不需要安裝模型。

1. **手動開啟 Bionic**，下載文字模型 Qwen3-8B 和視覺模型 Qwen3-VL-4B-Instruct，確認本機 API 的連接埠與模型 ID。
2. 依下例修改 `.env` 的對應欄位。若先前已啟用其他模組，請把 `poopenguin.ai_cog` 加到原本的清單。範例中的 `1234` 和模型 ID 請換成你電腦上實際使用的值。

```dotenv
BOT_COGS_EXTRA=poopenguin.ai_cog
LM_STUDIO_BASE_URL=http://127.0.0.1:1234/v1
LM_STUDIO_MODEL=qwen/qwen3-8b
LM_STUDIO_VISION_MODEL=qwen3-vl-4b-instruct
BIONIC_PRELOAD=1
```

- **Windows 預載模式**　`BIONIC_PRELOAD=1` 會在啟動 Bot 時透過 `lms.exe` 檢查已開啟的 Bionic，視需要啟動本機 API 並載入缺少的模型。它不會開啟桌面程式或下載模型。Bionic 未開啟時會跳過預載，Bot 仍會啟動。
- **手動模式**　將 `BIONIC_PRELOAD` 留空或設為 `0`，自行啟動本機 API 並載入模型。若手上的版本沒有 `BIONIC_PRELOAD` 選項，也可用這個方式。請保留網址結尾的 `/v1`，只使用本機位址。
- **想直接 @ 企鵝聊天**　將同一行改為 `BOT_COGS_EXTRA=poopenguin.ai_cog,poopenguin.messages_cog`，並保留其他需要的模組。只使用 `/chat` 時可單獨啟用 AI。

重啟後先用 `/chat` 傳一句文字，再用同一指令的 `image` 欄位附上一張小圖和問題。文字與圖片會交給設定的本機模型處理。同一頻道共用對話脈絡，`/chatreset` 會清除整個頻道的 AI 對話記憶。

## 常見問題

| 現象 | 先檢查這些地方 |
| --- | --- |
| 找不到 `uv`、`git` 或 `launcher.py` | 安裝後重開終端機。用 `Get-Location` 和 `Get-ChildItem -Force` 確認目前資料夾包含 `launcher.py`、`bot.ini` 與 `.env`。 |
| `Cannot load Discord token` 或 Discord 拒絕登入 | 確認檔名是 `.env`，沒有多出 `.txt`。檢查 `TOKEN` 有值、沒有重複的設定鍵，且啟動時有帶 `--env-file .env`。 |
| 出現 `Message Content Intent not enabled` 或 `4014` | 到 Developer Portal 的 **Bot** 開啟 **Message Content Intent**，儲存後重啟。 |
| `!play` 可用，卻看不到 `/play` | 確認啟動時同步成功，再檢查「伺服器設定 → 整合」的[指令權限](https://support-apps.discord.com/hc/en-us/articles/26501869403159-Command-Permissions)和使用者在該頻道的「使用應用程式指令」權限。 |
| 能進語音頻道但沒有聲音 | 檢查 Bot 有「說話」權限且未被伺服器靜音。確認啟動 Bot 的終端機找到 FFmpeg。只有播放失敗時再檢查 Deno，只有朗讀失敗時確認使用語音頻道內建的文字聊天。 |
| 找不到 `/b50` 或 `/b30` | 先從 `/account` 查看 Best 50。要用 `/best50` 或 `/b30`，請啟用 `chunithm.best_plays` 再重啟。 |
| AI 回覆「個腦剛剛滑咗落海」 | 確認本機 API 正在執行、連接埠和文字模型 ID 一致，並查看終端機是否有載入失敗或逾時訊息。 |
| AI 回覆「睇唔到」圖片 | 確認視覺模型已載入且 ID 相符。先用一張不超過 10 MiB 的 PNG、JPEG、WebP 或 GIF 測試。 |

**只想測試 Discord 登入**，可先停止 Bot，再執行下方指令。它會用暫存資料庫連到 Discord，確認 Gateway 連線後自行結束，不會發訊或更新遠端指令。結果在 `reports/discord-live.json`。

```powershell
uv run --no-sync python -X utf8 -m penguin discord-check --env-file .env --gateway
```

**維護者需要測試舊版 Chunirec 讀取時**，在 `.env` 填入你本人的 `CHUNIREC_PLAYER_TOKEN`，並將 `CHUNIREC_REGION` 設為 `jp2` 或 `jp`。這項檢查不會綁定 Discord 帳號。

```powershell
uv run --no-sync python -X utf8 -m penguin source-check --env-file .env
```

**要檢查本機 AI**，在 Bionic 啟動 API 後執行以下兩行。第一行列出 API 可用的模型 ID，第二行列出實際載入的模型。連接埠若有變更，請一併修改。

```powershell
(Invoke-RestMethod 'http://127.0.0.1:1234/v1/models').data.id
& "$env:USERPROFILE\.lmstudio\bin\lms.exe" ps
```

**要排查指令同步**，Bot 擁有者可用 `!cog status` 檢查模組、`!treediff` 比對指令。確定所需模組都載入後，才用 `!treesync` 手動同步。自動和手動同步都會更新整份全域指令清單，已停用模組的指令會一併移除。

## 備份與更新

按 `Ctrl+C` 停止 Bot。備份 `.env`、`bot.ini` 和 `data/` 中的資料庫與 `poopenguin/` 設定。若有 `data/.vault.key`，請另行安全保存，還原 Chunirec 憑證時需要同一把金鑰。資料庫可能含有 NET Cookie，請限制原檔與備份的存取權限。

**用 Git 安裝** 的使用者先執行 `git status`。確認本機修改已妥善保存、工作目錄乾淨，再執行以下指令。

```powershell
git pull --ff-only
```

**用 ZIP 安裝** 的使用者請解壓新版到新資料夾，將原有 `.env`、`bot.ini` 和 `data/` 一起複製過去，進入新專案目錄。

兩種方式都要對照新版 `.env.example` 補上需要的欄位，然後更新套件並檢查。若原先還有其他 `--extra` 選項，請一併保留。

```powershell
uv sync --locked --no-dev --extra rating --python 3.14
uv run --no-sync python -X utf8 -m penguin check
```

若版本涉及資料庫調整，請先閱讀 [資料庫備份與升級](docs/ANNOTATION_DATABASE.md) 和 [遷移說明](docs/MIGRATION.md)。確認資料已就緒後，依照 [啟動與驗收](#啟動與驗收) 重新上線。

更多資料可參閱 [安裝細節](docs/GITHUB_SETUP.md)、[資料來源](docs/SOURCES.md)、[專案授權](LICENSE) 和 [Poopenguin 授權](LICENSES/Poopenguin-MIT.txt)。

## 隱私、備份與驗證

`/login`、`/account` 與個人成績查詢使用私人回應。`/chart` 直接顯示譜面。這一版不再綁定 Chunirec 個人帳號。舊版留存的加密資料仍使用原有 `data/.vault.key`，NET Cookie 仍存放在本機。限制 `data` 目錄的存取權限，備份資料庫時另行保存金鑰。錯誤輸出不含原始 HTTP URL、Token 或 SQL 參數。

沒有遷移或修改舊專案玩家資料。正式資料遷移前必須離線備份、驗證並準備復原，見 [遷移邊界](docs/MIGRATION.md)。

要重播本版離線驗收，請使用已備妥鎖定依賴的 Python 3.14 虛擬環境，在專案根目錄逐項執行。

```text
python -I -S -B -X utf8 workspace/package_release.py
python -I -S -B -X utf8 workspace/check_release.py tests
python -I -S -B -X utf8 workspace/check_release.py data
python -I -S -B -X utf8 workspace/check_release.py previews
```

[本版交付報告](DELIVERY-2027.1.md)列出測試範圍和未驗項目。原有 [DELIVERY.md](DELIVERY.md)、[PLAN.md](PLAN.md)、[ISSUES.md](ISSUES.md) 和 [WORK_SUMMARY.md](WORK_SUMMARY.md) 保留舊版歷史，當中的部署、登入與測試紀錄只對應各自的歷史版本。
