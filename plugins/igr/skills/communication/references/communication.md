# Communication channel

One contract for the ticket flow. Ticket policy owns content, checkpoints,
phase order, approvals and worker ownership. An hc caller uses hc; otherwise
Herdr is used. Saved addresses select their own backend. [Conformance cases and optional live command](conformance.md).

## Entry and identifiers

`python3 /absolute/plugin/skills/communication/scripts/comm.py ACTION ...`
uses the installed canonical checkout; `tk-comm` exposes the same CLI. Python
returns values; CLI prints JSON to stdout and errors/native details to stderr.
Exits: **0** success/observation, **1** stopped/refused, **2** usage, **3**
setup/backend, **124** timeout. STOPPED and TIMEOUT never mean completion.

| Identifier | Source and lifetime | Meaning |
|---|---|---|
| terminal address (`address`) | self/spawn/list; terminal lifetime | Opaque routing target, quoted unchanged as `--to`; survives clear/resume/moves; replacement gets a new address |
| display name (`name`) | label/spawn; may clear on restart | Human recognition only, never routes |
| ticket label | label; until relabelled | Tab number; replaces only empty/numeric labels, preserves human labels |
| conversation ID (`session`) | Native agent; changes on clear | Explicit resume identity, nullable; Herdr Codex reports CODEX_THREAD_ID; hc has no conversation ID |
| view | Visible pane/tab; terminal lifetime | Spawn places it beside caller; Herdr keeps focus, hc restores the previous pane |

Addresses include backend, connection and stable terminal identity internally.
Never construct/parse them, repair a name or guess a replacement. No bind file,
backend override, fallback or automatic respawn. Caller handles a lost worker.
Discard saved hc addresses after a known core state wipe.

| Action | Arguments | Result / guarantee |
|---|---|---|
| self | none | Read-only caller address, even before an agent starts; independent of focus |
| label | VALUE [--name NAME] [--to ADDRESS] | LABELED; defaults to caller; refused rename is an error after tab labelling |
| spawn | --cwd WORKTREE --name codex-N [--placement right\|down] | SPAWNED/address; visible worker beside verified caller, right by default; Herdr keeps focus, hc restores previous pane |
| list | none | peers: address/name/kind/status/cwd/session/current; includes shells |
| close | --to ADDRESS | CLOSED; ticket caller must first prove ownership and merged-head safety |
| inspect | --to ADDRESS [--lines N] | Fresh name/kind/status/cwd/session, screen/context; name source agrees with list |
| send | --to ADDRESS BRIEF ANSWER [--timeout S] [--interval S] | READY / STOPPED / TIMEOUT file round |
| signal | --to ADDRESS TEXT | SUBMITTED only; Herdr shell uses pane-run, agent uses prompt; hc uses send |
| wait | --to ADDRESS [--timeout S] | OBSERVED / STOPPED / TIMEOUT; no input, never file-round READY |
| answer | --to ADDRESS TEXT | Deliberate text + Enter only when blocked or idle (trust dialog may appear idle) |
| notify | --to ADDRESS ready FILE / evidence CLAIM FILE | SENT / ALREADY_SENT / STOPPED; explicit resolved Claude recipient |

Outside both backends, list is empty for optional tk checks. Inside either, failed
identity/inventory is an error. Shell kind/session may be null; unknown activity
stays unknown. Inspect prefers visible text when blocked, otherwise recent
unwrapped history with visible fallback. A screen-only failure keeps the fresh
record with null screen/context and screen_error; resolution failures stay hard.
Screens are observations; long answers belong in files.

## Spawn, startup and dialogs

On Herdr, public spawn and Python reserve/start retry only its structured
`agent_pane_busy` pre-launch refusal, waiting 0.2 seconds between attempts in
the same pane for up to 10 seconds. Expiry raises the last native error; no
second pane or fallback. Accepted agent startup keeps its existing timeout;
startup blockage and other errors are never retried. Conformance item 36 covers
the Herdr readiness retry in unit tests. hc reserves a plain sh via one app split,
starts Codex with --no-daemon and disables automatic restart. hc spawn/tab
labelling require an open Herdr app window; otherwise fail before starting anything.

