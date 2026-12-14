"""The finding ledger (D00 T05 §2): under a pin with `finding_classes` every blocking finding of a completion or
reconciliation names its class, the dispatcher derives the ledger from the findings file alone, shows it to each
reconciliation and refuses a reply the ledger cannot follow; `--ledger` prints it and writes nothing."""
import hashlib
import importlib.util
from pathlib import Path
import unittest

from test_three_pass import LENSES, PIN, ThreePass

CLASSES_PIN = PIN.replace('pass_cap = 5\n', 'pass_cap = 9\nblocking = ["P1", "P2"]\nfinding_classes = true\n')
assert 'finding_classes = true' in CLASSES_PIN
P1_ONLY_PIN = CLASSES_PIN.replace('blocking = ["P1", "P2"]', 'blocking = ["P1"]')


def say(kind, body, top, gaps=True):
    lines = [f"LENS {name}: {'findings' if gaps else 'clean'}" for name in LENSES[kind]] + [f"HIGHEST: {top}"]
    return "\n".join([body, *lines, f"{kind.upper()}: {'gaps' if gaps else 'complete'}"])


COMPLETION = "\n".join(["## Part 1", "1. **P2.** The matcher drops an indented rule.", "## Gap list",
                        "1. **P2.** The matcher drops an indented rule.", "   Class: ignore-matcher",
                        "2. **P2.** The report omits a refusal.", "   Class: `report-refusal`",
                        "3. **P3.** A comment is stale."])


def tree(root):
    h = hashlib.sha256()
    for p in sorted(Path(root).rglob("*")):
        h.update(p.relative_to(root).as_posix().encode())
        if p.is_file():
            h.update(p.read_bytes())
    return h.hexdigest()


