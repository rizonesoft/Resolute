---
name: independent-review
description: Get an independent review of your own work from the reviewer pinned in .conclave/reviewers.toml (a different model family from yours, with explicit effort capped at medium), through scripts/review-dispatch.py, then verify and act on every finding. Use before calling a nontrivial change done, before a commit that ships, or when a TODO section needs its review round.
---

# Independent review

Your own review is not enough for a nontrivial change: a different model reviews it. The supported writers are Claude Code (`claude`) and Antigravity (`gemini`, through `agy`). Codex is reviewer only: both routes use Astra (`gpt-6.2-astra` through `codex`), under `.conclave/reviewers.toml`'s three-pass schedule (`policy = "three-pass"`): `medium` effort for plan and the single defect round, `low` effort for completion and reconciliations, `pass_cap = 33` returned passes total, `blocking = ["P1", "P2"]`, and conditional `design-plan` / `design` by path for `src/` and `DESIGN.md` (the open legacy chain `D00 T05 §4` finishes under its initiating rotation pin). A timeout, empty response or malformed verdict is not approval. Historical receipts remain readable; removed writer routes cannot start or resume reviews. Pass `--writer <claude|gemini> --writer-model <exact-model-version>` and keep one findings file. `scripts/review-dispatch.py` writes the review to the `--record` findings file and appends the writer's settled items (`- Filed:`, `- Not taken:`, `- Settled:` lines in that file) to every prompt.

| Work written by | `--writer` flag | Reviewer (explicit effort capped at `medium`) | Fallback |
| --- | --- | --- | --- |
| Claude (`claude`) | `--writer claude` | GPT-6.2 Astra (`codex`) | none |
| Antigravity / Gemini (`agy`) | `--writer gemini` | GPT-6.2 Astra (`codex`) | none |

The pin refuses an unknown writer or reviewer CLI, an effort above `medium`, a route with anything other than one reviewer, and a reviewer of the writer's own model family. Under three-pass (`pass_cap = 33`, `blocking = ["P1", "P2"]`), the dispatcher enforces `plan -> round -> completion -> reconciliation` on the same record and requires `HIGHEST:` plus every scheduled `LENS <name>:` verdict line; an outage or incomplete reply is recorded as no review and never counts as a pass.

## Steps

1. Review your own change first and fix what you find.
2. Write the review prompt to a scratch file, not the repository, from `docs/review-round-prompt.md`: name the candidate commit or range, the governing documents (`AGENTS.md`, `DESIGN.md`, `resolute_au3/`), and the lenses that apply.
3. Run the passes in three-pass order on the one findings record: plan first (`--kind plan --candidate <sha>`), then the single defect round (`--kind round --candidate <sha>`), then completion (`--kind completion --candidate <sha>`), then reconciliations (`--kind reconciliation --candidate <sha>`) on the same record after completion gaps (the open legacy chain `D00 T05 §4` finishes under its initiating rotation pin). Run a pass:

   ```bash
   python scripts/review-dispatch.py --writer <claude|gemini> --writer-model <exact-model-version> --prompt <scratch>/review-prompt.md --record docs/reviews/<topic>.md
   ```

4. Read the review. Verify every finding against the code before acting: fix what is real, and record why anything else is not.
5. Fix blocking findings (`P1` and `P2`) in new commits, record `- Implemented: <gap> in <sha>` or `- Filed: DNN TNN §N (<gap>)` under the pass in the same findings file, and run `--kind completion` (after the round) or `--kind reconciliation` (after completion or reconciliation gaps) on the new tip up to `pass_cap` (33 passes total); `P3` findings are filed through `add-todo` and do not block. A unit that needs patching three passes running gets re-thought, not patched again.

## Rules

- The dispatcher's JSON output and the `## Round N` section it appends are the evidence. A verdict with no record is an opinion.
- Exit 1 means the reviewer returned no review (not installed, failed, timed out, empty or blocked), and nothing else runs. That is never an approval: say so, record the outage, and do not ship on it.
- A reviewer that could not reach the work (its sandbox could not read the repository) replies `OVERALL: blocked`, which is recorded as no review. If its sandbox keeps failing, put the diff in the prompt and run the round again.
- The reviewer runs read-only. Never pass it a secret, and never ask it to edit files.
- Change the reviewer only in `.conclave/reviewers.toml` (never past `medium` effort), never by calling a model directly.
