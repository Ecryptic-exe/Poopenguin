# Poopenguin

[手機預覽](index.html)　[English preview](index.html?lang=en)　[English guide](#english)

## 繁體中文

[試用譜面分析卡](analysis.html)　使用離線公開樣本，可切換兩站、難度及圖表。

**2027.1**　手機預覽上方選 **繁中**／**English**，分析頁選 **繁中**／**EN**。Discord 互動依用戶端語言顯示。預覽表單按 **返回原卡** 關閉，無法送出查詢。

| 想做的事 | 入口 |
| --- | --- |
| 找歌 | `/song_search` 輸入曲名片段或別名，按 **選一首歌開啟**。在歌曲資訊頁按 **返回搜尋結果**。 |
| 選譜 | `/song` 可切換歌曲資訊、視譜、我的成績、音符明細、容錯／失分、成績分佈。下一列可選難度與版本。 |
| 看譜或查分 | `/chart` 有圖即可切鏡像，按 **Song** 留在同一譜面。缺圖可切其他難度。`/score` 按 **Song** 回到同譜的歌曲資訊。 |
| 看分佈 | 在 `/rating_chart` 的 `song` 填 `id:2888`，或在 `/song` 選難度後按 **成績分佈**。`/rating` 反推目標 Rating 所需分數。 |
| 查自己的成績 | 用 `/login` 登入 CHUNITHM-NET，再用 `/recent` 看最近遊玩。查單曲用 `/score` 輸入歌名，或在自己的 `/song` 卡按 **我的成績 · 僅本人**。個人成績以私密回覆顯示。 |
| 看成績變化 | `/b50` 看 Best 50，`/compare` 比較分數，`/dailyupdate` 看當日變化。 |
| 管理帳號 | `/account` 可同步成績、看 Best 50、最近遊玩、單曲查分和每日變化。要登出，進入 **帳號設定**，按 **登出 NET** 並確認。 |

把搜尋結果的 `id:2765` 貼到 `/song`、`/chart` 或 `/score` 可指定歌曲。`/chart` 或 `/score` 查無歌曲時按 **重新輸入**。單曲選單的 **重新搜尋** 會帶入原詞，取消仍保留原卡。直接查譜或查分後按 **查下一首**，表單會留空。

- `/song_search` 可按 **下一頁** 或 **重新搜尋**。從結果開啟分析後，先按 **返回單曲**，再按 **返回搜尋結果**。表單過期請從目前的卡片重開，整張卡逾時則重下原指令。
- 鏡像失敗時按 **重試** 或 **還原正譜**。若這張譜沒有圖，先在 `/chart` 按 **Song**，再選其他難度或 **音符明細**。舊版 WORLD’S END 圖片可能沒有外部連結。

缺少成績時，在 `/account` 按 **同步成績**，等同步完成再查一次。登入失效時先用 `/login` 重新登入。舊卡失效時重新開啟 `/score`。

個人成績只查 CHUNITHM-NET。你主動查詢或同步時才會抓分，不會每天自動抓取。單曲成績最多快取 3 小時。舊資料仍保留，不會併入查分或 Best 50。

手動重新登入後，第一次成功執行 `/dailyupdate` 會開始新的當日比較。原本的基準與最後一次紀錄仍按 30 天期限保存，新的報告只比較這次登入的成績。一般同步或自動更新登入狀態不會重新起算。

`/account` → **單曲查分** 有結果時按 **查下一首** 或 **返回帳號**。沒結果時按 **查詢成績** 改用其他曲名或曲號。舊版個人混合查分、Chunirec 綁定與 Chunilib 匯入入口已退役。`mixed` 只比較公開統計。

本版僅做離線核對，尚未在 Discord 實機驗證登入、查分與同步。

在手機預覽的 `/song_search` 選曲、換頁再返回即可試看流程。「ず」的搜尋範例使用本機小曲庫，`id:2765` 可開啟[成績分佈](analysis.html?lang=zh#2765)。帳號、分數與視譜是示例。表單僅供預覽，其他未示範的操作會停用。第五個分頁可開啟譜面分析。

### 看公開譜面統計

`/rating_chart` 預設選 MASTER 和兩站比較（`mixed`）。`source` 可單選一站。卡片上也能切換 **分析來源**。這不會改變你用 `/score` 查到的 NET 成績。

- `id:2888` MASTER 比較兩站。Chunilib（2026-10-30）有 1,650 人，Chunirec（2026-10-04）有 7,569 人。兩站可能有相同玩家，請分開看。
- `id:3` MASTER 單選 Chunirec 沒有資料，改選 Chunilib（`lib`）看 1,267 人的達成率。
- `id:2966` EXPERT 選 Chunirec（`rec`）看 2,012 人的實測。Rating 15.00 組缺人數，該站無法推估。

兩站都能看實測，資料足夠時也能看推估分。預設顯示聚焦圖，開啟 `detailed` 可看完整圖。依資料選 **達成率**、**實力分組** 或 **推估分**。

[試看 #2888](analysis.html?lang=zh#2888)。有圖時，底部 **完整圖** 會從聚焦切到完整範圍，按 **聚焦圖** 切回。分組表用 **切換頁次／歌曲** 翻頁，按 **返回總覽** 回圖表。按 **返回單曲** 看歌曲資訊。

[試看 #2966](analysis.html?lang=zh#2966)，選 EXPERT 和 Chunirec，讀 **資料說明**。缺人數不代表零人，仍可看 **達成率**。若只有一站回應，可先看該站或切換來源。Discord 出現 **重試** 時可再讀一次，離線預覽停用這項操作。

離線快照中，至少一站有整體統計的譜面共 3,346 張，其中 24 張兩站都有，12 張有共同分組。推估分只供群體比較。

[Chunirec](https://chunirec.net/) 預定於台灣時間 2027 年 1 月 12 日 23:00 停服。本機的公開譜面統計仍可查閱。

在伺服器聊天引用經文即可觸發回覆。三位不同成員在同一頻道連續貼出相同文字，企鵝就會複讀。用 `/keyword list` 看關鍵字組，管理員可依序用 `/keyword create`、`/keyword addkeyword`、`/keyword addresponse` 設定回覆。預設關閉自動封禁、投票與外部轉發。

其他工具見 `/help`。文字捷徑保留 `!menu` 和 `!tools`。

## English

[Try the interactive analysis cards](analysis.html?lang=en) with local public snapshots. Switch sources, difficulties and charts offline.

**2027.1**　Use **繁中** or **English** at the top of the gallery and **繁中** or **EN** on the analysis page. Discord uses your client language when supported. Choose **Back to card** to close a read-only preview form.

| Goal | Command |
| --- | --- |
| Find a song | Enter part of a title or an alias in `/song_search`. Choose **Open a song**, then **Back to results** on the song overview to continue browsing. |
| Choose a chart | Use `/song` for song info, chart view, scores, note breakdown, borders and deductions, or score distribution. Pick a difficulty or version on the next row. |
| View a chart or score | On `/chart`, switch to the mirror directly. **Song** keeps the chart and orientation. Try another difficulty if a chart is unavailable. On `/score`, **Song** opens info for the same chart. |
| Compare sources | Enter `id:2888` in the `song` field of `/rating_chart`, or pick a difficulty in `/song` and choose **Score distribution**. Use `/rating` to find the score you need for a target Rating. |
| Check your scores | Sign in to CHUNITHM-NET with `/login`. Use `/recent` for recent plays or `/score` with a song title. On your own `/song` card, choose **My scores · private**. Only you can see the score reply. |
| Review results | Use `/b50` for Best 50, `/compare` to compare scores, or `/dailyupdate` for daily changes. |
| Manage your account | Open `/account` to sync scores, view Best 50 or recent plays, check a song, or review daily changes. To sign out of NET, open account settings and confirm sign-out. |

Paste a result such as `id:2765` into `/song`, `/chart` or `/score` to select that song. If nothing matches, edit your query and retry. Searching again from the song menu keeps your query. Cancel to keep the original card. After a direct chart or score lookup, **Another song** opens a blank form.

- In `/song_search`, use **Next** or **Search again**. From an analysis opened through the results, choose **Back to song**, then **Back to results**. If the form expires, reopen it on the current card. If the card expires, run the command again.
- If no song matches, choose **Enter again**. If a mirror fails, choose **Retry** or **Original chart**. When an image is missing, choose **Song** on `/chart` before changing difficulty or opening **Note breakdown**. Some archived WORLD’S END charts have an image without an external viewer.

If scores are missing, sync in `/account`, wait for the sync to finish, then retry. If your login expired, use `/login` again. If a card expired, reopen `/score`.

Personal scores come only from CHUNITHM-NET. The bot fetches them when you ask or sync. It does not fetch scores on a daily schedule. It caches song scores for up to 3 hours. Older records stay saved but do not count toward NET results or Best 50.

After you sign in again, the first successful `/dailyupdate` starts a new comparison for the day. The previous baseline and last observation remain in the 30-day history. A regular sync or automatic session refresh keeps the current baseline.

In `/account`, choose **Song score**. From a result, choose **Another song** or **Account**. If nothing matches, use **Find scores** to try another title or ID. Personal mixed lookups, Chunirec linking and Chunilib imports have been retired. Only public chart comparisons use `mixed`.

This guide was checked offline. Sign-in, score queries, and sync remain unverified on Discord with a live NET account.

Try selecting a song, paging and returning in the `/song_search` gallery. The sample query ず uses a small local catalog. Open [Score distribution](analysis.html?lang=en#2765) from `id:2765` or choose **Analysis** in the fifth tab. Accounts, scores and chart artwork are illustrative. Forms are read-only and actions outside the demo are disabled.

### Read public chart statistics

`/rating_chart` defaults to MASTER and both sources (`mixed`). Pick one site with `source` or change **Analysis source** on the card. Your private `/score` results still come from NET.

- For `id:2888` MASTER, compare Chunilib (1,650 players on 2026-10-30) with Chunirec (7,569 on 2026-10-04). The samples may overlap. Keep the counts separate.
- For `id:3` MASTER, Chunirec has no archived data. Switch to Chunilib (`lib`) for rates based on 1,267 players.
- For `id:2966` EXPERT, choose Chunirec (`rec`) for observed rates from 2,012 players. The Rating 15.00 group lacks a player count, so Chunirec cannot provide estimates for this chart.

Both sites support observed rates and group estimates when the data allows. Turn on `detailed` to open the full chart instead of the focus chart. Choose **Rates**, **Rating groups** or **Estimates** when available.

[Try #2888](analysis.html?lang=en#2888). On cards with an image, the bottom button names the view it opens. Choose **Full chart** to expand the default focus view and **Focus chart** to switch back. Use **Change page / song** to page through groups, **Back to summary** to return to the chart or **Back to song** for song info.

[Try #2966](analysis.html?lang=en#2966), select EXPERT and Chunirec, then read **Notes**. The group size is unknown. You can still open **Rates**. If only one site responds, read its results or switch sources. Use **Retry** when offered in Discord. The offline preview disables retries.

The archive covers 3,346 charts with overall statistics from at least one site. Both sites cover 24 charts and share comparable groups on 12. Estimates describe groups and cannot predict your individual score.

[Chunirec](https://chunirec.net/) plans to close at 00:00 JST on January 13, 2027. Local chart statistics remain available.

Quote scripture in server chat for a reply. The bot echoes identical text after three different members post it in a row in one channel. Use `/keyword list` to see existing sets. Admins can set up replies with `/keyword create`, `/keyword addkeyword`, then `/keyword addresponse`. Auto-bans, voting, and external feed posts are off by default.

Browse tools with `/help`. The text shortcuts `!menu` and `!tools` still work.
