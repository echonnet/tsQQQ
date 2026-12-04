# tsQQQ 交易失敗歸因研究（Train／Validation）
日期：2026-12-04

## 1. 結論摘要

本輪只分析既有完整交易日回測中，實際於 **High Volatility × 11:00–12:00 ET** 成交的交易；沒有重新執行策略模擬，沒有修改策略參數，也沒有讀取 Forward OOS 或歷史 Test OOS。

主要結論：

1. **執行價格對齊不是主要失敗來源。** 經候選版本核對後的 3,645 筆 Train／Validation 交易，QQQ／ETF 所需 1m bars 全部完整；3,645／3,645 筆模擬入場價均精確等於相應 ETF 1m bar open。QQQ 訊號與 TQQQ／SQQQ 執行時間沒有發現資料缺口。
2. **主要問題是 Stop 比例偏高及成本侵蝕。** High-volatility 時段的 Trend、Trend + FVG、Trend + FVG Balance，Train 的 Stop 比例分別為 64.0%、71.9% 及 63.6%。現行成本模型平均每筆消耗約 0.185–0.198R。
3. **Trend 在 High Volatility 時段相對低波幅時段較好，但仍未轉正。** Train／Validation 平均 Net R 分別為 -0.131R 及 -0.198R。
4. **Trend + FVG 的 Train 結果明顯偏弱。** Train 平均 -0.315R，95% day-cluster bootstrap CI 為 [-0.589R, -0.032R]；Validation 平均 +0.225R，但只有 14 筆，CI 很寬。
5. **Trend + FVG Balance 的 Validation 結果最好，但樣本只有 11 筆。** 平均 +0.536R、Median +1.305R、Net win rate 63.6%；95% CI [-0.137R, +1.193R] 仍跨越零。Train 平均 -0.117R，未證明穩定優勢。
6. **Balance 的入場改善並非每筆交易都受惠。** 相對 Zone，Balance 的配對交易平均入場價格改善約 15–19 bps，但配對 Net R 差異的 Median 為 0；不少交易結果相同，亦有交易較差。不能把平均改善視為普遍改善。

目前不應更改 2/2 Trend Bars、合併 Trend + FVG 與 Balance，亦不應將任何策略升格為可部署 Alpha。

## 2. 研究範圍及資料保護

### 固定研究定義

- 訊號標的：QQQ。
- 執行標的：Bullish QQQ → TQQQ；Bearish QQQ → SQQQ。
- Trend Bars：2-left / 2-right。
- 策略保持獨立：Trend、Trend + FVG、Trend + FVG Balance。
- High Volatility 門檻：Train-only QQQ 5m ATR(14)/close 的 2/3 分位數，**18.291699 bps**。
- 主要時段：[11:00, 12:00) ET。
- Train：2018-11-27 至 2023-09-14。
- Validation：2023-09-15 至 2025-04-24。

### 本輪使用及排除的資料

使用既有 base-cost Train／Validation trade CSV、已修正的 FVG Candidate Evidence、Balance 配對交易資料，以及 QQQ／TQQQ／SQQQ 1m 和 QQQ 5m feature Parquet。Parquet 讀取均以 2025-04-24 為上限；沒有讀取其後的列。

明確沒有讀取：

