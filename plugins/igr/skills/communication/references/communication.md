# Communication channel

Communication mechanics live here; ticket policy owns task content, checkpoints,
phase order and approvals. Use the existing visible worker on its selected
worktree. Changing workers requires owner approval. Herdr is the only backend;
hc belongs to IGR-45. There is no plain-terminal backend.

PR 1 supplies this channel and moves tk onto it. The ticket's existing briefs,
watcher and mechanics reference remain active until PR 2. The post-merge notify
rule proof below must pass before PR 2 activates the new callback instructions.

## Entry and addresses

Invoke `python3 /absolute/plugin/skills/communication/scripts/comm.py ACTION ...`.
Use the installed canonical checkout; the authorization gate below pins its exact path.
The Python module returns values without printing; the CLI emits JSON on stdout,
errors/native failure details on stderr. Exits: 0 success/observation, 1
stopped/refused, 2 usage, 3 setup/backend, 124 timeout.

`self` reads the caller's opaque address. `spawn` and `list` return worker
addresses. Pass them unchanged as `--to ADDRESS`; quote each address as one shell
argument. Never construct or parse an address. It contains the backend,
connection scope and stable terminal identity. The channel resolves the current
pane on each call; agent display names and UI focus do not route messages.
There is no bind file, name-repair step, backend override or silent fallback.
A missing terminal is an error requiring session reconciliation, not a respawn.

| Action | CLI arguments | Result |
|---|---|---|
| self | none | Read-only caller address; works before an agent starts |
| label | VALUE [--to ADDRESS] | Presentation tab label; defaults to caller |
| spawn | --cwd WORKTREE --name codex-N | Visible named Codex worker beside caller; returns address |
| list | none | Peers including shells, cwd, kind, status, session and addresses |
| close | --to ADDRESS | Close that terminal; ticket caller first proves ownership/merged-head safety |
| inspect | --to ADDRESS [--lines N] | Kind/session/cwd/status, screen and last context percentage, if present |
| send | --to ADDRESS BRIEF ANSWER [--timeout S] [--interval S] | File-round READY, STOPPED or TIMEOUT |
| signal | --to ADDRESS TEXT | Submission only, without waiting |
| wait | --to ADDRESS [--timeout S] | Observation only; never file-round READY |
| answer | --to ADDRESS TEXT | Deliberate blocked-dialog text followed by Enter |
| notify | --to ADDRESS ready FILE | Resolved-lead notification; SENT/ALREADY_SENT/STOPPED |
| notify | --to ADDRESS evidence CLAIM FILE | Interim evidence notice, independently deduplicated |

`list` returns no peers outside Herdr, preserving optional tk pane checks; that
is capability absence, not another backend. Inside Herdr, unreadable caller
identity or inventory is an error; reconcile the saved session. Shell peers have no
agent kind; session is the explicit agent-session ID or null when unavailable.
Unknown activity remains unknown. `inspect` reads visible text when blocked or
when recent unwrapped history is empty; normal footer/context reads are retained.
Short UI snapshots do not replace long answers in files.

## Spawn, startup and dialogs

Worktree creation belongs to ticket start, before spawn. Spawn uses the verified
caller pane, the selected cwd and no-focus. Wide panes split right; narrow/tall
panes split down. Returned native IDs are read from JSON internally. The worker
presentation name is `codex-<N>`, beginning with a lowercase letter; the returned
address, not that name, routes later calls. `label` does not establish identity.

A blocked startup returns STOPPED (exit 1), its worker address and the native
reason. Continue with that same worker: inspect, answer an authorized dialog,
then wait and inspect again; do not spawn another worker. Inspect before the
first dispatch: a fresh-worktree trust modal can report idle.
A stopped/blocked result grants no trust or approval. For an authorized dialog,
use `answer`, then observation-only `wait` in the background and inspect again.
It sends text and Enter deliberately through the pane. Ordinary prompts refused
while blocked never fall back to raw keys. Waiting sends no keys; Escape can
interrupt an answer. Chat questions also require inspection and an answer, not a
claim that the assignment finished.

## File rounds and caller harness

The caller supplies durable absolute brief/answer paths; the channel builds one
literal pointer message using list argv, never shell evaluation. Do not inline a
brief with shell `cat` expansion. Put the callback below in the brief as needed.

Run `send` with the caller harness's background facility (for example Claude
Bash's `run_in_background`), retain that task's ID, then end the caller turn.
Read its completion through that same harness (for example TaskOutput); inspect
the worker and read the answer on wake. Cancel only owned watcher/wait tasks
through the actual harness (for example TaskStop). Python supplies no substitute
for those facilities. Submission alone does not prove the recipient started or
read the message.

All five file-round/delivery properties are retained:

1. Capture the answer's pre-send mtime, size and hash. READY needs a changed,
   nonempty answer plus two consecutive idle/done observations. Missing, stale
   or unknown cannot establish READY.
2. Without a fresh answer, STOPPED needs 30 continuous seconds idle/done plus two
   observations. Working/unknown resets grace; blocked returns immediately with
   no input. Default observation interval is 2 seconds.
