---
name: review-todo-section
description: Quality-gate a just-implemented TODO section with self-review, independent review lenses and a bounded fix loop, then write the Verified stamp and sync the plan. Also runs in audit stance on shipped sections. Use after process-todo-section or when asked whether a section is really done.
---

# Review TODO Section

The gate between "code exists" and "the row says `[x]`". Nothing else may flip that row, and the flip happens only when a section has no unticked items, no open prerequisite, no waiting Need, and full review evidence recorded in `docs/reviews/<NN-domain>/D<NN>-T<NN>-s<N>.md`.

Review is mandatory and independent. The supported writers are Claude Code (`claude`) and Antigravity (`gemini`, through `agy`). Codex is reviewer only: both routes use Astra (`gpt-6.2-astra` through `codex`), under `.conclave/reviewers.toml`'s three-pass schedule (`policy = "three-pass"`): `medium` effort for plan and the single defect round, `low` effort for completion and reconciliations, `pass_cap = 33` returned passes total, `blocking = ["P1", "P2"]`, and conditional `design-plan` / `design` by path for `src/` and `DESIGN.md` (the open legacy chain `D00 T05 §4` finishes under its initiating rotation pin). A timeout, empty response or malformed verdict is not approval. Historical receipts remain readable; removed writer routes cannot start or resume reviews. Run every pass through `scripts/review-dispatch.py` with `--writer <claude|gemini> --writer-model <exact-model-version>`. Record the writer's decisions as settled items in the findings files (`- Filed: DNN TNN §N (...)` and `- Not taken: <item> (<reason>)` under the completion review or a `## Writer note: settled` heading): the dispatcher gives them to every reviewer, so a repeated one never keeps a loop running. A verdict with no record is an opinion.

## Use this skill when

- A section was just implemented (`process-todo-section` ends by invoking this).
- The user asks "is §N really done?", "re-verify §N", "audit §N": run in audit stance (below).
- Before closing a TODO file with `process-todo-file`.

## Step 0: resolve the argument

Same front door as `process-todo-section`: `python scripts/todo-graph.py resolve "$ARGUMENTS"`. Exit 3 means the row is already `[x]`: that is the signal for audit stance, not an error.

## The three questions

Every review answers these with code and behavior evidence, never assertion:

1. **Does it make sense?** Does the implementation produce the exact outcome the section asked for, without unnecessary scope?
2. **Is it logical?** Do the contracts agree: threading rules, error paths, settings consumers, UI states, failure behavior, restore/undo paths?
3. **Did it break anything else?** Inspect callers, consumers, tests and adjacent workflows that read what changed.

## Workflow

### 1. Fix the candidate

Name the candidate: the implementation commit, or the commit range (`<BASE_SHA>..<TIP_SHA>`) when the section landed across multiple logical step commits or when fix-loop commits append (commits are never amended once review starts). Record the full SHA(s) in the findings file at `docs/reviews/<NN-domain>/D<NN>-T<NN>-s<N>.md`. For an audit, the candidate is the section's own stamped commit plus every later change to the files it owns, up to today's tip (`<STAMPED_SHA>..HEAD -- <owned paths>`): a regression lives in those later changes. Read the actual diff (`git show` or `git diff <BASE_SHA>..<TIP_SHA>`), not memory of writing it. Map each ticked micro-step checklist item (its `Done when:` and `Cheaper substitute that fails the checkpoint:`) to the code and test that satisfy it; an item with no corresponding change or a partially met `Done when:` (`partial-flip-shipped`) is not done (untick it) or was already true (note where).

### 2. Self-review

Work the three questions across the diff and its blast radius. You may also run the read-only `delegate-check` subagent as self-review input (never as a lens verdict). Fix what you find, then re-ask them. Route the fetching, never the judging: stale-claim and count checks are true mechanical work, so run `scripts/todo-claims.py` and `scripts/todo-graph.py` directly and give them to no model; dummy work around them (locating callers, extracting a quoted value, batched small lookups) goes to the `spark` workflow (`.agents/workflows/spark.js`) in Muse sessions: a single named command or a single-file extraction sets `route: "ember"` with its `kind` for `muse-ember-1.0` at medium effort, and batched or multi-file briefs go to `muse-spark-1.3` at medium effort in one batched brief. Before spawning, apply the routing gate in `AGENTS.md`: the brief must ask for a quotable fact that can carry a cited source (`file:line` or the exact producing command) and must need no choosing, assessing, or deciding what is relevant; a brief that fails is judgment, stays with the lead, and is never reworded past the `spark.js` judgment screen. Spark output is self-review input only, never a lens verdict: act on a fact only after opening its cited line or re-running its quoted command, and never use evidence from an incomplete or partial task. On a partial or failed run, do not relaunch from scratch: resume the Spark run so completed briefs replay, and pass the prior result references into one follow-up brief covering only the unresolved items. If a return is wrong, dropped, or leaks judgment, apply the orchestrator autonomy rule in `AGENTS.md`: re-route that class upward at once, tighten the mechanic that allowed the failure in the same session, and report the change. Look specifically for the failure modes this codebase invites:

