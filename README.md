# Poopenguin 🐧 糞企鵝

Poopenguin 是一隻支援繁體中文和英文的 Discord 機器人。你可以用它查 CHUNITHM 譜面與成績、抽卡、在語音頻道點歌，或讓它用廣東話讀出聊天訊息。

**想把機器人架到自己的伺服器？** 從 [首次安裝](#首次安裝) 開始。只需一個 Discord Bot Token 就能使用基本功能。音樂、語音朗讀和本機 AI 可以之後再設定。

**伺服器已經有機器人？** 在 Discord 輸入 `/menu`，或直接看 [玩家入門](#玩家入門) 和 [音樂與語音朗讀](#音樂與語音朗讀)。

[啟動與驗收](#啟動與驗收) · [選用模組](#選用模組) · [本機 AI](#本機-ai) · [常見問題](#常見問題) · [備份與更新](#備份與更新)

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
| 綁定帳號、同步或匯入成績 | `/account` 選擇資料來源，依面板提示操作 |
| 查個人成績 | `/score` 搜尋歌曲，或在 `/account` 的「個人紀錄」查看來源成績 |
| 看國際版 Best 50 | `/account` → NET → 個人紀錄 → Best 50，包含 Best 30 和 New 20 |
| 看日服 All 30 | `/account` → CHUNITHM-NET → 個人紀錄 → All 30，合併新舊曲取單曲 Rating 最高的 30 張譜面 |
| 算 Rating、定數或容錯 | `/tools` 選擇計算工具 |
| 抽卡、抽籤或讓企鵝幫忙選 | `/gacha`、`/rng`、`/pick`、`/ask` |

**All 30** 預設可用。連結 NET 後，機器人會讀取你的全部最佳成績，按最新收錄的日服譜面定數（目前為 Mate+）重算。只計入曲目 ID、曲名、難度都符合且有定數的譜面。圖上的 Rating 以 30 格計算，未滿 30 張的空格按 0 分計。結果會標示使用的曲庫版本，並沿用 Best 50 的隱私設定。

第一次查個人成績時，在 `/account` 選 **NET** 依提示登入，或選 **Chunirec** 後指定 `jp2`／`jp` 並連結帳號。使用 **Chunilib** 的玩家可從 [Chunilib](https://chuni.tsaibee.org/) 取得 player-data JSON，再透過面板私人上傳。

請使用私人表單提交登入資料，勿貼在公開頻道。`.env` 的 `CHUNIREC_PLAYER_TOKEN` 僅供架設者測試連線，玩家直接在 Discord 連結帳號即可。更多操作見 [互動面板](docs/INTERACTION_PANELS.md)、[玩家評價](docs/CHART_REVIEWS.md) 和 [成績分佈](docs/SCORE_DISTRIBUTION.md)。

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

## 選用模組

在 `.env` **修改原有的 `BOT_COGS_EXTRA=` 那一行**，用半形逗號分隔需要的模組，儲存後重啟。下例同時啟用進階成績指令和伺服器管理。

```dotenv
BOT_COGS_EXTRA=chunithm.best_plays,poopenguin.admin_cog
```

| 模組 | 啟用後可使用 |
| --- | --- |
| `chunithm.best_plays` | `/best50`、`!b50` 和支援版本選擇的 `/b30` |
| `poopenguin.admin_cog` | 伺服器管理員用 `!lang` 或 `/lang` 切換中英文，另有自動反應與管理設定 |
| `poopenguin.messages_cog` | 關鍵字自動回覆、重複訊息、回應提及，以及已設定的自動管理規則 |
| `poopenguin.ai_cog` | `/chat`、`/chatreset`，需先設定下方的本機模型 |
| `poopenguin.vote_cog` | 投票禁言和投票設定 |
| `poopenguin.feed_cog` | 追蹤 Bluesky 帳號並自動發文到指定頻道 |
| `poopenguin.scripture_cog` | 辨識聊天中的經文引述 |

每個設定鍵只寫一次。`BOT_COGS_EXTRA` 有值時會取代 `bot.ini` 的 `[cogs] extra`。若同時列入 `BOT_COGS_DISABLED`，停用優先。使用 `[cogs] enabled` 白名單時，記得納入需要的預設模組，例如 `media_voice`。

`/copypasta` 和 `/keyword` 預設可用。模板和關鍵字會在同一隻 Bot 加入的伺服器之間共用，只有伺服器管理員可以修改。若要讓關鍵字自動觸發回覆，再啟用 `poopenguin.messages_cog`。更多設定見 [Poopenguin 功能清單](docs/POOPENGUIN_FEATURES.md)。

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
| 找不到 `/b50` 或 `/b30` | 預設從 `/account` → 個人紀錄 → Best 50 進入。要用 `/best50` 或 `/b30`，請啟用 `chunithm.best_plays` 再重啟。 |
| AI 回覆「個腦剛剛滑咗落海」 | 確認本機 API 正在執行、連接埠和文字模型 ID 一致，並查看終端機是否有載入失敗或逾時訊息。 |
| AI 回覆「睇唔到」圖片 | 確認視覺模型已載入且 ID 相符。先用一張不超過 10 MiB 的 PNG、JPEG、WebP 或 GIF 測試。 |

**只想測試 Discord 登入**，可先停止 Bot，再執行下方指令。它會用暫存資料庫連到 Discord，確認 Gateway 連線後自行結束，不會發訊或更新遠端指令。結果在 `reports/discord-live.json`。

```powershell
uv run --no-sync python -X utf8 -m penguin discord-check --env-file .env --gateway
```

**要測試 Chunirec 讀取**，在 `.env` 填入你本人的 `CHUNIREC_PLAYER_TOKEN`，並將 `CHUNIREC_REGION` 設為 `jp2` 或 `jp`。這項檢查不會綁定 Discord 帳號。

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