3. Initial native prompt-with-wait is capped at 10 seconds. Only the structured
   server timeout continues answer observation, without a second prompt. Local
   subprocess timeout and other structured errors remain failures. The overall
   send deadline defaults to 1800 seconds; timeout is not success.
4. Send and notify construct one native message argument with fixed argv. Literal
   spaces, backticks and dollar signs in paths remain data, not shell syntax.
5. Notify verifies the resolved live recipient is Claude, refuses blocked input,
   and records only successful submissions. Dedup includes file/content, actual
   connection/pane/session and emitted ready/evidence message. Receipt locking
   and atomic writes stay under `$TMPDIR/igr-ticket/ping-receipts.json` (fallback
   `/tmp/igr-ticket`). Distinct evidence claims cannot suppress each other.

A prior receipt may return ALREADY_SENT without sending again, even if the lead
is now blocked. It proves neither current delivery nor recipient reading.

Handle structured delivery failures by inspecting before sending anything else.
`agent_prompt_stalled` means no activity was observed, not proof no bytes arrived.
Do not blindly resend after a timeout, interruption or refusal. Continue the
existing assignment: inspect, answer an authorized question/dialog, observe with
`wait`, and read/verify the saved answer. Bare wait reports lifecycle settling
(idle, done or blocked); it cannot reconstruct a lost send's freshness proof.
Do not replace initial send-with-wait with immediate standalone wait: initial
idle can false-fire. Do not wait on the answer file alone: it misses blockage.

## Callbacks and recovery

The lead obtains its own address with `self` and supplies it in the active brief:

```text
python3 /absolute/plugin/skills/communication/scripts/comm.py notify --to <opaque-lead-address> ready /absolute/worktree/igr/answer.md
python3 /absolute/plugin/skills/communication/scripts/comm.py notify --to <opaque-lead-address> evidence C44-NEW /absolute/worktree/igr/design-check.md
```

The worker does not need self to notify. Notifications are file-read hints, not
approval or task authority. A failed callback leaves the answer intact. Inspect
an unavailable recipient's connection/terminal and saved session; do not diagnose
it solely as a missing name, repair names or guess another recipient.

The existing checkpoint records worker address, explicit agent-session ID,
assignment/active brief and answer paths. The caller owns that checkpoint; comm
neither writes nor parses it. Clear/fork in the same terminal keeps its address.
If the lead terminal was replaced, inspect the recorded worker and read any
completed answer first. For active work, update the active brief's callback to
current self and `signal --to <worker-address> "Reply to <new-lead-address>; continue the same assignment"`.
Do not resend the assignment. An old in-flight address does not auto-forward.
If the worker is unreachable, report the reconciliation failure.

## Runtime recipes

- Reset the same worker at the ticket's reset checkpoint with
  `signal --to <worker-address> /clear`; inspect, then send the next file brief.
  Codex owns its own compaction; there is no compact/interrupt/swap operation.
- Effort: `signal --to <worker-address> /model`, inspect the runtime selector and
  use the authorized `answer` path for its model/effort choice when blocked.
  Retain existing model/effort inputs; no new settings. Inspect the result rather
  than assuming a submitted slash command changed the runtime.
- Resume: inspect the saved terminal/session. Only at a verified shell use
  `signal --to <worker-address> "codex resume <explicit-session-id>"`; signal uses
  the pane-run path for a shell. Never resume with `--last`. Inspect startup and
  reuse the existing checkpoint; record a replacement terminal explicitly.
- Handoff: save the checkpoint and dispose only owned watchers under the existing
  resume policy. Read `self`, then separately submit
  `signal --to <self-address> /clear` and
  `signal --to <self-address> "/igr:ticket resume <KEY> <absolute-worktree>"`.
  End the turn. Both submit without waiting; no sleep or self-wait. The existing
  human type-clear-and-resume fallback in the visible Herdr pane remains.
  IGR-45 must verify its own hc recipe; these two submissions do not prove hc
  ordering and require no ticket-policy change when that backend arrives.

Native independent review stays the existing companion job, not the worker's
session. From the clean worktree, use the caller harness's background facility:
`node ~/.claude/plugins/marketplaces/openai-codex/plugins/codex/scripts/codex-companion.mjs review --wait --base <base>`
with stdout to the saved review file. Always supply the comparison base;
`adversarial-review` uses the same script/base plus its focus text. Review policy
and independent findings remain with the ticket flow.

## Post-merge notify authorization gate

After PR 1 merges, install exactly one entry in `~/.codex/rules/default.rules`,
preserving all existing content, and load it in a fresh Codex session:

```text
prefix_rule(pattern=["python3", "/Users/igorr/my/dev-tools/jigs/plugins/igr/skills/communication/scripts/comm.py", "notify"], decision="allow")
```

At the canonical path above, execute one harmless fresh ready callback to the
real explicit lead. Capture effective-rule and executor evidence proving this
exact prefix permits outside-sandbox execution without new human/auto-review
approval or unrelated network/permission changes. Require SENT, socket access
and observed intended-lead delivery; matcher success, ALREADY_SENT or no visible
dialog alone do not pass. Reuse that receipt for the final smoke. If the rule
only skips review and leaves socket access restricted, STOP and report it. No
broader grant, worktree-specific rule, escape/retry wrapper or callback cutover.
