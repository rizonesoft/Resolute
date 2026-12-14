"""scripts/review-census.py: every chain a repository keeps, read with the dispatcher's own reader, counted by the
pin's blocking levels, kept chains folded into a section total, and nothing written inside a scanned repository."""
import contextlib
import hashlib
import os
import shutil
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

SCRIPTS = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("review_census_under_test", SCRIPTS / "review-census.py")
census = importlib.util.module_from_spec(spec)
spec.loader.exec_module(census)
dispatch = census.dispatch

SHA = ["1" * 40, "2" * 40, "3" * 40, "4" * 40, "5" * 40]
PIN = '[schedule]\npolicy = "three-pass"\nblocking = ["P1", "P2"]\n'


def reply(kind, body, highest, verdict):
    lenses = {"plan": ["plan"], "round": ["adversarial"], "completion": ["plan-delivery"],
              "reconciliation": ["adversarial"]}[kind]
    lines = [body, ""] + [f"LENS {name}: findings" for name in lenses] + [f"HIGHEST: {highest}"]
    lines += {"plan": [f"PLAN: {verdict}", "OVERALL: approve"], "round": [f"OVERALL: {verdict}"],
              "completion": [f"COMPLETION: {verdict}"], "reconciliation": [f"RECONCILIATION: {verdict}"]}[kind]
    return {"reviewer": "astra", "model": "gpt-6.2-astra", "cli": "codex", "writer": "claude", "effort": "medium",
            "lenses": lenses, "failover": [], "review": "\n".join(lines)}


def outage(kind):
    return {"reviewer": None, "model": None, "cli": None, "writer": "claude", "effort": "medium", "lenses": [],
            "failover": [], "review": None}


def write_chain(path, reconciliations=2, plan_sha=SHA[0], blocking=("1. **P2 · adversarial · A.**", "2. **P2 · adversarial · B.**",
                                                       "3. **P3 · quality · C.**")):
    """A three-pass chain recorded by the dispatcher itself: plan, round, completion with gaps, then reconciliations,
    the last complete."""
    path.parent.mkdir(parents=True, exist_ok=True)
    dispatch.record_completion(path, reply("plan", "Plan holds.", "none", "complete"), "2026-11-30T00:00:00Z", plan_sha,
                               kind="plan")
    dispatch.record(path, reply("round", "Round is clean.", "none", "approve"), "2026-11-30T00:01:00Z", SHA[1])
    dispatch.record_completion(path, reply("completion", "\n\n".join(blocking), "P2", "gaps"),
                               "2026-11-30T00:02:00Z", SHA[2])
    for n in range(reconciliations):
        last = n == reconciliations - 1
        body = "1. **Gap 1, closed.** Fixed." if last else "1. **Gap 1, open, P2.** Still there.\n\n2. **closed, P2:** ok"
        dispatch.record_completion(path, reply("reconciliation", body, "none" if last else "P2",
                                               "complete" if last else "gaps"),
                                   f"2026-11-30T00:0{3 + n}:00Z", SHA[3], kind="reconciliation")


def tree_digest(root):
    """Every path under root and every file's bytes, so a file or folder added, removed or changed shows."""
    h = hashlib.sha256()
    for p in sorted(Path(root).rglob("*")):
        h.update(p.relative_to(root).as_posix().encode())
        if p.is_file():
            h.update(p.read_bytes())
    return h.hexdigest()


def git(root, *args):
    """Run git in root and return its output: commits name a throwaway author."""
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"] if args[0] == "commit" else []
    return subprocess.run(["git", "-C", str(root), *who, *args], check=True, capture_output=True,
                          text=True).stdout.strip()


def commit_pin(root, text, message):
    (root / ".conclave" / "reviewers.toml").write_text(text, encoding="utf-8")
    git(root, "add", ".conclave")
    git(root, "commit", "-q", "-m", message)
    return git(root, "rev-parse", "HEAD")


class CensusTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "repo"
        (self.root / ".conclave").mkdir(parents=True)
        (self.root / ".conclave" / "reviewers.toml").write_text(PIN, encoding="utf-8")
        self.live = self.root / "docs" / "reviews" / "00-reviewer" / "D00-T05-s1.md"

    def tearDown(self):
        self.tmp.cleanup()

    def test_pass_list_is_the_dispatchers_own_in_file_order(self):
        write_chain(self.live)
        row = census.census(self.root)["chains"][0]
        found = dispatch.read_findings(self.live.read_text(encoding="utf-8"))
        self.assertEqual(row["pass_kinds"], ["plan", "round", "completion", "reconciliation", "reconciliation"])
        self.assertEqual(row["passes"], len(found["plans"]) + len(found["rounds"]) + len(found["completions"])
                         + len(found["reconciliations"]))
        self.assertEqual((row["ref"], row["chain"]), ("D00 T05 §1", "live"))

    def test_reconciliations_are_counted_exactly(self):
        write_chain(self.live, reconciliations=3)
        self.assertEqual(census.census(self.root)["chains"][0]["reconciliations"], 3)

    def test_blocking_findings_follow_the_pins_levels(self):
        write_chain(self.live)
        row = census.census(self.root)["chains"][0]
        self.assertEqual(row["blocking_per_pass"], [0, 0, 2, 1, 0])
        (self.root / ".conclave" / "reviewers.toml").unlink()  # no pin: every level holds the stamp
        self.assertEqual(census.census(self.root)["chains"][0]["blocking_per_pass"][2], 3)

    def test_finding_shapes_reviewers_write(self):
        cases = {"1. **P2 · plan · Fix.**": "P2", "**P1 | Adversarial. Loss.**": "P1", "- P3: tidy": "P3",
                 "3. **Gap 3, open, P1.** **Path:** x": "P1", "4. **open, P2, repeated gap 4.**": "P2",
                 "7. **missing-in-scope, P2**. Detail": "P2", "| P2 | Integration | detail |": "P2",
                 "1. **closed, P2:** done": None, "1. **Gap 1, closed.** P2 fixed": None,
                 "2. **closed (original P2):** done": None, "1. **Live input: closed in code. P2 regression gap.**": "P2",
                 "HIGHEST: P2": None, "LENS adversarial: findings": None, "The P2 from before is gone.": None,
                 "**Path:** P1 user": None, "| Severity | Lens |": None, "### P3 Quality": "P3",
                 # round 1 findings 5, 6 and 10 (docs/reviews/00-reviewer/D00-T05-s1.md)
                 "1. **P1 | §13 line 544. A queued `replan` can archive a section that `stamp` has just closed.**": "P1",
                 "2. **closed, P2: Working-directory proof, including the earlier reconciliation's open gap.**": None,
                 "2. **P2, §11 lines 396 and 412. The replays can pass while reviews still suppress P3 findings.**": "P2",
                 "2. **Legacy ledger: closed in code. P2 evidence gap.**": "P2",
                 "1. **closed (P2), one-commit instruction.**": None,
                 # completion gap 1: the state after the severity (docs/reviews/01-forge/D01-T01-s3.md:122)
                 "1. **P2, closed:** Unsafe or unreadable recorded WordPress pins no longer abort planning.": None,
                 "2. **P2 | stays open when closed by hand.**": "P2",
                 # reconciliation 1 gap 4: an explicit state before the severity wins over a title word after it
                 "1. **open, P2: aborted reviews are marked closed**": "P2",
                 "1. **closed in code, new P2: the guard misses links.**": "P2",
                 "1. **reopened, P1: closed once, back again.**": "P1",
                 # reconciliation 2 gap 5: a state word in the title after a bare severity is title text
                 "1. **P2: aborted reviews are marked closed**": "P2",
                 "1. **Lock closed on exit: `missing-in-scope`, P2.**": "P2",
                 "1. **Closed | Reconciliation 21 P2.** Both snippets now decode": None,
                 "1. **P2 gap: closed.** `forge.py:3581` checks shard coverage": None,
                 # reconciliation 3 gap 5: a title that starts with a state word
                 "1. **P2: Closed tickets lose their receipts**": "P2", "2. **P2: retries lose the receipt**": "P2",
                 "1. **Closed tickets lose receipts, P2.**": "P2", "1. **P2, closed tickets lose receipts.**": "P2",
                 "1. **P2 Closed tickets lose receipts**": "P2", "1. **closed, new P2: the guard misses links.**": "P2",
                 # reconciliation 4 gaps 4, 5 and 7
                 "1. **open, P2: Closed/open filter drops pending tickets**": "P2",
                 "1. **P2: Closed/open filter drops pending tickets**": "P2", "1. **Closed P2: retries now preserve receipts**": None}
        for line, want in cases.items():
            with self.subTest(line=line):
                self.assertEqual(census.finding_severity(line), want)

    def test_kept_chains_fold_into_a_section_total(self):
        write_chain(self.live, reconciliations=1)
        write_chain(self.live.with_name("D00-T05-s1-chain1.md"), reconciliations=2)
        result = census.census(self.root)
        self.assertEqual(sorted(r["chain"] for r in result["chains"]), ["chain1", "live"])
        total = result["sections"][0]
        self.assertEqual((total["ref"], total["reconciliations"], total["passes"]), ("D00 T05 §1", 3, 9))
        self.assertEqual(result["summary"]["reconciliations"], 3)

    def test_revoked_and_superseded_files_are_kept_chains(self):
        write_chain(self.live.with_name("D00-T05-s1.revoked-2026-11-14.md"), reconciliations=1)
        write_chain(self.live.with_name("D00-T05-s1.superseded-2026-11-12.md"), reconciliations=1)
        self.assertEqual(sorted(r["chain"] for r in census.census(self.root)["chains"]),
                         ["revoked-2026-11-14", "superseded-2026-11-12"])

    def test_custom_layout_is_read(self):
        (self.root / "todo").mkdir()
        (self.root / "todo" / "plan.json").write_text(json.dumps({"layout": {"receipts": "records/reviews"}}),
                                                     encoding="utf-8")
        write_chain(self.root / "records" / "reviews" / "01-forge" / "D01-T02-s3.md")
        write_chain(self.live)  # outside the layout's folder: not read
        result = census.census(self.root)
        self.assertEqual(result["receipts"], "records/reviews")
        self.assertEqual([r["ref"] for r in result["chains"]], ["D01 T02 §3"])

    def test_unreadable_file_is_a_row_not_a_crash(self):
        self.live.parent.mkdir(parents=True)
        self.live.write_text("## Round 1: astra\n\nnot a record\n", encoding="utf-8")
        row = census.census(self.root)["chains"][0]
        self.assertIn("unreadable", row)
        self.assertEqual(census.census(self.root)["summary"]["unreadable"], 1)

    def test_two_repositories_json_and_nothing_written(self):
        other = Path(self.tmp.name) / "other"
        write_chain(self.live)
        write_chain(other / "docs" / "reviews" / "02-unattended" / "D02-T01-s1.md", reconciliations=1)
        before = (tree_digest(self.root), tree_digest(other))
        run = subprocess.run([sys.executable, str(SCRIPTS / "review-census.py"), "--repo", str(self.root), "--repo",
                              str(other), "--json"], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr)
        data = json.loads(run.stdout)
        self.assertEqual([r["summary"]["reconciliations"] for r in data["repos"]], [2, 1])
        self.assertEqual(data["repos"][1]["blocking"], ["P1", "P2", "P3"])
        self.assertEqual((tree_digest(self.root), tree_digest(other)), before)

    def test_unreadable_pin_refuses_that_repository_only(self):
        write_chain(self.live)
        bad = Path(self.tmp.name) / "bad"
        (bad / ".conclave").mkdir(parents=True)
        (bad / ".conclave" / "reviewers.toml").write_text("[schedule\n", encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = census.main(["--repo", str(self.root), "--repo", str(bad)])
        self.assertEqual(code, 2)
        self.assertIn("D00 T05 §1", out.getvalue())
        self.assertIn("unreadable .conclave/reviewers.toml", err.getvalue())

    def test_outage_attempt_is_an_attempt_not_a_pass(self):
        write_chain(self.live, reconciliations=1)
        dispatch.record_completion(self.live, outage("reconciliation"), "2026-11-30T01:00:00Z", SHA[4],
                                   kind="reconciliation")
        dispatch.record_completion(self.live, reply("reconciliation", "1. **Gap 1, closed.**", "none", "complete"),
                                   "2026-11-30T01:01:00Z", SHA[4], kind="reconciliation")
        row = census.census(self.root)["chains"][0]
        self.assertEqual((row["reconciliations"], row["attempts"] - row["passes"]), (2, 1))

    def test_exact_counts_in_mixed_shapes_and_negative_controls(self):
        body = "\n\n".join(["1. **P1 · adversarial · Loss.**", "**Gap 2, open, P1.** Still lost.",
                            "3. **closed, P1:** fixed", "| P3 | Quality | tidy |"])
        write_chain(self.live, reconciliations=1, blocking=(body,))
        with self.live.open("a", encoding="utf-8") as f:  # a writer note under the completion is not a finding
            f.write("\n- Implemented: P1 gap 1, fixed in abc1234\n- Filed: D00 T05 §2 (P2 thing)\n")
        row = census.census(self.root)["chains"][0]
        self.assertEqual(row["blocking_per_pass"], [0, 0, 2, 0])

    def test_a_count_that_disagrees_with_highest_is_reported(self):
        write_chain(self.live, reconciliations=1)  # every pass agrees with its HIGHEST line
        self.assertEqual(census.census(self.root)["summary"]["passes_disagreeing_with_highest"], 0)
        other = self.live.with_name("D00-T05-s2.md")
        write_chain(other, reconciliations=1, blocking=("1. **closed, P2:** done", "2. **P3 · quality · tidy.**"))
        rows = {r["ref"]: r for r in census.census(self.root)["chains"]}
        self.assertEqual(rows["D00 T05 §2"]["disagreeing_passes"], [3])  # the completion declares P2, counts P3
        self.assertIn("disagrees with their HIGHEST line 1", census.table(census.census(self.root)))

    def test_a_state_word_outside_the_label_is_counted_by_the_label_and_reported(self):
        cases = {"1. **P2: Closed, revoked and superseded chains disappear from the report**": ("P2", True),
                 "1. **open, P2: Closed/open filter drops pending tickets**": ("P2", True),
                 "2. **closed, P2: Working-directory proof, including the earlier open gap.**": (None, True),
                 "1. **P2, closed:** done": (None, False),
                 "1. **P2 · plan · Fix the guard.**": ("P2", False), "1. **closed, P2:** done": (None, False),
                 "1. **P2 regression: new links slip past**": ("P2", False),
                 # reconciliation 6 gaps 5, 8 and 9
                 "1. **P2: `closed: false` still removes active tickets**": ("P2", False),
                 "1. **P2, closed, original gap 1.** The regression passes.": (None, False),
                 "1. P2, _closed_: issue resolved": (None, True),
                 # reconciliation 7 gaps 5 and 10
                 "1. **P2: `closed`: false is treated as true**": ("P2", True),
                 "1. **P2: closed: false is treated as true**": ("P2", True),
                 "1. `[P3]` The audit table drops a row.": ("P3", False), "1. **`[P2]` Retries lose receipts**": ("P2", False),
                 # reconciliation 8 gaps 5 and 11: a state after the severity with title text after it is ambiguous
                 "1. **P2 | Closed: false is treated as true**": (None, True), "1. **P2, `closed`: issue resolved**": (None, True),
                 "1. **P2, closed.**": (None, False), "1. P2 data (closed): save failure fixed.": (None, True), "1. **P2 gap: closed.** `forge.py:3581` checks": (None, False)}
        for line, want in cases.items():
            with self.subTest(line=line):
                self.assertEqual(census.read_finding(line), want)
        body = "\n\n".join(["1. **P2: Closed, revoked and superseded chains disappear from the report**",
                            "2. **P2: retries lose the receipt**"])
        write_chain(self.live, reconciliations=1, blocking=(body,))
        result = census.census(self.root)
        self.assertEqual(result["chains"][0]["blocking_per_pass"][2], 2)  # reconciliation 5 gap 5: both count
        self.assertEqual(result["chains"][0]["ambiguous_per_pass"], [0, 0, 1, 0])
        self.assertEqual(result["summary"]["findings_read_with_a_state_word_outside_the_label"], 1)
        self.assertIn("state word outside their label 1", census.table(result))

    def test_a_file_the_census_cannot_count_is_refused_alone(self):
        write_chain(self.live)
        write_chain(self.live.with_name("D00-T05-s2.md"), blocking=("1. **P2 · boom · A.**",))
        real = census.read_label

        def read(line):
            if "boom" in line:
                raise ValueError("list.remove(x): x not in list")
            return real(line)

        with unittest.mock.patch.object(census, "read_label", read):
            result = census.census(self.root)
        rows = {r["ref"]: r for r in result["chains"]}
        self.assertEqual(rows["D00 T05 §1"]["reconciliations"], 2)
        self.assertIn("could not count it: ValueError", rows["D00 T05 §2"]["unreadable"])
        self.assertEqual(len(result["problems"]), 1)

    def test_a_broken_working_pin_refuses_only_the_chains_that_need_it(self):
        git(self.root, "init", "-q")
        good = commit_pin(self.root, PIN, "pin")
        (self.root / ".conclave" / "reviewers.toml").write_text("[schedule\n", encoding="utf-8")
        write_chain(self.live, reconciliations=2, plan_sha=good)
        write_chain(self.live.with_name("D00-T05-s2.md"), reconciliations=1)  # its plan candidate is no commit
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = census.main(["--json", "--repo", str(self.root)])
        rows = {r["ref"]: r for r in json.loads(out.getvalue())["repos"][0]["chains"]}
        self.assertEqual(code, 2)
        self.assertEqual((rows["D00 T05 §1"]["blocking_per_pass"], rows["D00 T05 §1"]["blocking_source"]),
                         ([0, 0, 2, 1, 0], "plan-candidate"))
        self.assertIn("needs the working pin", rows["D00 T05 §2"]["unreadable"])
        self.assertIn("unreadable .conclave/reviewers.toml", err.getvalue())

    def test_a_non_object_plan_json_is_refused(self):
        (self.root / "todo").mkdir()
        (self.root / "todo" / "plan.json").write_text("[]", encoding="utf-8")
        write_chain(self.live)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = census.main(["--json", "--repo", str(self.root)])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(out.getvalue())["refused"][0]["refused"], "todo/plan.json must be a JSON object")
        self.assertIn("todo/plan.json must be a JSON object", err.getvalue())

    def test_canonical_labels_read_exactly(self):
        for line, want in {"1. **P2.** Retries lose the receipt.": ("P2", False),
                           "1. **open, P2.** Retries lose the receipt.": ("P2", False),
                           "1. **closed.** The receipt is kept.": (None, False),
                           "2. **P1.** Closed tickets lose receipts.": ("P1", False)}.items():
            with self.subTest(line=line):
                self.assertEqual(census.read_finding(line), want)

    def test_a_completion_without_a_gap_list_is_reported(self):
        canonical = "\n\n".join(["## Part 1", "1. **P2.** A is missing.", "## Gap list", "1. **P2.** A is missing."])
        write_chain(self.live, reconciliations=1, blocking=(canonical,))
        old = "\n\n".join(["## Part 1", "1. **P2.** A is missing.", "## Part 2", "1. **P2.** A is missing."])
        write_chain(self.live.with_name("D00-T05-s2.md"), reconciliations=1, blocking=(old,))
        result = census.census(self.root)
        rows = {r["ref"]: r for r in result["chains"]}
        self.assertEqual((rows["D00 T05 §1"]["blocking_per_pass"][2], rows["D00 T05 §1"]["gap_list_unknown_passes"]),
                         (1, []))
        self.assertEqual(rows["D00 T05 §2"]["gap_list_unknown_passes"], [3])
        self.assertEqual(result["summary"]["completions_without_a_gap_list"], 1)

    def test_git_never_fetches_into_a_partial_clone(self):
        calls = []

        def run(*args, **kwargs):
            calls.append(kwargs.get("env", {}))
            raise OSError("no git here")

        with unittest.mock.patch.object(census.subprocess, "run", run):
            self.assertEqual(census.committed_levels(self.root, ["1" * 40]), {"1" * 40: None})
        self.assertEqual((calls[0]["GIT_NO_LAZY_FETCH"], calls[0]["GIT_OPTIONAL_LOCKS"]), ("1", "0"))

    def test_standalone_review_records_are_chains_and_documents_are_not(self):
        folder = self.live.parent
        write_chain(folder / "2026-11-12-dispatch-dead-lock.md", reconciliations=1)
        (folder / "notes.md").write_text("# Notes\n\nNo review here.\n", encoding="utf-8")
        (folder / "audit-d00-t05-s1.md").write_text("## Round 1: astra\n\nbroken\n", encoding="utf-8")
        result = census.census(self.root)
        rows = {r["ref"]: r for r in result["chains"]}
        self.assertEqual((rows["2026-11-12-dispatch-dead-lock"]["chain"], rows["2026-11-12-dispatch-dead-lock"]["passes"]),
                         ("standalone", 4))
        self.assertNotIn("notes", rows)
        self.assertIn("unreadable", rows["audit-d00-t05-s1"])

    def test_fenced_examples_and_evidence_prose_are_not_findings(self):
        body = "\n".join(["1. **P2.** Duplicated reply.", "", "```", "1. **P2.** Example.", "```", "",
                          "- Evidence: the P2 label is duplicated."])
        self.assertEqual(census.finding_severities(body + "\nHIGHEST: P2"), ["P2"])
        self.assertEqual(census.read_finding("- Evidence: the P2 label is duplicated."), (None, False))
        self.assertEqual(census.read_finding("P2: The fix is incomplete."), ("P2", False))

    def test_every_completion_without_a_gap_list_is_flagged_and_prose_is_no_boundary(self):
        self.assertTrue(census.gap_list_unknown("HIGHEST: none\nCOMPLETION: complete", "completion"))
        self.assertFalse(census.gap_list_unknown("## Gap list\n\nGap list: empty.\nHIGHEST: none", "completion"))
        body = "\n".join(["## Gap list", "1. **P2.** A.", "Gaps remain in the next two cases.", "2. **P2.** B.",
                          "HIGHEST: P2"])
        self.assertEqual(census.finding_severities(body, "completion"), ["P2", "P2"])

    def test_a_linked_receipts_folder_is_refused_not_empty(self):
        real = Path(self.tmp.name) / "real-reviews"
        write_chain(real / "00-reviewer" / "D00-T05-s1.md")
        (self.root / "docs").mkdir()
        try:
            os.symlink(real, self.root / "docs" / "reviews", target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"no symlink here: {exc}")
        result = census.census(self.root)
        self.assertEqual(result["chains"], [])
        self.assertEqual(result["problems"], ["the receipts folder docs/reviews is reached through a link and was not read"])

    def test_a_lead_in_labels_nothing_and_its_pass_is_reported_unlabelled(self):
        body = "\n".join(["Two P2 findings remain in `--rerun`:", "", "- **The idle check misses older runs.** x",
                          "- **An idle snapshot does not guarantee execution.** y", "", "HIGHEST: P2"])
        self.assertEqual(census.finding_severities(body), [])
        self.assertTrue(census.unlabelled(body, "round"))
        self.assertTrue(census.agrees(body, "round"))  # nothing readable to disagree with
        # the edges reconciliations 1 to 4 of the re-planned chain built on the lead-in rule label nothing either
        for text in ("Two P2 findings are open:\n- a\n- b", "Two P2 findings remain:\n- A\n - B",
                     "Two P2 findings remain:\n- **A.**\n\n\t- **P2.** quoted\n- **B.**",
                     "Two P2 findings remain:\n    - example\n    - example\n- **closed.** A\n- **P2.** B"):
            with self.subTest(text=text):
                self.assertEqual(census.finding_severities(text), [] if "**P2.** B" not in text else ["P2"])
        self.assertEqual(census.finding_severities("Two P2 findings remain:\n- **A.**\n### **P1.** Independent."),
                         ["P1"])
        write_chain(self.live, reconciliations=1, blocking=("Two P2 findings remain:\n\n- **A.** x\n- **B.** y",))
        result = census.census(self.root)
        self.assertEqual((result["chains"][0]["unlabelled_passes"], result["summary"]["passes_with_no_finding_label"]),
                         ([3], 1))
        self.assertIn("passes with no finding label 1", census.table(result))
        # reconciliation 5 gap 12: labels that are all closed under a blocking HIGHEST disagree, never unlabelled
        closed_only = "1. **closed, P2.** A\nHIGHEST: P2"
        self.assertEqual((census.agrees(closed_only, "reconciliation"), census.unlabelled(closed_only, "reconciliation")),
                         (False, False))

    def test_an_unlabelled_count_is_unknown_beside_a_clean_zero(self):
        write_chain(self.live, reconciliations=1, blocking=("Two P2 findings remain:\n\n- **A.** x\n- **B.** y",))
        row = census.census(self.root)["chains"][0]
        self.assertEqual(row["blocking_per_pass"], [0, 0, None, 0])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            census.main(["--json", "--repo", str(self.root)])
        self.assertEqual(json.loads(out.getvalue())["repos"][0]["chains"][0]["blocking_per_pass"], [0, 0, None, 0])
        self.assertIn("blocking per pass: 0 0 ?g 0", census.table(census.census(self.root)))  # g: no gap list

    def test_the_text_report_names_the_pin_source_and_marks_each_warning(self):
        write_chain(self.live, reconciliations=1,
                    blocking=("1. **P2: Closed, revoked and superseded chains disappear**",))
        write_chain(self.live.with_name("D00-T05-s2.md"), reconciliations=1, blocking=("1. **closed, P2:** done",))
        text = census.table(census.census(self.root))
        self.assertIn("D00 T05 §1    live                 passes   4  reconciliations   1  pin current  classes unknown  "
                      "blocking per pass: 0 0 1~g 0", text)
        self.assertIn("D00 T05 §2    live                 passes   4  reconciliations   1  pin current  classes unknown  "
                      "blocking per pass: 0 0 0!g 0", text)

    def test_a_linked_repository_and_a_receipts_file_are_refused(self):
        write_chain(self.live)
        filed = Path(self.tmp.name) / "filed"
        (filed / "todo").mkdir(parents=True)
        (filed / "todo" / "plan.json").write_text(json.dumps({"layout": {"receipts": "records"}}), encoding="utf-8")
        (filed / "records").write_text("not a folder", encoding="utf-8")
        linked = Path(self.tmp.name) / "linked"
        try:
            os.symlink(self.root, linked, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"no symlink here: {exc}")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = census.main(["--json", "--repo", str(linked), "--repo", str(filed), "--repo", str(self.root)])
        data = json.loads(out.getvalue())
        self.assertEqual(code, 2)
        reasons = {r["repo"]: r["refused"] for r in data["refused"]}
        self.assertEqual(reasons[str(linked)], "the repository is reached through a link and was not read")
        self.assertEqual(reasons[str(filed)], "the receipts folder records is not a folder")
        self.assertEqual(data["repos"][-1]["summary"]["chains"], 1)
        self.assertIn("reached through a link", err.getvalue())

    # Each label shape the SDK's record holds, as recorded (docs/reviews), with `^` where its title starts and the
    # reading it must have, stated here rather than taken from the parser under test.
    RECORDED_SHAPES = [("1. **P2 · plan · Update the active launch instructions.** ^Path: x", "P2"),
                       ("**P2 | Adversarial, integration, plan-delivery. ^Forge can accept an ineffective rule.**", "P2"),
                       ("3. **open, P1, repeated gap 3.** ^**Path:** x", "P1"),
                       ("3. **Gap 3, open, P1.** ^**Path:** x", "P1"),
                       ("7. **missing-in-scope, P2**. ^Both historical trial rows say old.", "P2"),
                       ("1. `missing-in-scope` P1. ^Two pasted SHAs satisfy the check.", "P1"),
                       ("1. **[missing-in-scope] [P2]** ^Define and test reconciliation.", "P2"),
                       ("| P2 | Integration | ^A valid checkout path passes the helper check |", "P2"),
                       ("1. **closed, P2:** ^All four injected setup failures now pass.", None),
                       ("1. **P2, closed:** ^Unsafe or unreadable recorded pins no longer abort planning.", None),
                       ("1. **closed (original P2):** ^Ownership checks now depend on valid lens lists.", None),
                       ("1. **Closed | Reconciliation 21 P2.** ^Both snippets now decode.", None),
                       ("1. **P2 gap: closed.** ^`forge.py:3581` checks shard coverage.", None),
                       ("1. **Live input: closed in code. P2 regression gap.** ^Path: x", "P2"),
                       ("1. **Open, record P3.** ^The two resolution entries omit the prefix.", "P3"),
                       ("1. P2 data (closed): ^save failure fixed.", None),
                       ("P2: ^The fix is incomplete.", "P2"),
                       ("1. `[P3]` ^The audit table drops a row.", "P3"),
                       ("13. **closed for the WSL crash, open for the P2 record finding.** ^x", "P2"),
                       ("1. **P2.** ^Retries lose the receipt.", "P2"),
                       ("1. **open, P2.** ^Retries lose the receipt.", "P2"),
                       ("1. **closed.** ^The receipt is kept.", None)]

    def test_a_state_word_in_a_title_never_changes_a_recorded_shape_silently(self):
        """The class behind both earlier chains of D00 T05 §1: a finding's state read from its title. Every recorded
        label shape reads as stated, and keeps that reading when its title starts or ends with a state word, in every
        Markdown form and joined by every label mark, or the census reports the reading as ambiguous."""
        forms = [f.format(w=w) for w in ("closed", "Closed", "open", "new", "reopened")
                 for f in ("{w}", "`{w}`", "_{w}_", "*{w}*", "`{w}: false`")]
        joins = (": ", ", ", "/", " ", "`: ")
        changed = []
        for shape, want in self.RECORDED_SHAPES:
            at = shape.index("^")
            line = shape[:at] + shape[at + 1:]
            with self.subTest(line=line):
                self.assertEqual(census.finding_severity(line), want)
            edits = [f"{line[:at]}{form}{join}tickets lose receipts {line[at:]}" for form in forms for join in joins]
            edits += [f"{line} that the reviewer marked {form}" for form in forms]
            for edited in edits:
                now, ambiguous = census.read_finding(edited)
                if now != want and not ambiguous:
                    changed.append(edited)
        self.assertEqual(changed[:20], [])

    def test_a_dangling_linked_receipts_folder_is_refused(self):
        (self.root / "docs").mkdir()
        try:
            os.symlink(Path(self.tmp.name) / "gone", self.root / "docs" / "reviews", target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"no symlink here: {exc}")
        self.assertEqual(census.census(self.root)["problems"],
                         ["the receipts folder docs/reviews is reached through a link and was not read"])

    def test_an_export_inside_a_checkout_never_borrows_its_pins(self):
        git(self.root, "init", "-q")
        sha = commit_pin(self.root, PIN, "pin")
        export = self.root / "export"
        export.mkdir()
        self.assertEqual(census.committed_levels(export, [sha]), {sha: None})
        self.assertEqual(census.committed_levels(self.root, [sha]), {sha: (["P1", "P2"], False)})

    def test_inherited_git_variables_never_pick_the_repository(self):
        git(self.root, "init", "-q")
        sha = commit_pin(self.root, PIN, "pin")
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        git(other, "init", "-q")
        with unittest.mock.patch.dict(os.environ, {"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)}):
            self.assertEqual(census.committed_levels(self.root, [sha]), {sha: (["P1", "P2"], False)})

    def test_a_dangling_todo_link_is_refused(self):
        try:
            os.symlink(Path(self.tmp.name) / "moved-todo", self.root / "todo", target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"no symlink here: {exc}")
        with self.assertRaisesRegex(census.review_layout.LayoutError, "is not a readable file"):
            census.review_layout.receipts_folder(self.root)

    def test_a_live_todo_link_with_no_plan_json_is_the_default_and_a_file_in_its_place_refuses(self):
        shared = Path(self.tmp.name) / "shared-todo"
        shared.mkdir()
        try:
            os.symlink(shared, self.root / "todo", target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"no symlink here: {exc}")
        self.assertEqual(census.review_layout.receipts_folder(self.root), "docs/reviews")
        (self.root / "todo").unlink()
        (self.root / "todo").write_text("a file", encoding="utf-8")
        with self.assertRaisesRegex(census.review_layout.LayoutError, "is not a readable file"):
            census.review_layout.receipts_folder(self.root)

    @unittest.skipUnless(os.name == "nt", "junctions are a Windows link")
    def test_a_dangling_todo_junction_is_refused(self):
        target = Path(self.tmp.name) / "moved-todo"
        target.mkdir()
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(self.root / "todo"), str(target)], capture_output=True,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if made.returncode:
            self.skipTest("mklink /J is not available")
        target.rmdir()
        with self.assertRaisesRegex(census.review_layout.LayoutError, "is not a readable file"):
            census.review_layout.receipts_folder(self.root)

    def test_anything_but_a_folder_at_todo_is_refused(self):
        real_lexists, real_is_dir = os.path.lexists, Path.is_dir
        todo = self.root / "todo"
        # a FIFO at todo/: something is there, and it is not a folder (simulated, so the test runs on Windows too)
        with unittest.mock.patch.object(census.review_layout.os.path, "lexists",
                                        lambda p: True if Path(p) == todo else real_lexists(p)), \
                unittest.mock.patch.object(Path, "is_dir", lambda p: False if p == todo else real_is_dir(p)):
            with self.assertRaisesRegex(census.review_layout.LayoutError, "is not a readable file"):
                census.review_layout.receipts_folder(self.root)

    def test_a_dangling_plan_json_link_is_refused(self):
        (self.root / "todo").mkdir()
        try:
            os.symlink(Path(self.tmp.name) / "gone.json", self.root / "todo" / "plan.json")
        except OSError as exc:
            self.skipTest(f"no symlink here: {exc}")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(census.main(["--json", "--repo", str(self.root)]), 2)
        self.assertIn("todo/plan.json is not a readable file", err.getvalue())

    def test_output_is_utf8_whatever_the_console_code_page(self):
        write_chain(self.live)
        env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
        for extra in ([], ["--json"]):
            run = subprocess.run([sys.executable, str(SCRIPTS / "review-census.py"), "--repo", str(self.root), *extra],
                                 capture_output=True, env=env)
            self.assertEqual(run.returncode, 0, run.stderr)
            text = run.stdout.decode("utf-8")
            self.assertIn("D00 T05 §1", json.loads(text)["repos"][0]["chains"][0]["ref"] if extra else text)

    def test_a_plan_json_that_cannot_be_inspected_is_refused(self):
        real = os.stat

        def denied(path, *args, **kwargs):
            if str(path).replace("\\", "/").endswith("todo/plan.json"):
                raise PermissionError(13, "Permission denied", str(path))
            return real(path, *args, **kwargs)

        with unittest.mock.patch.object(census.review_layout.os, "stat", denied):
            with self.assertRaisesRegex(census.review_layout.LayoutError, "cannot be inspected: Permission denied"):
                census.review_layout.receipts_folder(self.root)

    def test_git_keeps_the_callers_configuration(self):
        with unittest.mock.patch.dict(os.environ, {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "safe.directory",
                                                   "GIT_CONFIG_VALUE_0": "*", "GIT_DIR": "elsewhere"}):
            env = census.read_only_git_env(self.root)
        self.assertEqual((env["GIT_CONFIG_COUNT"], env["GIT_CONFIG_VALUE_0"]), ("1", "*"))
        self.assertNotIn("GIT_DIR", env)
        with unittest.mock.patch.dict(os.environ, {"GIT_TRACE2_EVENT": str(self.root / "trace.json"), "GIT_TRACE": "1",
                                                   "GIT_REDIRECT_STDERR": str(self.root / "err.txt")}):
            env = census.read_only_git_env(self.root)
        self.assertFalse([k for k in env if k.startswith(("GIT_TRACE", "GIT_REDIRECT_")) and env[k] != "0"])

    def test_git_writes_no_trace_even_when_its_configuration_asks(self):
        git(self.root, "init", "-q")
        sha = commit_pin(self.root, PIN, "pin")
        trace = self.root / "trace.json"
        config = Path(self.tmp.name) / "global.gitconfig"
        config.write_text(f"[trace2]\n\teventTarget = {trace.as_posix()}\n\tnormalTarget = {trace.as_posix()}\n",
                          encoding="utf-8")
        with unittest.mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config)}):
            subprocess.run(["git", "-C", str(self.root), "rev-parse", "HEAD"], capture_output=True)
            if not trace.exists():
                self.skipTest("this git does not honour GIT_CONFIG_GLOBAL trace2 targets")
            trace.unlink()
            self.assertEqual(census.committed_levels(self.root, [sha]), {sha: (["P1", "P2"], False)})
        self.assertFalse(trace.exists())

    def test_classified_chains_report_their_classes_and_others_are_unclassified(self):
        git(self.root, "init", "-q")
        on = commit_pin(self.root, PIN.replace("blocking", "finding_classes = true\nblocking"), "classes on")
        off = commit_pin(self.root, PIN, "classes off")
        body = "## Gap list\n1. **P2.** A.\n   Class: alpha\n2. **P2.** B.\n   Class: beta"
        write_chain(self.live, reconciliations=1, plan_sha=on, blocking=(body,))
        with self.live.open("a", encoding="utf-8") as f:
            f.write("\n")
        # reconciliation 1 closes alpha; a second chain reopens it, under the same pin
        reopen = self.live.with_name("D00-T05-s2.md")
        write_chain(reopen, reconciliations=0, plan_sha=on, blocking=(body,))
        for text, top, verdict in (("1. **closed.** a.\n   Class: alpha\n2. **open, P2.** b.\n   Class: beta", "P2", "gaps"),
                                   ("1. **open, P2.** a.\n   Class: alpha\n2. **closed.** b.\n   Class: beta", "P2", "gaps")):
            census.dispatch.record_completion(reopen, reply("reconciliation", text, top, verdict),
                                              "2026-11-30T01:00:00Z", SHA[3], kind="reconciliation")
        write_chain(self.live.with_name("D00-T05-s3.md"), reconciliations=1, plan_sha=off)
        rows = {r["ref"]: r for r in census.census(self.root)["chains"]}
        self.assertEqual(rows["D00 T05 §2"]["classes"], {"opened": 2, "reopened": 1, "closed": 1})
        self.assertEqual(rows["D00 T05 §3"]["classes"], "unclassified")
        # reconciliation 2: a chain whose plan candidate git cannot show has unknown classes, never today's pin's
        write_chain(self.live.with_name("D00-T05-s4.md"), reconciliations=1, plan_sha="f" * 40)
        (self.root / ".conclave" / "reviewers.toml").write_text(PIN.replace("blocking", "finding_classes = true\nblocking"),
                                                               encoding="utf-8")
        self.assertEqual({r["ref"]: r for r in census.census(self.root)["chains"]}["D00 T05 §4"]["classes"], "unknown")
        self.assertEqual(rows["D00 T05 §1"]["classes"]["opened"], 2)
        self.assertIn("classes opened 2 reopened 1 closed 1", census.table(census.census(self.root)))

    def test_an_invalid_finding_classes_value_is_refused_not_read_as_off(self):
        (self.root / ".conclave" / "reviewers.toml").write_text(PIN + 'finding_classes = "true"\n', encoding="utf-8")
        write_chain(self.live)
        self.assertIn(".conclave/reviewers.toml: [schedule] finding_classes needs true or false",
                      census.census(self.root)["problems"])

    def test_a_fenced_gap_list_heading_is_no_boundary(self):
        body = "## Part 1\n1. **P2.** A.\n```\n## Gap list\n```\nHIGHEST: P2"
        self.assertTrue(census.gap_list_unknown(body, "completion"))
        self.assertEqual(census.finding_severities(body, "completion"), ["P2"])
    def test_completion_gap_list_is_counted_once(self):
        for heading in ("## Gap list", "Gap list:", "**Gap list**", "## Consolidated gaps", "## Gaps"):
            with self.subTest(heading=heading):
                body = "\n\n".join(["## Part 1", "1. **missing-in-scope, P2**. A.", "2. **missing-in-scope, P1**. B.",
                                    heading, "1. **missing-in-scope, P2**. A.", "2. **missing-in-scope, P1**. B."])
                self.live.unlink(missing_ok=True)
                write_chain(self.live, reconciliations=1, blocking=(body,))
                self.assertEqual(census.census(self.root)["chains"][0]["blocking_per_pass"][2], 2)

    def test_blocking_levels_come_from_the_pin_at_the_plan_candidate(self):
        git(self.root, "init", "-q")
        strict = commit_pin(self.root, '[schedule]\nblocking = ["P1"]\n', "p1")
        wide = commit_pin(self.root, PIN, "p1 and p2")
        one = ("1. **P2 · adversarial · A.**",)
        write_chain(self.live.with_name("D00-T05-s1.md"), reconciliations=1, plan_sha=strict, blocking=one)
        write_chain(self.live.with_name("D00-T05-s2.md"), reconciliations=1, plan_sha=wide, blocking=one)
        rows = {r["ref"]: r for r in census.census(self.root)["chains"]}
        self.assertEqual(rows["D00 T05 §1"]["blocking_per_pass"][2], 0)
        self.assertEqual(rows["D00 T05 §2"]["blocking_per_pass"][2], 1)
        self.assertEqual({r["blocking_source"] for r in rows.values()}, {"plan-candidate"})

    def test_unknown_plan_candidate_falls_back_to_the_working_pin(self):
        write_chain(self.live)
        row = census.census(self.root)["chains"][0]
        self.assertEqual((row["blocking"], row["blocking_source"]), (["P1", "P2"], "current"))

    def test_incomplete_scan_is_reported_and_readable_rows_kept(self):
        empty, missing, malformed = (Path(self.tmp.name) / n for n in ("empty", "missing", "malformed"))
        empty.mkdir()
        (malformed / "todo").mkdir(parents=True)
        (malformed / "todo" / "plan.json").write_text('{"layout": {"receipts": "../out"}}', encoding="utf-8")
        write_chain(self.live)
        broken = self.live.with_name("D00-T05-s2.md")
        broken.write_text("## Round 1: astra\n\nnot a record\n", encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = census.main(["--json", "--repo", str(empty), "--repo", str(missing), "--repo", str(malformed),
                                "--repo", str(self.root)])
        data = json.loads(out.getvalue())
        self.assertEqual(code, 2)
        self.assertEqual([r["summary"]["chains"] for r in data["repos"]], [0, 2])
        self.assertIn("not a folder", err.getvalue())
        self.assertIn("unreadable findings file 00-reviewer/D00-T05-s2.md", err.getvalue())
        reasons = {r["repo"]: r["refused"] for r in data["refused"]}
        self.assertEqual(reasons[str(missing)], "not a folder")
        self.assertIn("layout receipts", reasons[str(malformed)])
        self.assertIn("unreadable findings file 00-reviewer/D00-T05-s2.md", reasons[str(self.root)])
        self.assertEqual(data["repos"][1]["chains"][0]["reconciliations"], 2)

    def test_empty_repository_is_zero_chains_and_exit_0(self):
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(census.main(["--json", "--repo", str(empty)]), 0)

    def test_rows_are_kept_per_repository(self):
        other = Path(self.tmp.name) / "other"
        write_chain(self.live, reconciliations=1)
        write_chain(self.live.with_name("D00-T05-s1-chain1.md"), reconciliations=1)
        same = other / "docs" / "reviews" / "00-reviewer"
        write_chain(same / "D00-T05-s1.md", reconciliations=3)
        write_chain(same / "D00-T05-s1-chain1.md", reconciliations=4)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            census.main(["--json", "--repo", str(self.root), "--repo", str(other)])
        data = json.loads(out.getvalue())
        self.assertEqual([[r["reconciliations"] for r in repo["chains"]] for repo in data["repos"]], [[1, 1], [4, 3]])
        self.assertEqual([repo["sections"][0]["reconciliations"] for repo in data["repos"]], [2, 7])
        text = io.StringIO()
        with contextlib.redirect_stdout(text):
            census.main(["--repo", str(self.root), "--repo", str(other)])
        self.assertIn("D00 T05 §1    section total (chain1, live): passes 8, reconciliations 2", text.getvalue())
        self.assertIn("D00 T05 §1    section total (chain1, live): passes 13, reconciliations 7", text.getvalue())

    def test_summary_threshold_and_a_stable_cut_at_the_tenth_place(self):
        folder = self.live.parent
        write_chain(folder / "D01-T01-s1.md", reconciliations=4)
        for n in range(1, 12):
            write_chain(folder / f"D02-T01-s{n}.md", reconciliations=5)
        result = census.census(self.root)
        self.assertEqual(result["summary"]["chains_with_5_or_more_reconciliations"], 11)
        top = census.longest(result, 10)
        self.assertEqual([r["ref"] for r in top][-2:], ["D02 T01 §9", "D02 T01 §10"])
        self.assertNotIn("D01 T01 §1", [r["ref"] for r in top])

    def test_installed_command_writes_nothing_in_its_own_repository(self):
        installed = Path(self.tmp.name) / "installed"
        (installed / "scripts").mkdir(parents=True)
        for name in ("review-census.py", "review-dispatch.py", "review_pin.py", "review_layout.py"):
            shutil.copy2(SCRIPTS / name, installed / "scripts" / name)
        write_chain(installed / "docs" / "reviews" / "00-reviewer" / "D00-T05-s1.md", reconciliations=1)
        write_chain(self.live)
        before = (tree_digest(installed), tree_digest(self.root))
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX")}
        run = subprocess.run([sys.executable, "scripts/review-census.py", "--json", "--repo", str(self.root)],
                             cwd=installed, env=env, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr)
        run = subprocess.run([sys.executable, "scripts/review-census.py"], cwd=installed, env=env,
                             capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("reconciliations 1", run.stdout)
        self.assertEqual((tree_digest(installed), tree_digest(self.root)), before)
    def test_empty_findings_file_is_unreadable(self):
        write_chain(self.live)
        self.live.with_name("D00-T05-s2.md").write_bytes(b"")
        result = census.census(self.root)
        self.assertEqual(result["summary"]["unreadable"], 1)
        self.assertIn("unreadable findings file 00-reviewer/D00-T05-s2.md: holds no recorded pass", result["problems"])

    def test_linked_findings_file_is_not_read(self):
        outside = Path(self.tmp.name) / "outside.md"
        write_chain(outside)
        self.live.parent.mkdir(parents=True)
        try:
            os.symlink(outside, self.live)
        except OSError as exc:
            self.skipTest(f"no symlink here: {exc}")
        result = census.census(self.root)
        self.assertEqual(result["chains"], [])
        self.assertEqual(result["problems"], ["linked findings file 00-reviewer/D00-T05-s1.md was not read"])

    def test_unlistable_folder_leaves_the_scan_incomplete(self):
        write_chain(self.live)
        real = os.walk

        def walk(top, onerror=None, followlinks=False):
            onerror(PermissionError(13, "Access is denied", str(Path(top) / "01-forge")))
            yield from real(top, onerror=onerror, followlinks=followlinks)

        with unittest.mock.patch.object(census.os, "walk", walk):
            result = census.census(self.root)
        self.assertEqual(result["summary"]["chains"], 1)
        self.assertEqual(result["problems"], ["cannot list 01-forge: Access is denied"])

    def test_default_table_lists_every_chain(self):
        for n in range(1, 13):
            write_chain(self.live.with_name(f"D00-T05-s{n}.md"), reconciliations=1)
        text = census.table(census.census(self.root))
        self.assertEqual(text.count("blocking per pass"), 12)
        self.assertEqual(census.table(census.census(self.root), 3).count("blocking per pass"), 3)

    def test_malformed_schedule_is_refused_not_read_as_every_level(self):
        (self.root / ".conclave" / "reviewers.toml").write_text("schedule = 7\n", encoding="utf-8")
        result = census.census(self.root)
        self.assertIn(".conclave/reviewers.toml: [schedule] must be a table", result["problems"])
        self.assertIsNone(result["blocking"])

    def test_malformed_pin_at_the_plan_candidate_falls_back_and_says_so(self):
        git(self.root, "init", "-q")
        bad = commit_pin(self.root, "schedule = 7\n", "bad pin")
        (self.root / ".conclave" / "reviewers.toml").write_text(PIN, encoding="utf-8")
        write_chain(self.live, reconciliations=1, plan_sha=bad)
        row = census.census(self.root)["chains"][0]
        self.assertEqual((row["blocking"], row["blocking_source"]), (["P1", "P2"], "current"))

    def test_blocking_without_p1_is_refused_like_the_pin_refuses_it(self):
        (self.root / ".conclave" / "reviewers.toml").write_text('[schedule]\nblocking = ["P2"]\n', encoding="utf-8")
        self.assertTrue(any("blocking" in p for p in census.census(self.root)["problems"]))

    def test_one_git_process_reads_every_candidate_pin(self):
        git(self.root, "init", "-q")
        shas = [commit_pin(self.root, f"# pin {n}\n" + PIN, f"pin {n}") for n in range(3)]
        for n, sha in enumerate(shas, 1):
            write_chain(self.live.with_name(f"D00-T05-s{n}.md"), reconciliations=1, plan_sha=sha)
        calls = []
        real = census.subprocess.run

        def run(*args, **kwargs):
            calls.append(args[0])
            return real(*args, **kwargs)

        with unittest.mock.patch.object(census.subprocess, "run", run):
            rows = census.census(self.root)["chains"]
        self.assertEqual(len(calls), 1)
        self.assertEqual({r["blocking_source"] for r in rows}, {"plan-candidate"})


CLASSIFIED_PIN = (
    'schema_version = 1\n\n'
    '[reviewers.astra]\ncli = "codex"\nmodel = "gpt-test"\n\n'
    '[reviewers.opus]\ncli = "claude"\nmodel = "claude-opus-4-6"\n\n'
    '[routes]\nagy = ["astra"]\nclaude = ["astra"]\ncodex = ["opus"]\n\n'
    '[schedule]\npolicy = "three-pass"\nblocking = ["P1", "P2"]\nfinding_classes = true\n'
    'recurrence_cap = 3\npass_cap = 33\n'
    '[schedule.plan]\neffort = "medium"\nlenses = ["plan"]\n'
    '[[schedule.rounds]]\neffort = "medium"\nlenses = ["adversarial", "integration"]\n'
    '[schedule.completion]\neffort = "low"\nlenses = ["plan-delivery", "record"]\n'
    '[schedule.reconciliation]\neffort = "medium"\nlenses = ["adversarial", "integration", "plan-delivery", "record"]\n'
)


def _write_classified_chain(path, plan_sha, completion_body, reconciliations, completion_tail=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    dispatch.record_completion(path, reply("plan", "Plan holds.", "none", "complete"),
                               "2026-12-01T10:00:00Z", plan_sha, kind="plan")
    dispatch.record(path, reply("round", "Round is clean.", "none", "approve"),
                    "2026-12-01T10:05:00Z", plan_sha)
    comp_highest = "none" if "COMPLETION: complete" in completion_body else "P2"
    comp_verdict = "complete" if comp_highest == "none" else "gaps"
    dispatch.record_completion(path, reply("completion", completion_body, comp_highest, comp_verdict),
                               "2026-12-01T10:10:00Z", plan_sha)
    if completion_tail:
        with path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write("\n" + completion_tail.rstrip("\n") + "\n")
    for idx, (cand, body, highest, verdict, tail) in enumerate(reconciliations, 1):
        dispatch.record_completion(path, reply("reconciliation", body, highest, verdict),
                                   f"2026-12-01T10:{15 + idx:02d}:00Z", cand, kind="reconciliation")
        if tail:
            with path.open("a", encoding="utf-8", newline="\n") as fh:
                fh.write("\n" + tail.rstrip("\n") + "\n")


class ReplayAndRebuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "repo"
        (self.root / ".conclave").mkdir(parents=True)
        (self.root / ".conclave" / "reviewers.toml").write_text(CLASSIFIED_PIN, encoding="utf-8")
        git(self.root, "init", "-q")
        self.plan_sha = commit_pin(self.root, CLASSIFIED_PIN, "init classified pin")
        self.live = self.root / "docs" / "reviews" / "00-reviewer" / "D00-T05-s1.md"
        self.live.parent.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_prefix_replay_ignores_later_redesign_note_and_later_close(self):
        open_item = "1. **open, P2.** Ignore matcher fails.\n   Class: ignore-matcher"
        comp = "## Gap list\n\n1. **open, P2.** Ignore matcher fails.\n   Class: ignore-matcher"
        closed = "1. **closed.** Ignore matcher fixed.\n   Class: ignore-matcher"
        late_note = (
            "## Redesign: ignore-matcher\n"
            "- Mechanism: Replaced hand-rolled matcher with git check-ignore.\n"
            "- Class regression: test_ignore_matcher_class in tests/test_ignore.py.\n"
        )
        # Open in completion (1), recon 1 (2), recon 2 (3 -> redesign_at, no note after recon 2),
        # recon 3 (4 -> cap_stop_at), then a late note after recon 3 and close in recon 4.
        _write_classified_chain(self.live, self.plan_sha, comp, [
            (self.plan_sha, open_item, "P2", "gaps", ""),
            (self.plan_sha, open_item, "P2", "gaps", ""),
            (self.plan_sha, open_item, "P2", "gaps", late_note),
            (self.plan_sha, closed, "none", "complete", ""),
        ])
        out_json, out_txt = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_json):
            code = census.main(["--json", "--repo", str(self.root)])
        self.assertEqual(code, 0)
        row = json.loads(out_json.getvalue())["repos"][0]["chains"][0]
        self.assertEqual(row["replay"], {
            "redesign_at": "reconciliation 2",
            "cap_stop_at": "reconciliation 3",
            "cap": 3,
            "source": "ledger",
        })
        with contextlib.redirect_stdout(out_txt):
            census.main(["--repo", str(self.root)])
        self.assertIn("replay redesign=reconciliation 2 stop=reconciliation 3 (cap 3)", out_txt.getvalue())

        # Non-default --replay-cap 2 shifts cap_stop_at to reconciliation 1 in both JSON and text.
        out_cap_json, out_cap_txt = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out_cap_json):
            self.assertEqual(census.main(["--json", "--replay-cap", "2", "--repo", str(self.root)]), 0)
        row2 = json.loads(out_cap_json.getvalue())["repos"][0]["chains"][0]
        self.assertEqual(row2["replay"]["cap_stop_at"], "reconciliation 1")
        self.assertEqual(row2["replay"]["cap"], 2)
        with contextlib.redirect_stdout(out_cap_txt):
            census.main(["--replay-cap", "2", "--repo", str(self.root)])
        self.assertIn("stop=reconciliation 1 (cap 2)", out_cap_txt.getvalue())

    def test_classified_chain_that_never_stops_and_unclassified_chain_are_distinct(self):
        comp = "## Gap list\n\n1. **open, P2.** Minor bug.\n   Class: minor-bug"
        closed = "1. **closed.** Minor bug fixed.\n   Class: minor-bug"
        _write_classified_chain(self.live, self.plan_sha, comp, [(self.plan_sha, closed, "none", "complete", "")])
        unclass_sha = commit_pin(self.root, PIN, "unclassified pin")
        write_chain(self.live.with_name("D00-T05-s2.md"), reconciliations=1, plan_sha=unclass_sha)
        rows = {r["ref"]: r for r in census.census(self.root)["chains"]}
        self.assertEqual(rows["D00 T05 §1"]["replay"], {
            "redesign_at": None, "cap_stop_at": None, "cap": 3, "source": "ledger"
        })
        self.assertEqual(rows["D00 T05 §2"]["replay"], {
            "redesign_at": None, "cap_stop_at": None, "cap": 3, "source": "unclassified"
        })

    def test_blame_derived_class_triggers_replay_redesign_and_stop(self):
        src = self.root / "app.py"
        src.write_text("x = 1\n", encoding="utf-8")
        git(self.root, "add", "app.py")
        git(self.root, "commit", "-q", "-m", "add app")

        src.write_text("x = 2\n", encoding="utf-8")
        git(self.root, "add", "app.py")
        git(self.root, "commit", "-q", "-m", "repair 1")
        c1 = git(self.root, "rev-parse", "HEAD")

        comp = "## Gap list\n\n1. **open, P2.** Bad value at `app.py:1`.\n   Class: alpha-bug"
        rec1 = "1. **open, P2.** Still broken at `app.py:1`.\n   Class: renamed-one"
        rec2 = "1. **open, P2.** Still broken at `app.py:1`.\n   Class: renamed-two"
        rec3 = "1. **open, P2.** Still broken at `app.py:1`.\n   Class: renamed-three"
        _write_classified_chain(self.live, self.plan_sha, comp, [
            (c1, rec1, "P2", "gaps", ""),
            (c1, rec2, "P2", "gaps", ""),
            (c1, rec3, "P2", "gaps", ""),
        ], completion_tail=f"- Implemented: fixed alpha-bug in {c1}")
        row = census.census(self.root)["chains"][0]
        self.assertEqual(row["replay"]["redesign_at"], "reconciliation 2")
        self.assertEqual(row["replay"]["cap_stop_at"], "reconciliation 3")

    def test_rebuild_ledger_groups_findings_stays_read_only_and_cleans_scratch(self):
        unclass_sha = commit_pin(self.root, CLASSIFIED_PIN.replace("finding_classes = true\n", ""), "unclassified pin")
        write_chain(
            self.live,
            reconciliations=4,
            plan_sha=unclass_sha,
            blocking=("1. **P2.** Ignore rule fails on indented line.",),
        )
        before_tree = tree_digest(self.root)
        created_tmp = []
        real_mkdtemp = census.tempfile.mkdtemp

        def track_mkdtemp(*args, **kwargs):
            d = real_mkdtemp(*args, **kwargs)
            created_tmp.append(Path(d))
            return d

        def fake_run(argv, stdin_text, timeout, out_paths):
            # Codex writes to message_path (out_paths[1]).
            out_paths[1].write_text(json.dumps({
                "p1-f1": "ignore-matcher",
                "p2-f1": "ignore-matcher",
                "p3-f1": "ignore-matcher",
                "p4-f1": "ignore-matcher",
            }), encoding="utf-8")
            return 0, None

        out_json, out_txt = io.StringIO(), io.StringIO()
        with unittest.mock.patch.object(census.tempfile, "mkdtemp", track_mkdtemp), \
                unittest.mock.patch.object(census.dispatch, "find_cli", return_value="codex"), \
                unittest.mock.patch.object(census.dispatch, "run", fake_run):
            with contextlib.redirect_stdout(out_json):
                code = census.main(["--json", "--rebuild-ledger", str(self.live)])
            with contextlib.redirect_stdout(out_txt):
                code2 = census.main(["--rebuild-ledger", str(self.live)])
        self.assertEqual((code, code2), (0, 0))
        data = json.loads(out_json.getvalue())
        self.assertEqual(data["refused"], [])
        rec = data["rebuilds"][0]
        self.assertEqual(rec["replay"], {
            "redesign_at": "reconciliation 2",
            "cap_stop_at": "reconciliation 3",
            "cap": 3,
            "source": "rebuilt",
        })
        self.assertEqual(list(rec["classes"].keys()), ["ignore-matcher"])
        self.assertEqual(len(rec["classes"]["ignore-matcher"]["open_in"]), 4)
        self.assertIn("replay redesign=reconciliation 2 stop=reconciliation 3 (cap 3)", out_txt.getvalue())
        self.assertEqual(tree_digest(self.root), before_tree)
        self.assertTrue(created_tmp)
        self.assertTrue(all(not d.exists() for d in created_tmp))

    def test_rebuild_ledger_repeatable_partial_failure_and_id_validation(self):
        unclass_sha = commit_pin(self.root, CLASSIFIED_PIN.replace("finding_classes = true\n", ""), "unclassified pin")
        good = self.live
        bad = self.live.with_name("D00-T05-s2.md")
        write_chain(good, reconciliations=2, plan_sha=unclass_sha, blocking=("1. **P2.** A.",))
        write_chain(bad, reconciliations=2, plan_sha=unclass_sha, blocking=("1. **P2.** B.",))
        replies = [
            json.dumps({"p1-f1": "class-a", "p2-f1": "class-a"}),
            json.dumps({"p1-f1": "class-b"}),  # missing p2-f1
        ]

        def fake_run(argv, stdin_text, timeout, out_paths):
            out_paths[1].write_text(replies.pop(0), encoding="utf-8")
            return 0, None

        out, err = io.StringIO(), io.StringIO()
        with unittest.mock.patch.object(census.dispatch, "find_cli", return_value="codex"), \
                unittest.mock.patch.object(census.dispatch, "run", fake_run):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = census.main(["--json", "--rebuild-ledger", str(good), "--rebuild-ledger", str(bad)])
        self.assertEqual(code, 2)
        data = json.loads(out.getvalue())
        self.assertEqual(len(data["rebuilds"]), 1)
        self.assertEqual(len(data["refused"]), 1)
        self.assertIn("missing IDs: p2-f1", data["refused"][0]["refused"])

        # Duplicate keys, unknown IDs, and invalid slugs are each refused.
        for label, payload in (
            ("duplicate", '{"p1-f1": "class-a", "p1-f1": "class-a", "p2-f1": "class-a"}'),
            ("unknown", '{"p1-f1": "class-a", "p2-f1": "class-a", "p9-f9": "class-a"}'),
            ("bad_slug", '{"p1-f1": "Bad Slug!", "p2-f1": "class-a"}'),
            ("not_json", "not json at all"),
        ):
            with self.subTest(label=label):
                with self.assertRaises(ValueError):
                    census._parse_class_assignments(payload, ["p1-f1", "p2-f1"])

    def test_rebuild_ledger_operational_failures_and_cli_validation(self):
        unclass_sha = commit_pin(self.root, CLASSIFIED_PIN.replace("finding_classes = true\n", ""), "unclassified pin")
        write_chain(self.live, reconciliations=1, plan_sha=unclass_sha, blocking=("1. **P2.** A.",))
        before_tree = tree_digest(self.root)

        # CLI validation errors
        for bad_args in (
            ["--replay-cap", "0"],
            ["--replay-cap", "1000"],
            ["--writer", "unknown"],
            ["--repo", str(self.root), "--repo", str(self.root), "--rebuild-ledger", str(self.live)],
        ):
            with self.subTest(bad_args=bad_args), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(census.main(bad_args), 2)

        # File outside --repo
        outside = Path(self.tmp.name) / "outside.md"
        write_chain(outside, reconciliations=1, blocking=("1. **P2.** A.",))
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(census.main(["--json", "--repo", str(self.root), "--rebuild-ledger", str(outside)]), 2)

        # Locked file
        with unittest.mock.patch.object(Path, "read_bytes", side_effect=PermissionError("locked")), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(census.main(["--json", "--rebuild-ledger", str(self.live)]), 2)

        # Failed scratch write
        with unittest.mock.patch.object(census.dispatch, "find_cli", return_value="codex"), \
                unittest.mock.patch.object(census.tempfile, "mkdtemp", side_effect=OSError("disk full")), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(census.main(["--json", "--rebuild-ledger", str(self.live)]), 2)

        # Missing reviewer CLI
        with unittest.mock.patch.object(census.dispatch, "find_cli", return_value=None), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(census.main(["--json", "--rebuild-ledger", str(self.live)]), 2)

        # Timeout & absent reviewer output file (verify scratch cleaned up)
        created = []
        real_mkdtemp = census.tempfile.mkdtemp

        def track(*args, **kwargs):
            d = real_mkdtemp(*args, **kwargs)
            created.append(Path(d))
            return d

        for scenario, runner in (
            ("timeout", lambda *a: (None, "timed out after 300s")),
            ("missing_output", lambda *a: (0, None)),
        ):
            with self.subTest(scenario=scenario), \
                    unittest.mock.patch.object(census.tempfile, "mkdtemp", track), \
                    unittest.mock.patch.object(census.dispatch, "find_cli", return_value="codex"), \
                    unittest.mock.patch.object(census.dispatch, "run", runner), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(census.main(["--json", "--rebuild-ledger", str(self.live)]), 2)

        self.assertTrue(created)
        self.assertTrue(all(not d.exists() for d in created))
        self.assertEqual(tree_digest(self.root), before_tree)

    def test_rebuild_ledger_hardening_git_worktree_history_truncation_tempdir_cleanup_and_recursion(self):
        # 1. File outside any git worktree (no --repo) and plain non-git dir (--repo) refuse with zero reviewer calls.
        plain_dir = Path(self.tmp.name) / "plain"
        plain_file = plain_dir / "D00-T05-s1.md"
        write_chain(plain_file, reconciliations=1, blocking=("1. **P2.** A.",))
        called = []
        with unittest.mock.patch.object(census.dispatch, "run", side_effect=lambda *a: called.append(a)), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(census.main(["--json", "--rebuild-ledger", str(plain_file)]), 2)
            self.assertEqual(census.main(["--json", "--repo", str(plain_dir), "--rebuild-ledger", str(plain_file)]), 2)
        self.assertEqual(called, [])

        # 2. Missing historical plan-candidate pin refuses instead of substituting working pin; present pin omitting
        # recurrence_cap gets default cap = 3.
        missing_sha = "f" * 40
        write_chain(self.live, reconciliations=1, plan_sha=missing_sha, blocking=("1. **P2.** A.",))
        out, err = io.StringIO(), io.StringIO()
        with unittest.mock.patch.object(census.dispatch, "run", side_effect=lambda *a: called.append(a)), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.assertEqual(census.main(["--json", "--rebuild-ledger", str(self.live)]), 2)
        self.assertIn("historical plan-candidate pin", err.getvalue())
        self.assertEqual(called, [])

        no_cap_pin = CLASSIFIED_PIN.replace("recurrence_cap = 3\n", "").replace("finding_classes = true\n", "")
        no_cap_sha = commit_pin(self.root, no_cap_pin, "pin without recurrence_cap")
        prefix = "Shared symptom text " * 22  # > 400 chars
        f1 = f"1. **P2.** {prefix} Mechanism Alpha fails in parser_a."
        f2 = f"2. **P2.** {prefix} Mechanism Beta fails in parser_b."
        self.live.unlink()
        write_chain(self.live, reconciliations=1, plan_sha=no_cap_sha, blocking=(f1, f2))

        # 3. Full finding text beyond 320 chars is preserved in prompt; deeply nested JSON (RecursionError) exits 2.
        seen_prompts = []

        def capture_prompt_then_ok(argv, stdin_text, timeout, out_paths):
            seen_prompts.append(stdin_text)
            out_paths[1].write_text(json.dumps({
                "p1-f1": "mech-alpha", "p1-f2": "mech-beta",
            }), encoding="utf-8")
            return 0, None

        out_ok = io.StringIO()
        with unittest.mock.patch.object(census.dispatch, "find_cli", return_value="codex"), \
                unittest.mock.patch.object(census.dispatch, "run", capture_prompt_then_ok), \
                contextlib.redirect_stdout(out_ok):
            self.assertEqual(census.main(["--json", "--rebuild-ledger", str(self.live)]), 0)
        self.assertIn("Mechanism Alpha fails in parser_a", seen_prompts[0])
        self.assertIn("Mechanism Beta fails in parser_b", seen_prompts[0])
        self.assertEqual(json.loads(out_ok.getvalue())["rebuilds"][0]["replay"]["cap"], 3)

        # 4. Deeply nested JSON reply causing RecursionError exits 2 cleanly.
        def nested_reply(argv, stdin_text, timeout, out_paths):
            out_paths[1].write_text("[" * 2000 + "]" * 2000, encoding="utf-8")
            return 0, None

        with unittest.mock.patch.object(census.dispatch, "find_cli", return_value="codex"), \
                unittest.mock.patch.object(census.dispatch, "run", nested_reply), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(census.main(["--json", "--rebuild-ledger", str(self.live)]), 2)

        # 5. Temp dir pointing inside scanned repository refuses before creating scratch (via TMPDIR env var).
        inside_tmp = self.root / "tmp_inside"
        inside_tmp.mkdir()
        with unittest.mock.patch.dict(os.environ, {"TMPDIR": str(inside_tmp)}), \
                unittest.mock.patch.object(census.dispatch, "find_cli", return_value="codex"), \
                unittest.mock.patch.object(census.dispatch, "run", side_effect=lambda *a: called.append(a)), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err := io.StringIO()):
            self.assertEqual(census.main(["--json", "--rebuild-ledger", str(self.live)]), 2)
        self.assertIn("lies inside scanned repository", err.getvalue())
        self.assertEqual(called, [])

        # 6. Persistent scratch cleanup failure withholds result and exits 2.
        leaked = []
        real_mkdtemp = census.tempfile.mkdtemp

        def keep_scratch(p):
            leaked.append(Path(p))

        out_leak, err_leak = io.StringIO(), io.StringIO()
        try:
            with unittest.mock.patch.object(census.tempfile, "mkdtemp", real_mkdtemp), \
                    unittest.mock.patch.object(census.dispatch, "find_cli", return_value="codex"), \
                    unittest.mock.patch.object(census.dispatch, "run", capture_prompt_then_ok), \
                    unittest.mock.patch.object(census.dispatch, "remove_scratch", keep_scratch), \
                    contextlib.redirect_stdout(out_leak), contextlib.redirect_stderr(err_leak):
                self.assertEqual(census.main(["--json", "--rebuild-ledger", str(self.live)]), 2)
            self.assertEqual(json.loads(out_leak.getvalue())["rebuilds"], [])
            self.assertIn("could not be removed", err_leak.getvalue())
        finally:
            for p in leaked:
                shutil.rmtree(p, ignore_errors=True)

    def test_rebuild_ledger_round1_regressions(self):
        # 1. TMPDIR/TEMP pointing inside a third Git worktree refuses BEFORE tempfile.gettempdir() is ever called.
        third_repo = Path(self.tmp.name) / "third_repo"
        third_repo.mkdir()
        git(third_repo, "init", "-q")
        unclass_sha = commit_pin(self.root, CLASSIFIED_PIN.replace("finding_classes = true\n", ""), "unclass")
        write_chain(self.live, reconciliations=1, plan_sha=unclass_sha, blocking=("1. **P2.** A.",))
        gettemp_calls = []
        with unittest.mock.patch.dict(os.environ, {"TMPDIR": str(third_repo)}), \
                unittest.mock.patch.object(census.dispatch, "find_cli", return_value="codex"), \
                unittest.mock.patch.object(census.tempfile, "gettempdir",
                                           side_effect=lambda: gettemp_calls.append(1) or str(third_repo)), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err := io.StringIO()):
            self.assertEqual(census.main(["--json", "--rebuild-ledger", str(self.live)]), 2)
        self.assertEqual(gettemp_calls, [])
        self.assertIn("Git worktree", err.getvalue())

        # 2. Rebuilding an already-classified chain replaces prior Class: lines cleanly without dual-class conflict.
        comp = "## Gap list\n\n1. **open, P2.** Bug.\n   Class: old-name"
        rec1 = "1. **open, P2.** Bug.\n   Class: old-name"
        rec2 = "1. **open, P2.** Bug.\n   Class: old-name"
        rec3 = "1. **open, P2.** Bug.\n   Class: old-name"
        _write_classified_chain(self.live, self.plan_sha, comp, [
            (self.plan_sha, rec1, "P2", "gaps", ""),
            (self.plan_sha, rec2, "P2", "gaps", ""),
            (self.plan_sha, rec3, "P2", "gaps", ""),
        ])

        def reassign_run(argv, stdin_text, timeout, out_paths):
            out_paths[1].write_text(json.dumps({
                "p1-f1": "new-name", "p2-f1": "new-name", "p3-f1": "new-name", "p4-f1": "new-name",
            }), encoding="utf-8")
            return 0, None

        out_re = io.StringIO()
        with unittest.mock.patch.object(census.dispatch, "find_cli", return_value="codex"), \
                unittest.mock.patch.object(census.dispatch, "run", reassign_run), \
                contextlib.redirect_stdout(out_re):
            self.assertEqual(census.main(["--json", "--rebuild-ledger", str(self.live)]), 0)
        re_data = json.loads(out_re.getvalue())["rebuilds"][0]
        self.assertEqual(list(re_data["classes"].keys()), ["new-name"])
        self.assertEqual(re_data["replay"]["redesign_at"], "reconciliation 2")
        self.assertEqual(re_data["replay"]["cap_stop_at"], "reconciliation 3")

        # 3. Peer heading after ## Gap list stops extraction (does not include trailing ## Notes example).
        comp_notes = (
            "## Gap list\n\n1. **open, P2.** Real gap.\n\n"
            "## Notes\n\n1. **open, P2.** Example outside gap list.\n\nHIGHEST: P2\nCOMPLETION: gaps"
        )
        items = census._extract_pass_findings(comp_notes, "completion", ["P1", "P2"], 1)
        self.assertEqual([i["id"] for i in items], ["p1-f1"])

        # 4. Unlabelled blocking pass (HIGHEST: P2 with prose only, no labelled finding) is refused with exit 2.
        self.live.unlink()
        dispatch.record_completion(self.live, reply("plan", "Plan holds.", "none", "complete"),
                                   "2026-12-01T10:00:00Z", unclass_sha, kind="plan")
        dispatch.record(self.live, reply("round", "Clean.", "none", "approve"),
                        "2026-12-01T10:05:00Z", unclass_sha)
        dispatch.record_completion(
            self.live,
            reply("completion", "Prose describing a blocker with no label.", "P2", "gaps"),
            "2026-12-01T10:10:00Z", unclass_sha,
        )
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err_unlab := io.StringIO()):
            self.assertEqual(census.main(["--json", "--rebuild-ledger", str(self.live)]), 2)
        self.assertIn("no recognizable finding label", err_unlab.getvalue())

        # 5. Post-allocation scratch write failure (prompt.md.tmp write_text raises OSError) cleans up allocated dir.
        self.live.unlink()
        write_chain(self.live, reconciliations=1, plan_sha=unclass_sha, blocking=("1. **P2.** A.",))
        allocated = []
        real_mkdtemp = census.tempfile.mkdtemp
        real_write_text = Path.write_text

        def track_mkdtemp(*args, **kwargs):
            d = real_mkdtemp(*args, **kwargs)
            allocated.append(Path(d))
            return d

        def fail_prompt_write(p, *args, **kwargs):
            if p.name == "prompt.md.tmp":
                raise OSError("disk full on prompt write")
            return real_write_text(p, *args, **kwargs)

        with unittest.mock.patch.object(census.tempfile, "mkdtemp", track_mkdtemp), \
                unittest.mock.patch.object(Path, "write_text", fail_prompt_write), \
                unittest.mock.patch.object(census.dispatch, "find_cli", return_value="codex"), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err_w := io.StringIO()):
            self.assertEqual(census.main(["--json", "--rebuild-ledger", str(self.live)]), 2)
        self.assertIn("disk full on prompt write", err_w.getvalue())
        self.assertEqual(len(allocated), 1)
        self.assertFalse(allocated[0].exists())

        # 6. When OS temp dirs are unavailable/unwritable while cwd is inside a checkout, zero file-create attempts
        # occur inside the checkout and tempfile.gettempdir() is never called (no cwd fallback probe).
        attempted_dirs = []

        def fail_mkdtemp(*args, **kwargs):
            d = kwargs.get("dir")
            attempted_dirs.append(Path(d).resolve() if d else None)
            raise OSError("read-only temp fs")

        clean_env = {k: v for k, v in os.environ.items() if k not in ("TMPDIR", "TEMP", "TMP", "LOCALAPPDATA")}
        old_cwd = os.getcwd()
        try:
            os.chdir(self.root)
            with unittest.mock.patch.dict(os.environ, clean_env, clear=True), \
                    unittest.mock.patch.object(census.tempfile, "gettempdir",
                                               side_effect=AssertionError("gettempdir must not be called")), \
                    unittest.mock.patch.object(census.tempfile, "mkdtemp", fail_mkdtemp), \
                    unittest.mock.patch.object(census.dispatch, "find_cli", return_value="codex"), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err_no_tmp := io.StringIO()):
                self.assertEqual(census.main(["--json", "--rebuild-ledger", str(self.live)]), 2)
        finally:
            os.chdir(old_cwd)
        self.assertIn("no writable temporary directory outside repositories", err_no_tmp.getvalue())
        repo_res = self.root.resolve()
        for d in attempted_dirs:
            self.assertIsNotNone(d)
            self.assertFalse(d == repo_res or d.is_relative_to(repo_res))


if __name__ == "__main__":
    unittest.main()
