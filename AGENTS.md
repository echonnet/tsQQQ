# Working on tsQQQ

Start with the [handoff](research/fvg-study/PROJECT_HANDOFF.md), [protocol](research/fvg-study/RESEARCH_PROTOCOL.md), [decisions](research/fvg-study/RESEARCH_DECISIONS.md) and [study index](research/fvg-study/README.md). Read the applicable issue and PR. Treat snapshots as dated evidence. Verify live state before acting.

ChatGPT alone performs development. Route every Bash invocation through HC, including via RDC → Ubuntu → HC. Keep work visible in Herdr through the existing tsQQQ coordinator. Verify its identity, foreground activity and intended checkout each time. Its shell may point at a different worktree. Use an explicit path in a subshell. Never create a competing Owner, terminal writer or worktree.

## Admission and delivery

1. Start read-only. Check worktrees, branch, HEAD, tracked and untracked changes, operations in progress, PR base/head, reviews, checks and evidence. Stop on conflicting ownership, active work, dirt, drift or ambiguity. Leave other worktrees alone. Never stash, reset, clean, overwrite or interrupt to gain access.
2. Only the current Owner may write. All writers must cooperate on one nonblocking exclusive flock on tsqqq-owner.lock in the absolute Git common directory. Hold it across recheck, edits, validation and delivery. A free advisory lock alone cannot establish ownership. Skip if busy. Recheck state under lock and before staging explicit paths.
3. Take one approved item. For hourly work cap the whole turn at 40 minutes, reserving time to validate and hand off. Stop safely on timeout or failure. Report unfinished paths to the Owner. Leave dirty work for manual reconciliation.
4. Run relevant offline tests and git diff --check. Update the handoff with evidence, tested revision, limitations, blocker and one next action. Record the final delivered SHA and review in the PR. Revalidate changed revisions. Merge needs explicit human approval.
5. Preserve frozen research, keep raw data local and exclude protected outcomes. Research only. No live trading, orders, other LLMs or scope expansion. A new chat starts read-only and inherits no ownership by reading these files.
