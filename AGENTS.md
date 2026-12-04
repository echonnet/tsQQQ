# Working on tsQQQ

Start with the [handoff](research/fvg-study/PROJECT_HANDOFF.md), [protocol](research/fvg-study/RESEARCH_PROTOCOL.md), [decisions](research/fvg-study/RESEARCH_DECISIONS.md) and [study index](research/fvg-study/README.md). Read the applicable issue and PR. Treat snapshots as dated evidence. Verify live state before acting.

ChatGPT alone performs development. Route every Bash invocation through HC, including via RDC → Ubuntu → HC. Keep work visible in Herdr through the existing tsQQQ coordinator. Verify its identity, foreground activity and intended checkout each time. Its shell may point at a different worktree. Use an explicit path in a subshell. Never create a competing Owner, terminal writer or worktree.

## Admission and delivery

1. Start read-only. Check worktrees, branch, HEAD, tracked and untracked changes, operations in progress, PR base/head, reviews, checks and evidence. Stop on conflicting ownership, active work, dirt, drift or ambiguity. Leave other worktrees alone. Never stash, reset, clean, overwrite or interrupt to gain access.
2. Only the current Owner may write. All writers must cooperate on one nonblocking exclusive flock on tsqqq-owner.lock in the absolute Git common directory. Hold it across recheck, edits, validation and delivery. A free advisory lock alone cannot establish ownership. Skip if busy. Recheck state under lock and before staging explicit paths.
3. Take one approved item. For hourly work cap the whole turn at 40 minutes, reserving time to validate and hand off. Stop safely on timeout or failure. Report unfinished paths to the Owner. Leave dirty work for manual reconciliation.
4. Run relevant offline tests and git diff --check. Update the handoff with evidence, tested revision, limitations, blocker and one next action. Record the final delivered SHA and review in the PR. Revalidate changed revisions. Merge needs explicit human approval.
5. Preserve frozen research, keep raw data local and exclude protected outcomes. Research only. No live trading, orders, other LLMs or scope expansion. A new chat starts read-only and inherits no ownership by reading these files.

## Cold-start runtime admission

- RDC-launched Ubuntu may be non-login. /home/user/.local/bin may therefore be absent from PATH; invoke HC by its absolute path, /home/user/.local/bin/hc, and verify it with --version. Do not change shell profiles or global PATH to solve a one-off cold-start lookup.
- hc exec runs the supplied argv directly; it does not create a shell. Route every Bash command through HC and invoke Bash explicitly, for example: /home/user/.local/bin/hc exec --cwd /home/user/tradebot/tsQQQ --timeout 60 /bin/bash -lc '...'. Always set the exact checkout with --cwd and use absolute paths inside the command.
- Before work, refresh hc ls --all --json and inspect the selected terminal with hc get <terminal> --json. Verify labels.repo, labels.role, PID, argv, terminal cwd, foreground argv/cwd, and Herdr Space/Tab. Cross-check the live PID's actual cwd (for example /proc/<pid>/cwd) and process tree; HC terminal metadata can be stale.
- A coordinator is quiescent only when its foreground is the expected interactive shell, the PID is live, it has no child process, it has no open target-repository files other than its cwd, its actual cwd agrees with the verified binding, and its ownership is unambiguous. Keep the coordinator alive. state=live, status=idle, or status=error alone never proves that work is idle or finished.
- A foreground command waiting for stdin is a blocked command, not an idle shell. Do not send input to it. If hc get returns not_found, refresh hc ls --all --json; discard the stale terminal ID rather than reusing it. An error status does not prove the underlying PID has exited.
- Use the existing coordinator only to submit an hc exec invocation; do not run Bash directly in its shell or rely on its current cwd. Acquire a nonblocking exclusive flock on tsqqq-owner.lock under the absolute path returned by git rev-parse --path-format=absolute --git-common-dir. Hold it across the final recheck, edits, validation, commit, and normal push. A free advisory lock alone does not establish ownership. Stage only explicit intended paths.

## Mandatory stop conditions

Stop before editing if the target checkout or coordinator worktree is dirty (including untracked files), a Git index lock or merge/rebase/cherry-pick/revert is present, the shared lock is busy, or the branch/HEAD/upstream/PR head/base differs from the verified snapshot. Also stop if ownership or Herdr binding is ambiguous, the foreground command or actual cwd cannot be reconciled with HC metadata, a child or unrelated writer is active in the target checkout, or a process has target-repository files open.

Stop on HC/WSL failure, validation or link-check failure, timeout, authentication failure, or rejected push. Leave all state untouched and report the terminal, PID, path, command, and evidence. Never recover access by attaching to another terminal, sending input to a blocked process, interrupting or killing a process, stashing, resetting, cleaning, checking out over changes, rebasing, force-pushing, or creating a competing Owner or worktree.
