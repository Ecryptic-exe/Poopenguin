# 糞企鵝 Poopenguin v2027.1

本版將 `PP-UI-full` 的 v2027.1 交付內容整合到上游 `6afabef`。原交付以 `9e3a84d` 為起點，含該分支上已存在的本機改動。以下重建方式適用於這份整合樹，不需登入 Discord。

[玩家速查](preview/changes.md)　[主畫廊](preview/index.html)　[分析卡](preview/analysis.html)　[資料快查](docs/OFFLINE_SOURCES-2027.1.md)　[分階證據](docs/PHASES-2027.1.md)　[修前反例與複驗](docs/evidence/decisions.tsv)

## 從玩家操作驗收

| 要驗的流程 | 可重播的結果 |
|---|---|
| `/song_search` → 選曲或複製 `id:2765` | 每頁最多五首。選曲可回原頁，指定編號不會借用別名或外站編號。輸入 `1` 仍能找歌名。|
| `/chart`、`/score`、`/song` | 直達後可查下一首。一般重搜保留原詞，取消保留原卡。換難度、來源或頁籤後，遲到的表單不能蓋掉新卡。圖源不明時可查成績和統計。|
| `/account`、`/sync`、`/dailyupdate`、`/b50` | 個人成績只用 CHUNITHM-NET。手動同步和每日查詢互斥，舊匯入保留。換登入會讓舊查分、翻頁與同步失效。Best 50 在空快取下也能產圖。|
| 日服 All 30 | 保留 Mate+ 定數和跨新舊曲的 30 格計算。登入後從帳號面板進入，與 Best 50 分開，沿用分享限制。|
| `/rating_chart` 或單曲的「成績分佈」 | 預設比較兩站，可選 `lib` 或 `rec`。每站都可計算資料支持的實測、分組、推估及特徵。樣本數和日期分列，單站缺資料不會自動改查另一站。|

主畫廊可用中英兩語言預覽選單、紀錄、表單和返回。使用示例圖片與合成帳號，表單只能檢視。分析卡來自隨附公開快照和程式產生的 Embed、圖表及控制項，可選七首歌。手機排版檢查使用離線 Chromium。正式 Discord 可能有不同的斷行與互動時序。

## 上游整合核對

- 保留上游的 Bionic 啟動設定、日服 Mate+ 曲庫與 All 30。個人成績只查 NET，過期來源卡無法借用目前登入查分。新增無需建立 Discord Client 的帳號測例，另保留原註冊測試。
- 先處理語音指令的專屬譯名，再使用一般指令說明。測試兩種載入順序、現有翻譯器、卸載及獨立翻譯。語音和說明模組之外的指令仍使用原有翻譯方式。
- 同一張卡的分頁、私人查分和重新搜尋使用當前狀態。若 Discord 確認操作前已逾時或切換頁面，不再發布舊結果。
- 第 0 至 7 階的原始紀錄對應整合前的交付。原包 1,436 項與本版 1,466 項重疊，不能相加。重播使用合成帳號、暫存資料庫和離線依賴。

## 資料邊界

NET 簡版資料沒有必定可用的固定玩家識別碼。每次明確登入成功後，第一次成功取得每日紀錄會建立新基準，即使名稱相同也不跨登入比較。一般同步與自動更新登入狀態會保留基準。本機會用隨機標記區分登入，不寫入原始 Cookie 到每日紀錄。舊版 v1、v2 快照仍可讀。同日跨登入時，舊紀錄組會寫入 v3 格式的 `previous_logins`，沿用 30 天期限。舊版程式不認得 v3，未來如需實際部署或回復，應將每日紀錄連同資料庫一起備份並按版本配對。

