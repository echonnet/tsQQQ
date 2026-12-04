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

A fresh ordinary Chat recovered the coordinator, both clean checkouts, PR relationship, evidence limits and locked review gates through RDC and HC. It read published aggregate descriptions and checked the summary by digest. Its mandate ended at read-only inspection. Work recorded this delivery through the existing Owner. At that review point, Ordinary Chat autonomous writing and scheduled execution remained unverified. This follow-up verifies one documentation-only write, validation, commit and push through the existing coordinator; scheduled execution remains unverified and out of scope. This review records documentation checks only. Human merge approval remains pending.

## Cold-start HC admission and idle-terminal review · 2026-12-05

This follow-up extends the first delivery review with the operational checks needed for a fresh ordinary-Chat handoff. The checks used RDC (lings, DESKTOP-781J40B) → Ubuntu WSL → HC. No other LLM, trading workflow, schedule, or protected performance output was used.

### HC path and execution contract

- The RDC-launched Ubuntu process was non-login. Its PATH did not contain /home/user/.local/bin; which hc returned no path. /home/user/.local/bin/hc --version succeeded and reported hc 0.1.22. Use that absolute HC path; do not modify shell startup files to compensate.
- hc exec --help confirmed that it runs one program by argv and does not start a shell. Bash therefore must be explicit (/bin/bash -lc) and every invocation must set --cwd /home/user/tradebot/tsQQQ. The coordinator's own shell cwd is not the target checkout.
- The existing chatgpt-tsqqq coordinator remained t268, with repo=tsQQQ and role=coordinator. Its live PID was 3826206; foreground was /usr/bin/zsh -i; actual cwd was /home/user/tradebot/worktrees/tsQQQ-fvg-full-mitigation-invalidation. ps showed a waiting interactive shell with no child, lsof showed no open tsQQQ source file, and hc read showed a prompt. It was retained and used only to submit an hc exec command with an explicit target path and the shared lock.
- The shared lock is /home/user/tradebot/tsQQQ/.git/tsqqq-owner.lock (the absolute Git common directory plus tsqqq-owner.lock). A nonblocking preflight probe succeeded. The delivery command acquired the exclusive nonblocking lock and held it across recheck, documentation edits, validation, commit, push, and GitHub verification.

### Terminal classification evidence

- t258 had previously appeared as a grep -nE REPORTS foreground process waiting for stdin, with no child and no repository file open. A later hc get t258 --json returned not_found, and the refreshed live-terminal list no longer contained it. Treat that ID as stale. A stdin-blocked command is not an idle shell; do not send it input.
- t2hf reported status=error, but HC still reported the terminal as live. Its shell PID 316215 and foreground PID 317134 still existed. HC's terminal cwd metadata pointed at the FVG worktree, while /proc showed the actual shell and foreground cwd as /home/user/tradebot/agy-agents. This is a metadata/process-cwd mismatch, not proof of exit or safe reuse. It was not interacted with.
- The target documentation checkout was clean on docs/tsqqq-handoff at the pre-edit revision. The separate FVG worktree was clean and left untouched. No active live terminal was registered with the target documentation checkout as its cwd at the final admission check.

### Safe stop rule

Stop before writing on dirty tracked or untracked state, a busy shared lock, a Git operation in progress, branch/HEAD/upstream or PR drift, ambiguous Owner/Herdr binding, an unexplained HC-metadata versus actual-process-cwd mismatch, a live child/writer in the target checkout, or open target-repository files. Also stop on HC/WSL failure, validation failure, timeout, authentication failure, or rejected push. Do not kill, interrupt, attach, retarget, send input to a blocked process, stash, reset, clean, rebase, or force-push to recover access. Preserve the other worktrees and report the exact blocker.

This follow-up changes documentation only. It verifies one ordinary-Chat documentation write, link validation, whitespace validation, commit, and normal push through the existing coordinator. It does not verify or authorize scheduled execution. The final commit SHA and PR state are recorded in the follow-up delivery comment on [PR #3](https://github.com/echonnet/tsQQQ/pull/3).

## Schedule and research handoff · 2026-12-05

- An hourly run reached the existing coordinator through RDC, WSL and HC. The user delegated PR merge approval and set paper-trading eligibility as the completion condition. Keep work offline until a strategy qualifies.
- [PR #2](https://github.com/echonnet/tsQQQ/pull/2) merged at `0715046908b0515f0b3de570e0905f86f4fd158a` after validation at `b063e81a0eeae8490c2c76c4ef6fa52179afe72e`. The capture writer now serializes captures, records a pending digest before publishing and recovers without overwriting a published partition. Offline regression tests covered interruption both before and after publication. The capture protocol and historical splits are unchanged.
- The effective [PR #3](https://github.com/echonnet/tsQQQ/pull/3) diff on main matched the original seven-file stack before this handoff update. The reviewed Train/Validation evidence retains the provenance limits above.
- Parquet footer timestamps place the current raw archive between 2018-11-27 and the partial session on 2026-12-02 for all three instruments. The separate prospective manifest showed 2026-12-03 as the sole complete session at the check. No additional independent historical interval has been established. The current evidence qualifies no strategy for paper trading.

## Next action

Inventory available historical one-minute archives for QQQ, TQQQ and SQQQ using date and provenance metadata. If an eligible unexposed interval exists, record the frozen strategy, costs, sample and decision rules before examining results. Continue protecting the prospective holdout and preserve the existing research and risk gates.
