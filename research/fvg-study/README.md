# FVG Full Mitigation and Trend Timing Study

Start with the [handoff](PROJECT_HANDOFF.md), [protocol](RESEARCH_PROTOCOL.md), [decisions](RESEARCH_DECISIONS.md) and [operating rules](../../AGENTS.md).

## Provenance and split

Baseline commit: 30498e654bbdc2705355f81ab4f92332c0ba4884.
Complete common sessions: 2013. FVG events: 2216.
All strategy selection and performance comparisons use Train and Validation only.
The exact 2,013-session chronological assignment is persisted in evidence/split_sessions.csv.
Historical test_oos (2025-04-25 through 2026-12-01) has already been inspected. It is not a fresh Forward OOS and is excluded from performance summaries and parameter selection. Partial 2026-12-02 is excluded.

| split | sessions | start | end |
| --- | --- | --- | --- |
| train | 1207 | 2018-11-27 | 2023-09-14 |
| validation | 403 | 2023-09-15 | 2025-04-24 |
| test_oos | 403 | 2025-04-25 | 2026-12-01 |

## FVG Full Mitigation

The original candidate loop checked entry-time and trend eligibility before full mitigation. A gap could be fully filled while trend was neutral/opposite or outside the entry window, then reactivate after trend realignment. The corrected scan checks every post-detection 1m bar through expiry; full mitigation is terminal and precedes time, trend, zone and CE filters.

Strategy-specific violations: 7. Unique affected FVG events: 6.

| split | strategy_violation_rows | unique_fvg_events |
| --- | --- | --- |
| test_oos | 1 | 1 |
| train | 3 | 3 |
| validation | 3 | 2 |

| strategy | split | original_candidates | corrected_candidates | removed_candidates | removed_by_full_mitigation |
| --- | --- | --- | --- | --- | --- |
| trend_fvg | train | 795 | 794 | 1 | 1 |
| trend_fvg | validation | 230 | 228 | 2 | 2 |
| trend_fvg_balance | train | 523 | 521 | 2 | 2 |
| trend_fvg_balance | validation | 143 | 142 | 1 | 1 |

## Trend + FVG Balance paired attribution

Zone and Balance candidates are matched by FVG ID, session date and direction. Entry prices use the next execution ETF 1m bar open. Volatility uses QQQ ATR(14)/close at signal and 30m execution ETF realized volatility. Same-clock comparison exits both candidate paths 30 minutes after the later entry.

| split | metric | pairs | delta_mean | delta_ci_low | delta_ci_high |
| --- | --- | --- | --- | --- | --- |
| train | delay_min | 521 | 6.4376 | 5.6724 | 7.2196 |
| train | qqq_price_improvement_bps | 521 | 4.5155 | 4.0268 | 5.0416 |
| train | execution_price_improvement_bps | 521 | 13.3495 | 11.9124 | 14.8693 |
| train | atr_pct_bps | 521 | -0.1412 | -0.2193 | -0.0621 |
| train | execution_rv_bps30 | 521 | 1.0525 | 0.0579 | 2.2628 |
| train | same_clock_price_delta_bps | 521 | 13.3616 | 11.8940 | 14.9315 |
| train | own30_return_delta_bps | 521 | 9.6866 | 6.2684 | 13.1091 |
| train | time_path_residual_bps | 521 | -3.6750 | -7.0150 | -0.4050 |
| train | qqq_fwd_signed_atr30 | 521 | 0.2326 | 0.1593 | 0.3113 |
| train | qqq_mfe_atr30 | 521 | 0.2105 | 0.1551 | 0.2681 |
| train | qqq_mae_atr30 | 521 | -0.0913 | -0.1366 | -0.0435 |
| validation | delay_min | 142 | 5.0352 | 3.9097 | 6.2536 |
| validation | qqq_price_improvement_bps | 142 | 3.5153 | 2.8633 | 4.2258 |
| validation | execution_price_improvement_bps | 142 | 10.2011 | 8.0690 | 12.4441 |
| validation | atr_pct_bps | 142 | -0.1000 | -0.2009 | -0.0061 |
| validation | execution_rv_bps30 | 142 | -0.6376 | -1.5230 | 0.3670 |
| validation | same_clock_price_delta_bps | 142 | 10.2345 | 8.1519 | 12.4262 |
| validation | own30_return_delta_bps | 142 | 10.5837 | 6.5611 | 14.6352 |
| validation | time_path_residual_bps | 142 | 0.3492 | -3.3037 | 3.7833 |
| validation | qqq_fwd_signed_atr30 | 142 | 0.2829 | 0.1761 | 0.3903 |
| validation | qqq_mfe_atr30 | 142 | 0.2007 | 0.1237 | 0.2796 |
| validation | qqq_mae_atr30 | 142 | -0.1567 | -0.2413 | -0.0463 |

