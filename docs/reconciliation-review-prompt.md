# Reconciliation review prompt

Fill this with `python scripts/review-prompt.py --kind reconciliation --candidate <FULL_SHA> --failed <COMPLETION_SHA> [--last <LAST_SHA>] --findings <file> --gates <file> --governing <file> [--ref "<DNN TNN §N>"] [--fidelity <source>] --out <scratch file>` (`--help` lists every option, and it refuses a placeholder it has no value for), or by hand: copy this into a scratch file, fill in the placeholders, delete the lines that do not apply, and pass it to `scripts/review-dispatch.py --kind reconciliation --candidate <FULL_SHA of the repaired candidate> --writer <claude|codex|agy> --writer-model <exact model id> --prompt <file> --record <receipts>/<NN-domain>/D<NN>-T<NN>-s<N>.md` (`<receipts>` being `layout.receipts` in `todo/plan.json`, `docs/reviews` by default). It exists only under a pin with `policy = "three-pass"`. It runs after a completion review ended `COMPLETION: gaps` and its gaps were repaired and the gates rerun, and again after each reconciliation that ended `RECONCILIATION: gaps`, until one ends `RECONCILIATION: complete` or the section has spent the pin's `pass_cap` passes. The dispatcher appends its lenses from the pin, asks for one `LENS <name>:` line per lens and a `HIGHEST:` line, and refuses a pass out of order, past the cap, or after a pass whose worst finding is below the pin's `blocking` levels.

---

You are an independent reviewer. Do not modify any file. A completion review of this TODO section returned gaps, and the writer says they are repaired; or a pass ended complete and the work changed after it (the repair of a red build), and then that change is what you review. Decide whether the repair really closes them and breaks nothing. The obligations are the ones that review held the section to: they cannot be narrowed, reclassified or waived to obtain approval.

## Candidate

- TODO section: `<DNN TNN §N>` (its contract: `python3 scripts/todo-graph.py resolve "<DNN TNN §N>"`).
- Fidelity: `<the design source the section names>`, or `none (Surface: no)`.
- Threat model: `<the section's Threat model line>`.
- Findings file holding the failed completion review, any earlier reconciliations that returned gaps, and the writer's `- Implemented:` and `- Filed:` lines: `<docs/reviews/<NN-domain>/D<NN>-T<NN>-s<N>.md>`.
- The failed completion's candidate: `<COMPLETION_SHA>`.
- The last reviewed candidate (the failed completion's, or the last reconciliation's): `<LAST_SHA>`.
- The repaired candidate: `<FULL_SHA>`. The repair is `<COMPLETION_SHA>..<FULL_SHA>`, read all of it, with `<LAST_SHA>..<FULL_SHA>` the newest part.
- Gate results on the repaired candidate: `<quoted output>`.
- Governing documents: `AGENTS.md` and `<the spec or plan that applies>`.

## What to check

1. Every gap in the failed completion review and in each earlier reconciliation that returned gaps: closed or still open. A gap that review marked in scope (`missing-in-scope` or `in-scope`) is closed only by the repair, shown by the `path:line` or test and the writer's `- Implemented: gap N, what, in sha at path:line; check -> result` line (carrying a resolving commit SHA, a `path:line` existing at that commit, and a passing check result); filing it elsewhere is narrowing the section's promise and leaves it open. A gap that review marked out of scope (`missing-out-of-scope` or `out-of-scope`) is closed when it is filed: a `- Filed: DNN TNN §N (gap N, what) because out-of-scope reason` line under the review that raised it, naming a section that exists (`python3 scripts/todo-graph.py resolve "DNN TNN §N"` does not exit 1 or 2) and whose text owns that gap. A filed section that does not resolve, or does not cover the gap, leaves it open.
2. Each repair: does it introduce a regression, a weakened test or a narrowed behaviour?
3. The section's contract: are its promises the same as when the completion review read them? The stamp compares the section's text at both commits and refuses a changed promise.

When the review is of a TODO section, that section is stamped after its review: `python3 scripts/todo-graph.py stamp` ticks its `- [ ] Commit:` item and its Implementation Order row (`todo/README.md`, Stamps and receipts), so on an unstamped section both are open by design and are not a gap. A gap that only reports that open item or row is closed by this rule: mark it `closed`, citing the rule as its evidence; it needs no checkbox edit and no `- Implemented:` line.

Severity and contested grades: grade every open gap and new finding under the likelihood-weighted severity rubric that `scripts/review-dispatch.py` appends to this prompt (which grades and never filters). An open gap the writer's `## Writer note:` contests on its grade (its `Path:` or `Evidence:`) is graded again under the rubric, and keeps its grade only when you name the real path; its revised grade contributes to `HIGHEST:`.

## Reply format

Cite every repository location as `path:line` in backticks. Number each gap with `closed` or `open` and its evidence, then any new finding from the repair, each tagged `P1`, `P2` or `P3` under the appended severity rubric. Under a pin with `finding_classes` each gap and finding also carries one `Class: <slug>` line naming its cause (the same slug for the same cause, even when its line or wording moved; a closed gap keeps the class it was reported under), and the reply accounts for every class the appended finding ledger holds open. Then the lines the dispatcher appends a request for: one `LENS <name>: clean` or `LENS <name>: findings` per lens, and `HIGHEST: P1`, `HIGHEST: P2`, `HIGHEST: P3` or `HIGHEST: none`. End with a final line: `RECONCILIATION: complete` only when every gap is closed and the repair introduced no real defect, otherwise `RECONCILIATION: gaps`. If you could not read the candidate or the findings file, say why in one line and end with `OVERALL: blocked` instead: that is not a review.
