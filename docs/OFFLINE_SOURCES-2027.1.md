# v2027.1 離線公開資料快查

只想看結果，可直接開啟[離線分析卡](../preview/analysis.html)。它重播七首歌的既有畫面。要換曲重算，必須保留下列原表、對應版本的曲庫和模型程式。預覽、圖片和覆蓋報告都不能還原原表。

## 重算前先核對輸入

| 用途 | 必要檔案與版本 | 缺件時的界線 |
| --- | --- | --- |
| 辨認譜面 | [本機歌曲種子](../chuni_penguin/database/seeds/songs.json)提供遊戲曲號、版本、難度、定數與來源鍵。[新版清單](../assets/chart_sources/manifest.json)鎖定 Lib `20261224v1` 的 3 檔及 sdvx.in 的 16 份 JSON，共 **19 檔**。 | [身分讀取器](../chuni_penguin/services/chart_identity.py)核對新版來源網址、長度和 SHA-256。缺件、版本不合或對應有歧義時，只用仍能確認的來源。不可用同名曲或另一版編號替換。 |
| Lib 歷史彙總 | [歷史清單](../assets/chart_sources/historical.json)對應 [舊曲庫](../assets/tsaibee/catalog/README.md)的 `20261022v3` 三檔，另備 [statistics.json](../assets/tsaibee/statistics.json) 及其列出的兩份 2026-10-30 回應。[lib-stat-song.json](../assets/tsaibee/lib-stat-song.json) 是整體統計，[lib-stat-songr.json](../assets/tsaibee/lib-stat-songr.json) 是 BEST30 分組。 | [Lib 讀取器](../chuni_penguin/services/tsaibee_statistics.py)依摘要驗證回應。缺總表或沒有該譜有效人數，該站不可用。分組檔失效時仍可看總表，不能據此補出分組。歷史三檔與兩份回應均另計，不在 19 檔內。 |
| Rec 歷史彙總 | [固定索引](../snapshots/statistics/index.json)列 12 首、22 份快照。每份含 `manifest.json`、`source.html`、`embedded_stats.txt`、`selected_stats.json`、兩份 CSV 和 `music.js`。**154 檔**為 22 × 7，不含索引。 | [Rec 讀取器](../chuni_penguin/services/analysis_rec.py)先核對程式內固定的索引 SHA-256（`9338d0afa4…fe11800c86`），再核對所用資料夾全部七檔。已索引難度缺檔或不符就拒用，不能改讀別份。未單列的難度取同曲 MASTER 原頁的對應區塊。保留腳本供核對，不執行它。 |

Rec 的 2026-10-04 原頁含多個難度。按曲號與難度去重後共 48 張，含另取的 26 張。只有單一難度 JSON 或 CSV 不足以重建這批資料。核對數量看[公開檔案檢查](evidence/public-sources.json)，核對曲號看[身分報告](evidence/chart-identity.json)。

**同曲的年份要看欄位。** 以 #2765 MASTER 為例，[樣本對照](evidence/analysis-reference.md)的 Lib 1,757 人與 Rec 9,952 人來自不同日期的 2026 年快照，玩家可能重疊。2027-01-02 是新版公開資料與視譜規格的查核日。它不能把歷史人數更新為 2027 年樣本，也不能代替遊戲收錄版本。

## 從專案根目錄核對

使用已備妥依賴的 Python 3.14。先跑前兩行檢查檔案與身分。後兩行分別重算可用分組和模型覆蓋，供整合驗收使用。以下命令不更新基準。

```text
python -X utf8 -B workspace/check_public_sources.py
python -X utf8 -B -S -m workspace.audit_chart_identity --check
python -X utf8 -B -m workspace.audit_analysis --check
python -X utf8 -B -m workspace.evaluate_analysis
```

[公開來源檢查器](../workspace/check_public_sources.py)會在缺檔或摘要錯誤時停止。單張卡仍可能顯示另一站的有效結果。離線程式請明設 `TsaibeeStatistics(offline=True)`，不要直接假設建構子的預設值會阻擋網路。[分析入口](../chuni_penguin/services/chart_analysis.py)的 `lib`、`rec` 只查指定站，`mixed` 分站處理。數值推估還要有[本機模型載入器](../chuni_penguin/services/analysis_runtime.py)、`vendor/rating_bot/engine` 和數值依賴。模型失敗時可保留觀測值。

[輸入與分組報告](evidence/analysis-coverage.json)列出 3,346 張至少一站有總表、24 張兩站都有、12 張有共同分組。[模型報告](evidence/model-coverage.json)才記錄實際推估覆蓋。每組至少 100 人仍須符合資料條件。

- #2966 月葬 EXP 的 Rec 有 2,012 人，15.00 組均分 982,155 卻缺人數。保留總表，停止該站推估，不補零。
- #2880 輪廻玲々 EXP 的 Rec 定數 14.3 未確認，本機為 14.4。可有推估點，但[模型](../chuni_penguin/services/analysis_engine.py)標記 `constant_conflict`，不能當成定數一致的持續性判斷。

詳見[統計解讀、重算與預覽指令](PUBLIC_SOURCES.md#分析結果怎麼讀)。缺資料不代表達成率為零，也不能外推到未收錄的譜面、其他年份或個人表現。

## 只有檔頭或摘要時

[視譜紀錄](evidence/viewer-resources.json)只列 Viewer 程式的摘要、行號及影像探測結果。10071 MASTER 四個網址各讀開頭 64 位元組，紀錄保留解析出的格式、尺寸與回應資訊。02077、03038 也只查物件檔頭。`HEAD_only` 只有回應狀態與類型。這些紀錄無法重建完整 WebP、合成 JPEG 或辨識音符事件。

舊 WE #8306 的 `data01052end2.webp` 曾回 HTTP 200，但類型為 HTML。不可省略尾碼、建立不適用的 Viewer 連結或改用 #8009 的 `012`。已有可信的完整三層套件才能按[封存說明](CHART_LAYERS.md#保存與核對)離線驗回。交付版沒有附上全站圖檔。

[既有查核](PUBLIC_SOURCES.md#統計與推估)記錄 Lib 匿名統計請求回覆 403、Rec 維護頁回覆 503。Lib 讀取器對單份統計設有 4 MiB 上限。遇到限制就保留已驗版本，缺件須由已授權的同版副本復原，不能靠摘要反推內容或用私人資料補足。本次只核對離線資料，不證明外站現況、NET 登入或 Discord 實際呈現。
