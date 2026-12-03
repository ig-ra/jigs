# Resume ticket work

`/igr:ticket resume [key]` continues an existing ticket from its worktree's `igr/resume.md`. The checkpoint is an index into durable artifacts, not a second contract or a transcript. Start and finish remain in `../SKILL.md`; the working rules remain in `loop.md`.

## Save the checkpoint

Write `LOCAL/resume.md` at the events listed in `loop.md` ("Continuation checkpoint"), and before a handoff or intentional stop. Keep it at 60 lines or fewer, replacing obsolete state rather than appending a history. The start procedure's root-only `/igr/` ignore must already cover this file.

Use this shape; write `none`, `pending` or `unknown` explicitly where appropriate. Paths to ticket artifacts are relative to the recorded worktree; repository and worktree paths are absolute. Use full observed SHAs, and evidence paths or URLs instead of copied output.

```markdown
# Resume TEAM-123
Updated: <UTC timestamp>
Ticket: <key and Linear URL>
Repository: <canonical checkout>
Worktree: <existing ticket worktree>
Branch: <branch>
Phase: <design | develop | review | finish>
Loop position: <section, step and current round/plan step>
Contract: <igr/final-plan.md with its "go" time(s) and "Final plan" comment URL, plus igr/model-B.md; or pending>
Plan: <plan file and first unchecked step, or none>
Scope exclusions: <short scope fence or its artifact path>
PR: <number and URL, or none>
Head: <local HEAD SHA>
Base: <review/base ref and its observed SHA, or unknown>
Codex: <worker terminal address; conversation ID in igr/codex-id; current assignment/active brief and reply file, or none>
Watcher: <purpose, task/process id, status and parameters needed to rearm, or none>
State: igr/state.json
Evidence: <review/check artifact, result and exact head/base or inputs it covers>
Deviations: <implementation deviations from the contract, with their source, or none>
Unresolved: <findings/decision file and remaining items, or none>
Follow-ups: <file or list of deferred items, or none>
Corrections: <igr/corrections.md, or none>
Design numbers: <igr/state.json → design (route, R, intake and approval times, C/X/D events via tk design), or pending>
Next action: <the loop step by its heading, plus this ticket's data (PR, head, pending pass); identify any human decision it awaits>
```

`Next action` says where and with what data, never how: do not restate a loop step's method or name a tool, skill or workflow for it. `loop.md` defines how each step runs.

Phase records the actual position: `design` through approval, `develop` for implementation, `review` for PR review/fixes/checks/merge waits, `finish` when the ticket's deliverables are ready for the finish procedure. Record `develop` once the plan is approved, even if dispatch has not happened yet. A pending approval stays `design`. A multi-PR ticket records the current PR and its own next action.

Keep detailed evidence in the existing model, plan, findings and review files. `igr/state.json` remains authoritative for band state and open timer ids: point to it instead of copying or resetting those ids. An interrupted pass is incomplete unless its artifact proves completion. Preserve outstanding human decisions as outstanding.