Create the selected worktree before spawn. Keep the existing owned worker;
changing workers needs owner approval. Names must be codex-N. Startup blockage
returns STOPPED/address/native reason: inspect that same worker, answer only an
authorized dialog, wait in the background and inspect again. Inspect before
first dispatch: idle can hide a trust dialog. No blocked result authorizes an
approval or raw-key fallback. Chat questions require a new file round on the
same answer path. Wait sends no keys; Escape can interrupt an answer.

Python-only reserve/start supports kind, model, effort and native launch args
for the optional live conformance run; the public worker CLI stays unchanged.

## File rounds and caller harness

Use durable absolute brief/answer paths. Send constructs one literal pointer
message with argv, never shell expansion. Run send through the caller harness's
background facility, retain its task identity and end the turn. Collect its
result only after the matching harness completion event, using that harness's
result reader; then inspect and read the answer. Do not poll or sleep while
waiting. Cancel only owned tasks. Python supplies no substitute.

Claude Code recipe: Bash `run_in_background`, retain the task ID and end the
turn; wait for the matching task-notification, then use Read once on its
output-file. Cancel owned tasks with TaskStop.

The five delivery rules:

1. Capture pre-send mtime/size/hash. READY requires a changed nonempty answer and two consecutive idle/done observations; stale/missing/unknown cannot prove it.
2. Without a fresh answer, STOPPED requires 30 continuous idle/done seconds and two observations. Working/unknown resets grace; blocked stops immediately without input. Default interval: 2 seconds.
3. Initial post-delivery wait is capped at 10 seconds; hc first waits for the person's draft without a local subprocess deadline. Structured native timeout continues observation, never a second prompt. Local subprocess timeout/other errors fail. Overall default: 1800 seconds.
4. Send/notify submit one native message argument using fixed argv. Spaces, dollars and backticks in paths stay literal data.
5. Notify resolves a live Claude recipient, refuses blocked input and records only successful submissions. Dedupe covers file/content, actual connection/pane/session and ready/evidence message; distinct claims remain distinct. hc exception: without a conversation ID, dedupe is terminal-scoped; the same file/content/message to the same hc terminal stays ALREADY_SENT across /clear. Locked atomic receipts: $TMPDIR/igr-ticket/ping-receipts.json (fallback /tmp).

ALREADY_SENT may reflect an old successful receipt even if currently blocked;
it proves neither current delivery nor reading. Submission alone proves neither
turn start nor message reading. Inspect structured failures before more input:
agent_prompt_stalled/timeout/interruption do not prove non-delivery. Never blindly
resend. Wait cannot recover lost freshness proof; initial standalone wait can
false-fire on idle; answer-file-only polling misses blockage.

## Callbacks and recovery

Lead gets self and embeds its full canonical command/address in the brief:
`python3 /Users/igorr/my/dev-tools/jigs/plugins/igr/skills/communication/scripts/comm.py notify --to ADDRESS ready /absolute/answer.md` or
`python3 /Users/igorr/my/dev-tools/jigs/plugins/igr/skills/communication/scripts/comm.py notify --to ADDRESS evidence CLAIM /absolute/evidence.md`.
The command path must be the canonical checkout's, spelled exactly as in the
authorization gate below, never the skill base directory or a worktree copy:
the Codex allow rule matches only that spelling. The worker needs
no self call. Notices are file hints, never task/approval authority. Failed
callbacks leave files intact. Saved ticket files own address/assignment/paths;
comm does not parse checkpoints. On lead replacement, inspect the saved worker
and completed answer, update the active brief's callback, then signal the new
lead address to the same active assignment. Old addresses never forward.

## Runtime recipes

- Worker reset: signal `/clear`, verify reset, then send continuation; arm watcher afterwards. Codex owns compaction; no interrupt/swap operation.
- Effort: signal `/model`, inspect selector and use authorized answer; preserve existing inputs, verify actual result.
- Conversation resume: inspect saved session and verified shell, then signal `codex resume ID`; never `--last`. Inspect startup; record a replacement explicitly.
- Self-handoff: save checkpoint, stop only owned watchers; separately signal self `/clear`, then `/igr:ticket resume KEY /absolute/worktree`; end turn, no sleep/self-wait. Fresh conversation must receive the slash resume in order, reconcile real approval/checkpoint and continue without repeating handoff. Worker assignment continues; resumed lead rearms once. Plain-text resume ordering is unproven/known broken; human type-clear-and-resume fallback remains. IGR-45 must prove hc's recipe independently.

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
