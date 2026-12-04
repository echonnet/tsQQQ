# Research protocol

Read the [locked parameters](forward_oos_protocol.json), [split evidence](evidence/split_boundaries.json), [decisions](RESEARCH_DECISIONS.md) and [handoff](PROJECT_HANDOFF.md). The JSON governs the frozen study. Stop on disagreement and record a proposed revision separately before changing any rule.

Use unadjusted one-minute regular-session bars in America/New_York. Signal on QQQ and simulate bullish exposure with TQQQ and bearish exposure with SQQQ. Keep 2-left / 2-right pivots causal, waiting for right-side confirmation. Evaluate Trend, Trend + FVG and Trend + FVG Balance separately. Distinguish full-day portfolio trades selected after simulation from candidates filtered before simulation. Report the denominator, execution assumptions, costs and uncertainty. The r6 base model charges 1 bp fees, 3 bps slippage and 5 bps spread per side, with zero fixed fee.

| Period inclusive | Permitted use |
| --- | --- |
| 2018-11-27 to 2023-09-14 | Train, 1,207 sessions. Fit thresholds here. |
| 2023-09-15 to 2025-04-24 | Validation, 403 sessions. Document repeated use. |
| 2025-04-25 to 2026-12-01 | Historical test, 403 sessions already inspected. Exclude from selection, tuning and fresh claims. |
| 2026-12-02 | Excluded partial tail. |
| From 2026-12-03 | Append complete daily raw partitions and integrity manifests. Protect outcomes. |

Use only allowed Train/Validation inputs for attribution. Avoid pooled files, diagnostics and protected rows, including during hashing. For prospective capture check coverage and integrity only. No interim performance inspection. Wait for 403 complete new sessions before review and require at least 200 executed trades per strategy for preliminary assessment. Treat insufficient samples as inconclusive.

Any proposed independent historical holdout requires documented non-exposure, chronological eligibility and a frozen plan covering parameters, costs, endpoints, sample size and decision rules before access. No eligible additional interval has been established. Historical replay and prospective collection answer different questions. Neither authorizes orders.

For each formal run preserve a unique ID, exact code and config identity, invocation, dependencies, seeds, allowed dates, input locations and hashes, exclusions, output hashes and compact summary. Track these in Git under runs/<id>/ and retain full outputs locally. Record missing provenance explicitly. Preserve prior runs. See the [study index](README.md).
