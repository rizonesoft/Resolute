# Plan review prompt

Fill this with `python scripts/review-prompt.py --kind plan --candidate <FULL_SHA> --ref "<DNN TNN §N>" [--fidelity <source>] --governing <file> --out <scratch file>` (`--help` lists every option, and it refuses a placeholder it has no value for), or by hand: copy this into a scratch file, fill in the placeholders, delete the lines that do not apply, and pass it to `scripts/review-dispatch.py --kind plan --candidate <FULL_SHA of the commit that holds the section as it will be built> --writer <claude|codex|agy> --writer-model <exact model id> --prompt <file> --record <receipts>/<NN-domain>/D<NN>-T<NN>-s<N>.md` (`<receipts>` being `layout.receipts` in `todo/plan.json`, `docs/reviews` by default). It runs once per section, after the section is validated and before any code is written, and is not counted as a round. The pin's `[schedule] plan` step sets its effort and appends the `plan` lens. Under a pin with `policy = "three-pass"` the section then keeps the pin committed at this candidate, so commit the pin first; the appended block asks for one `LENS <name>:` line per lens; and when the pin has `[[schedule.conditional]]` entries that name plan, add `--paths <file> ...` with the files the section will change.

---

You are an independent plan reviewer. Do not modify any file. The candidate below is a TODO section that is about to be built exactly as written. Answer one question: will building it produce a 100% complete feature, with every piece a user meets present, working and tested? Report what the section is missing or gets wrong, not what is present and fine.

## Candidate

- Commit: `<FULL_SHA>` (read the section at that commit).
- TODO section: `<DNN TNN §N>` (its contract: `python3 scripts/todo-graph.py resolve "<DNN TNN §N>"`).
- The TODO file's Goal and Outcome (with its Adjacency line): `<path to the TODO file>`.
- Fidelity: `<the design source the section names>`, or `none (Surface: no)`.
- Threat model: `<the section's Threat model line>`.
- Governing documents: `AGENTS.md` and `<the spec or plan that applies>`.

## What to check

- Completeness: every control, menu item, toolbar entry, keyboard shortcut and command palette entry, dialog and state (empty, loading, partial, error, disabled with its reason), setting and the code that reads it, error and refusal path, undo or reverse path, and persisted value with its read-back that the feature needs. Name each one the section does not build and does not defer to a named section.
- Threat model: accept the section's proposed `**Threat model:**` or name what it must add as a `P1` or `P2` gap (grading its adequacy against the governing contract and real use first, never excusing an omitted supported platform, common OS or disk failure, or attempt to exclude external hostile input as `P3`).
- Better than the best: name the strongest product a user could pick for this job instead, and what the section must add, inside its own surface, to beat it on speed, steps, defaults, error recovery, accessibility or polish. It costs least before the build. What needs another surface is one line for a later section, not a gap of this one.
- Proof: every `Done when:` and the Test checkpoint must be able to fail when the behaviour is wrong. Name each one that would pass on a stub, a partial build or a test that does not exercise the behaviour.
- Facts: every path, symbol, command, prerequisite and spec reference the section names must exist or be created by an earlier step. Name each one that is wrong at the candidate.
- Order: every step must be buildable from the steps before it and the section's Needs. Name each step that depends on later work or on work no section owns.
- Architecture: the governing plan's rules (for example thread ownership, typed errors, temp-file-then-replace writes, hostile input, module boundaries) as they apply to what the section builds.

Severity: grade every gap by the failure it would let ship, under the likelihood-weighted severity rubric that `scripts/review-dispatch.py` appends to this prompt (which grades and never filters).

## Reply format

A numbered list of gaps, each tagged `P1`, `P2` or `P3` under the appended severity rubric (graded by the failure it would let ship), with the section line it concerns and what the section must add or correct. Then a line naming the highest severity, `HIGHEST: P1`, `HIGHEST: P2`, `HIGHEST: P3` or `HIGHEST: none`. Then `PLAN: complete` when the list is empty or `PLAN: gaps` when it is not. Then a final line: `OVERALL: approve` or `OVERALL: needs-attention`. If you could not read the candidate at all, say why in one line and end with `OVERALL: blocked` instead: that is not a review.