### Paired actual trades

| split | paired_trades | active_days | zone_mean_net_r | balance_mean_net_r | balance_minus_zone_net_r | delta_ci_low | delta_ci_high | balance_better_fraction |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| train | 426 | 381 | -0.4051 | -0.2616 | 0.1435 | 0.0887 | 0.1998 | 0.4296 |
| validation | 133 | 122 | -0.3954 | -0.2517 | 0.1437 | 0.0372 | 0.2531 | 0.3835 |

## Trend confirmation right-bars

Pivot left bars remain 2; right bars are 2, 1 and 0. Each pivot is confirmed only after the required right-hand bars close. Prefix-invariance tests truncate future bars and verify prior trend states do not change.

| pivot_right_bars | strategy | split | candidate_count | trade_count | mean_net_r | net_r_ci_low | net_r_ci_high |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2 | trend | train | 4029 | 1487 | -0.2849 | -0.3392 | -0.2304 |
| 2 | trend | validation | 1311 | 714 | -0.3178 | -0.3930 | -0.2424 |
| 2 | trend_fvg | train | 794 | 645 | -0.2748 | -0.3522 | -0.1983 |
| 2 | trend_fvg | validation | 228 | 209 | -0.1849 | -0.3150 | -0.0554 |
| 2 | trend_fvg_balance | train | 521 | 454 | -0.2749 | -0.3687 | -0.1849 |
| 2 | trend_fvg_balance | validation | 142 | 137 | -0.2425 | -0.4036 | -0.0782 |
| 1 | trend | train | 4863 | 1555 | -0.2610 | -0.3091 | -0.2103 |
| 1 | trend | validation | 1605 | 720 | -0.3312 | -0.4024 | -0.2568 |
| 1 | trend_fvg | train | 879 | 711 | -0.2649 | -0.3410 | -0.1909 |
| 1 | trend_fvg | validation | 241 | 223 | -0.2467 | -0.3709 | -0.1209 |
| 1 | trend_fvg_balance | train | 549 | 482 | -0.2790 | -0.3677 | -0.1892 |
| 1 | trend_fvg_balance | validation | 144 | 142 | -0.2453 | -0.4103 | -0.0874 |
| 0 | trend | train | 6869 | 1733 | -0.2230 | -0.2720 | -0.1716 |
| 0 | trend | validation | 2304 | 737 | -0.2973 | -0.3717 | -0.2234 |
| 0 | trend_fvg | train | 630 | 543 | -0.2501 | -0.3336 | -0.1683 |
| 0 | trend_fvg | validation | 166 | 160 | -0.1970 | -0.3539 | -0.0381 |
| 0 | trend_fvg_balance | train | 358 | 333 | -0.2687 | -0.3782 | -0.1599 |
| 0 | trend_fvg_balance | validation | 90 | 89 | -0.2741 | -0.4693 | -0.0659 |

### High Volatility × 11:00–12:00 ET

Train-only 2/3 quantile threshold of QQQ 5m ATR(14)/close, sampled 10:40–15:30 ET: 18.292 bps. Held fixed for Validation.

| strategy | split | candidate_count | trade_count | mean_net_r | net_r_ci_low | net_r_ci_high |
| --- | --- | --- | --- | --- | --- | --- |
| trend | train | 485 | 415 | -0.1518 | -0.2609 | -0.0357 |
| trend | validation | 109 | 100 | -0.1582 | -0.3792 | 0.0699 |
| trend_fvg | train | 63 | 58 | -0.3271 | -0.5889 | -0.0237 |
| trend_fvg | validation | 15 | 14 | 0.2254 | -0.4645 | 0.9102 |
| trend_fvg_balance | train | 35 | 33 | -0.1174 | -0.4932 | 0.3152 |
| trend_fvg_balance | validation | 11 | 11 | 0.5360 | -0.1355 | 1.2061 |