class Pure(unittest.TestCase):
    """The reading and the ledger as functions of the reply and the findings file."""

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("review_dispatch_for_ledger",
                                                      Path(__file__).resolve().parents[1] / "review-dispatch.py")
        cls.dispatch = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.dispatch)

    def test_items_read_the_gap_list_once_with_one_class_each(self):
        items = self.dispatch.finding_items(COMPLETION, "completion")
        self.assertEqual([(i["number"], i["state"], i["severity"], i["classes"]) for i in items],
                         [(1, "open", "P2", ["ignore-matcher"]), (2, "open", "P2", ["report-refusal"]),
                          (3, "open", "P3", [])])

    def test_an_item_with_two_classes_or_a_malformed_one_is_a_problem(self):
        two = self.dispatch.finding_items("1. **P2.** A.\n   Class: a\n   Class: b", "round")[0]
        bad = self.dispatch.finding_items("1. **P2.** A.\n   Class: Not_A_Slug", "round")[0]
        same = self.dispatch.finding_items("1. **P2.** A.\n   Class: a\n   Class: a", "round")[0]
        self.assertIn("names 2 classes", self.dispatch.item_class(two)[1])
        self.assertIn("no valid class", self.dispatch.item_class(bad)[1])
        self.assertEqual(self.dispatch.item_class(same), ("a", None))

    def test_problems_name_a_missing_class_an_unaccounted_one_and_an_unknown_closure(self):
        levels = ["P1", "P2"]
        ledger = {"passes": [], "classes": {"held": {"state": "open", "open_in": ["completion"], "reopened": 0,
                                                     "closed_at": None}}}
        problems = self.dispatch.class_problems("1. **open, P2.** A.\n2. **closed.** B.\n   Class: ghost", "reconciliation",
                                                levels, ledger)
        self.assertEqual(problems, ["item 1 (P2) has no Class line", "item 2 closes class ghost, which the ledger "
                                    "does not hold", "the ledger's open class held not reported closed or open"])
        # a P3 and a classless closure of a gap from before classes are accepted
        self.assertEqual(self.dispatch.class_problems("1. **P3.** A.\n2. **closed.** B.", "reconciliation", levels,
                                                      self.dispatch.empty_ledger()), [])


    def test_a_class_in_prose_or_quoted_output_is_not_read(self):
        quoted = "## Gap list\n1. **P2.** Example\n   Evidence: the output contains Class: example only"
        self.assertEqual(self.dispatch.class_problems(quoted, "completion", ["P2"], self.dispatch.empty_ledger()),
                         ["item 1 (P2) has no Class line"])

    def test_a_completion_counts_its_gap_list_section_only(self):
        reply = "## Gap list\n1. **P2.** A.\n   Class: a\n## Notes\n1. **P1.** Example evidence."
        self.assertEqual([i["number"] for i in self.dispatch.finding_items(reply, "completion")], [1])
        self.assertEqual(self.dispatch.finding_items("1. **P1.** Outside.", "completion"), [])
        self.assertEqual(self.dispatch.class_problems("1. **P1.** Outside.\nHIGHEST: P1", "completion", ["P1"],
                                                      self.dispatch.empty_ledger()),
                         ["no ## Gap list heading for its blocking findings"])

    def test_a_blocking_highest_needs_a_tracked_item(self):
        levels, empty = ["P1", "P2"], self.dispatch.empty_ledger()
        fenced = "1. **P2.** a.\n```\n## Gap list\n```\nHIGHEST: P2"
        self.assertEqual(self.dispatch.class_problems(fenced, "completion", levels, empty),
                         ["no ## Gap list heading for its blocking findings"])  # the fenced heading is an example
        self.assertEqual(self.dispatch.class_problems("## Gap list\nHIGHEST: P2", "completion", levels, empty),
                         ["no gap list item at its HIGHEST P2"])
        self.assertEqual(self.dispatch.class_problems("No label here.\nHIGHEST: P1", "reconciliation", levels, empty),
                         ["no tracked item at its HIGHEST P1"])
        # reconciliation 1: a lesser gap in the list does not stand for a worse finding left out of it
        # reconciliation 2: a blocking item in the list under a lesser HIGHEST would close the section with it open
        listed = "## Gap list\n1. **P1.** open.\n   Class: x\nHIGHEST: none"
        self.assertEqual(self.dispatch.class_problems(listed, "completion", levels, empty),
                         ["the gap list items' worst is P1, not its HIGHEST none"])
        # reconciliation 3: levels need not be contiguous, a blocking P3 under ["P1", "P3"] counts too
        gapped = "## Gap list\n1. **P2.** a.\n   Class: x\n2. **P3.** b.\n   Class: y\nHIGHEST: none"
        self.assertEqual(self.dispatch.class_problems(gapped, "completion", ["P1", "P3"], empty),
                         ["the gap list items' worst is P2, not its HIGHEST none"])
        # reconciliation 5: an accurate HIGHEST P2 under ["P1", "P3"] with a listed P3 and a complete verdict
        accurate = "## Gap list\n1. **P2.** a.\n   Class: x\n2. **P3.** b.\n   Class: y\nHIGHEST: P2\nCOMPLETION: complete"
        self.assertEqual(self.dispatch.class_problems(accurate, "completion", ["P1", "P3"], empty),
                         ["a tracked open item at a blocking level under COMPLETION: complete"])
        hidden = "## Part 1\n1. **P1.** worse.\n## Gap list\n1. **P2.** lesser.\n   Class: stale-display\nHIGHEST: P1"
        self.assertEqual(self.dispatch.class_problems(hidden, "completion", levels, empty),
                         ["the gap list items' worst is P2, not its HIGHEST P1"])
        self.assertEqual(self.dispatch.class_problems("## Gap list\n1. **P2.** a.\n   Class: a\nHIGHEST: P2",
                                                      "completion", levels, empty), [])

    def test_one_open_item_keeps_its_class_open_in_either_order(self):
        for body in ("1. **closed.** a.\n   Class: x\n2. **open, P2.** b.\n   Class: x",
                     "1. **open, P2.** b.\n   Class: x\n2. **closed.** a.\n   Class: x"):
            with self.subTest(body=body):
                found = {"plans": [], "rounds": [], "completions": [], "reconciliations": []}
                entry = {"reviewer": "sol", "model": "m", "cli": "codex", "writer": "claude", "candidate": "1" * 40,
                         "review": body + "\nLENS a: findings\nHIGHEST: P2\nRECONCILIATION: gaps"}
                original = self.dispatch.returned_one_pass
                self.dispatch.returned_one_pass = lambda e, k: True
                try:
                    found["reconciliations"].append(entry)
                    ledger = self.dispatch.ledger_from_findings(found, ["P1", "P2"])
                finally:
                    self.dispatch.returned_one_pass = original
                self.assertEqual(ledger["classes"]["x"]["state"], "open")