- The failure modes `AGENTS.md` and `DESIGN.md` call out for the area you touched: list them in the findings file and check each one.
- Reimplementing shared framework (`src/framework/`) or repair contract (`src/repair/`) behavior privately in a tool.
- A file or registry write without atomic replacement and readback, or a system mutation without a `RestoreRecord` or explicit non-reversibility notice.
- Missing action-time elevation check on an administrative operation.
- A hard-coded colour, size or spacing where `DESIGN.md` tokens or `sdk/shared/resolute-ui` own it, or a control without an accessible name.
- A test that passes without exercising the behavior.

### 3. Independent review rounds (the pinned reviewer)

The order on every section or audit record is fixed by `scripts/review-dispatch.py`: one plan pass (`--kind plan`), then the single defect round (`--kind round --candidate <sha>`), then completion (`--kind completion --candidate <sha>`), then reconciliations (`--kind reconciliation --candidate <sha>`) on the same record after completion gaps. No other order dispatches.

The dispatcher picks each round's lenses and optional effort overrides from the pin's schedule, at least one round by the pinned independent reviewer. Write the prompt to a scratch file from `docs/review-round-prompt.md` (candidate SHA, section contract, governing documents, lenses), then run it, naming your own agent as the writer (with `run_in_background` when in Claude Code):

```bash
python scripts/review-dispatch.py --kind round --candidate <full candidate SHA> --writer <claude|gemini> --writer-model <exact-model-version> --prompt <scratch-review-prompt.md> --record docs/reviews/<NN-domain>/D<NN>-T<NN>-s<N>.md
```

The dispatcher appends a `## Round N` section naming the reviewer, its model, effort and lenses, or `none` with the reason when the reviewer returned no review. Pass `--surface` on the round of a section with `Surface: yes` so `design` joins the round (sections changing files under `src/` or `DESIGN.md` also receive `design-plan` on `plan` and `design` on `round` and `reconciliation` automatically by path). Headings that start `## Round`, `## Completion review`, `## Reconciliation review` or `## Plan review` are reserved for what `--record` writes: a writer's own note in a findings file uses another heading (for example `## Writer note: ...`), or the file stops being readable and the next review is refused with the offending line named.

| Lens | Asks |
| ---- | ---- |
| `plan` | Will the section as written produce a 100% complete feature? (plan review only) |
| `plan-delivery` | Does the build deliver every item the plan promised, with nothing quietly narrowed? |
| `adversarial` | How does this fail on hostile input, races, aborts, missing elevation, or unsafe writes? |
| `consistency` | Does it match the module rules (`src/framework/`, `src/repair/`, `sdk/shared/resolute-ui`), naming, and settings? |
| `integration` | Do callers and consumers still hold, with every contract kept? |
| `source-defect` | Is the upstream spec (`resolute_au3/`, `DESIGN.md`, Win32/wxWidgets docs) read accurately with deviations noted? |
| `quality` | Is the code clear, tested where it can fail, and free of dead or duplicated logic? |
| `design` | Does the rendered UI match `DESIGN.md` and `docs/captures/`? |
| `optimization` | Is there avoidable work, allocation, latency or step count on a hot path? |
| `record` | Does evidence match what ran, with owned deferrals and earned flip? |

Under three-pass (`pass_cap = 33`, `blocking = ["P1", "P2"]`), the section runs one defect round (`--kind round --candidate <sha>`), fixes every blocking finding in new commits, then runs completion (`--kind completion --candidate <sha>`) on the same record (the open legacy chain `D00 T05 §4` finishes under its initiating rotation pin). Non-blocking `P3` findings are filed through `add-todo`. When the dispatcher exits 1 (the reviewer returned no review), record the outage in the findings file and re-run or stop without a stamp: a session-only pass is not a substitute.

### 4. Completion and excellence review (one pass)