- data/forward/
- results/trades/*test_oos.csv
- results/trades/all_trades.csv
- results/trades/all_trades.parquet
- results/diagnostics/

沒有重跑訊號產生、策略回測或已裁決假設。

### 交易來源版本核對

原有 trade CSV 與 Full Mitigation 修正後的 Candidate Evidence 有 6 筆不一致：

| 策略 | Train 過時紀錄 | Validation 過時紀錄 |
|---|---:|---:|
| Trend + FVG | 1 | 2 |
| Trend + FVG Balance | 2 | 1 |
| 合計 | 3 | 3 |

六筆紀錄均在 12:00 ET 或之後，且不再符合修正後的 Candidate Evidence。本輪將它們排除，並確認它們沒有進入 11:00–12:00 ET 研究 cohort。由於這些紀錄可能影響其後時段的每日交易容量，本報告不產生全日績效結論。

### 與既有 High-volatility 研究的口徑差異

既有研究先篩選 High-volatility candidates，再獨立執行 simulator；其參考成交數為 Trend 415／100、Trend + FVG 58／14、Balance 33／11（Train／Validation）。

本輪則從已完成的全日 base portfolio trade logs 抽取 11:00–12:00 ET 的實際成交。完整交易日內較早訊號、持倉重疊及每日風險限制會影響可用交易容量。因此兩種口徑並非相同分母，不能直接把交易數差異解讀為資料錯誤或策略退化。本輪沒有為追上舊數字而重新模擬。

## 3. High Volatility × 11:00–12:00 ET 結果

Net R 的 95% CI 使用 2,000 次 session-day cluster bootstrap。

| 策略 | Split | 筆數 | 平均 Gross R | 平均成本 R | 平均 Net R | 95% CI | Median Net R | Net Win Rate | 平均持倉分鐘 |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| Trend | Train | 242 | +0.054 | 0.185 | -0.131 | [-0.277, +0.021] | -1.000 | 36.0% | 47.2 |
| Trend | Validation | 92 | +0.000 | 0.198 | -0.198 | [-0.417, +0.033] | -1.000 | 33.7% | 47.2 |
| Trend + FVG | Train | 57 | -0.118 | 0.197 | -0.315 | [-0.589, -0.032] | -1.000 | 28.1% | 40.4 |
| Trend + FVG | Validation | 14 | +0.421 | 0.195 | +0.225 | [-0.465, +0.789] | +0.175 | 50.0% | 34.0 |
| Trend + FVG Balance | Train | 33 | +0.080 | 0.197 | -0.117 | [-0.496, +0.303] | -1.000 | 36.4% | 53.0 |
| Trend + FVG Balance | Validation | 11 | +0.734 | 0.198 | +0.536 | [-0.137, +1.193] | +1.305 | 63.6% | 29.4 |

### 同一時段的低波幅對照

| 策略 | Split | 筆數 | 平均 Net R | 95% CI |
|---|---|---:|---:|---:|
| Trend | Train | 261 | -0.358 | [-0.470, -0.240] |
| Trend | Validation | 177 | -0.376 | [-0.507, -0.241] |
| Trend + FVG | Train | 56 | -0.214 | [-0.474, +0.057] |
| Trend + FVG | Validation | 19 | -0.122 | [-0.539, +0.328] |
| Trend + FVG Balance | Train | 35 | -0.211 | [-0.533, +0.116] |
| Trend + FVG Balance | Validation | 12 | -0.477 | [-0.887, +0.059] |

Trend 在 High Volatility × 11:00–12:00 的表現較低波幅對照好，但兩個 Split 仍為負數。Balance 在 Validation 的差異較明顯，但 11 筆不足以確認穩定性。

## 4. Exit Attribution

| 策略 | Split | Stop | Target | EOD |
|---|---|---:|---:|---:|
| Trend | Train | 155／242（64.0%） | 83／242（34.3%） | 4／242（1.7%） |
| Trend | Validation | 61／92（66.3%） | 31／92（33.7%） | 0 |
| Trend + FVG | Train | 41／57（71.9%） | 16／57（28.1%） | 0 |
| Trend + FVG | Validation | 7／14（50.0%） | 7／14（50.0%） | 0 |
| Trend + FVG Balance | Train | 21／33（63.6%） | 12／33（36.4%） | 0 |
| Trend + FVG Balance | Validation | 4／11（36.4%） | 7／11（63.6%） | 0 |

本 cohort 的 same-bar Stop／Target ambiguity 全部為 0。Stop 結果約為 -1R，Target 結果約為 +1.4R Gross R；在現行成本模型下，單純提高 Target 次數仍不足以忽略成本及虧損尾部。

### TQQQ／SQQQ 分拆

| 策略 | Split | 執行標的 | 筆數 | 平均 Net R | Stop Rate | Target Rate |
|---|---|---|---:|---:|---:|---:|
| Trend | Train | SQQQ | 145 | -0.124 | 63.4% | 35.2% |
| Trend | Train | TQQQ | 97 | -0.142 | 64.9% | 33.0% |
| Trend | Validation | SQQQ | 53 | -0.279 | 69.8% | 30.2% |
| Trend | Validation | TQQQ | 39 | -0.088 | 61.5% | 38.5% |
| Trend + FVG | Train | SQQQ | 36 | -0.395 | 75.0% | 25.0% |
| Trend + FVG | Train | TQQQ | 21 | -0.178 | 66.7% | 33.3% |
| Trend + FVG | Validation | SQQQ | 9 | +0.365 | 44.4% | 55.6% |
| Trend + FVG | Validation | TQQQ | 5 | -0.026 | 60.0% | 40.0% |
| Trend + FVG Balance | Train | SQQQ | 18 | -0.460 | 77.8% | 22.2% |
| Trend + FVG Balance | Train | TQQQ | 15 | +0.294 | 46.7% | 53.3% |
| Trend + FVG Balance | Validation | SQQQ | 7 | +0.731 | 28.6% | 71.4% |
| Trend + FVG Balance | Validation | TQQQ | 4 | +0.195 | 50.0% | 50.0% |

Balance 的 Train 負值主要集中於 SQQQ 方向；TQQQ 方向則為正。Validation 兩個方向均為正，但單一標的樣本只有 4–7 筆，不能據此建立方向性參數或更改 QQQ 訊號規則。

## 5. Entry Timing 與 Balance 配對比較

### FVG 年齡及入場延遲

| 策略 | Split | 筆數 | Median FVG Age | P90 FVG Age | Median Signal-to-entry Delay |
|---|---|---:|---:|---:|---:|
| Trend + FVG | Train | 57 | 3 分鐘 | 18.4 分鐘 | 0 分鐘 |
| Trend + FVG | Validation | 14 | 2 分鐘 | 14.7 分鐘 | 0 分鐘 |
| Trend + FVG Balance | Train | 33 | 6 分鐘 | 26.4 分鐘 | 0 分鐘 |
| Trend + FVG Balance | Validation | 11 | 9 分鐘 | 18.0 分鐘 | 0 分鐘 |

Signal-to-entry latency 為 0 分鐘；執行 bar-end label 比 signal timestamp 晚 1 分鐘。Balance 的 FVG age 較長，符合等待 Balance 條件後才入場的設計。

### Zone 與 Balance 配對交易

| Split | 配對範圍 | 筆數 | Balance 平均延遲 | 入場價格改善 | 平均 Δ Net R | Median Δ Net R | 95% CI | Better／Equal／Worse |
|---|---|---:|---:|---:|---:|---:|---:|
| Train | Zone signal 為 High Vol × 11–12 | 37 | 6.49 分鐘 | +19.17 bps | +0.192R | 0.000R | [-0.077, +0.520] | 24.3%／51.4%／24.3% |
| Train | Zone 及 Balance signal 均在 High Vol × 11–12 | 32 | 5.31 分鐘 | +15.95 bps | +0.227R | 0.000R | [-0.002, +0.528] | 25.0%／50.0%／25.0% |
| Validation | Zone signal 為 High Vol × 11–12 | 11 | 2.73 分鐘 | +15.27 bps | +0.638R | 0.000R | [+0.205, +1.288] | 36.4%／27.3%／36.4% |

配對結果使用 1e-9R 容差區分 Better／Equal／Worse，避免浮點誤差把相同結果計作改善。Balance 的入場價格改善約 15–19 bps，接近現行約 18 bps 的 round-trip 模型成本；但配對 Net R 的 Median 為 0，Train 大部分配對結果相同，Validation 則有改善及惡化兩端。入場價格改善不等同淨收益改善，正平均值不能解讀為 Balance 對每筆交易都有改善。

## 6. QQQ → TQQQ／SQQQ 執行對齊

全體 3,645 筆已核對交易：

- QQQ signal 及 ETF execution 1m bars 完整：3,645／3,645。
- 模擬 entry price 與 ETF execution bar open 精確相同：3,645／3,645。
- TQQQ／SQQQ 方向映射全部正確。
- Entry timestamp 等於 signal timestamp；execution bar-end label 為 +1 分鐘。
- High-volatility cohort 的 QQQ／ETF entry-minute return correlation 約 0.95–0.996；方向一致率約 89.7%–100%。

因此，現有資料沒有顯示系統性時間戳或 ETF 價格映射錯誤。惟 1m OHLCV 只能核對模擬價格，不能證明真實 broker fill、bid/ask spread、queue position 或市場衝擊。

## 7. Transaction Cost Attribution

Base cost 假設為每邊 Spread 5 bps、Slippage 3 bps、Fee Proxy 1 bps，即約 **18 bps round-trip**。

High-volatility cohort 平均成本約為：

| 策略 | Split | 平均 Cost R | Gross R | Net R |
|---|---|---:|---:|---:|
| Trend | Train | 0.185 | +0.054 | -0.131 |
| Trend | Validation | 0.198 | +0.000 | -0.198 |
| Trend + FVG | Train | 0.197 | -0.118 | -0.315 |
| Trend + FVG | Validation | 0.195 | +0.421 | +0.225 |
| Trend + FVG Balance | Train | 0.197 | +0.080 | -0.117 |
| Trend + FVG Balance | Validation | 0.198 | +0.734 | +0.536 |

Gross／Cost／Net R 的最大 reconciliation error 約為 8.9e-16，屬浮點計算誤差。

成本不是唯一問題：Trend + FVG Train 在扣除成本前已是負期望；Trend 及 Balance Train 的 Gross R 雖為正，但不足以覆蓋約 0.19R 的成本。Validation 的 FVG／Balance 正值仍須以更大樣本驗證。

Fixed-fee stress 的每筆訂單固定費為 USD 0.99，來回固定費 USD 1.98，已高於 USD 1.00 planned-risk budget；六個 Stress trade CSV 均只有 header，沒有可供估算的成交樣本。因此不能把它描述為已完成的費用敏感度績效測試。

## 8. 最終判斷

- **Trend：** High-volatility 時段相對低波幅對照較好，但 Train／Validation 仍為負值；不應推進為 Alpha。
- **Trend + FVG：** Train 的高波幅時段明顯負值；Validation 正值樣本太少，未形成跨 Split 證據。
- **Trend + FVG Balance：** 最值得保留作獨立候選。Validation 平均及 Median 均為正，但樣本只有 11 筆、CI 跨零；Train 仍為負，且 Train 的 SQQQ 方向表現較弱。
- **Execution：** 未發現 QQQ → ETF 的 bar 對齊錯誤；優先問題是入場後的方向延續、Stop／Target 分布及成本，而非資料時間戳。
- **Balance Entry：** 能改善平均入場價格，但配對交易沒有顯示一致的逐筆優勢。

本輪只完成歸因及研究工具，沒有改變策略參數、沒有重跑已裁決假設、沒有觸及 Forward OOS，也沒有 Push、Merge 或建立 PR。

## 9. 可追溯產物

- Research script：scripts/attribute_train_validation.py
- Tests：tests/test_trade_attribution.py
- 本次 run：results/attribution/20261204-train-validation-r6/
- Run manifest：results/attribution/20261204-train-validation-r6/run_manifest.json
- Manifest 記錄 Train／Validation 日期界限、策略約束、輸入 CSV SHA-256、config.json SHA-256、base cost model、Parquet 篩選後列數、輸出 SHA-256、樣本數及 OOS exclusion flags。
- results/attribution/ 為本機 ignored 產物；本報告與研究程式可追蹤。為避免讀取允許日期以外的 Parquet row groups，Manifest 不計算整個 Parquet 檔案的 SHA-256；原始 Parquet 版本仍依賴本機資料狀態。