- 本機 2,289 首、8,316 張譜面。[對照報告](docs/evidence/chart-identity.json)中，現役 EXP、MAS、ULT 共 3,298 張，sdvx.in 已確認 3,266 張，28 張物量不符、4 張缺件。另有 318 張 WE，306 張已確認。對應成立不保證線上圖檔隨時可用。
- 兩站歷史彙總共涵蓋 3,346 張。Chunilib 有 3,322 張，Chunirec 有 48 張，24 張重疊，12 張有共同分組。[混合方法](docs/evidence/mixing-study.md)只在可比較的分組提供加權參考，兩站人數不相加。[模型覆蓋](docs/evidence/model-coverage.json)區分至少一個估計點與能判斷持續性的資料。
- [sdvx.in 圖層](docs/CHART_LAYERS.md)可在取圖時保存合成前的原始 WebP 與中繼資料。隨附的公開核對證據以入口、檔頭和尺寸為主。三張點陣圖無法直接提供音符時刻、軌道或判定結果。餡密警察另案處理。

## 離線重建

從乾淨的 Git 工作樹或解壓後含有 `pyproject.toml` 的目錄開始。核對納入發行包的每份檔案。請依 `.gitattributes` 保留來源快照的原始位元組。

```text
python -I -S -B -X utf8 workspace/package_release.py
```

重建條件為 Windows x64、CPython 3.14、uv 和本機已有的鎖定套件快取。此處採用 uv 0.13.6、Python 3.14.0。使用空白虛擬環境與離線快取，依鎖檔安裝測試和分析依賴。缺少對應快取時，請先由已授權的環境取得本版依賴。ZIP 不附 Python、瀏覽器、第三方套件快取或虛擬環境。

```text
uv sync --offline --no-config --no-python-downloads --no-build --no-install-workspace --no-default-groups --frozen --group test --extra rating --link-mode copy --python 3.14
.venv\Scripts\python.exe -I -S -B -X utf8 workspace/check_release.py tests
.venv\Scripts\python.exe -I -S -B -X utf8 workspace/check_release.py data
.venv\Scripts\python.exe -I -S -B -X utf8 workspace/check_release.py previews
```

逐條執行。測試器直接載入本包和 `packages/httpx-aiohttp/src`，略過系統及使用者啟動掛鉤，檢查專案模組位置，使用暫存目錄與合成資料。它禁止建立 Discord 用戶端、啟動 Bot、存取正式設定、外連及另開子程序。Windows 的事件迴圈需本機 socketpair。這些檢查不會替你建立正式資料庫或連上服務。

| 項目 | 核對方式 |
|---|---|
| tests | 從 95 個測試檔執行 1,466 項，全部通過。另排除 5 項 Bot 建構、37 項使用實體 Bot 的測試環境、2 項 Discord Client 建構和 2 項舊工作程序案例。另有 16 個測試檔未列入這份離線選測。|
| data | 重查公開來源、編號、混合分組與可推估覆蓋，預設不改寫基準。|
| previews | 重算 5 張圖、分析頁的 1,258 個畫面與 208 張獨立圖表、主畫廊每種語言 75 種狀態。|
| 單獨複驗 | 例如在 `tests` 後加 `--only release_net net_queued_write sync_publication` 可只跑換帳號與舊結果相關反例。|

選用的版面測試另需本機已安裝 Playwright 的 Python 和 Chromium 核心瀏覽器。指定本機路徑執行，不需登入。

```text
python -B -X utf8 workspace/check_mobile_preview.py --chromium "C:/Program Files/Google/Chrome/Application/chrome.exe" --gallery
```

需要重建同版 ZIP 時，在尚無同名壓縮檔的乾淨資料夾執行以下命令。程式只收錄[核定清單](docs/evidence/release-files.sha256)與清單本身，固定檔案順序和時間。未列入的檔案不會被加入。原始快照不能任意轉換換行。

```text
python -I -S -B -X utf8 workspace/package_release.py --build
```

## 驗證限制與異常

六個部門的回件分開核對，未完成的中斷批次未計入。玩家介面階段有兩個誤選測例建立離線 Bot 物件並執行初始化，超出該階限制。當時使用合成設定及暫存 SQLite，阻擋網路，未登入或啟動正式服務。該批已排除，改用合成互動重驗。交付測試器另攔截建構。

沒有測試真人帳號、線上服務狀態、Discord 正式用戶端、無快取的全新電腦、實際部署或部署回復。此版沒有遷移或刪除現有玩家資料。工作目錄內舊版報告的上線與測試數字只適用於當時版本。