Once per section, after the returned defect round (step 3) and its fixes, the pinned reviewer runs the completion and excellence review against `resolute_au3/` and `DESIGN.md`. The dispatcher refuses completion before a returned round and refuses a second round under three-pass; if completion returns `COMPLETION: gaps`, repair in new commits and run `--kind reconciliation` on the same record. Write the prompt to a scratch file from `docs/completion-review-prompt.md` (the candidate SHA, the section contract, the TODO file's Goal and Outcome, the `DESIGN.md` sections and `resolute_au3/` counterpart, the delivered diff), then run it (with `run_in_background` as enforced by `scripts/dispatch_hook.py`):

```bash
python scripts/review-dispatch.py --kind completion --candidate <full candidate SHA> --writer <claude|gemini> --writer-model <exact-model-version> --prompt <scratch-completion-prompt.md> --record docs/reviews/<NN-domain>/D<NN>-T<NN>-s<N>.md
```

The dispatcher appends a `## Completion review` section (reviewer, model, candidate SHA), which counts toward `pass_cap` (33 returned passes total across plan, round, completion, and reconciliations), and a findings file takes one returned completion review. The review ends `COMPLETION: complete` or `COMPLETION: gaps`.

Then implement every `missing-in-scope` gap and every `in-scope` excellence item in this section (new commits appended to the candidate, the section's checklist and gates covering them), and file every `missing-out-of-scope` gap and `out-of-scope` item through `add-todo` as a new section. Under the completion review in the findings file, add one line per gap: `- Implemented: <gap> in <commit>`, or `- Filed: DNN TNN §N (<gap>)` for each section filed, and add a `> **Deferred:** <what> -- > XREF: DNN TNN §N` line to the section when its surface shows the filed item. When the dispatcher exits 1 (the reviewer returned no completion review), run the pass again. After fixing completion gaps in new commits and recording `- Implemented: <gap> in <sha>` or `- Filed: DNN TNN §N (<gap>)` under the pass in the same findings file, run `--kind reconciliation --candidate <new sha>` on the same findings record (repeating until `RECONCILIATION: complete` or no blocking finding remains, within `pass_cap = 33`).

### 5. Re-run the gates

After the last fix, on the final candidate and once, re-run the section's Test checkpoint and its owed gates under the test cadence in `AGENTS.md` (the affected tests, what only this machine can run, and `python scripts/ci-status.py` green for the final candidate when the section changed code, recorded in the stamp: CI runs `check-all` whole on every push, so a full local `pwsh scripts/check-all.ps1` is for phase closeout, a release or reproducing a red run; fix-loop commits before that re-run the touched tests alone, build warnings clean, `python scripts/todo-graph.py validate`, `python scripts/todo-claims.py`, and the Freeze check in frozen files). Quote the outputs in the findings file. A fix verified by reasoning is not verified. A red gate reopens the candidate: fix, re-run to green, and re-review, because earlier verdicts rested on the broken candidate. The re-review follows three-pass order on the same findings record: run `--kind completion` after fixing round findings, and `--kind reconciliation` on the new tip after any completion or reconciliation gaps, because verdicts never transfer across candidates.

### 6. Surface, feature, and frozen checks

Surface and feature completeness: 100% of every control, menu item, dialog and state on the Fidelity counterpart is working (proven on the rendered surface with real data and read-back in this review) or deferred to a named, resolving section, and every required refusal/error/undo path is exercised. Refuse the stamp for an unaccounted control or a `Cheaper substitute` shortcut. Frozen files: every `**Freeze check:**` ran and passed with the result quoted; a frozen behavior that moved without a recorded operator approval means no stamp and a question for the operator.

### 7. Stamp

Confirm every checklist item in the section is `[x]`, then record the stamp block at the end of the section in the TODO file (per `todo/README.md`), flip the section's row in the Implementation Order table to `[x]`, and run:

```powershell
python scripts/todo-graph.py plan --sync
python scripts/todo-graph.py validate
python scripts/todo-graph.py plan --check
```

The stamp block records:
- `> **Verified:** <YYYY-MM-DD> | §<N> | <quoted checkpoint and gate outputs>`
- `> **Review:** round <N> <reviewer from the round record> (<effort>), candidates <sha>(round 1) ... -- <lens verdicts> · Raw findings: docs/reviews/<NN-domain>/D<NN>-T<NN>-s<N>.md`
- `> **Completion:** <reviewer from the completion record> (pinned reviewer default), candidate <sha> -- COMPLETION: complete · Reconciliations: <none, or final reconciliation verdict and candidate>`
- `> **Plan review:** <reviewer from the plan record> -- <outcome>`
- `> **CRUD:** <applicable or not applicable (...)>`
- `> **Duration:** <start UTC> to <end UTC>`
- `> **Implementer:** <writer and exact writer model from the records>`

Commit the stamp, findings file, and regenerated plan together as `todo: stamp <ref>`.

### 8. Audit stance

On an already-`[x]` section: run steps 1, 2 and 3 to 6 against the section's own candidate, recording the audit in `docs/reviews/<NN-domain>/audit-d<NN>-t<NN>-s<N>.md` (`--record` that path). That fresh record takes its own plan pass first (step 3a's dispatch with `--kind plan` on the audit candidate), then its rounds, then completion last: the dispatcher refuses a round on a record with no returned plan review. Confirm the stamp's evidence still holds (re-run the checkpoint) or find the regression. If a regression is found, reopen the section by replacing its `> **Verified:**` line with `> **Reopened:** <YYYY-MM-DD> -- <reason>; prior stamp <date> superseded`, unticking the affected checklist items and the Implementation Order row, and running `python scripts/todo-graph.py plan --sync`. A re-confirmed row keeps its stamp; say so in one line.

## Guardrails

- Do not stamp without a findings file, its plan review, its completion review, and at least one independent round.
- Do not stamp an unaccounted control on a surface section, or a moved frozen behavior.
- Do not review the working tree when the candidate is a commit or range. Name the hashes.
- Do not transfer evidence across changed candidates: a new tip re-runs its gates.