`igr/codex-id` holds codex's conversation ID; codex overwrites it after every spawn and `/clear`. Until it does, the file holds the previous conversation, which a resume would restore; either way the resumed codex rereads the plan files. Never guess an ID. With no file, a new codex starts from the plan files. [loop.md](loop.md) says when codex writes it; the [communication reference's resume recipe](../../communication/references/communication.md#runtime-recipes) says how to resume.

## Hand off to a fresh session

The loop hands off at fixed points only (`loop.md`): after approval, before the implement dispatch (phase `develop`); when codex reports a PR ready, before its reviews (phase `review`); and when the next PR of a multi-PR ticket starts after the previous one merged (phase `develop`). The PR-ready handoff happens only when the checkpoint's phase moves from `develop` to `review`; a fix report while already in `review` keeps the session, as do all ordinary review/fix rounds. Trivial changes do not hand off.

1. Stop this session's own background watchers (TaskStop) and record in `Watcher:` what the next session must rearm. Codex keeps running in its own pane; never stop it for a handoff.
2. Save the checkpoint with the new phase, and with `Loop position` and `Next action` set to the action after the handoff: the codex dispatch for `develop`, After code step 1 for `review`. A resumed session never repeats the handoff that created it. Before `/clear`, record every pending design fact and C, X or D event with `tk design`: `/clear` drops whatever exists only in the conversation. Token counts need nothing here; finish reads them from the usage logs.
3. Follow the [communication reference's handoff recipe](../../communication/references/communication.md#runtime-recipes), using my terminal address from comm `self` and the worktree's absolute path. After `/clear` the session returns to the directory Claude was launched from, which may not be the worktree or even a Git repository. End the turn with one short line naming the handoff.
4. If the channel is unavailable or my terminal address cannot be verified, report the handoff and ask the human to type `/clear`, then `/igr:ticket resume <KEY> <worktree>`.

A failed or interrupted handoff leaves the saved checkpoint; `/igr:ticket resume` in any session continues from it.

## Resume procedure

### 1. Locate the existing worktree

When a worktree path was supplied (a handoff always passes one), use that path's `igr/resume.md`; otherwise use the current Git worktree's `igr/resume.md` when present. If a key was supplied, normalize it using `../SKILL.md`'s input rules and require it to match the checkpoint.

Otherwise, use the supplied key or the ticket identified by the current branch/session. Run `tk prep <KEY>` as described in `../SKILL.md`; inspect the returned existing same-ticket worktrees for their checkpoint. Use the checkpoint's actual registered worktree, not a newly derived path. If no key is known, inspect `git worktree list --porcelain` for existing checkpoints; use one only when it identifies a single ticket and worktree. Ambiguity needs the key or worktree from the user.

A missing, unreadable or incomplete checkpoint, a missing worktree or a conflicting ticket identity is a stop with the exact missing/conflicting item. Leave existing work intact. Resume does not fall back to start, create a worktree, fetch/merge/rebase a branch, rename panes, or change ticket status during validation.

### 2. Verify the checkpoint against current evidence

Before changing anything:

- Verify the recorded repository/worktree against Git's registered worktrees and common Git directory. Verify the actual branch and ticket identity. A different branch or worktree is a conflict, not a reason to rewrite the checkpoint to match it.
- Read `git status --short`, actual HEAD, and the recorded base ref's current SHA. Preserve uncommitted work; it may belong to an active Codex run.
- Read the ticket, its "Final plan" comment, `igr/final-plan.md` and the comments created or edited after the checkpoint's `Updated:` time (`list_comments` ordered by update time). Read the referenced contract/plan, unresolved findings and `igr/state.json`. A `develop` or `review` checkpoint needs recorded approval, not merely a Model B file. A missing approval or a conflicting contract needs reconciliation before implementation continues; a pending decision remains pending.
- If there is a PR, use `tk pr state <PR>` and read the PR's head/base refs to confirm it belongs to the recorded branch. Follow the session's GitHub auth/sandbox rules. Compare its current head and base with the checkpoint and local Git evidence; local and remote heads may legitimately differ while Codex is working.
- Treat recorded review/check passes as evidence for their recorded inputs only. When HEAD, base, dependencies or relevant configuration changed, inspect those changes before deciding which evidence still applies. Follow the loop/repo's reuse rules; a checkpoint is not permission to skip a required check or repeat an unchanged gate.
- When a worker or watcher is recorded, read the [communication reference](../../communication/references/communication.md). Verify the saved worker terminal address against the live inventory, worktree, current activity, assignment and completed reply. Resume a lost conversation through comm only with the ID in `igr/codex-id`. A saved task id does not prove a watcher is still running.

Changed HEAD/base, a finished agent or a missing watcher can be normal progress. Read the new diff/report/results, reconcile the checkpoint and invalidate only evidence whose inputs changed. A wrong ticket/branch, unresolved contract change or unavailable required evidence stops dependent work. Keep the approved contract intact while reconciling.

### 3. Continue the recorded next action

When the session's current directory is already the verified worktree (the usual case after a handoff), skip `EnterWorktree`: it would only prompt again. Otherwise enter the worktree with `EnterWorktree`; if it refuses (for example from a non-Git directory), run a Bash `cd <worktree>` and retry; if it still refuses, use literal absolute paths and `git -C <worktree>`.

When the channel is available, obtain my terminal address with comm `self` and re-run `label <N> --name <key>` to restore the lead pane name after `/clear` or restart; a tab label you typed yourself is kept. If the agent rename is refused, report it and continue; names never route. If the lead terminal changed, inspect the recorded worker and read completed output first; for active work, refresh the active brief's callback to that address and steer the existing worker as described in the communication reference. Continue the same assignment without resending it; old callbacks do not forward automatically. An unreachable worker needs reconciliation before dispatch.

Read `loop.md` and the repo instructions/working memories needed for this phase, then continue from the checkpoint's exact loop position. `loop.md` decides how a step runs; the checkpoint only says where and with what data. If the checkpoint names a method, tool, skill or workflow that the loop step does not, follow `loop.md`, correct the checkpoint and add a line to `corrections.md`:

- `design`: continue the pending investigation, codex design turn, contract read, batched round or approval from the existing artifacts. Preserve the recorded route, completed independent work, `design-check.md` and, on the design-choice route, the immutable Model A.
- `develop`: continue the plan's first unchecked step or the recorded active dispatch. Reuse the existing Codex pane; read a completed reply before sending anything. Dispatch only when no run is already doing that work and the contract authorizes it.
- `review`: continue the recorded review/fix/check/merge-wait action. Keep ordinary fix rounds in the existing review context and preserve the loop's review/rerun rules.
- `finish`: run the existing finish procedure, including its delivery and cleanup proofs.

Rearm a missing owned watcher for an active run only after confirming an equivalent watcher is not already alive. Retain open timers from `state.json`; close/report them through `tk step` when their run actually reports. A resume is neither a new dispatch nor a completed review.

Refresh `resume.md` from the verified state, report the phase and immediate next action in one short line, and continue unless that action awaits a human or is blocked. A resumed conversation does not repeat ticket intake, restart the design or re-ask an already recorded approval. New evidence of a contract gap follows the existing decision process.