Causality prefix checks passed: 72/72.

### Earlier confirmation lead time

| pivot_right_bars | split | early_candidate_count | matched_to_later_2right_signal | match_fraction | median_lead_min | mean_lead_min |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | train | 4863 | 2882 | 0.5926 | 5.0000 | 9.4917 |
| 1 | validation | 1605 | 924 | 0.5757 | 5.0000 | 9.7944 |
| 0 | train | 6869 | 2630 | 0.3829 | 15.0000 | 16.4297 |
| 0 | validation | 2304 | 792 | 0.3438 | 15.0000 | 16.0417 |

## Strategy decisions

1. Correct FVG Full Mitigation to be unconditional and permanent.
2. Retain Trend + FVG and Trend + FVG Balance as separate candidates; Balance does not replace ordinary FVG.
3. Balance's most consistent advantage is entry-price improvement; ATR and realized-volatility changes are small and not directionally stable across Train/Validation.
4. Retain 2-right pivots as baseline. Earlier confirmation increases signal count and leads by several minutes, but has not established positive net edge.
5. Retain High Volatility × 11:00–12:00 as a research stratum, not a mandatory trade filter.
6. Do not change Stop/Target in this round.
7. Use Train/Validation for candidate construction. A genuinely new Forward OOS requires complete future sessions after the historical inspected boundary.

## Limitations

Historical bid/ask is unavailable; spread, slippage and fees remain modeled. One-minute OHLCV cannot reveal intrabar order; the simulator assumes stop-first if stop and target are both touched. Candidate-pair attribution is descriptive; actual paired trades are reported separately. Small High Volatility/time samples have wide uncertainty. Historical OOS is included only in defect audit/reconciliation, not model selection.

Evidence and SHA-256 checksums are stored in evidence/. Re-run: python3 research/fvg-study/analyze.py


## Locked Forward OOS protocol

The Train and Validation date ranges are frozen at 2018-11-27 through 2023-09-14 and 2023-09-15 through 2025-04-24. The historical OOS period (2025-04-25 through 2026-12-01) has already been inspected and is permanently excluded from candidate selection. The partial 2026-12-02 tail is excluded. New Forward OOS collection starts on 2026-12-03; appending data must never move the historical split boundaries.

The primary research stratum remains High Volatility x 11:00-12:00 ET. High volatility is frozen at the Train-only 2/3 quantile of QQQ 5m ATR(14)/close (18.2917 bps, sampled 10:40-15:30 ET). It remains a research stratum, not a mandatory trade filter. QQQ remains the signal source; TQQQ/SQQQ remain separate execution instruments. Trend remains 2-left/2-right. Trend, Trend + FVG, and Trend + FVG Balance remain independent candidates.

research/fvg-study/forward_oos_protocol.json is the machine-readable lock. The first review is not permitted before 403 new complete RTH sessions have been collected. Each strategy still needs at least 200 executed trades for preliminary edge review; otherwise its result is labelled insufficient sample. No interim Forward OOS performance inspection is permitted.

Capture complete daily raw bars with scripts/capture_forward_oos.sh --start-date YYYY-MM-DD --end-date YYYY-MM-DD. Use --quota-only to inspect Futu history quota without downloading. The capture writes only append-only daily partitions and a manifest under data/forward/; it does not modify the historical raw partitions, derived features, baseline reports, or inspected OOS evidence. Incomplete sessions are not written or admitted to the holdout.

Evidence provenance note: the existing study evidence is a frozen run from baseline commit 30498e6. Its recorded backtest.py hash is intentionally historical. Commit 34996a8 later changed FVG full-mitigation ordering and added isolated run-output handling. The study's FVG candidate builder is implemented in analyze.py; the shared trend candidate, simulation, and metrics functions used by that study were not changed in 34996a8. Existing evidence must remain untouched; any future rerun must use a new run ID and a separate evidence directory.
