# 離線保存視譜原始圖層

本機程式取得已授權的 `ChartLayers` 後，可呼叫 `save_layers` 保存背景、物件與小節標記。它直接寫入合成 JPEG 前的三份 WebP 位元組，不重新編碼，也不發出網路請求。一般視譜不會自動建立封存。

## 保存與核對

以下函式接受同一次擷取的三層及本機專用輸出目錄。呼叫者應先確認有權保存這批資料，並把回傳的摘要另存於可信位置。

```python
from hashlib import sha256
from pathlib import Path

from chuni_penguin.services.chart_archive import load_layers, save_layers
from chuni_penguin.services.chart_view import ChartLayers


def archive(layers: ChartLayers, directory: Path) -> tuple[Path, str]:
    package = save_layers(layers, directory)
    receipt = sha256((package / "manifest.json").read_bytes()).hexdigest()
    restored = load_layers(package, expected=layers.locator, manifest_sha256=receipt)
    assert restored == layers
    return package, receipt
```

`save_layers` 回傳新建的套件目錄。相同鍵已存在時會拋出 `FileExistsError`，要保留另一次擷取，請指定另一個父目錄。程式先在同一父目錄寫好暫存套件，再改名交付。請使用只允許受信任程式寫入的本機目錄。

讀回時傳入套件目錄，保留原目錄名。建議用 `expected` 傳入獨立確認的 `ChartLocator`，並用 `manifest_sha256` 傳入保存時另記的摘要。驗證失敗會拋出 `ValueError`。保留原件，先核對來源、版本和摘要，不要把其他譜面或另一方向的圖補進來。

## 套件內容

例如遊戲曲號 2765 的 MASTER，正譜為 `2765-10071-MAS-normal`，鏡像為 `2765-10071-MAS-mirror`。兩者各有四個檔案。

| 相對檔名 | 內容 |
| --- | --- |
| `manifest.json` | UTF-8 清單，格式版本 1、專案版號 2027.1、公開遊戲版本、曲號、視譜 ID、難度、尾碼、正鏡、Viewer 與三層公開來源網址 |
| `background.webp` | 背景原圖 |
| `objects.webp` | 正譜或鏡像物件原圖，例為 `data10071mst.webp` 或 `mrr10071mst.webp` |
| `bars.webp` | 小節標記原圖 |

清單的 `layers` 按角色記錄相對檔名、位元組數、寬高與 SHA-256。遊戲版本取自本版公開譜面，譜面未列版本時取歌曲版本。清單不記錄本機絕對路徑、帳號或請求標頭。檔案原樣保存，只應交入可信的公開圖層。

## 驗證範圍

- 使用同版離線曲庫與定位器重建公開來源，核對完整鍵。三位 WE `008` 保留前導零。舊五位 WE `01052` 另帶尾碼 `2`，物件為 `data01052end2.webp`，Viewer 留空。鍵成立不保證線上有圖。即使回應成功，HTML 也不能當作 WebP。
- 讀取固定檔名，拒絕缺檔、額外檔案、符號連結、路徑改寫與摘要不合。三層須是可解碼且尺寸一致的靜態 WebP，每層上限 16 MiB 和 1,200 萬像素。讀回重建清單並逐位元組核對，重新排版也會失敗。
- 內部摘要可以發現封存後的毀損或對調。若整包連同清單一起被替換，需靠外部留存的可信摘要辨識。交入前已混入同尺寸的其他合法影像，無法單靠像素驗明來源。請保留同一次可信擷取所產生的三層。
- 物件層是點陣圖，沒有音符事件、軌道或可靠時基。SD 層的來源、格線、拍號和時間對應仍需獨立驗證。舊版外部辨識程式的版本、輸入規格、權限與輸出可信度也要另驗。本介面不啟動或串接辨識程式。

本階只用合成圖離線測試。公開路徑的依據見[視譜與圖層](PUBLIC_SOURCES.md#視譜與圖層)。

## 歌曲卡如何取用

卡片資料服務提供 `await data.chart_image(chart, mirror=False)` 取得 JPEG，以及 `await data.chart_layers(chart, mirror=False)` 取得同一張譜面的原始三層。需要保存同一次取得的素材時使用 `layers = await data.chart_layers(chart, mirror=False)`，再呼叫 `await data.save_chart_layers(layers, directory)`。保存方法本身不會重抓。若原始物件尚未取得，第一次查圖層仍需有可用的圖源。

正譜和鏡像使用不同的快取鍵。每個 HTTP 用戶端最多 32 筆、合計 64 MiB，最多保留 15 分鐘。只保留三層均完成解碼、尺寸相同且成功合成的結果。單層上限 16 MiB 和 1,200 萬像素，超過上限會提示失敗。清除該用戶端的圖層和顯示圖可呼叫 `invalidate_chart_cache(client)`。不會清除手動匯出的套件。

## 公開規格查核

2027 年 1 月 2 日檢查 [sdvx.in 顯示程式](https://sdvx.in/chunithm/_/viewer.js) 的難度、鏡像和檔名規則，並保留[來源摘要與檔頭紀錄](evidence/viewer-resources.json)。一般譜五位編號，BASIC 是 bsc，MASTER 是 mst，ULTIMA 是 ult。編號 10071 的正譜與[鏡像](https://sdvx.in/chunithm/_/viewer.php?id=10071&diff=mst&mrr=1) 使用同一組背景和小節標記。其 BASIC 等級是 _3，視為未公開。

- 10071 MASTER 的背景、正譜、鏡像和小節四個網址各取最初 64 位元組，HTTP 206，均為 4450 × 1968 的 WebP。02077 和 03038 的 MASTER 正譜亦只驗檔頭，分別為 5850 × 1584、6050 × 1584。
- 三位特殊譜使用 `diff=we` 及 `end` 目錄。舊版 8306 的 01052 加尾碼 2 不能表示成這個 Viewer 的網址。原物件網址的 HEAD 成功但回覆 HTML，不能當成譜圖。8009 的 012 有另一個本機曲號及收錄期，即使同曲且五類音符相同也不自動代換。
- 這次公開查核沒有將完整真站圖檔放入交付版。成分疊合、透明度、下載失敗、快取失效及原檔匯出使用合成 WebP 和模擬 HTTP 驗證。公開回覆不能證明未來可用性或 Discord 上傳成功。原始物件層是透明點陣圖，仍須獨立配對格線、辨識與校準，沒有把它轉成逐顆的遊戲事件。