class Dispatched(ThreePass):
    """The whole chain through the command line with a fake reviewer."""

    def setUp(self):
        super().setUp()
        self.base = self.commit("classes pin", {".conclave/reviewers.toml": CLASSES_PIN})

    def chain_to_completion(self, body=COMPLETION):
        self.ok("plan", self.base)
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        self.ok("round", built)
        self.ok("completion", built, say=say("completion", body, "P2"))
        return built

    def prompt_of_last_call(self):
        return self.calls()[-1]["stdin"]

    def test_the_rule_names_the_pins_levels_and_reconciliation_sees_the_ledger(self):
        built = self.chain_to_completion()
        completion_prompt = self.calls()[-1]["stdin"]
        self.assertIn("## Finding classes (asked for by scripts/review-dispatch.py)", completion_prompt)
        self.assertIn("at P1 or P2 one line `Class: <slug>`", completion_prompt)
        self.assertNotIn("## Finding ledger", completion_prompt)
        repaired = self.commit("repair", {"src/app/a.py": "x = 2\n"})
        self.resolve(repaired)
        body = "1. **closed.** Fixed.\n   Class: ignore-matcher\n2. **open, P2.** Still there.\n   Class: report-refusal"
        result, summary = self.run_pass("reconciliation", repaired, say=say("reconciliation", body, "P2"))
        self.assertEqual(result.returncode, 0, result.stderr)
        sent = self.prompt_of_last_call()
        self.assertIn("## Finding ledger (from scripts/review-dispatch.py)", sent)
        self.assertIn("- `ignore-matcher`: open; open in completion", sent)
        self.assertIn("- `report-refusal`: open; open in completion", sent)
        ledger = self.module().build_ledger(self.record.read_text(encoding="utf-8"), ["P1", "P2"])
        self.assertEqual(ledger["classes"]["ignore-matcher"]["closed_at"], {"pass": "reconciliation 1",
                                                                            "candidate": repaired})
        self.assertEqual(ledger["classes"]["report-refusal"]["open_in"], ["completion", "reconciliation 1"])

    def test_a_reply_without_a_class_is_incomplete_and_counts_for_nothing(self):
        built = self.chain_to_completion()
        repaired = self.commit("repair", {"src/app/a.py": "x = 2\n"})
        self.resolve(repaired)
        missing = "1. **closed.** Fixed.\n   Class: ignore-matcher\n2. **open, P2.** New gap."
        result, summary = self.run_pass("reconciliation", repaired, say=say("reconciliation", missing, "P2"))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("item 2 (P2) has no Class line", summary["failover"][0]["reason"])
        self.assertIn("report-refusal not reported closed or open", summary["failover"][0]["reason"])
        ledger = self.module().build_ledger(self.record.read_text(encoding="utf-8"), ["P1", "P2"])
        self.assertEqual(ledger["passes"], [{"pass": "completion", "candidate": built}])  # the attempt adds nothing
        self.assertIn("New gap.", self.record.read_text(encoding="utf-8"))  # the reviewer's text is kept

    def test_reopen_and_downgrade_are_recorded(self):
        self.chain_to_completion()
        for n, body in enumerate(["1. **closed.** a.\n   Class: ignore-matcher\n2. **open, P2.** b.\n   Class: report-refusal",
                                  "1. **open, P2.** back.\n   Class: ignore-matcher\n2. **open, P3.** minor.\n"
                                  "   Class: report-refusal"], 1):
            repaired = self.commit(f"repair {n}", {"src/app/a.py": f"x = {n + 2}\n"})
            self.resolve(repaired)
            result, _ = self.run_pass("reconciliation", repaired, say=say("reconciliation", body, "P2"))
            self.assertEqual(result.returncode, 0, result.stderr)
        classes = self.module().build_ledger(self.record.read_text(encoding="utf-8"), ["P1", "P2"])["classes"]
        self.assertEqual((classes["ignore-matcher"]["state"], classes["ignore-matcher"]["reopened"]), ("open", 1))
        self.assertEqual(classes["report-refusal"]["state"], "below")

    def test_ledger_of_a_kept_chain_reads_its_own_plan_candidates_pin(self):
        self.chain_to_completion()
        kept = self.record.with_name(self.record.stem + "-chain1.md")
        self.record.rename(kept)
        self.commit("working pin narrows", {".conclave/reviewers.toml": CLASSES_PIN.replace('["P1", "P2"]', '["P1"]')})
        result, _ = self.dispatch("--ledger", str(kept))
        self.assertIn("- `ignore-matcher`: open; open in completion", result.stdout)

    def test_a_first_ledger_call_in_a_fresh_install_writes_nothing(self):
        self.chain_to_completion()
        for cache in self.repo.rglob("__pycache__"):
            for f in cache.iterdir():
                f.unlink()
            cache.rmdir()
        before = tree(self.repo)
        env = {k: v for k, v in self.dispatch_env().items()}
        env.pop("PYTHONDONTWRITEBYTECODE", None)
        done = __import__("subprocess").run([__import__("sys").executable, str(self.repo / "scripts/review-dispatch.py"),
                                             "--ledger", str(self.record)], capture_output=True, text=True, env=env,
                                            cwd=str(self.repo), timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(tree(self.repo), before)

    def test_a_closure_of_an_unknown_class_is_incomplete_and_a_legacy_one_is_accepted(self):
        built = self.chain_to_completion()
        repaired = self.commit("repair", {"src/app/a.py": "x = 2\n"})
        self.resolve(repaired)
        unknown = ("1. **closed.** a.\n   Class: ghost\n2. **open, P2.** b.\n   Class: report-refusal\n"
                   "3. **closed.** c.\n   Class: ignore-matcher")
        result, summary = self.run_pass("reconciliation", repaired, say=say("reconciliation", unknown, "P2"))
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("item 1 closes class ghost, which the ledger does not hold", summary["failover"][0]["reason"])
        self.assertIn("Class: ghost", self.record.read_text(encoding="utf-8"))  # the reply is kept as an attempt
        legacy = ("1. **closed.** an old gap from before classes.\n2. **open, P2.** b.\n   Class: report-refusal\n"
                  "3. **closed.** c.\n   Class: ignore-matcher")
        result, summary = self.run_pass("reconciliation", repaired, say=say("reconciliation", legacy, "P2"))
        self.assertEqual(result.returncode, 0, result.stderr)
        ledger = self.module().build_ledger(self.record.read_text(encoding="utf-8"), ["P1", "P2"])
        self.assertEqual([p["pass"] for p in ledger["passes"]], ["completion", "reconciliation 1"])
        self.assertEqual(sorted(ledger["classes"]), ["ignore-matcher", "report-refusal"])

    def test_ledger_of_a_chain_without_classes_is_unclassified(self):
        self.base = self.commit("plain pin", {".conclave/reviewers.toml": PIN.replace("pass_cap = 5", "pass_cap = 9")})
        self.chain_to_completion(body="## Gap list\n1. **P2.** a.\n   Class: x")
        self.commit("classes on later", {".conclave/reviewers.toml": CLASSES_PIN})
        result, _ = self.dispatch("--ledger", str(self.record))
        self.assertEqual(result.stdout.strip(), "unclassified: this chain's pin does not set finding_classes")

    def test_ledger_refuses_when_the_chains_own_pin_cannot_be_read(self):
        self.chain_to_completion()
        text = self.record.read_text(encoding="utf-8")
        plan = self.module().read_findings(text)["plans"][0]["candidate"]
        self.record.write_text(text.replace(plan, "f" * 40), encoding="utf-8")  # a plan commit this history lacks
        result, _ = self.dispatch("--ledger", str(self.record))
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot be read here", result.stderr)

    def test_ledger_command_prints_and_writes_nothing(self):
        self.chain_to_completion()
        before = tree(self.repo)
        result, _ = self.dispatch("--ledger", str(self.record))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("- `ignore-matcher`: open; open in completion", result.stdout)
        self.assertEqual(tree(self.repo), before)

    def test_without_the_key_no_rule_and_no_check(self):
        self.base = self.commit("plain pin", {".conclave/reviewers.toml": PIN.replace("pass_cap = 5", "pass_cap = 9")})
        self.chain_to_completion(body="## Gap list\n1. **P2.** No class here.")
        self.assertNotIn("## Finding classes", self.calls()[-1]["stdin"])

    def test_a_p1_only_pin_asks_for_p1(self):
        self.base = self.commit("p1 pin", {".conclave/reviewers.toml": P1_ONLY_PIN})
        self.chain_to_completion(body="## Gap list\n1. **P2.** Below the levels, no class needed.")
        self.assertIn("at P1 one line `Class: <slug>`", self.calls()[-1]["stdin"])

    def test_nested_numbered_steps_keep_class_attached_to_parent_finding(self):
        m = self.module()
        review = (
            "## Part 1\n"
            "1. **P3.** (out-of-model) summary before gap list.\n"
            "wrapped continuation at column zero.\n"
            "   ## Gap list\n\n"
            "## Gap list\n"
            "1. **P2.** Wrong result on retry.\n"
            "   ## Evidence\n"
            "   ## Gap list\n"
            "   1. Open the receipt.\n"
            "   2. **Inspect the closed receipt**.\n"
            "   3. P2 is the expected grade.\n"
            "   4. P2: verify that the dispatcher refuses the receipt.\n"
            "   Class: wrong-result\n"
            "        ## Gap list\n"
            "2. **P3.** (out-of-model) FIFO handling.\n\n"
            "## Notes\n"
            "1. **P3.** (out-of-model) repeated summary in trailing notes.\n"
            "wrapped paragraph continuation at the left margin.\n"
            "   ## Gap list\n"
            "HIGHEST: P2\n"
            "COMPLETION: gaps\n"
        )
        self.assertEqual(m.class_problems(review, "completion", ("P1", "P2"), m.empty_ledger()), [])
        items = m.finding_items(review, "completion")
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["classes"], ["wrong-result"])
        self.assertEqual(items[1]["severity"], "P3")

        # A left-margin blockquote ends a prior list so a 3-space `## Gap list` is a peer heading, and a tab after
        # `1.` places its content at column 4 under CommonMark tab stops so a 3-space `2. **P3.**` is a peer finding.
        tab_and_quote = (
            "## Part 1\n"
            "1. Summary line.\n"
            "> Quoted context that terminates the summary list.\n"
            "   ## Gap list\n"
            "1.\t**P2.** Tab-separated finding.\n"
            "   Class: tab-stop\n"
            "   2. **P3.** (out-of-model) FIFO.\n"
            "HIGHEST: P2\n"
            "COMPLETION: gaps\n"
        )
        self.assertEqual(m.class_problems(tab_and_quote, "completion", ("P1", "P2"), m.empty_ledger()), [])
        tq_items = m.finding_items(tab_and_quote, "completion")
        self.assertEqual([(it["number"], it["severity"]) for it in tq_items], [(1, "P2"), (2, "P3")])
        self.assertEqual(tq_items[0]["classes"], ["tab-stop"])

        # Left-margin thematic breaks (`- - -`), fenced blocks, and CommonMark §4.6 HTML blocks (Types 1 to 6,
        # including `<pre>`, comments, and block tags) terminate prior lists and skip quoted headings/items through
        # their end conditions both before `## Gap list` and between peer findings inside `## Gap list`.
        for sep in (
            "- - -",
            "```\nexample\n```",
            "<!-- reviewer note -->",
            "<!--\n## Gap list\n-->",
            "<pre>\n## Gap list\n1. Example step.\n</pre>\n",
            "<div>\n## Gap list\n</div>\n",
            "\n<code>\n## Gap list\n</code>\n",
        ):
            with self.subTest(sep=sep):
                sep_review = (
                    "## Part 1\n"
                    "1. Summary line.\n"
                    f"{sep}\n"
                    "   ## Gap list\n"
                    "1. **P2.** First finding.\n"
                    "   Class: sep-boundary\n"
                    f"{sep}\n"
                    "   2. **P3.** (out-of-model) FIFO.\n"
                    "HIGHEST: P2\n"
                    "COMPLETION: gaps\n"
                )
                self.assertEqual(m.class_problems(sep_review, "completion", ("P1", "P2"), m.empty_ledger()), [])
                sep_items = m.finding_items(sep_review, "completion")
                self.assertEqual([(it["number"], it["severity"]) for it in sep_items], [(1, "P2"), (2, "P3")])
                self.assertEqual(sep_items[0]["classes"], ["sep-boundary"])

        # An HTML block nested inside finding 1 (`   <div>Diagnostic</div>`) ends when the next peer finding dedents
        # out of finding 1's list container, even without an intervening blank line.
        nested_html = (
            "## Gap list\n"
            "1. **P2.** First finding.\n"
            "   Class: nested-html\n"
            "   <div>Diagnostic</div>\n"
            "2. **P3.** (out-of-model) FIFO.\n"
            "HIGHEST: P2\n"
            "COMPLETION: gaps\n"
        )
        self.assertEqual(m.class_problems(nested_html, "completion", ("P1", "P2"), m.empty_ledger()), [])
        nh_items = m.finding_items(nested_html, "completion")
        self.assertEqual([(it["number"], it["severity"]) for it in nh_items], [(1, "P2"), (2, "P3")])
        self.assertEqual(nh_items[0]["classes"], ["nested-html"])

        # Setext heading before Type 7 `<code>`, dedent from nested `<div>` directly into Type 7 `<code>`, and a
        # 4-space closing fence inside a 3-space-content finding before `(out-of-model)` all stay accurate.
        setext_and_fence = (
            "Example\n"
            "=======\n"
            "<code>\n"
            "## Gap list\n"
            "</code>\n\n"
            "## Gap list\n"
            "1. **P2.** First finding.\n"
            "   Class: setext-fence\n"
            "   <div>Diagnostic</div>\n"
            "<code>\n"
            "1. Example.\n"
            "</code>\n\n"
            "   2. **P3.** (out-of-model) Peer after dedent.\n"
            "3. **P3.** Fenced evidence finding.\n"
            "   ```\n"
            "   quoted\n"
            "    ```\n"
            "   Path: (out-of-model) FIFO.\n"
            "HIGHEST: P2\n"
            "COMPLETION: gaps\n"
        )
        self.assertEqual(m.class_problems(setext_and_fence, "completion", ("P1", "P2"), m.empty_ledger()), [])
        sf_items = m.finding_items(setext_and_fence, "completion")
        self.assertEqual([(it["number"], it["severity"]) for it in sf_items], [(1, "P2"), (2, "P3"), (3, "P3")])
        self.assertEqual(sf_items[0]["classes"], ["setext-fence"])
        self.assertIn("Path: (out-of-model) FIFO.", "\n".join(sf_items[2]["lines"]))

        # Bare `-` bullet containing `  ## Gap list`, nested bullet containing a 5-col/7-col fence before
        # `Path: (out-of-model)`, and a trailing Setext `Notes\n-----` heading ending the gap list.
        container_stack = (
            "## Part 1\n"
            "-\n"
            "  ## Gap list\n\n"
            "## Gap list\n"
            "1. **P3.** Nested bullet fence.\n"
            "   - Diagnostic:\n"
            "     ```\n"
            "     quoted\n"
            "       ```\n"
            "   Path: (out-of-model) FIFO.\n\n"
            "Notes\n"
            "-----\n"
            "1. **P3.** (out-of-model) Trailing note item that must not be extracted.\n"
            "HIGHEST: P3\n"
            "COMPLETION: gaps\n"
        )
        cs_items = m.finding_items(container_stack, "completion")
        self.assertEqual([(it["number"], it["severity"]) for it in cs_items], [(1, "P3")])
        self.assertIn("Path: (out-of-model) FIFO.", "\n".join(cs_items[0]["lines"]))

        # ATX closing hashes (`## Gap list ##`), nested Setext underline (`   Evidence\n   ---`) inside finding 1,
        # and nested thematic break (`   ***`) inside finding 2 all preserve every finding, class, and filing tag.
        nested_setext_and_hr = (
            "## Part 1\n"
            "1. **P3.** (out-of-model) Summary mention only.\n\n"
            "## Gap list ##\n"
            "1. **P2.** First finding.\n"
            "   Evidence\n"
            "   ---\n"
            "   Class: nested-setext\n"
            "2. **P3.** Second finding.\n\n"
            "   ***\n\n"
            "   Path: (out-of-model) FIFO.\n"
            "HIGHEST: P2\n"
            "COMPLETION: gaps\n"
        )
        self.assertEqual(m.class_problems(nested_setext_and_hr, "completion", ("P1", "P2"), m.empty_ledger()), [])
        nsh_items = m.finding_items(nested_setext_and_hr, "completion")
        self.assertEqual([(it["number"], it["severity"]) for it in nsh_items], [(1, "P2"), (2, "P3")])
        self.assertEqual(nsh_items[0]["classes"], ["nested-setext"])
        self.assertIn("Path: (out-of-model) FIFO.", "\n".join(nsh_items[1]["lines"]))

        # A left-margin `---` immediately after finding 1 is a thematic break (not a Setext underline of finding 1)
        # so finding 2 is preserved, and a nested ATX heading (`   ### Path (out-of-model)`) stays in finding 2's body.
        hr_and_nested_heading = (
            "## Gap list\n"
            "1. **P2.** First finding.\n"
            "   Class: hr-sep\n"
            "---\n"
            "2. **P3.** FIFO handling.\n"
            "   ### Path (out-of-model)\n"
            "   Details.\n"
            "HIGHEST: P2\n"
            "COMPLETION: gaps\n"
        )
        self.assertEqual(m.class_problems(hr_and_nested_heading, "completion", ("P1", "P2"), m.empty_ledger()), [])
        hnh_items = m.finding_items(hr_and_nested_heading, "completion")
        self.assertEqual([(it["number"], it["severity"]) for it in hnh_items], [(1, "P2"), (2, "P3")])
        self.assertEqual(hnh_items[0]["classes"], ["hr-sep"])
        self.assertIn("### Path (out-of-model)", "\n".join(hnh_items[1]["lines"]))

        # Link reference definition (with next-line title) before `---`, link title mentioning `(out-of-model)`
        # inside an in-model finding, empty `##` heading ending the gap list, and quoted
        # `   > ### Previous diagnosis (out-of-model)` inside an in-model finding.
        ref_empty_bq = (
            "## Gap list\n"
            "1. **P2.** First finding.\n"
            "   Class: ref-def\n\n"
            "[log]: https://example.com/log\n"
            '  "Build log"\n'
            "---\n"
            "2. **P3.** In-model wording defect.\n\n"
            "   [prev]: https://example.com/prev\n"
            '   "Previous diagnosis (out-of-model)"\n'
            "   > ### Previous diagnosis (out-of-model)\n"
            "   Fix the wording.\n"
            "3. **P3.** (out-of-model) FIFO.\n"
            "##\n"
            "1. **P3.** (out-of-model) Trailing note after empty heading.\n"
            "HIGHEST: P2\n"
            "COMPLETION: gaps\n"
        )
        self.assertEqual(m.class_problems(ref_empty_bq, "completion", ("P1", "P2"), m.empty_ledger()), [])
        reb_items = m.finding_items(ref_empty_bq, "completion")
        self.assertEqual([(it["number"], it["severity"]) for it in reb_items], [(1, "P2"), (2, "P3"), (3, "P3")])
        self.assertNotIn("(out-of-model)", "\n".join(reb_items[1]["lines"]))
        self.assertIn("(out-of-model)", "\n".join(reb_items[2]["lines"]))

        # An unterminated next-line link title inside finding 1 must stop at peer finding 2 rather than scanning
        # across finding 2 to a later quote.
        unterminated_title = (
            "## Gap list\n"
            "1. **P2.** First finding.\n"
            "   Class: unterminated-title\n\n"
            "   [log]: https://example.com/log\n"
            '   "Build log\n'
            '2. **P3.** (out-of-model) FIFO with trailing quote "\n'
            "HIGHEST: P2\n"
            "COMPLETION: gaps\n"
        )
        self.assertEqual(m.class_problems(unterminated_title, "completion", ("P1", "P2"), m.empty_ledger()), [])
        ut_items = m.finding_items(unterminated_title, "completion")
        self.assertEqual([(it["number"], it["severity"]) for it in ut_items], [(1, "P2"), (2, "P3")])
        self.assertIn("(out-of-model)", "\n".join(ut_items[1]["lines"]))

        # Bold `**Path:**` at column 0 continues a finding paragraph (not a `*` bullet), and `*Windows*` at column 0
        # continues a multiline link title (not a `*` bullet) so an in-model link title stays excluded.
        bold_and_italic_cont = (
            "## Gap list\n"
            "1. **P3.** FIFO handling.\n"
            "**Path:** (out-of-model) A FIFO replaces the file.\n"
            "2. **P3.** In-model wording.\n\n"
            "   [log]: https://example.com/log\n"
            '   "Prior diagnosis (out-of-model) on\n'
            '*Windows* only"\n'
            "HIGHEST: P3\n"
            "COMPLETION: gaps\n"
        )
        bi_items = m.finding_items(bold_and_italic_cont, "completion")
        self.assertEqual([(it["number"], it["severity"]) for it in bi_items], [(1, "P3"), (2, "P3")])
        self.assertIn("(out-of-model)", "\n".join(bi_items[0]["lines"]))
        self.assertNotIn("(out-of-model)", "\n".join(bi_items[1]["lines"]))


if __name__ == "__main__":
    unittest.main()
