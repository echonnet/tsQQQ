# tsQQQ — Intraday Strategy Research Dataset

## Scope

A reproducible, non-live research workspace for comparing:

1. **Trend** — QQQ 5m market-structure trend.
2. **Trend + FVG** — trend plus first retracement into a valid 5m Fair Value Gap.
3. **Trend + FVG Balance** — trend plus first retracement to the FVG 50% midpoint (Consequent Encroachment).

QQQ generates signals. Bullish QQQ signals buy TQQQ; bearish QQQ signals buy SQQQ. All positions are long ETF positions, cash-sized, and closed before the end of the same US regular session.

This project does not place orders, subscribe to data, or modify the running OpenD/HSI containers.

## Data

- Source: existing Futu OpenD, using the existing encrypted RSA connection.
- Instruments: `US.QQQ`, `US.TQQQ`, `US.SQQQ`.
- Interval: 1 minute.
- Range requested: 2018-11-27 through 2026-12-02.
- Session: US regular trading hours only (`extended_time=False`).
- Adjustment: `AuType.NONE` (unadjusted historical prices), so the historical share price remains suitable for USD 200 cash-only share sizing.
- Download chunks: one calendar-year request per instrument; `max_count=None` requests all bars in the selected range. Each partition is written atomically and can be reused on rerun.
- Futu `time_key` is treated as America/New_York bar-end time. A 09:31 label represents the 09:30–09:31 bar.

The latest date can be an incomplete live session. The pipeline retains it in raw data but excludes an incomplete tail session from backtest samples. The exact exclusion is recorded in `results/reports/data_quality.json`.

## Feature definitions

- **Opening Range:** high/low of the first 30 one-minute RTH bars, labelled 09:31 through 10:00 ET. No signal is allowed before 10:00 ET.
- **VWAP:** session cumulative typical-price VWAP, `(H+L+C)/3`, volume-weighted.
- **5m bars:** aggregated from the 1m source with right-closed, right-labelled five-minute windows. Only complete five-minute groups are retained.
- **Market structure:** 2-left/2-right confirmed swing pivots, evaluated only after the two right-hand bars have closed. Bull trend requires higher high + higher low and close above session VWAP; bear trend requires lower high + lower low and close below VWAP.
- **Displacement:** middle candle body at least 1.0 × the current session's 5m ATR(14), with close in the top/bottom 30% of its range in the direction of travel.
- **FVG:** three-candle 5m gap in the direction of the confirmed QQQ trend.
- **FVG Balance:** midpoint of the FVG zone.
- **FVG expiry:** 12 subsequent 5m bars (60 minutes); first qualifying retracement only. Fully mitigated gaps are rejected.

ATR, pivots and VWAP are session-aware. ATR and market structure reset each day to avoid carrying overnight gaps or split discontinuities into intraday risk calculations.

## Backtest execution assumptions

- Entry: next one-minute execution-ETF bar open after the QQQ signal bar closes.
- Instrument: TQQQ for bullish QQQ signals; SQQQ for bearish QQQ signals.
- Stop: 1.0 × execution ETF 5m ATR(14), with a 0.3% minimum distance.
- Target: 2.0R.
- Risk: USD 200 starting capital per chronological split, USD 1 planned risk budget per trade, USD 2 daily realized-loss stop, maximum two trades per day.
- Sizing: whole shares only, cash-funded; a candidate is skipped if one share exceeds the risk budget.
- Exit: stop, target, or session close. If stop and target are both touched in one 1m bar, stop is assumed first. Stop gaps fill at the worse bar open; target fills at the target price.
- No overnight positions, short sales, margin, or options.

### Cost scenarios

The actual account-specific Futu fee schedule has not been verified. Results therefore include two explicit scenarios:

- `base`: 5 bps spread proxy + 3 bps slippage + 1 bp fee proxy per side.
- `fixed_fee_stress`: same variable friction plus USD 0.99 fixed fee per order (sensitivity only; not an assertion about the user's actual Futu charges).

Historical Bid/Ask is not available through the audited OpenD history API. Costs are modeled rather than replayed from historical quotes.

## Out-of-sample design

Trading sessions are split chronologically:

- First 60%: train / descriptive baseline.
- Next 20%: validation.
- Final 20%: untouched out-of-sample test.

No parameter optimization is performed. A positive OOS result is not treated as proof of an edge: the report also shows trade count, expectancy, profit factor, drawdown, costs and a day-block bootstrap interval. Fewer than 200 OOS trades is marked as insufficient for preliminary review.

## Run

From WSL Ubuntu:

```bash
cd /home/user/tradebot/tsQQQ
./run_pipeline.sh
```

The download stage uses a temporary `--rm --read-only` helper container on the existing `tradebot-net`, mounting only this project directory read/write and the existing RSA key read-only. It does not change the persistent OpenD or HSI containers.

For feature/backtest-only reruns after data is downloaded:

```bash
python3 scripts/build_features.py
python3 scripts/backtest.py --splits train validation
```

The backtest defaults to Train and Validation only. The historical test_oos split is excluded unless explicitly included in --splits; it is not a fresh Forward OOS and must not be used for candidate selection. Candidate signal Parquet outputs are restricted to the selected split dates, so a default run does not materialize historical test_oos candidates. Each run writes to a new UTC-stamped directory under results/runs/ by default. --output-dir selects a deterministic path. Non-empty output directories are protected unless --overwrite is explicitly supplied. Each run includes run_manifest.json with the source commit, code/config hashes, input data hashes, split boundaries, and output hashes.

## Output layout

```
config.json
scripts/
  download_data.py
  build_features.py
  backtest.py
  run_pipeline.sh
data/
  raw/1m_none/{US.QQQ,US.TQQQ,US.SQQQ}/{year}.parquet
  derived/5m/*.parquet
  derived/features/*.parquet
  signals/*.parquet
results/
  reports/
    download_report.json
    data_quality.json
  runs/<run-id>/
    reports/
      backtest_summary.csv
      backtest_summary.json
      backtest_report.json
    trades/
      *.csv
      all_trades.parquet
    signals/
      *_candidates.parquet
    split_sessions.csv
    run_manifest.json
```

## Research caveats

This is a deterministic research baseline, not a live execution system or investment recommendation. OHLCV bars cannot reveal queue position, intrabar event ordering, or historical bid/ask. The stop-first rule is deliberately pessimistic when both stop and target occur in one bar. Cost sensitivity is important for a USD 200 account; verify the actual Futu minimum fees before interpreting any net result.

## Current Baseline v1 result

The first full run contains 2,346,617 source 1m bars across the three instruments, 2,013 common complete RTH sessions, and no missing RTH minute slots on those complete sessions. The partial 2026-12-02 tail is retained in raw data and excluded from backtests.

The historical test_oos period is 2025-04-25 through 2026-12-01. It has already been inspected, is not a fresh Forward OOS, and is excluded from Train/Validation candidate selection. Trend, Trend + FVG and Trend + FVG Balance all returned negative expectancy and negative day-block bootstrap intervals under the base cost model. None is accepted for paper/live trading. The initial Baseline v1 metrics remain in results/reports/; new isolated backtest runs are stored under results/runs/<run-id>/.

The raw Parquet, derived Parquet, signals and result files remain present locally but are excluded from Git by .gitignore to avoid adding large generated datasets to source history. Source scripts, configuration and methodology remain visible to Git.
