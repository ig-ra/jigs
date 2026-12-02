# TODO

## Open items

- Integrate the parked file-based send/ping commands into the Herdr layer, settle the Codex allow rule and reference location, and update brief/reply instructions; see [communication](plugins/igr/skills/communication/references/communication.md).
- Remove the band hook's old `<TMP>/igr-ticket/<key>/state.json` fallback (`hooks/ticket-band.tsx`) once the ticket sessions started before the switch to `<worktree>/igr/` have finished.
- **TS `verify-plan` sig-diff** — unsupported (`SIG_CFG` = rust+go); on TS plans P3a checks
  citations only and prints a loud UNSUPPORTED notice. Worth building now that curator (TS) is a
  production target: return-type + arg-count diff are achievable from plan code fences
  (`Promise<T>` vs `T`, `| null` unions map to the fallibility class); thrown-exception
  fallibility stays with the codex angles.
- **Dev-SKILL preflight: codex-session detect** (skipped low #5) — the impl row requires a codex
  session but the detect paragraph has no check for it.
- **Stall-based per-angle cap** (parked in `plan.md` §P3b "Pending refinement") — replace flat
  cap-3 with "loop while each round finds a NEW defect class"; adopt only with the
  class-generalization discipline, after data from real runs. **Both preconditions now exist:**
  the `CLASS:` line on every FOLD (SKILL.md invariant 6) makes "a NEW class this round" a recorded
  fact rather than a recollection, and the per-round FOLD/DISCUSS/DROP mix gives the stall signal.
  Needs data from 2–3 real runs before flipping the rule.

## Tools to evaluate

Candidates that overlap with parts of this plugin — check whether they replace or improve a layer:

- **[claude-octopus](https://github.com/nyldn/claude-octopus)** — orchestrates up to 10 models
  (Claude, Codex, Gemini, Ollama…) with consensus gates (75% agreement) and adversarial-review
  patterns over a Discover→Define→Develop→Deliver workflow. Overlap: multi-model adversarial
  review — compare against the single-reviewer codex loop (L1) and the workflow pipeline (L3).
- **[codemoot](https://github.com/katarmal-ram/codemoot)** — Claude + GPT as complementary
  reviewers: one plans/writes, the other critiques, iterate to consensus with automated fixing
  loops. Overlap: the produce-then-adversarially-review core of igr-dev — compare its debate loop
  against the fold/park triage discipline.
- **codex MCP** (`codex mcp-server` in the Codex CLI) — exposes Codex as an MCP server so Claude
  calls it as a tool instead of shelling out. Could replace the companion mechanics in
  `/igr:codex-adversarial-loop` (outfile polling, zsh eval gotchas, backtick/`$` stripping) with
  structured tool calls. Check: review-model/effort control, long-run streaming, and whether the
  no-codegraph constraint still holds.
