# Research decisions

2026-12-04 baseline. Append dated changes with rationale, evidence, approval and the decision superseded. Consult the [protocol](RESEARCH_PROTOCOL.md) and [handoff](PROJECT_HANDOFF.md).

| Decision | Status and basis |
| --- | --- |
| QQQ signal, TQQQ/SQQQ execution, 2/2 pivots, three independent strategies | Frozen in the [study definition](forward_oos_protocol.json). Preserve comparability and pivot confirmation timing. |
| High volatility during [11:00, 12:00) ET | Priority research cohort. Train-only two-thirds quantile of QQQ 5m ATR(14)/close at 18.29169981969037 bps. Keep as a stratum. A mandatory entry filter would change the experiment. |
| Historical test exposure | Already inspected per [splits](evidence/split_boundaries.json). Permanently label reused evidence. Keep prospective review gates locked. |
| Attribution | [Report](TRADE_ATTRIBUTION_2026-12-04.md) excludes six stale post-window records. Daily capacity limits prevent full-day extrapolation. Preserve distinct cohort denominators. |
| Candidate status | No strategy accepted. Trend remained negative in both high-volatility samples. FVG and Balance validation had 14 and 11 trades respectively. Balance uncertainty spans zero. Empty fixed-fee stress files leave that question open. See [r6 summary](runs/20261204-train-validation-r6/stratum_summary.csv). |
