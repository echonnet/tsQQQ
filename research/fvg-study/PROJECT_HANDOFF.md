# Resume tsQQQ

Read [operating rules](../../AGENTS.md), [study index](README.md), [protocol](RESEARCH_PROTOCOL.md), [locked JSON](forward_oos_protocol.json) and [decisions](RESEARCH_DECISIONS.md). The objective is reproducible Train/Validation attribution with prospective outcomes sealed.

## Delivery snapshot · 2026-12-04

- Verify the live checkout at /home/user/tradebot/tsQQQ via HC. The existing chatgpt-tsqqq coordinator was t268 and its shell pointed at the separate FVG worktree. Protect that worktree. Recheck identity and activity. Read-only reviewers never take the writer lock.
- This handoff originates on docs/tsqqq-handoff stacked on research/tsqqq-train-validation-20261204. Resolve current HEAD with Git. Check [open and closed deliveries](https://github.com/echonnet/tsQQQ/pulls?q=is%3Apr+head%3Adocs%2Ftsqqq-handoff) and [PR #2](https://github.com/echonnet/tsQQQ/pull/2) live. At capture #2 was open against main. Keep its reviewed tip intact. After #2 lands, check ancestry and diff before targeting main. Escalate divergent or squash history to the Owner.
- Research revision **5caa0d1c004cc125d288000a2ef9d7b0b7197b55**. PR #2 reports 44 pytest tests plus 24 subtests passed locally, compilation and whitespace checks passed, and a separate read-only review with temporary-directory limitations. No GitHub checks or formal reviews were listed at capture. Verify current results for any new revision.
- Completed split isolation, capture safeguards and [attribution](TRADE_ATTRIBUTION_2026-12-04.md). Keep [baseline evidence](evidence/run_manifest.json) distinct from the archived [r6 manifest](runs/20261204-train-validation-r6/run_manifest.json) and [summary](runs/20261204-train-validation-r6/stratum_summary.csv).

## Evidence limits

Original local directory results/attribution/20261204-train-validation-r6/ is ignored. At archival, all nine input CSV hashes, config and nine output hashes matched the manifest. Git carries the original manifest and compact summary. To check the summary, compare its SHA-256 with output_sha256.stratum_summary.csv. Full replay needs the permitted local inputs. The manifest records 242cd647 as source HEAD. The [script](../../scripts/attribute_train_validation.py) entered Git at 07ca2e3 alongside the [report](TRADE_ATTRIBUTION_2026-12-04.md). Exact run-time script bytes and filtered Parquet identity remain unproven. Preserve this limitation and the original manifest.

## Delivery review · 2026-12-04

Reviewed [PR #3](https://github.com/echonnet/tsQQQ/pull/3) at 38913db7ef5ca7dfb96399fb388cbd9a591338cd against the research revision above. The seven-file change supplies the operating rules, study navigation, protocol, decisions, handoff and two archived artifacts. Relative links, ancestry, whitespace and the archived summary digest passed. The provenance limitations above remain open.

A fresh ordinary Chat recovered the coordinator, both clean checkouts, PR relationship, evidence limits and locked review gates through RDC and HC. It read published aggregate descriptions and checked the summary by digest. Its mandate ended at read-only inspection. Work recorded this delivery through the existing Owner. Ordinary Chat autonomous writing and scheduled execution remain unverified. This review records documentation checks only. Human merge approval remains pending.

## Next action

Check PR #2 status. While open, await human review. Once merged, compare ancestry and the effective documentation diff against main before proposing the final base for #3. Stop on divergence. Preserve the research revision and prospective holdout.
