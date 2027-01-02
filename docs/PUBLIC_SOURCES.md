# 版本化公開資料與玩家入口

個人成績只使用 CHUNITHM-NET。此頁列出的曲庫和統計可供公開譜面比對，沒有收錄個人成績或個人憑證。檢查時間為台灣時間 2027 年 1 月 2 日。

## 曲目與譜面

每首歌以本機 Song.id 對應 NET 的 idx，每張譜還要指定難度與版本。保留特殊譜原始身分、前導零和分支編號。不要只憑同名、同數字或同總物量把譜面合併。

- [新版公開資料清單](../assets/chart_sources/manifest.json) 記錄每個來源網址、UTC 擷取時間、長度與 SHA-256。Lib 的 [版本](https://chuni.tsaibee.org/data/version.json) 在讀取前後均為 20261224v1。[曲庫索引](https://chuni.tsaibee.org/data/idx.json) 含 1,676 筆，[Mate 定數](https://chuni.tsaibee.org/data/song-const/mate.json) 是以標題為鍵的另一份資料，曲名有歧義時不能單獨用來認曲。
- 新索引使用五位字串 chart 對應視譜，例如 2765 對應 10071。從 chart 前兩位決定分類，保存本版實際引用的 01 至 11 類公開 JSON。[第 10 類](https://sdvx.in/chunithm/_/json/songs10.json) 的 levels 與各難度資料可核對曲名、等級和 TAP、HOLD、SLIDE、AIR、FLICK 數量。底線開頭的等級不能直接視為有圖。分類 11 的 11000 是空白預留列。另保存 Viewer 明列的下架表 songs_del 和四份 WORLD’S END 表，普通譜與特殊譜分開核對。
- [歷史 Lib 曲庫](../assets/tsaibee/catalog/README.md) 與 [v2026.4 副本檔案摘要](../assets/chart_sources/historical.json) 保留 20261022v3，共 1,701 筆。兩版共有 1,631 個 ID。新版多 45 個、少 70 個。原始曲庫採用 exp_chart、mas_chart、ult_chart 分列。只比較譜面編號與難度，不能把舊 ult 目錄本身當成改號。
- [遊戲曲庫](../chuni_penguin/database/seeds/songs.json) 保留 NET 曲號、曲師、版本、五種物量、BPM、額外難度和來源 ID。新索引不直接覆寫這份曲庫或既有資料庫。

## 統計與推估

[Lib 來源說明](../assets/tsaibee/statistics.json) 記錄兩份 2026-10-30 歷史公開回應的摘要、請求格式與欄位。全體統計有 3,326 張，按舊曲庫可核對 3,322 張。BEST30 分組有 1,716 張，其中 1,714 張可核對。此次匿名統計請求回覆 403，沒有繞過限制。新曲庫日期不代表統計已更新。

[Rec 索引](../snapshots/statistics/index.json) 指向 12 首歌的 22 份公開譜面快照。每份包含 manifest、來源頁面、原始多難度統計、單一難度 JSON、兩份 CSV 和頁面顯示邏輯。歌曲的 16 位 Chunirec ID 與難度都要核對。網頁腳本只作計數定義的證據。不要執行保存的第三方 JavaScript。

原頁保留 BASIC、ADVANCED、EXPERT、MASTER 的彙總，去重後可見 48 張。額外 26 張只有輪廻玲々 EXP 同時通過原均分與人數分組配對、每組 100 人等必要條件，且 Rec 的 14.3 未確認，與本機 14.4 有差異。月葬 EXP 的 15.00 均分缺分組，不能自行填零。資料存在不等於可以作出吃分判斷。

[Chunirec](https://chunirec.net/) 與[歌曲資料庫](https://db.chunirec.net/) 此次為 503 維護頁。專案依已公告的 2027-01-12 23:00 台灣時間停用線上取得。保留可離線讀取的歷史統計。不能將 Lib 和 Rec 人數直接相加，兩站可能有重疊玩家。

## 視譜與圖層

[原始圖層的保存與查驗](CHART_LAYERS.md) 記錄三層 WebP 的使用方法、快取與特殊譜限制。

[Viewer](https://sdvx.in/chunithm/_/viewer.php?id=10071&diff=mst) 以五位編號及難度開啟一般譜面。[網站顯示程式](https://sdvx.in/chunithm/_/viewer.js) 使用背景、物件和小節標記三層。以 10071 MASTER 為例，四個可核對的路徑為 [背景](https://sdvx.in/chunithm/10/bg/10071bg.webp)、[正譜](https://sdvx.in/chunithm/10/obj/data10071mst.webp)、[鏡像](https://sdvx.in/chunithm/10/obj/mrr10071mst.webp) 和 [小節](https://sdvx.in/chunithm/10/bg/10071bar.webp)。只有物件層隨正譜與鏡像切換。

物件層是整張透明點陣圖。判讀軌道和時間還需格線、拍號與可靠的時基。物件圖和背景需在合成顯示用 JPEG 以前保持原始位元組。此處沒有打包全站譜圖或外部辨識程式。

## 重建與更新

可先看[離線公開資料快查](OFFLINE_SOURCES-2027.1.md)確認哪些檔案能重算。若要一次核對本版所有輸入、圖表與操作流程，依[離線重建步驟](../DELIVERY-2027.1.md#離線重建)進行。

在專案根目錄執行 `python -B -X utf8 workspace/check_public_sources.py`，不需登入即可重驗 19 份新版曲庫資源、3 份舊版曲庫、歷史統計及 154 份 Rec 檔案。[本版查驗結果](evidence/public-sources.json)。

依清單中的相對位置核對檔案 SHA-256 和長度，來源切換時先保留舊版，確認版本前後相同，再逐項重驗曲號、曲名、曲師、難度與物量。遇到站點限制或缺少證據時保留已核實的離線內容。請勿使用私人資料補足公開統計缺口。

## 如何使用對照

`/song_search` 的 `id:2765` 是遊戲曲號。把同一字串貼入 `/song`、`/score`、`/chart` 或 `/rating_chart`。NET 查歌仍傳 2765。sdvx.in 使用自己的 10071，不能拿它或資料表的 Chart 主鍵替代歌曲 ID。`1` 仍可作為歌名，特殊譜請選對版本或明確指定該版曲號。單一來源有疑義時保留其他已確認的功能。

開發者使用 [resolve_chart](../chuni_penguin/services/chart_identity.py) 讀取已載入 song 關聯的 Chart，或使用 resolve_seed 檢查本機資料。結果包含新 Lib、歷史 Lib、Rec 和 sdvx 四個分開的判斷。只有 confirmed 代表本來源已能對應，candidate 代表尚無足夠證據，conflict 包含曲師、音符數、歸屬或版本矛盾，missing 代表無可用資料。統計應採 lib_statistics 或 rec，視譜採 sdvx。匹配不保證連線或圖檔可取用。

在專案根目錄執行 `python -B -S -X utf8 -m workspace.audit_chart_identity --check` 可重比 [每版統計與例外](evidence/chart-identity.json)。例如 #3069 的 EXP、MAS 可由新版欄位補足 11073，#50 與 #81 各兩張仍無視譜確證，兩首的歷史 Lib 曲庫身分雖可核對，隨附全體統計並沒有這兩首的樣本。#3038 保留本機狀態，新圖號 11039 有出處，與舊統計曲師矛盾則拒用那一份統計。

## 分析結果怎麼讀

從兩站已確認的資料分別計算。Lib 的評級人數是累計值。Rec 的評級、AJ 和不含 AJ 的 FC 先分項計數，再換算成相同的達標人數。達成率的分母是該站該分組的人數。Rec 這批快照沒有發表整體均分，保留其分組均分。平均分或 AJ、FC 缺值都不能自行補成 0。

分組曲線以 Rating 的 0.1 為單位。人數至少 100，且評級和均分能相容，才用同一套原版 Rating Bot 公式做分組估計。P5、P10、P30、P50、P70 依分數由高到低分別代表 0–10%、0–20%、20–40%、40–60%、60–80% 人群的推估平均分。這些區段會重疊。P50 不是單點中位數。個人差看 P10 與 P70 的差距，相對特化看 P10 與實測均分的差距，吃分看 P50 或 P30 對應的 Rating 優勢。判斷持續性至少要三個相鄰分組，涵蓋 0.2。中斷不插值，資料不足不能解讀成沒有現象。

混合時對齊本機曲號、難度及同一個分組。保留各站估計、日期和人數。若有同定數且兩站都有效的估計，以每站 n/(n+100) 為權重再正規化，產生雙站參考值。大站的影響力有上限。兩站範圍只表示兩個估計的落點，沒有去重或合併母體。權重是呈現選擇，無法以這批資料證明優於其他預測方式。[權重對照](evidence/mixing-study.md) · [樣本手算](evidence/analysis-reference.md)

每組人數改用 50、100、200 的聚焦初篩，Lib 分別是 455、166、0 張，Rec 分別是 17、16、14 張。兩站樣本量差距很大，未取得能校準預測誤差的獨立真值。保留原 100 人門檻，低樣本仍可查實測值。兩站都應顯示自己的資料限制。

| 離線重算範圍 | Lib | Rec |
| --- | ---: | ---: |
| 可核對的整體統計 | 3,322 | 48 |
| 有實力分組 | 1,714 | 48 |
| 至少一個合格推估點 | 1,015 | 23 |
| 至少兩個合格推估點 | 882 | 23 |
| 可在聚焦範圍判斷持續性且無定數衝突 | 166 | 15 |

Rec 另有 12 張缺人數配對，7 張的分組評級人數超過相應的整體評級，兩組有 5 張重疊。合計 14 張保留整體觀測，停止該站推估。兩站各自未提供的欄位不能用另一站補上。

在已安裝本版依賴的 Python 3.14 環境中，從專案根目錄執行下列指令。它們只用公開快照，預設核對，另加 `--write` 才重建驗收檔或範例圖。

```text
python -B -X utf8 -m workspace.audit_analysis --check
python -B -X utf8 -m workspace.evaluate_analysis
python -B -X utf8 -m workspace.render_analysis_examples
```

[資料初篩與例外](evidence/analysis-coverage.json) · [實際全分組模型結果](evidence/model-coverage.json) · [雙來源聚焦圖](../preview/analysis-2888-mixed.png) · [完整版英文](../preview/analysis-2888-full-en.png) · [達成率](../preview/analysis-2765-rates.png) · [Lib](../preview/analysis-887-lib.png) · [Rec](../preview/analysis-90-rec.png)

## 離線互動卡

[互動分析卡](../preview/analysis.html) 收錄七首歌與本版實際產生的中英 Embed、選單、按鈕及圖片。首張為 #2888 MASTER。切換 **Chunilib** 或 **Chunirec** 可核對同一張譜的來源差異，**實力分組** 可以逐頁看各組人數。選擇 #2966 EXP 或 #50 可檢查資料不足時的呈現。預覽只重播已匯出的畫面，不會登入、查詢個人成績或對外發送。未收錄在分析示範內的單曲功能會停用。

在專案根目錄執行 `python -B -X utf8 -m workspace.render_analysis_preview`，可用同環境重算並對照 HTML。若已核准更新，可加 `--write`。另有選用的瀏覽器檢查 `python -B -X utf8 workspace/check_mobile_preview.py --chromium "<本機 Chrome 執行檔>"`，需安裝 Python Playwright。它使用獨立暫存目錄及離線模式，`--capture` 會重新產生[中文版畫面](../preview/analysis-mobile.png)和[英文版畫面](../preview/analysis-mobile-en.png)。此檢查僅驗證瀏覽器排版與重播，正式 Discord 呈現仍需另外確認。
