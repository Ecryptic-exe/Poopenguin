# 從 GitHub 安裝

儲存庫為 [Ecryptic-exe/Poopenguin](https://github.com/Ecryptic-exe/Poopenguin)，預設分支為 `main`。首次下載可執行以下指令。

```powershell
git clone https://github.com/Ecryptic-exe/Poopenguin.git
Set-Location Poopenguin
```

儲存庫包含程式、必要資產、測試及已審核的社群譜面來源。`.env`、`bot.ini`、真實玩家資料庫、憑證、抽卡／管理資料、執行紀錄及快取不會上傳；現有電腦的資料保留在原處。

## 語音環境

YouTube 播放和中文朗讀由預設載入的 `media_voice` 提供。Python 套件隨下方的 `uv sync` 安裝。若要使用語音功能，請在執行機器人的電腦安裝 FFmpeg（解碼）和 Deno（供 yt-dlp 解析 YouTube）。Windows 可在 PowerShell 執行以下指令。

```powershell
winget install --id Gyan.FFmpeg --exact
winget install --id DenoLand.Deno --exact
```

安裝後重開終端機或 PyCharm，在機器人的執行環境確認兩個指令都能顯示版本。Linux 部署另需 libopus。

```powershell
ffmpeg -version
deno --version
```

在 Discord 完成以下設定。

1. 在 [Developer Portal](https://discord.com/developers/applications) 選取應用程式，在 **Bot → Privileged Gateway Intents** 開啟 **Message Content Intent** 並儲存，讓文字指令與朗讀能取得訊息內容。
2. 邀請機器人時包含 `bot` 和 `applications.commands`。在目標頻道允許「檢視頻道」、「連線」、「說話」、「傳送訊息」與「嵌入連結」，並檢查頻道權限覆寫。
3. 若使用 `bot.ini` 的 `[cogs] enabled` 白名單，請加入 `media_voice`，同時確認停用清單及 `BOT_COGS_DISABLED` 沒有它。

## 全新安裝

使用 Python 3.14 與 uv，在下載後的專案資料夾執行：

```powershell
uv sync --locked --no-dev --extra rating --python 3.14
Copy-Item bot.example.ini bot.ini
Copy-Item .env.example .env
```

在自己的 `.env` 填入 Discord `TOKEN`。依 `bot.example.ini` 調整 Bot 設定，再建立新的本機資料庫：

```powershell
uv run --no-sync python -X utf8 -m penguin init
uv run --no-sync python -X utf8 -m penguin import-annotations --apply
uv run --no-sync python -X utf8 -m penguin check
uv run --no-sync python -X utf8 launcher.py --env-file .env
```

`init` 只用公開種子建立新資料庫，已有檔案時拒絕覆寫。`import-annotations` 匯入隨附且已對應的 834 筆社群譜面資料，不包含既有使用者帳號或私人評論。

上面的複製／初始化步驟只用於全新安裝；已有部署時保留自己的設定和資料。既有資料庫升級與一致性備份，請參考 [資料庫說明](ANNOTATION_DATABASE.md) 及 [評價說明](CHART_REVIEWS.md)。

## 更新既有部署

先等通話結束再停止機器人，保留原有的 `.env`、`bot.ini` 和資料庫。完成上方語音環境設定後，在已使用 Git 下載的專案目錄執行以下指令。若原本使用其他 `--extra` 選項，請一併保留。

```powershell
git pull --ff-only
uv sync --locked --no-dev --extra rating --python 3.14
uv run --no-sync python -X utf8 launcher.py --env-file .env
```

正常啟動時，機器人會在資料庫就緒且指令樹檢查通過後同步全域斜線指令。若只重載模組或未看到新指令，擁有者可用 `!treediff` 檢查差異，確認模組完整後用 `!treesync` 同步。這會更新整棵全域指令樹。

### 能用 `!play` 卻看不到 `/play`

先在伺服器的文字頻道輸入 `/play`，確認選到 **Poop Pengin** 的指令，並在 `query` 欄位填入歌名或連結。若指令已同步但仍未顯示，請管理員檢查下列兩處。

- 在「伺服器設定 → 整合 → Poop Pengin」確認應用程式與個別指令都允許目標頻道和使用者的身分組。Discord 會隱藏使用者沒有權限的指令。詳見 [Discord 指令權限](https://support-apps.discord.com/hc/en-us/articles/26501869403159-Command-Permissions)。
- 在目標頻道檢查使用者是否有「使用應用程式指令」（Use Application Commands）權限。詳見 [Discord 頻道權限](https://support.discord.com/hc/en-us/articles/10543994968087-Channel-Permissions-Settings-101)。

## 測試播放與朗讀

1. 進入語音頻道，輸入 `/join`。在該語音頻道內建的文字聊天傳送「你好」，確認能聽到朗讀。朗讀預設開啟，訊息文字會送至 Microsoft Edge TTS，可用 `/tts` 關閉。
2. 輸入 `!play 歌名` 後選歌，或用 `/play` 貼上單支公開 YouTube 影片連結。再傳送一句話，確認朗讀時音樂仍持續播放。音樂以串流播放，只在記憶體短暫緩衝，不會把整首歌存入專案。
3. 加入幾首歌後用 `/control`，按第二排最右邊的按鈕，依序確認單曲重複、隨機播放與順序播放。用 `/queue` 查看清單，用 `/leave` 結束測試。

若能加入但沒有聲音，請先確認機器人未被伺服器靜音，檢查「說話」權限，並確認啟動機器人的終端能找到 FFmpeg。只有 YouTube 失敗時，再檢查 Deno 和影片可用性。詳見 [語音指令與中英文設定](POOPENGUIN_FEATURES.md#語音播放與中文朗讀)。

## 部署提醒

- 成績分佈使用隨附的 Chunilib 和 Chunirec 公開彙總及圖表依賴。離線範例見[分析卡](../preview/analysis.html)。個人成績僅查 CHUNITHM-NET。
- Poopenguin 選配模組仍依 `.env.example`／設定檔啟用；沒有自動附帶管理資料或外部服務憑證。
- `reports/` 的測試及執行報告、其他產出圖與本機工作紀錄是執行後產生的檔案，未將本機紀錄當成部署必備資料。
- `.gitattributes` 保留來源證據與譜面資料的原始位元組，避免 Windows 換行轉換破壞輸入雜湊。

上游來源與授權保留在 `LICENSE`、`LICENSES/`、`docs/SOURCES.md` 及 `vendor/rating_bot/assets/`。
