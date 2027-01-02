# PP/3/1 公開統計手算對照

v2027.1 · F-3-1 · tests/test_analysis_reference.py

## 取值和單位

本機曲號、難度及譜面定數取自 chuni_penguin/database/seeds/songs.json。以 resolve_chart 核對身分。以下均為 MASTER，另列 EXPERT 例外。分組鍵 cls 為 Rating 乘十。兩站是不同採集日的公開群體，可能重疊，不能把兩站人數加總當作不重複玩家。

- Lib 依 assets/tsaibee/catalog/idx.json 歷史目錄 20261022v3 核對。assets/tsaibee/statistics.json 的 captured_on 是 2026-10-30。lib-stat-song.json 的 MAS 列為曲號、人數、平均、六項累計、AJ、含 AJ 的 FC。lib-stat-songr.json 的 MAS → 字串曲號 → BEST30 分組為分組值、人數、平均、六項累計，沒有燈數。
- Rec 依 snapshots/statistics/index.json 的 song_id、difficulty、folder、observed_at 對應。2026-10-04 為快照日，並非遊戲統計產生日。各資料夾 selected_stats.json 的 byr 依 cls 與 avg_score 的字串分組對齊。rank 互斥，按 max、sssp、sss、ssp、ss、s 累加。lamp.fc 是 FC 未達 AJ，須加 lamp.aj。全體平均未公布。EXPERT 另取同一首原始 source.html 的 urec_pdx E 區塊。
- Rec 資料夾依次為 54d0313d8b11d3bc_MAS、5b5402d31e6ee21e_MAS、47ee8e8878f5fb30_MAS、75c604a367a648bb_MAS，對應下表順序。

| 曲號 | Lib 全體 | Rec 全體 | Lib 17.0 人數／平均／SSS 以上 | Rec 17.0 人數／平均／SSS 以上 |
|---|---:|---:|---|---|
| 2888 | 1650 | 7569 | 129／1007173／61 | 568／1006484／201 |
| 2765 | 1757 | 9952 | 130／1006931／78 | 771／1007005／469 |
| 2966 | 1110 | 2967 | 97／1000654／0 | 239／985357／0 |
| 2880 | 1527 | 6179 | 127／1002213／0 | 423／1002141／1 |

表為公開快照人工核對。測試逐項斷言範圍見下文。人數、整數分數、分組鍵、日期、空值精確比對。#2888 Lib 為 61/129 = 47.29%，Rec 為 (0+5+196)/568 = 35.39%。比例用 0 到 1，浮點絕對誤差 1e-12，顯示取小數兩位百分比。#2765 Rec 取索引時間 2026-10-04T13:33:47.940087+08:00，含 AJ 的 FC 為 1601+2091 = 3692。Lib 的 503 已包含 AJ。

## 反例與測試位置

- 52–117 行以相同 20 人的兩種原始格式檢查累計、燈數和分母，再以 #2888 公開分組驗實際載入器。六項皆有序不代表語意正確，互斥的 196 人若直接當累計，會漏掉 5 人。
- 118–166 行核 #2765 人數、時間和平均。#2966 Rec 五組缺分母且平均為空。17.0 有 239 人，S 以上僅 225，SSS 實測為零。#2880 Rec 15.2 有 1 人、平均空白，仍須保留 S 達成率。
- 167–240 行將 #2765 Rec ID 套到 #2888 的記憶體副本，Rec 應報 conflict，Lib 保留。三種 mode 用記錄呼叫的包裝器轉交真正載入器，核對單選不觸碰另一站。#2888 兩站均有五個群體估計值。以當版權重 n/(n+100) 複算 P50 合併參考，兩站權重比為 (129×668) 比 (568×229)，絕對誤差上限 1e-6 分。單站估計來自實際模型，這項只驗合併算術及估計與實測的對應。
- 241–281 行從真實回傳中只抽掉一站的平均或六項計數，保留原模型。缺的比較值必須是 None，另一項仍可比較，舊估計不可帶入。#2966 Lib 97 人低於預設 100，實測零保留，無共同推估。
- 282 行起核對 EXPERT。#2966 Rec 15.0 有平均 982155 卻缺人數，不可補零或推估，保留全體 2012 人。#2880 Rec 未確認定數 14.3 與本機 14.4 不同，保留兩值及衝突原因。

## 重跑

從新版根目錄使用本案完整介面版 .venv 的 python.exe -I -S -B -X utf8。sys.path 前置新版根、新版 packages/httpx-aiohttp/src、該 .venv 的 Lib/site-packages。設 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1，顯式載入 pytest_asyncio.plugin，pytest 參數為 -q --noconftest -p no:cacheprovider --tb=short -o addopts= tests/test_analysis_reference.py。使用 TsaibeeStatistics(offline=True) 與本機 Rec 快照。沒有正式服務或帳號依賴。
