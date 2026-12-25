"""scripts/review_pin.py: the pin's rules. Every key refuses a wrong value with a message naming the key, a rotation
pin means what it meant, and the three-pass lookups (lenses, caps, blocking, lens verdicts) answer from the pin."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import tomllib
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("review_pin_under_test", SCRIPTS / "review_pin.py")
review_pin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review_pin)

HEAD = textwrap.dedent('''\
    schema_version = 1

    [reviewers.astra]
    cli = "codex"
    model = "gpt-6.2-astra"
    effort = "medium"

    [routes]
    claude = ["astra"]
''')

ROTATION = HEAD + textwrap.dedent('''
    [schedule]
    severity_stop_after = 0

    [schedule.plan]
    effort = "medium"
    lenses = ["plan"]

    [schedule.completion]
    effort = "medium"

    [[schedule.rounds]]
    effort = "high"
    lenses = ["adversarial", "integration"]

    [[schedule.rounds]]
    effort = "low"
    lenses = ["adversarial"]

    [schedule.rotation]
    effort = "low"
    lenses = ["consistency", "design", "record"]

    [schedule.escalation]
    effort = "medium"
    lenses = ["adversarial"]
''')

THREE_PASS = HEAD + textwrap.dedent('''
    [schedule]
    policy = "three-pass"
    pass_cap = 45
    no_progress_cap = 3
    blocking = ["P1", "P2"]

    [schedule.lenses]
    concurrency = "On two or more CPUs, which lock or teardown order is wrong?"

    [schedule.plan]
    effort = "medium"
    lenses = ["plan"]

    [[schedule.rounds]]
    effort = "medium"
    lenses = ["adversarial", "integration", "quality"]

    [schedule.completion]
    effort = "medium"
    lenses = ["plan-delivery", "record"]

    [schedule.reconciliation]
    effort = "medium"
    lenses = ["adversarial", "plan-delivery", "record"]

    [[schedule.conditional]]
    lenses = ["concurrency"]
    passes = ["round", "reconciliation"]
    paths = ["src/kernel/", "include/kernel/"]

    [[schedule.conditional]]
    lenses = ["design"]
    passes = ["plan", "round"]
    paths = ["src/ui/"]
''')

# The three-pass pin as it was written before completion had lenses and before the optional keys existed.
EARLIER_THREE_PASS = HEAD + textwrap.dedent('''
    [schedule]
    policy = "three-pass"

    [schedule.plan]
    effort = "medium"
    lenses = ["plan"]

    [[schedule.rounds]]
    effort = "medium"
    lenses = ["adversarial", "plan-delivery", "record", "design"]

    [schedule.completion]
    effort = "medium"

    [schedule.reconciliation]
    effort = "medium"
    lenses = ["adversarial", "plan-delivery", "record"]
''')


def load(text):
    return review_pin.load_pin(data=text.encode("utf-8"))


class Cases(unittest.TestCase):
    def refuses(self, text, *needles):
        self.assertNotIn(text, (ROTATION, THREE_PASS, EARLIER_THREE_PASS), "the edit matched nothing")
        with self.assertRaises(review_pin.Refused) as refused:
            load(text)
        for needle in needles:
            self.assertIn(needle, str(refused.exception))


class Rotation(Cases):
    def test_a_rotation_pin_schedules_what_it_always_did(self):
        schedule = load(ROTATION)["schedule"]
        step = review_pin.scheduled
        self.assertEqual(step(schedule, "plan", [], False),
                         {"position": None, "effort": "medium", "lenses": ["plan"], "escalated": False})
        self.assertEqual(step(schedule, "completion", [], False),
                         {"position": None, "effort": "medium", "lenses": [], "escalated": False})
        self.assertEqual(step(schedule, "round", [], False),
                         {"position": 1, "effort": "high", "lenses": ["adversarial", "integration"],
                          "escalated": False})

        def returned(effort, top):
            return {"reviewer": "astra", "writer": "claude", "cli": "codex", "effort": effort,
                    "review": f"1. x\nHIGHEST: {top}\nOVERALL: needs-attention"}
        two = [returned("high", "P2"), returned("low", "P2")]
        self.assertEqual(step(schedule, "round", two, False)["lenses"], ["consistency"])
        # The design lens joins the rotation only for a section with a surface.
        three = two + [returned("low", "P2")]
        self.assertEqual(step(schedule, "round", three, False)["lenses"], ["record"])
        self.assertEqual(step(schedule, "round", three, True)["lenses"], ["design"])
        # A low-effort round that found a P1 is followed by the escalation step.
        escalated = step(schedule, "round", [returned("high", "P2"), returned("low", "P1")], False)
        self.assertEqual((escalated["effort"], escalated["lenses"], escalated["escalated"]),
                         ("medium", ["adversarial"], True))
        # An outage does not move the position.
        self.assertEqual(step(schedule, "round", [{"reviewer": None, "writer": "claude"}], False)["position"], 1)

    def test_a_rotation_schedule_takes_none_of_the_three_pass_keys(self):
        for key in ('pass_cap = 33', 'no_progress_cap = 3', 'blocking = ["P1"]'):
            with self.subTest(key=key):
                self.refuses(ROTATION.replace("severity_stop_after = 0", f"severity_stop_after = 0\n{key}"),
                             "[schedule] needs exactly", "severity_stop_after")
        self.refuses(ROTATION + '\n[schedule.reconciliation]\neffort = "low"\nlenses = ["record"]\n',
                     "[schedule] needs exactly")
        self.refuses(ROTATION + '\n[[schedule.conditional]]\nlenses = ["design"]\npasses = ["round"]\npaths = ["a/"]\n',
                     "[schedule] needs exactly")

    def test_an_unknown_policy_is_refused(self):
        self.refuses(ROTATION.replace("severity_stop_after = 0", 'policy = "rotation"\nseverity_stop_after = 0'),
                     "policy", "three-pass")
        self.refuses(THREE_PASS.replace('policy = "three-pass"', "policy = 3"), "policy")

    def test_effort_is_optional_on_reviewers_and_steps(self):
        bare = ROTATION.replace('effort = "medium"\n', "").replace('effort = "high"\n', "").replace('effort = "low"\n', "")
        self.assertNotIn("effort", bare)
        schedule = load(bare)["schedule"]
        self.assertIsNone(review_pin.scheduled(schedule, "plan", [], False)["effort"])
        self.assertIsNone(review_pin.scheduled(schedule, "round", [], False)["effort"])
        self.assertNotIn("effort", load(THREE_PASS.replace('effort = "medium"\n', ""))["reviewers"]["astra"])
        # A wrong one still refuses, naming where.
        self.refuses(ROTATION.replace('[schedule.plan]\neffort = "medium"', '[schedule.plan]\neffort = "extreme"'),
                     "[schedule] plan needs effort")
        self.refuses(ROTATION.replace('[schedule.plan]\neffort = "medium"', '[schedule.plan]\neffort = 3'),
                     "[schedule] plan needs effort")
        self.refuses(THREE_PASS.replace('[schedule.reconciliation]\neffort = "medium"',
                                        '[schedule.reconciliation]\neffort = "max"'),
                     "[schedule] reconciliation needs effort")
        self.refuses(HEAD.replace('effort = "medium"', 'effort = "extreme"'), "reviewer 'astra' needs effort")
        self.refuses(HEAD.replace('effort = "medium"', "effort = 5"), "reviewer 'astra' needs effort")


class ThreePass(Cases):
    def test_the_policy_needs_its_four_passes_and_exactly_one_round(self):
        schedule = load(THREE_PASS)["schedule"]
        self.assertEqual(schedule["policy"], review_pin.THREE_PASS)
        second = '\n[[schedule.rounds]]\neffort = "medium"\nlenses = ["optimization"]\n'
        self.refuses(THREE_PASS + second, "exactly one round in rounds")
        head, _, tail = THREE_PASS.partition("[schedule.reconciliation]")
        self.refuses(head + "[[schedule.conditional]]" + tail.partition("[[schedule.conditional]]")[2],
                     "needs exactly", "reconciliation")
        self.refuses(THREE_PASS.replace("pass_cap = 45", "pass_cap = 45\nseverity_stop_after = 0"), "needs exactly")
        self.refuses(THREE_PASS.replace('lenses = ["plan"]', 'lenses = ["vibes"]'), "[schedule] plan needs lenses")
        self.refuses(THREE_PASS.replace('lenses = ["plan"]', 'lenses = ["plan", "plan"]'), "distinct lenses")

    def test_the_earlier_three_pass_pin_still_loads(self):
        # A section keeps the pin it began under, so a pin from before completion lenses and the optional keys loads.
        schedule = load(EARLIER_THREE_PASS)["schedule"]
        self.assertEqual(review_pin.pass_cap(schedule), 33)
        self.assertIsNone(review_pin.no_progress_cap(schedule))
        self.assertEqual(review_pin.scheduled(schedule, "completion", [], False)["lenses"], [])
        self.assertTrue(all(review_pin.blocks(schedule, level) for level in ("P1", "P2", "P3", None)))
        # Without a conditional entry, --surface still decides the round's design lens.
        self.assertNotIn("design", review_pin.scheduled(schedule, "round", [], False)["lenses"])
        self.assertIn("design", review_pin.scheduled(schedule, "round", [], True)["lenses"])

    def test_a_lens_has_one_owner_among_plan_round_and_completion(self):
        both = THREE_PASS.replace('lenses = ["adversarial", "integration", "quality"]',
                                  'lenses = ["adversarial", "integration", "quality", "plan-delivery"]')
        self.refuses(both, "the lens plan-delivery is listed in both round and completion")
        self.refuses(THREE_PASS.replace('lenses = ["plan-delivery", "record"]', 'lenses = ["plan", "record"]'),
                     "the lens plan is listed in both plan and completion")
        # A conditional entry cannot hand an owned lens to another of the three passes (round 1 of D00 T01 §1).
        entry = '[[schedule.conditional]]\nlenses = ["design"]\npasses = ["plan", "round"]\npaths = ["src/ui/"]\n'
        self.assertIn(entry, THREE_PASS)
        for lens, passes, owner in (("plan", '["round"]', "plan"), ("quality", '["plan"]', "round"),
                                    ("record", '["round"]', "completion"), ("adversarial", '["completion"]', "round")):
            with self.subTest(lens=lens, passes=passes):
                moved = entry.replace('["design"]', f'["{lens}"]').replace('["plan", "round"]', passes)
                self.refuses(THREE_PASS.replace(entry, moved), f"the lens {lens}, which belongs to {owner}")
        # Reconciliation may be given an owned lens by path, as it may list one outright.
        given = entry.replace('["design"]', '["quality"]').replace('["plan", "round"]', '["reconciliation"]')
        schedule = load(THREE_PASS.replace(entry, given))["schedule"]
        self.assertIn("quality", review_pin.lenses_for(schedule, "reconciliation", ["src/ui/a.c"]))
        # Reconciliation repeats the round's and the completion's lenses in the fixture, and loads.
        reconciliation = load(THREE_PASS)["schedule"]["reconciliation"]["lenses"]
        self.assertEqual(reconciliation, ["adversarial", "plan-delivery", "record"])

    def test_a_conditional_entry_gives_the_round_its_surface_gated_design_by_path(self):
        # A pin that keeps `design` in the round for --surface could not also name it in a conditional entry, so a
        # `Surface: no` section that changed a UI file was reviewed without the lens.
        base = ["adversarial", "integration", "quality"]
        owned = THREE_PASS.replace('lenses = ["adversarial", "integration", "quality"]',
                                   'lenses = ["adversarial", "integration", "quality", "design"]')
        # The round owns it now, so the fixture's entry can no longer hand it to plan.
        self.refuses(owned, "gives the plan pass the lens design, which belongs to round")
        entry = 'lenses = ["design"]\npasses = ["plan", "round"]'
        both = owned.replace(entry, 'lenses = ["design"]\npasses = ["round", "reconciliation"]')
        schedule = load(both)["schedule"]
        self.assertEqual(review_pin.faults(data=both.encode("utf-8")), [])
        lenses = review_pin.lenses_for
        self.assertEqual(lenses(schedule, "round", ["src/app/x.c"], False), base)
        self.assertEqual(lenses(schedule, "round", ["src/app/x.c"], True), base + ["design"])
        self.assertEqual(lenses(schedule, "round", ["src/ui/a.c"], False), base + ["design"])
        self.assertEqual(lenses(schedule, "round", ["src/ui/a.c"], True), base + ["design"])
        self.assertEqual(review_pin.scheduled(schedule, "round", [], False, ["src/ui/a.c"])["lenses"],
                         base + ["design"])
        reconciliation = ["adversarial", "plan-delivery", "record"]
        self.assertEqual(lenses(schedule, "reconciliation", ["src/app/x.c"], True), reconciliation)
        self.assertEqual(lenses(schedule, "reconciliation", ["src/ui/a.c"], False), reconciliation + ["design"])
        # The plan review's counterpart is a built-in lens of its own, so the round keeps `design`.
        planned = both + '\n[[schedule.conditional]]\nlenses = ["design-plan"]\npasses = ["plan"]\npaths = ["src/ui/"]\n'
        self.assertEqual(lenses(load(planned)["schedule"], "plan", ["src/ui/a.c"]), ["plan", "design-plan"])
        self.assertEqual(lenses(load(planned)["schedule"], "plan", ["src/app/x.c"]), ["plan"])
        # Declaring `design-plan` under [schedule.lenses] is refused as a built-in; renaming it migrates cleanly.
        redeclared = both.replace('[schedule.lenses]\n', '[schedule.lenses]\ndesign-plan = "Custom UI plan?"\n', 1)
        self.refuses(redeclared, "'design-plan' is already a built-in")
        migrated = (
            both.replace('[schedule.lenses]\n', '[schedule.lenses]\nui-plan = "Custom UI plan?"\n', 1)
            + '\n[[schedule.conditional]]\nlenses = ["ui-plan"]\npasses = ["plan"]\npaths = ["src/ui/"]\n'
        )
        migrated_schedule = load(migrated)["schedule"]
        self.assertEqual(lenses(migrated_schedule, "plan", ["src/ui/a.c"]), ["plan", "ui-plan"])
        self.assertEqual(review_pin.lens_table(migrated_schedule)["ui-plan"], "Custom UI plan?")
        # Only the surface-gated lens: any other lens the round always has is still a repeat, and another pass's
        # lens is still another pass's.
        moved = 'lenses = ["design"]\npasses = ["round", "reconciliation"]'
        self.refuses(both.replace(moved, 'lenses = ["quality"]\npasses = ["round"]'),
                     "repeats the lens quality, which the round pass always has")
        self.refuses(both.replace(moved, 'lenses = ["design"]\npasses = ["completion"]'),
                     "gives the completion pass the lens design, which belongs to round")
        import re
        for name in ("design", "source-defect", "design-plan"):
            question = review_pin.LENSES[name]
            self.assertNotIn("design/SPEC.md", question, "a lens names no project's contract path")
            self.assertIsNone(re.search(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", question),
                              f"{name} question must not hardcode a project path: {question!r}")
        self.assertIn("Fidelity", review_pin.LENSES["design"])
        self.assertIn("Fidelity", review_pin.LENSES["source-defect"])

    def test_extra_lenses_are_declared_with_their_question(self):
        schedule = load(THREE_PASS)["schedule"]
        self.assertIn("concurrency", review_pin.lens_table(schedule))
        named = THREE_PASS.replace('lenses = ["adversarial", "integration", "quality"]',
                                   'lenses = ["adversarial", "integration", "quality", "bare-metal"]')
        self.refuses(named, "[schedule] round 1 needs lenses")
        declared = named.replace('concurrency = "On', 'bare-metal = "What fails on real hardware?"\nconcurrency = "On')
        self.assertIn("bare-metal", load(declared)["schedule"]["rounds"][0]["lenses"])
        line = 'concurrency = "On two or more CPUs, which lock or teardown order is wrong?"'
        for bad, needle in ((THREE_PASS.replace(line, "concurrency = 7"), "'concurrency' needs its question"),
                            (THREE_PASS.replace(line, 'concurrency = ""'), "'concurrency' needs its question"),
                            (THREE_PASS.replace(line, line + '\nBad_Name = "x"'), "'Bad_Name' is not a lens name"),
                            (THREE_PASS.replace(line, line + '\nquality = "Mine"'), "'quality' is already a built-in"),
                            (THREE_PASS.replace("[schedule.lenses]\n" + line, "").replace(
                                "blocking = [\"P1\", \"P2\"]", "blocking = [\"P1\", \"P2\"]\nlenses = 3"),
                             "[schedule.lenses] must be a table")):
            with self.subTest(needle=needle):
                self.refuses(bad, "[schedule.lenses]", needle)

    def test_conditional_lenses_join_only_a_named_pass_with_a_matching_path(self):
        schedule = load(THREE_PASS)["schedule"]
        base = ["adversarial", "integration", "quality"]
        lenses = review_pin.lenses_for
        self.assertEqual(lenses(schedule, "round"), base)
        self.assertEqual(lenses(schedule, "round", ["docs/a.md", "src/app/x.c"]), base)
        self.assertEqual(lenses(schedule, "round", ["src/kernel/sched.c"]), base + ["concurrency"])
        self.assertEqual(lenses(schedule, "round", ["src/ui/a.c", "include/kernel/x.h"]),
                         base + ["concurrency", "design"])
        # Named passes only: completion never takes them, plan takes design, reconciliation takes concurrency.
        self.assertEqual(lenses(schedule, "completion", ["src/kernel/sched.c", "src/ui/a.c"]),
                         ["plan-delivery", "record"])
        self.assertEqual(lenses(schedule, "plan", ["src/kernel/sched.c", "src/ui/a.c"]), ["plan", "design"])
        self.assertEqual(lenses(schedule, "reconciliation", ["src/kernel/sched.c", "src/ui/a.c"]),
                         ["adversarial", "plan-delivery", "record", "concurrency"])
        # `scheduled` is the same lookup, so the dispatcher and the stamp agree.
        self.assertEqual(review_pin.scheduled(schedule, "round", [], False, ["src/kernel/sched.c"])["lenses"],
                         base + ["concurrency"])

    def test_a_hidden_folder_is_a_path_prefix_like_any_other(self):
        hidden = THREE_PASS.replace('paths = ["src/ui/"]', 'paths = [".github/", ".conclave/reviewers.toml"]')
        schedule = load(hidden)["schedule"]
        self.assertIn("design", review_pin.lenses_for(schedule, "round", [".github/workflows/ci.yml"]))
        self.assertIn("design", review_pin.lenses_for(schedule, "plan", [".conclave/reviewers.toml"]))
        self.assertNotIn("design", review_pin.lenses_for(schedule, "round", ["github/x", "src/.github/x"]))

    def test_a_key_refusal_names_the_offending_key(self):
        self.refuses(THREE_PASS.replace("pass_cap = 45", "pass_cpa = 45"), "(unknown: pass_cpa)")
        head, _, tail = THREE_PASS.partition("[schedule.reconciliation]")
        self.refuses(head + "[[schedule.conditional]]" + tail.partition("[[schedule.conditional]]")[2],
                     "(missing: reconciliation)")
        self.refuses(ROTATION.replace("severity_stop_after = 0", "severity_stop = 0"),
                     "[schedule] needs exactly", "(unknown: severity_stop; missing: severity_stop_after)")
        self.refuses(THREE_PASS.replace('paths = ["src/ui/"]', 'path = ["src/ui/"]'),
                     "[[schedule.conditional]] entry 2", "(unknown: path; missing: paths)")
        self.refuses(THREE_PASS.replace('[schedule.plan]\neffort = "medium"', '[schedule.plan]\nefort = "medium"'),
                     "[schedule] plan needs", "(unknown: efort)")
        self.refuses(ROTATION.replace('[schedule.completion]\neffort = "medium"',
                                      '[schedule.completion]\neffort = "medium"\nlenses = ["record"]'),
                     "[schedule] completion needs only effort", "(unknown: lenses)")
        self.refuses(ROTATION.replace('[schedule.plan]\neffort = "medium"\nlenses = ["plan"]',
                                      '[schedule.plan]\neffort = "medium"'),
                     "[schedule] plan needs", "(missing: lenses)")

    def test_a_conditional_entry_refuses_each_wrong_value(self):
        entry = '[[schedule.conditional]]\nlenses = ["concurrency"]\npasses = ["round", "reconciliation"]\n' \
                'paths = ["src/kernel/", "include/kernel/"]\n'
        self.assertIn(entry, THREE_PASS)
        for old, new, needle in (
                ('lenses = ["concurrency"]', 'lenses = "concurrency"', "needs lenses"),
                ('lenses = ["concurrency"]', 'lenses = ["nope"]', "needs lenses"),
                ('lenses = ["concurrency"]', 'lenses = ["concurrency", "concurrency"]', "needs lenses"),
                ('lenses = ["concurrency"]', 'lenses = ["adversarial"]', "repeats the lens adversarial, which the round"),
                ('passes = ["round", "reconciliation"]', 'passes = ["rounds"]', "needs passes"),
                ('passes = ["round", "reconciliation"]', 'passes = ["round", "round"]', "needs passes"),
                ('passes = ["round", "reconciliation"]', 'passes = "round"', "needs passes"),
                ('passes = ["round", "reconciliation"]', "passes = []", "needs passes"),
                ('paths = ["src/kernel/", "include/kernel/"]', 'paths = ["/abs/"]', "needs paths"),
                ('paths = ["src/kernel/", "include/kernel/"]', 'paths = ["src/../etc/"]', "needs paths"),
                ('paths = ["src/kernel/", "include/kernel/"]', 'paths = ["./src/"]', "needs paths"),
                ('paths = ["src/kernel/", "include/kernel/"]', 'paths = ["C:/src/"]', "needs paths"),
                ('paths = ["src/kernel/", "include/kernel/"]', 'paths = ["src\\\\kernel"]', "needs paths"),
                ('paths = ["src/kernel/", "include/kernel/"]', 'paths = ["a/", "a/"]', "needs paths"),
                ('paths = ["src/kernel/", "include/kernel/"]', "paths = [3]", "needs paths"),
                ('paths = ["src/kernel/", "include/kernel/"]', "paths = []", "needs paths"),
                ('paths = ["src/kernel/", "include/kernel/"]', 'paths = ["a/"]\nwhen = "always"', "needs exactly")):
            with self.subTest(new=new):
                self.refuses(THREE_PASS.replace(entry, entry.replace(old, new)), "[[schedule.conditional]] entry 1",
                             needle)
        # A prefix that could never match a changed file is refused rather than silently ignored.
        for bad in ('paths = ["src//x/"]', 'paths = ["src/./"]', 'paths = ["/"]', 'paths = [" src/"]'):
            with self.subTest(bad=bad):
                self.refuses(THREE_PASS.replace(entry, entry.replace(
                    'paths = ["src/kernel/", "include/kernel/"]', bad)), "needs paths")
        self.refuses(THREE_PASS.partition("[[schedule.conditional]]")[0].replace(
            "pass_cap = 45", "pass_cap = 45\nconditional = 3"), "[[schedule.conditional]] must be an array")

    def test_blocking_names_the_levels_that_hold_the_stamp(self):
        schedule = load(THREE_PASS)["schedule"]
        self.assertTrue(review_pin.blocks(schedule, "P1"))
        self.assertTrue(review_pin.blocks(schedule, "P2"))
        self.assertFalse(review_pin.blocks(schedule, "P3"))
        self.assertFalse(review_pin.blocks(schedule, "none"))
        # A review that declared no HIGHEST line counts as P1.
        self.assertTrue(review_pin.blocks(schedule, None))
        only_p1 = load(THREE_PASS.replace('blocking = ["P1", "P2"]', 'blocking = ["P1"]'))["schedule"]
        self.assertFalse(review_pin.blocks(only_p1, "P2"))
        # Historical pins with non-contiguous blocking levels stay valid so replay and census never break.
        p1_p3 = load(THREE_PASS.replace('blocking = ["P1", "P2"]', 'blocking = ["P1", "P3"]'))["schedule"]
        self.assertTrue(review_pin.blocks(p1_p3, "P1"))
        self.assertFalse(review_pin.blocks(p1_p3, "P2"))
        self.assertTrue(review_pin.blocks(p1_p3, "P3"))
        for bad in ('blocking = ["P2", "P3"]', 'blocking = ["P1", "P4"]', 'blocking = ["P1", "P1"]',
                    'blocking = "P1"', "blocking = []", "blocking = [1]"):
            with self.subTest(bad=bad):
                self.refuses(THREE_PASS.replace('blocking = ["P1", "P2"]', bad), "[schedule] blocking needs")

    def test_declared_highest_reads_the_last_highest_line(self):
        self.assertEqual(review_pin.declared_highest("x\nHIGHEST: P2\nCOMPLETION: gaps"), "P2")
        self.assertEqual(review_pin.declared_highest("HIGHEST: P1\nlater\nHIGHEST: none\nOVERALL: approve"), "none")
        self.assertIsNone(review_pin.declared_highest("no line here"))

    def test_the_caps_come_from_the_pin(self):
        schedule = load(THREE_PASS)["schedule"]
        self.assertEqual(review_pin.pass_cap(schedule), 45)
        self.assertEqual(review_pin.no_progress_cap(schedule), 3)
        without = load(THREE_PASS.replace("pass_cap = 45\n", "").replace("no_progress_cap = 3\n", ""))["schedule"]
        self.assertEqual(review_pin.pass_cap(without), 33)
        self.assertIsNone(review_pin.no_progress_cap(without))
        for bad in ("pass_cap = true", "pass_cap = 2", "pass_cap = 1000", 'pass_cap = "33"', "pass_cap = 3.0"):
            with self.subTest(bad=bad):
                self.refuses(THREE_PASS.replace("pass_cap = 45", bad).replace("no_progress_cap = 3\n", ""),
                             "[schedule] pass_cap needs")
        self.assertEqual(review_pin.at_cap(without), "ship")
        holding = load(THREE_PASS.replace("pass_cap = 45", 'pass_cap = 45\nat_cap = "hold"'))["schedule"]
        self.assertEqual(review_pin.section_cap(holding), (45, False))
        # A later pin that ships can only lower a section's cap; one that holds changes nothing.
        self.assertEqual(review_pin.section_cap(holding, without), (33, True))
        self.assertEqual(review_pin.section_cap(without, schedule), (33, True))
        self.assertEqual(review_pin.section_cap(without, dict(holding, pass_cap=3)), (33, True))
        self.refuses(THREE_PASS.replace("pass_cap = 45", 'pass_cap = 45\nat_cap = "park"'), "[schedule] at_cap needs")
        for bad in ("no_progress_cap = true", "no_progress_cap = 0", "no_progress_cap = 46", 'no_progress_cap = "3"'):
            with self.subTest(bad=bad):
                self.refuses(THREE_PASS.replace("no_progress_cap = 3", bad), "[schedule] no_progress_cap needs")
        # The bound is the pin's own pass_cap, 33 when the key is absent.
        self.refuses(THREE_PASS.replace("pass_cap = 45\n", "").replace("no_progress_cap = 3", "no_progress_cap = 34"),
                     "[schedule] no_progress_cap needs", "(33)")

    def test_an_antigravity_neon_reviewer_accepts_explicit_and_mixed_scheduled_efforts(self):
        neon = THREE_PASS.replace('cli = "codex"\nmodel = "gpt-6.2-astra"\neffort = "medium"',
                                  'cli = "agy"\nmodel = "gemini-4-neon-medium"\neffort = "high"')
        loaded = load(neon)
        self.assertEqual((loaded["reviewers"]["astra"]["cli"], loaded["reviewers"]["astra"]["effort"]), ("agy", "high"))
        self.assertEqual(review_pin.faults(data=neon.encode("utf-8")), [])
        # Mixed efforts across three-pass steps (medium plan/round, low completion/reconciliation) are accepted.
        mixed = neon.replace('[schedule.completion]\neffort = "medium"', '[schedule.completion]\neffort = "low"')
        self.assertEqual(load(mixed)["schedule"]["completion"]["effort"], "low")
        self.assertEqual(review_pin.faults(data=mixed.encode("utf-8")), [])
        # A step with no effort is allowed even when the reviewer entry sets a default effort.
        omitted_step = neon.replace('[schedule.completion]\neffort = "medium"\n', '[schedule.completion]\n')
        self.assertNotIn("effort", load(omitted_step)["schedule"]["completion"])
        # Invalid effort values on an Antigravity reviewer are refused, even alongside a malformed model.
        self.refuses(neon.replace('effort = "high"', 'effort = "ultra"'),
                     "reviewer 'astra' needs effort = one of low, medium, high, xhigh, max")
        both_bad = neon.replace('model = "gemini-4-neon-medium"', 'model = "?"').replace('effort = "high"', 'effort = "ultra"')
        self.assertEqual(
            review_pin.faults(data=both_bad.encode("utf-8")),
            ["reviewer 'astra' has a malformed model",
             "reviewer 'astra' needs effort = one of low, medium, high, xhigh, max"],
        )
        # A rotation pin with an Antigravity reviewer accepts reviewer-level and step efforts.
        rot = ROTATION.replace('cli = "codex"\nmodel = "gpt-6.2-astra"\neffort = "medium"',
                               'cli = "agy"\nmodel = "gemini-4-neon-medium"\neffort = "medium"')
        self.assertEqual(load(rot)["reviewers"]["astra"]["effort"], "medium")

    def test_an_antigravity_reviewer_runs_a_google_model(self):
        # D00 T02 §1: agy also serves Anthropic and OpenAI models, so its reviewer's family is its model's.
        agy = THREE_PASS.replace('cli = "codex"\nmodel = "gpt-6.2-astra"\neffort = "medium"',
                                 'cli = "agy"\nmodel = "gemini-4-carbon-medium"')
        self.assertEqual(load(agy)["reviewers"]["astra"]["model"], "gemini-4-carbon-medium")
        for model in ("claude-opus-5-5-medium", "gpt-oss-120b-medium"):
            with self.subTest(model):
                self.refuses(agy.replace("gemini-4-carbon-medium", model), "reviewer 'astra'",
                             "must be one of Google's (gemini-...)", model)

    def test_an_antigravity_orchestrator_manages_its_own_effort_and_rejects_scheduled_effort(self):
        for model in ("gemini-pro-orchestrator", "gemini-pro-orchestrator-argon", "gemini-pro-orchestrator-neon"):
            with self.subTest(model=model):
                unscheduled = HEAD.replace('cli = "codex"\nmodel = "gpt-6.2-astra"\neffort = "medium"',
                                           f'cli = "agy"\nmodel = "{model}"')
                self.assertEqual(load(unscheduled)["reviewers"]["astra"]["model"], model)
                self.assertEqual(review_pin.faults(data=unscheduled.encode("utf-8")), [])

                reviewer_effort = HEAD.replace('cli = "codex"\nmodel = "gpt-6.2-astra"\neffort = "medium"',
                                               f'cli = "agy"\nmodel = "{model}"\neffort = "medium"')
                self.refuses(reviewer_effort, "reviewer 'astra'", model, "manages its own effort and rejects --effort")
                with self.assertRaises(review_pin.Refused) as rev_exc:
                    load(reviewer_effort)
                self.assertEqual(review_pin.faults(data=reviewer_effort.encode("utf-8")), [str(rev_exc.exception)])

                three_pass_bare = THREE_PASS.replace(
                    'cli = "codex"\nmodel = "gpt-6.2-astra"\neffort = "medium"',
                    f'cli = "agy"\nmodel = "{model}"',
                ).replace('effort = "medium"\n', "")
                self.assertEqual(load(three_pass_bare)["reviewers"]["astra"]["model"], model)
                self.assertEqual(review_pin.faults(data=three_pass_bare.encode("utf-8")), [])

                for step in ("[schedule.plan]", "[[schedule.rounds]]", "[schedule.completion]",
                             "[schedule.reconciliation]"):
                    with self.subTest(three_pass_step=step):
                        three_pass_effort = three_pass_bare.replace(
                            f"{step}\n",
                            f'{step}\neffort = "medium"\n',
                            1,
                        )
                        self.assertNotEqual(three_pass_effort, three_pass_bare)
                        self.refuses(three_pass_effort, "reviewer 'astra'", model,
                                     "manages its own effort and rejects --effort", "effort = medium")
                        with self.assertRaises(review_pin.Refused) as tp_exc:
                            load(three_pass_effort)
                        self.assertEqual(review_pin.faults(data=three_pass_effort.encode("utf-8")), [str(tp_exc.exception)])

                rot_bare = ROTATION.replace(
                    'cli = "codex"\nmodel = "gpt-6.2-astra"\neffort = "medium"',
                    f'cli = "agy"\nmodel = "{model}"',
                ).replace('effort = "medium"\n', "").replace('effort = "high"\n', "").replace('effort = "low"\n', "")
                self.assertEqual(load(rot_bare)["reviewers"]["astra"]["model"], model)
                self.assertEqual(review_pin.faults(data=rot_bare.encode("utf-8")), [])

                for step in ("[schedule.plan]", "[schedule.completion]", "[schedule.rotation]",
                             "[schedule.escalation]", "[[schedule.rounds]]"):
                    with self.subTest(step=step):
                        rot_effort = rot_bare.replace(f"{step}\n", f'{step}\neffort = "medium"\n', 1)
                        self.refuses(rot_effort, "reviewer 'astra'", model, "manages its own effort and rejects --effort",
                                     "effort = medium")
                        with self.assertRaises(review_pin.Refused) as rot_exc:
                            load(rot_effort)
                        self.assertEqual(review_pin.faults(data=rot_effort.encode("utf-8")), [str(rot_exc.exception)])

    def test_the_lens_block_asks_each_lens_its_question_and_for_its_verdict_line(self):
        schedule = load(THREE_PASS)["schedule"]
        plan = review_pin.scheduled(schedule, "round", [], False, ["src/kernel/a.c"])
        block = review_pin.lens_block(plan, schedule)
        self.assertIn(f"- `adversarial`: {review_pin.LENSES['adversarial']}", block)
        self.assertIn("- `concurrency`: On two or more CPUs, which lock or teardown order is wrong?", block)
        for name in plan["lenses"]:
            self.assertIn(f"LENS {name}: <clean|findings>", block)
        self.assertIn("HIGHEST: none", block)
        self.assertIn("Round 1 runs at medium reasoning effort", block)
        # A rotation block is the text it always was: no verdict lines are asked for.
        rotation = load(ROTATION)["schedule"]
        old = review_pin.lens_block(review_pin.scheduled(rotation, "round", [], False), rotation)
        self.assertNotIn("LENS ", old)
        self.assertTrue(old.endswith(f"- `integration`: {review_pin.LENSES['integration']}\n"))
        # A step with no effort says so without naming one.
        bare = review_pin.lens_block({"position": None, "effort": None, "lenses": ["plan"], "escalated": False})
        self.assertIn("This pass has these lenses.", bare)

    def test_the_excellence_lens_owes_the_competitor_it_compared_with(self):
        # 2026-12-24: 748 completion reviews, 172 with a competitor named, because no lens asked and the block says "only".
        lenses = ["record", "excellence"]
        reply = "LENS record: clean\nLENS excellence: clean\nHIGHEST: none\nCOMPLETION: complete"
        self.assertEqual(review_pin.missing_lens_verdicts(lenses, reply), ["excellence"])
        for line in ("COMPETITOR:", "**COMPETITOR:**", "`COMPETITOR:`", "COMPETITOR: none", "`COMPETITOR: none.`"):
            self.assertEqual(review_pin.missing_lens_verdicts(lenses, f"{line}\n{reply}"), ["excellence"], line)
        for line in ("COMPETITOR: Good Sudoku 1.9", "`COMPETITOR: none, a build rule`", "**COMPETITOR:** Adobe Fonts",
                     "  COMPETITOR: Nonesuch 2"):
            self.assertEqual(review_pin.missing_lens_verdicts(lenses, f"{line}\n{reply}"), [], line)

    def test_a_reply_owes_one_verdict_line_per_lens(self):
        lenses = ["adversarial", "integration", "quality"]
        reply = "1. P2 a.py:3 breaks\nLENS adversarial: findings\n`LENS integration: clean`\n  LENS quality: clean  \n" \
                "HIGHEST: P2\nOVERALL: needs-attention"
        self.assertEqual(review_pin.missing_lens_verdicts(lenses, reply), [])
        self.assertEqual(review_pin.missing_lens_verdicts(lenses, reply.replace("LENS quality: clean", "")),
                         ["quality"])
        # Only the two verdict words count, and a line with anything else on it is not a verdict line.
        self.assertEqual(review_pin.missing_lens_verdicts(lenses, reply.replace("quality: clean", "quality: maybe")),
                         ["quality"])
        self.assertEqual(review_pin.missing_lens_verdicts(lenses, reply.replace("LENS adversarial", "- LENS adversarial")),
                         ["adversarial"])
        self.assertEqual(review_pin.missing_lens_verdicts(lenses, ""), lenses)
        self.assertEqual(review_pin.missing_lens_verdicts([], "anything"), [])


class Faults(unittest.TestCase):
    """`faults`: every independent fault at once, in the order of the pin's tables, while `load_pin` keeps its own."""

    def found(self, text):
        return review_pin.faults(data=text.encode("utf-8"))

    def first(self, text):
        with self.assertRaises(review_pin.Refused) as refused:
            load(text)
        return str(refused.exception)

    def test_a_pin_that_loads_has_no_faults(self):
        for text in (HEAD, ROTATION, THREE_PASS, EARLIER_THREE_PASS):
            self.assertEqual(self.found(text), [])

    def test_an_antigravity_reviewer_with_a_malformed_model_is_reported_not_raised(self):
        # D00 T02 §1, found by the Antigravity reviewer's own first live review: the family rule read the model
        # before the model was known to be sound, so `--check --all` crashed on these pins.
        agy = HEAD.replace('cli = "codex"\nmodel = "gpt-6.2-astra"\neffort = "medium"', 'cli = "agy"\nmodel = 123')
        self.assertEqual(self.found(agy), ["reviewer 'astra' has a malformed model"])
        missing = HEAD.replace('cli = "codex"\nmodel = "gpt-6.2-astra"\neffort = "medium"', 'cli = "agy"')
        self.assertEqual(self.found(missing), ["reviewer 'astra' has a malformed model"])
        foreign = HEAD.replace('cli = "codex"\nmodel = "gpt-6.2-astra"\neffort = "medium"',
                               'cli = "agy"\nmodel = "claude-opus-5-5-high"')
        self.assertEqual(self.found(foreign), [self.first(foreign)])
        self.assertIn("must be one of Google's", self.found(foreign)[0])

    def test_three_independent_faults_are_all_reported(self):
        bad = THREE_PASS.replace("pass_cap = 45", "pass_cap = 2").replace(
            'blocking = ["P1", "P2"]', 'blocking = ["P2"]').replace(
            'lenses = ["adversarial", "plan-delivery", "record"]', 'lenses = ["adversarial", "vibes"]')
        found = self.found(bad)
        self.assertEqual(len(found), 3, found)
        self.assertIn("[schedule] pass_cap needs", found[0])
        self.assertIn("[schedule] blocking needs", found[1])
        self.assertIn("[schedule] reconciliation needs lenses", found[2])
        # load_pin still raises one of them, and it is among those listed.
        self.assertIn(self.first(bad), found)

    def test_the_loader_keeps_its_order_while_faults_follows_the_file(self):
        # The loader checks the steps before the caps; the file has pass_cap before [schedule.plan].
        bad = THREE_PASS.replace("pass_cap = 45", "pass_cap = 2").replace('lenses = ["plan"]', 'lenses = ["vibes"]')
        self.assertIn("[schedule] plan needs lenses", self.first(bad))
        found = self.found(bad)
        self.assertEqual([m.split(" needs")[0] for m in found], ["[schedule] pass_cap", "[schedule] plan"])

    def test_faults_across_reviewers_routes_and_the_schedule(self):
        bad = THREE_PASS.replace('cli = "codex"', 'cli = "bash"').replace(
            'claude = ["astra"]', 'claude = ["astra"]\nopus = ["astra"]').replace("pass_cap = 45", "pass_cap = 1000")
        found = self.found(bad)
        self.assertEqual(len(found), 3, found)
        self.assertIn("reviewer 'astra' needs cli", found[0])
        self.assertIn("[routes] may only name the writers", found[1])
        self.assertIn("[schedule] pass_cap needs", found[2])
        # The route to the reviewer whose own entry is at fault adds nothing of its own.
        only = self.found(THREE_PASS.replace('cli = "codex"', 'cli = "bash"'))
        self.assertEqual(len(only), 1, only)
        self.assertIn("reviewer 'astra' needs cli", only[0])
        # A route that is itself wrong is still reported beside a sound reviewer.
        routes = self.found(HEAD.replace('claude = ["astra"]', 'claude = ["astra", "astra"]\ncodex = ["nobody"]'))
        self.assertEqual(len(routes), 2, routes)
        self.assertIn("route 'claude' must list exactly one reviewer", routes[0])
        self.assertIn("route 'codex' must list a defined reviewer", routes[1])

    def test_a_rotation_schedule_reports_each_bad_step(self):
        bad = ROTATION.replace('[schedule.plan]\neffort = "medium"', '[schedule.plan]\neffort = "extreme"').replace(
            '[schedule.escalation]\neffort = "medium"\nlenses = ["adversarial"]',
            '[schedule.escalation]\neffort = "medium"\nlenses = ["nope"]').replace(
            "severity_stop_after = 0", "severity_stop_after = 99")
        found = self.found(bad)
        self.assertEqual(len(found), 3, found)
        self.assertIn("severity_stop_after needs", found[0])
        self.assertIn("[schedule] plan needs effort", found[1])
        self.assertIn("[schedule] escalation needs lenses", found[2])
        # A wrong key set is one fault, and nothing under it is looked at.
        keys = self.found(ROTATION.replace("severity_stop_after = 0", "severity_stop = 0").replace(
            '[schedule.plan]\neffort = "medium"', '[schedule.plan]\neffort = "extreme"'))
        self.assertEqual(len(keys), 1, keys)
        self.assertIn("(unknown: severity_stop; missing: severity_stop_after)", keys[0])

    def test_extra_lenses_and_conditional_entries_are_each_checked(self):
        line = 'concurrency = "On two or more CPUs, which lock or teardown order is wrong?"'
        bad = THREE_PASS.replace(line, line + '\nquality = "Mine"\nBad_Name = "x"').replace(
            'passes = ["plan", "round"]', 'passes = ["rounds"]').replace(
            'paths = ["src/kernel/", "include/kernel/"]', 'paths = ["/abs/"]')
        found = self.found(bad)
        self.assertEqual(len(found), 4, found)
        self.assertIn("'quality' is already a built-in lens", found[0])
        self.assertIn("'Bad_Name' is not a lens name", found[1])
        self.assertIn("[[schedule.conditional]] entry 1 needs paths", found[2])
        self.assertIn("[[schedule.conditional]] entry 2 needs passes", found[3])

    def test_a_bad_lens_declaration_is_reported_once_where_it_is_declared(self):
        # Round of D00 T01 §5: an empty question also made every entry naming that lens look at fault.
        line = 'concurrency = "On two or more CPUs, which lock or teardown order is wrong?"'
        found = self.found(THREE_PASS.replace(line, 'concurrency = ""'))
        self.assertEqual(len(found), 1, found)
        self.assertIn("'concurrency' needs its question", found[0])

    def test_independent_faults_inside_one_table_are_each_reported(self):
        # Round of D00 T01 §5: only the first fault of a step was reported.
        step = self.found(THREE_PASS.replace('[schedule.plan]\neffort = "medium"\nlenses = ["plan"]',
                                             '[schedule.plan]\neffort = "bogus"\nlenses = ["unknown"]'))
        self.assertEqual(len(step), 2, step)
        self.assertIn("[schedule] plan needs effort", step[0])
        self.assertIn("[schedule] plan needs lenses", step[1])
        rotation = self.found(ROTATION.replace('[schedule.escalation]\neffort = "medium"\nlenses = ["adversarial"]',
                                               '[schedule.escalation]\neffort = "max"\nlenses = []'))
        self.assertEqual(len(rotation), 2, rotation)
        reviewer = self.found(HEAD.replace('model = "gpt-6.2-astra"\neffort = "medium"',
                                           'model = "bad model"\neffort = "extreme"\nsandbox = "x"'))
        self.assertEqual(len(reviewer), 3, reviewer)
        self.assertIn("unknown keys: sandbox", reviewer[0])
        self.assertIn("malformed model", reviewer[1])
        self.assertIn("needs effort", reviewer[2])
        # The effort rests on the cli: with a bad cli only the cli is reported.
        cli = self.found(HEAD.replace('cli = "codex"', 'cli = "bash"').replace('effort = "medium"', 'effort = "extreme"'))
        self.assertEqual(len(cli), 1, cli)
        entry = self.found(THREE_PASS.replace('lenses = ["design"]\npasses = ["plan", "round"]\npaths = ["src/ui/"]',
                                              'lenses = ["nope"]\npasses = ["rounds"]\npaths = ["/abs/"]'))
        self.assertEqual(len(entry), 3, entry)
        lens = self.found(THREE_PASS.replace('concurrency = "On two or more CPUs, which lock or teardown order is wrong?"',
                                             'Bad_Name = 7'))
        self.assertIn("'Bad_Name' is not a lens name", lens[0])
        self.assertIn("'Bad_Name' needs its question", lens[1])

    def test_the_one_owner_rule_reads_lenses_not_efforts_and_reports_every_conflict(self):
        # Completion review of D00 T01 §5: a bad effort hid an ownership conflict, and only the first conflict showed.
        hidden = self.found(THREE_PASS.replace('[schedule.plan]\neffort = "medium"', '[schedule.plan]\neffort = "bogus"')
                            .replace('lenses = ["plan-delivery", "record"]', 'lenses = ["plan", "record"]'))
        self.assertEqual(len(hidden), 2, hidden)
        self.assertIn("[schedule] plan needs effort", hidden[0])
        self.assertIn("the lens plan is listed in both plan and completion", hidden[1])
        two = self.found(THREE_PASS.replace('lenses = ["plan-delivery", "record"]', 'lenses = ["plan", "quality"]'))
        self.assertEqual(len(two), 2, two)
        self.assertIn("the lens plan is listed in both plan and completion", two[0])
        self.assertIn("the lens quality is listed in both round and completion", two[1])
        # Correcting either one leaves exactly the other.
        one = self.found(THREE_PASS.replace('lenses = ["plan-delivery", "record"]', 'lenses = ["record", "quality"]'))
        self.assertEqual(len(one), 1, one)
        self.assertIn("the lens quality", one[0])
        # load_pin still refuses with the first.
        self.assertEqual(self.first(THREE_PASS.replace('lenses = ["plan-delivery", "record"]',
                                                       'lenses = ["plan", "quality"]')), two[0])

    def test_a_check_that_rests_on_a_reported_part_is_skipped(self):
        # The round's lenses are at fault, so the one-owner rule and a conditional overlap that read them are not run.
        bad = THREE_PASS.replace('lenses = ["adversarial", "integration", "quality"]',
                                 'lenses = ["adversarial", "nope", "plan"]')
        found = self.found(bad)
        self.assertEqual(len(found), 1, found)
        self.assertIn("[schedule] round 1 needs lenses", found[0])
        # With sound steps the one-owner rule is reported, once.
        owner = self.found(THREE_PASS.replace('lenses = ["plan-delivery", "record"]', 'lenses = ["plan", "record"]'))
        self.assertEqual(len(owner), 1, owner)
        self.assertIn("the lens plan is listed in both plan and completion", owner[0])
        # A bad pass_cap is reported once; no_progress_cap is not blamed for a bound it cannot be held to.
        cap = self.found(THREE_PASS.replace("pass_cap = 45", "pass_cap = true"))
        self.assertEqual(len(cap), 1, cap)
        both = self.found(THREE_PASS.replace("pass_cap = 45", "pass_cap = true").replace(
            "no_progress_cap = 3", "no_progress_cap = 0"))
        self.assertEqual([m.split(" needs")[0] for m in both], ["[schedule] pass_cap", "[schedule] no_progress_cap"])
        # An unknown policy, or a wrong key set, is the schedule's one fault.
        policy = self.found(THREE_PASS.replace('policy = "three-pass"', 'policy = "two-pass"').replace(
            "pass_cap = 45", "pass_cap = 2"))
        self.assertEqual(len(policy), 1, policy)
        self.assertIn("policy must be", policy[0])
        keys = self.found(THREE_PASS.replace("pass_cap = 45", "pass_cpa = 2").replace(
            'lenses = ["plan"]', 'lenses = ["vibes"]'))
        self.assertEqual(len(keys), 1, keys)
        self.assertIn("(unknown: pass_cpa)", keys[0])

    def test_every_single_fault_the_loader_refuses_is_what_faults_reports(self):
        cases = (HEAD.replace("schema_version = 1", "schema_version = 2"),
                 HEAD.replace('model = "gpt-6.2-astra"', 'model = "bad model"'),
                 HEAD.replace('claude = ["astra"]', 'claude = []'),
                 HEAD.replace('claude = ["astra"]', 'claude = ["astra"]\ngemini = ["astra"]\nagy = ["astra"]'),
                 ROTATION.replace('lenses = ["consistency", "design", "record"]', "lenses = []"),
                 THREE_PASS + '\n[[schedule.rounds]]\neffort = "medium"\nlenses = ["optimization"]\n',
                 THREE_PASS.replace('lenses = ["design"]\npasses = ["plan", "round"]',
                                    'lenses = ["quality"]\npasses = ["plan"]'),
                 THREE_PASS.replace('cli = "codex"\nmodel = "gpt-6.2-astra"\neffort = "medium"',
                                    'cli = "agy"\nmodel = "gemini-pro-orchestrator"'))
        for text in cases:
            with self.subTest(text=text[-60:]):
                self.assertEqual(self.found(text), [self.first(text)])

    def test_a_pin_that_cannot_be_read_is_its_one_fault(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for label, make in (("missing", lambda p: None), ("a folder", lambda p: p.mkdir()),
                                ("not UTF-8", lambda p: p.write_bytes(b"schema_version = 1\n\xff\xfe")),
                                ("not TOML", lambda p: p.write_text("not toml [", encoding="utf-8"))):
                with self.subTest(label):
                    path = folder / (label.replace(" ", "-") + ".toml")
                    make(path)
                    with self.assertRaises(review_pin.Refused) as refused:
                        review_pin.load_pin(path)
                    self.assertEqual(review_pin.faults(path), [str(refused.exception)])


class CommandLine(unittest.TestCase):
    def run_cli(self, text, *args):
        with tempfile.TemporaryDirectory() as tmp:
            pin = Path(tmp) / "reviewers.toml"
            pin.write_text(text, encoding="utf-8")
            return subprocess.run([sys.executable, str(SCRIPTS / "review_pin.py"), *args, "--pin", str(pin)],
                                  capture_output=True, text=True, encoding="utf-8", timeout=60)

    def test_check_says_ok_or_refuses_with_the_message(self):
        for text in (ROTATION, THREE_PASS, HEAD):
            done = self.run_cli(text, "--check")
            self.assertEqual((done.returncode, done.stdout), (0, "ok\n"), done.stderr)
        bad = self.run_cli(THREE_PASS.replace("pass_cap = 45", "pass_cap = 2"), "--check")
        self.assertEqual(bad.returncode, 2)
        self.assertIn("review-pin refused: [schedule] pass_cap needs", bad.stderr)
        self.assertEqual(bad.stdout, "")

    def test_check_all_lists_every_fault_and_only_goes_with_check(self):
        bad = THREE_PASS.replace("pass_cap = 45", "pass_cap = 2").replace(
            'blocking = ["P1", "P2"]', 'blocking = ["P2"]').replace(
            'lenses = ["adversarial", "plan-delivery", "record"]', 'lenses = ["adversarial", "vibes"]')
        done = self.run_cli(bad, "--check", "--all")
        self.assertEqual(done.returncode, 2)
        lines = done.stderr.splitlines()
        self.assertEqual(len(lines), 3, done.stderr)
        self.assertTrue(all(line.startswith("review-pin refused: [schedule] ") for line in lines), done.stderr)
        self.assertEqual(done.stdout, "")
        self.assertNotIn("Traceback", done.stderr)
        # The plain check still stops at the first, in the loader's own order.
        one = self.run_cli(bad, "--check")
        self.assertEqual((one.returncode, len(one.stderr.splitlines())), (2, 1))
        ok = self.run_cli(THREE_PASS, "--check", "--all")
        self.assertEqual((ok.returncode, ok.stdout, ok.stderr), (0, "ok\n", ""))
        unreadable = self.run_cli("not toml [", "--check", "--all")
        self.assertEqual(unreadable.returncode, 2)
        self.assertEqual(len(unreadable.stderr.splitlines()), 1)
        self.assertIn("review-pin refused: unreadable reviewer pin", unreadable.stderr)
        self.assertNotIn("Traceback", unreadable.stderr)
        alone = self.run_cli(THREE_PASS, "--caps", "--all")
        self.assertEqual(alone.returncode, 2)
        self.assertIn("--all goes with --check", alone.stderr)
        # A pin that cannot be read: one line, the same message --check gives, exit 2 and no traceback.
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "a-folder.toml").mkdir()
            (folder / "not-utf8.toml").write_bytes(b"schema_version = 1\n\xff\xfe")
            (folder / "not-toml.toml").write_text("not toml [", encoding="utf-8")
            for name, needle in (("missing.toml", "no reviewer pin at"), ("a-folder.toml", "unreadable reviewer pin"),
                                 ("not-utf8.toml", "not UTF-8 text"), ("not-toml.toml", "unreadable reviewer pin")):
                with self.subTest(pin=name):
                    runs = [subprocess.run([sys.executable, str(SCRIPTS / "review_pin.py"), "--check", *extra, "--pin",
                                            str(folder / name)], capture_output=True, text=True, encoding="utf-8",
                                           timeout=60) for extra in ((), ("--all",))]
                    for run in runs:
                        self.assertEqual(run.returncode, 2, run.stderr)
                        self.assertNotIn("Traceback", run.stderr)
                        self.assertEqual(run.stdout, "")
                        self.assertEqual(len(run.stderr.splitlines()), 1, run.stderr)
                        self.assertIn("review-pin refused: ", run.stderr)
                        self.assertIn(needle, run.stderr)
                    self.assertEqual(runs[0].stderr, runs[1].stderr)

    def test_lenses_prints_each_lens_with_its_question(self):
        table = review_pin.lens_table(tomllib.loads(THREE_PASS)["schedule"])
        done = self.run_cli(THREE_PASS, "--lenses", "round")
        self.assertEqual(done.stdout.splitlines(),
                         [f"{name}: {table[name]}" for name in ("adversarial", "integration", "quality")], done.stderr)
        with_paths = self.run_cli(THREE_PASS, "--lenses", "round", "--paths", "src/kernel/a.c", "README.md")
        self.assertEqual(with_paths.stdout.splitlines()[-1], f"concurrency: {table['concurrency']}")
        self.assertEqual(len(with_paths.stdout.splitlines()), 4)
        completion = self.run_cli(THREE_PASS, "--lenses", "completion")
        self.assertEqual([line.split(":")[0] for line in completion.stdout.splitlines()], ["plan-delivery", "record"])

    def test_no_surface_lists_design_only_for_a_file_under_a_conditional_path(self):
        def names(done):
            self.assertEqual(done.returncode, 0, done.stderr)
            return [line.split(":")[0] for line in done.stdout.splitlines()]
        gated = THREE_PASS.replace('"integration", "quality"]', '"integration", "quality", "design"]').replace(
            'lenses = ["design"]\npasses = ["plan", "round"]', 'lenses = ["design"]\npasses = ["round"]')
        base = ["adversarial", "integration", "quality"]
        self.assertEqual(names(self.run_cli(gated, "--lenses", "round")), base + ["design"])
        self.assertEqual(names(self.run_cli(gated, "--lenses", "round", "--no-surface")), base)
        self.assertEqual(names(self.run_cli(gated, "--lenses", "round", "--no-surface", "--paths", "a.c")), base)
        self.assertEqual(names(self.run_cli(gated, "--lenses", "round", "--no-surface", "--paths", "src/ui/a.c")),
                         base + ["design"])
        refused = self.run_cli(gated, "--check", "--no-surface")
        self.assertEqual(refused.returncode, 2)
        self.assertIn("--no-surface goes with --lenses", refused.stderr)

    def test_recurrence_cap_is_checked_and_printed(self):
        for value, ok in (("3", True), ("2", True), ("45", True), ("1", False), ("46", False), ('"3"', False),
                          ("true", False)):
            with self.subTest(value):
                text = THREE_PASS.replace("pass_cap = 45", f"pass_cap = 45\nrecurrence_cap = {value}")
                done = self.run_cli(text, "--caps")
                if ok:
                    self.assertEqual(done.stdout, f"pass_cap 45\nat_cap ship\nno_progress_cap 3\nrecurrence_cap {value}\nreplan_cap none\n")
                else:
                    self.assertEqual(done.returncode, 2)
                    self.assertIn("recurrence_cap needs a whole number of passes from 2 to pass_cap", done.stderr)

    def test_replan_cap_is_checked_and_printed(self):
        for value, ok in (("1", True), ("2", True), ("999", True), ("0", False), ("-1", False), ("1000", False),
                          ("1.5", False), ('"2"', False), ("true", False)):
            with self.subTest(value=value):
                text = THREE_PASS.replace("pass_cap = 45", f"pass_cap = 45\nreplan_cap = {value}")
                done = self.run_cli(text, "--caps")
                all_check = self.run_cli(text, "--check", "--all")
                if ok:
                    self.assertEqual(done.returncode, 0, done.stderr)
                    self.assertEqual(
                        done.stdout,
                        f"pass_cap 45\nat_cap ship\nno_progress_cap 3\nrecurrence_cap none\nreplan_cap {value}\n",
                    )
                    self.assertEqual(all_check.returncode, 0, all_check.stderr)
                    self.assertEqual(all_check.stdout.strip(), "ok")
                else:
                    self.assertEqual(done.returncode, 2)
                    self.assertIn("replan_cap needs a whole number of replans from 1 to 999", done.stderr)
                    self.assertEqual(all_check.returncode, 2)
                    self.assertIn("replan_cap needs a whole number of replans from 1 to 999", all_check.stderr)
        schedule = tomllib.loads(THREE_PASS)["schedule"]
        self.assertIsNone(review_pin.replan_cap(schedule))
        self.assertEqual(review_pin.replan_cap({**schedule, "replan_cap": 2}), 2)

    def test_finding_classes_is_a_boolean_and_off_when_absent(self):
        for value, ok in (("true", True), ("false", True), ("1", False), ('"yes"', False)):
            with self.subTest(value):
                text = THREE_PASS.replace("pass_cap = 45", f"pass_cap = 45\nfinding_classes = {value}")
                done = self.run_cli(text, "--check")
                if ok:
                    self.assertEqual(done.returncode, 0, done.stderr)
                else:
                    self.assertEqual(done.returncode, 2)
                    self.assertIn("finding_classes needs true or false", done.stderr)
        schedule = tomllib.loads(THREE_PASS)["schedule"]
        self.assertFalse(review_pin.finding_classes(schedule))
        self.assertTrue(review_pin.finding_classes({**schedule, "finding_classes": True}))

    def test_a_recurrence_count_holds_only_as_far_as_its_marks_cite(self):
        schedule = {"recurrence_cap": 3, "blocking": ["P1", "P2"]}
        def chain(review):
            return [{"review": "HIGHEST: P2\nCOMPLETION: gaps"}, {"review": "x"}, {"review": review}]
        cited = "1. P2 (recurring: completion, reconciliation 1)\nHIGHEST: P2\nRECURRING: 3\nRECONCILIATION: gaps"
        self.assertEqual(review_pin.recurrence_stalled(schedule, chain(cited)), 3)
        self.assertEqual(review_pin.recurrence_stalled(schedule, chain(cited.replace("\n", "\r\n"))), 3)  # Windows replies
        for label, review in (
                ("uncited", "HIGHEST: P2\nRECURRING: 3\nRECONCILIATION: gaps"),
                ("one pass cited twice", cited.replace("reconciliation 1", "completion")),
                ("one pass cited twice, spaced apart", cited.replace("completion, reconciliation 1",
                                                                     "reconciliation 1, reconciliation  1")),
                ("split over two lines", cited.replace("RECURRING: 3", "RECURRING:\n3")),
                ("a later pass cited", cited.replace("reconciliation 1", "reconciliation 2")),
                ("below blocking", cited.replace("HIGHEST: P2", "HIGHEST: P3")),
                ("two lines", cited.replace("RECURRING: 3", "RECURRING: 3\nRECURRING: none"))):
            with self.subTest(label):
                self.assertIsNone(review_pin.recurrence_stalled(schedule, chain(review)))
        self.assertIsNone(review_pin.recurrence_stalled({}, chain(cited)))
    def test_caps_prints_the_configured_caps(self):
        self.assertEqual(self.run_cli(THREE_PASS, "--caps").stdout, "pass_cap 45\nat_cap ship\nno_progress_cap 3\nrecurrence_cap none\nreplan_cap none\n")
        self.assertEqual(self.run_cli(EARLIER_THREE_PASS, "--caps").stdout, "pass_cap 33\nat_cap ship\nno_progress_cap none\nrecurrence_cap none\nreplan_cap none\n")
        rotation = self.run_cli(ROTATION, "--caps")
        self.assertEqual(rotation.returncode, 2)
        self.assertIn("three-pass", rotation.stderr)

    def test_severity_rubric_has_levels_exception_fields_and_no_dashes(self):
        rubric = review_pin.SEVERITY_RUBRIC
        for needle in (
            "impact times likelihood",
            "grades and never filters",
            "report every finding at every lens",
            "when unsure between two grades on a named real path, take the higher",
            "`P1`: a severe failure",
            "on a path real operation takes",
            "`P2`: a severe failure on a real but uncommon path, or a moderate failure on a common path",
            "`P3`: everything else, whatever its impact: a precondition reached only through synthetic or hand-edited "
            "malformations of an internal state file written only by the tool itself",
            "Hostile input from outside the project",
            "user-edited configuration file",
            "hollow test that passes when the guarded behaviour breaks",
            "not truncation, disk-full, or file-lock recovery",
            "`Path:` who or what produces the precondition in real use",
            "`Evidence:` `ran` (with the command and observed output, preferred whenever executable)",
            "`traced` (citing exact `file:line` and concrete call or data path",
            "without a named real `Path:` grades `P3`",
        ):
            self.assertIn(needle, rubric, needle)
        self.assertNotIn("\u2014", rubric)
        self.assertNotIn("\u2013", rubric)

    def test_threat_model_pin_key_and_rubric_gating(self):
        base = review_pin.load_pin(data=THREE_PASS.encode("utf-8"))["schedule"]
        self.assertFalse(review_pin.threat_model(base))
        self.assertEqual(review_pin.severity_rubric(base), review_pin.SEVERITY_RUBRIC)
        enabled = review_pin.load_pin(data=THREE_PASS.replace('policy = "three-pass"', 'policy = "three-pass"\nthreat_model = true').encode("utf-8"))["schedule"]
        self.assertTrue(review_pin.threat_model(enabled))
        rubric = review_pin.severity_rubric(enabled)
        for needle in (
            "at plan review, grade the adequacy",
            "never excused as `P3` by the proposed model itself",
            "outside the section's accepted threat model is `P3`",
            "tagged `(out-of-model)`, and filed as its own section",
            "hostile input from outside the project stays in every model and cannot be excluded",
        ):
            self.assertIn(needle, rubric, needle)
        self.assertNotIn("\u2014", rubric)
        self.assertNotIn("\u2013", rubric)
        disabled = review_pin.load_pin(data=THREE_PASS.replace('policy = "three-pass"', 'policy = "three-pass"\nthreat_model = false').encode("utf-8"))["schedule"]
        self.assertFalse(review_pin.threat_model(disabled))
        for bad in ('"yes"', "1"):
            with self.assertRaises(review_pin.Refused) as ctx:
                review_pin.load_pin(data=THREE_PASS.replace('policy = "three-pass"', f'policy = "three-pass"\nthreat_model = {bad}').encode("utf-8"))
            self.assertIn("threat_model needs true or false", str(ctx.exception))

    def test_plan_self_check_pin_key(self):
        base = review_pin.load_pin(data=THREE_PASS.encode("utf-8"))["schedule"]
        self.assertFalse(review_pin.plan_self_check(base))
        enabled = review_pin.load_pin(data=THREE_PASS.replace('policy = "three-pass"', 'policy = "three-pass"\nplan_self_check = true').encode("utf-8"))["schedule"]
        self.assertTrue(review_pin.plan_self_check(enabled))
        disabled = review_pin.load_pin(data=THREE_PASS.replace('policy = "three-pass"', 'policy = "three-pass"\nplan_self_check = false').encode("utf-8"))["schedule"]
        self.assertFalse(review_pin.plan_self_check(disabled))
        for bad in ('"yes"', "1"):
            bad_pin = THREE_PASS.replace('policy = "three-pass"', f'policy = "three-pass"\nplan_self_check = {bad}').encode("utf-8")
            with self.assertRaises(review_pin.Refused) as ctx:
                review_pin.load_pin(data=bad_pin)
            self.assertIn("plan_self_check needs true or false", str(ctx.exception))
            self.assertTrue(any("plan_self_check needs true or false" in f for f in review_pin.faults(data=bad_pin)))

    def test_done_when_check_pin_key(self):
        base = review_pin.load_pin(data=THREE_PASS.encode("utf-8"))["schedule"]
        self.assertFalse(review_pin.done_when_check(base))
        enabled = review_pin.load_pin(data=THREE_PASS.replace('policy = "three-pass"', 'policy = "three-pass"\ndone_when_check = true').encode("utf-8"))["schedule"]
        self.assertTrue(review_pin.done_when_check(enabled))
        disabled = review_pin.load_pin(data=THREE_PASS.replace('policy = "three-pass"', 'policy = "three-pass"\ndone_when_check = false').encode("utf-8"))["schedule"]
        self.assertFalse(review_pin.done_when_check(disabled))
        for bad in ('"yes"', "1"):
            bad_pin = THREE_PASS.replace('policy = "three-pass"', f'policy = "three-pass"\ndone_when_check = {bad}').encode("utf-8")
            with self.assertRaises(review_pin.Refused) as ctx:
                review_pin.load_pin(data=bad_pin)
            self.assertIn("done_when_check needs true or false", str(ctx.exception))
            self.assertTrue(any("done_when_check needs true or false" in f for f in review_pin.faults(data=bad_pin)))

    def test_audit_rate_pin_key_bounds_and_rejections(self):
        base = review_pin.load_pin(data=THREE_PASS.encode("utf-8"))["schedule"]
        self.assertEqual(review_pin.audit_rate(base), 0.0)
        for raw, expected in (("0", 0.0), ("0.0", 0.0), ("0.1", 0.1), ("1", 1.0), ("1.0", 1.0)):
            with self.subTest(valid=raw):
                text = THREE_PASS.replace('policy = "three-pass"', f'policy = "three-pass"\naudit_rate = {raw}')
                sched = review_pin.load_pin(data=text.encode("utf-8"))["schedule"]
                self.assertEqual(review_pin.audit_rate(sched), expected)
                done = self.run_cli(text, "--check")
                self.assertEqual(done.returncode, 0, done.stderr)
        for bad in ("1.5", "-0.1", '"0.1"', "true", "false", "nan", "inf", "-inf", "9" * 310):
            with self.subTest(invalid=bad):
                text = THREE_PASS.replace('policy = "three-pass"', f'policy = "three-pass"\naudit_rate = {bad}')
                with self.assertRaises(review_pin.Refused) as ctx:
                    review_pin.load_pin(data=text.encode("utf-8"))
                self.assertIn("audit_rate needs a finite number from 0 to 1", str(ctx.exception))
                self.assertTrue(any("audit_rate needs a finite number from 0 to 1" in f
                                    for f in review_pin.faults(data=text.encode("utf-8"))))
                done = self.run_cli(text, "--check")
                self.assertEqual(done.returncode, 2)
                self.assertIn("audit_rate needs a finite number from 0 to 1", done.stderr)


class Fallback(Cases):
    SOUND = '\n[fallback]\ncli = "agy"\nmodel = "gemini-4-neon-high"\n'

    def test_a_sound_fallback_loads_without_faults(self):
        for base in (HEAD, ROTATION, THREE_PASS):
            text = base + self.SOUND
            self.assertEqual(load(text)["fallback"], {"cli": "agy", "model": "gemini-4-neon-high"})
            self.assertEqual(review_pin.faults(data=text.encode("utf-8")), [])

    def test_a_bad_cli_or_model_refuses_and_faults_reports_it(self):
        for old, new, needle in (('cli = "agy"', 'cli = "bash"', "reviewer 'fallback' needs cli"),
                                 ('"gemini-4-neon-high"', "123", "reviewer 'fallback' has a malformed model")):
            with self.subTest(needle=needle):
                text = HEAD + self.SOUND.replace(old, new)
                self.refuses(text, needle)
                (found,) = review_pin.faults(data=text.encode("utf-8"))
                self.assertIn(needle, found)

    def test_a_fallback_that_cannot_run_the_scheduled_efforts_refuses(self):
        # The stamp holds every pass to the scheduled effort, so such a stand-in's review could never close a section.
        orchestrator = THREE_PASS + self.SOUND.replace("gemini-4-neon-high", "gemini-pro-orchestrator")
        self.refuses(orchestrator, "reviewer 'fallback'", "manages its own effort")
        self.assertIn("manages its own effort", " ".join(review_pin.faults(data=orchestrator.encode("utf-8"))))
        # A schedule at `max` (a Claude reviewer takes it) with a Codex stand-in that does not.
        claude = THREE_PASS.replace('cli = "codex"\nmodel = "gpt-6.2-astra"', 'cli = "claude"\nmodel = "claude-opus-5-5"') \
            .replace('claude = ["astra"]', 'codex = ["astra"]') \
            .replace('[schedule.completion]\neffort = "medium"', '[schedule.completion]\neffort = "max"')
        load(claude)
        codex = claude + '\n[fallback]\ncli = "codex"\nmodel = "gpt-6.2-astra"\n'
        self.refuses(codex, "[fallback]", "max")
        self.assertIn("max", " ".join(review_pin.faults(data=codex.encode("utf-8"))))


class SameFamily(Cases):
    """`same_family = ["codex"]`: Codex may review a Codex runner's work; no other writer may opt in."""
    CODEX = THREE_PASS.replace("schema_version = 1\n", 'schema_version = 1\nsame_family = ["codex"]\n', 1) \
        .replace('claude = ["astra"]\n', 'claude = ["astra"]\ncodex = ["astra"]\n', 1)

    def test_a_codex_writer_routes_to_a_codex_reviewer_with_the_opt_in(self):
        self.assertEqual(load(self.CODEX)["routes"]["codex"], ["astra"])
        self.assertEqual(review_pin.faults(data=self.CODEX.encode("utf-8")), [])

    def test_without_the_opt_in_a_codex_route_to_codex_is_refused(self):
        self.refuses(self.CODEX.replace('same_family = ["codex"]\n', ""), "route 'codex' names astra",
                     'same_family = ["codex"]')

    def test_no_writer_but_codex_may_be_named(self):
        for bad in ('["claude"]', '["agy"]', '["codex", "codex"]', "[]", '"codex"', '["codex", "claude"]'):
            with self.subTest(same_family=bad):
                text = self.CODEX.replace('same_family = ["codex"]', f"same_family = {bad}")
                self.refuses(text, "same_family may only list codex")
                self.assertIn("same_family may only list codex, once: no other writer is reviewed by its own family",
                              review_pin.faults(data=text.encode("utf-8")))

    def test_the_opt_in_does_not_let_another_writer_review_itself(self):
        text = self.CODEX.replace("[reviewers.astra]", '[reviewers.opus]\ncli = "claude"\nmodel = "claude-opus-5-5"\n'
                                  'effort = "high"\n\n[reviewers.astra]', 1) \
            .replace('claude = ["astra"]\n', 'claude = ["opus"]\n', 1)
        self.refuses(text, "route 'claude' names opus, of the writer's own family")

    def test_only_codex_reviewing_codex_counts_as_a_same_family_review(self):
        count = review_pin.counts_as_review
        self.assertTrue(count("codex", "codex", ["codex"]))
        self.assertFalse(count("codex", "codex", ()))
        self.assertTrue(count("claude", "codex", ()))
        self.assertTrue(count("codex", "agy", ()))
        for writer, cli in (("claude", "claude"), ("agy", "agy"), ("gemini", "agy"), ("codex", None),
                            (None, "codex"), ("codex", "other")):
            with self.subTest(writer=writer, cli=cli):
                self.assertFalse(count(writer, cli, ["codex", "claude", "agy", "gemini"]))

    def test_a_codex_self_review_counts_only_while_the_project_pin_opts_in(self):
        entry = {"reviewer": "astra", "writer": "codex", "cli": "codex", "review": "ok\nOVERALL: approve"}
        with tempfile.TemporaryDirectory() as tmp:
            pin = Path(tmp) / "reviewers.toml"
            saved = review_pin.PIN
            review_pin.PIN = pin
            try:
                self.assertFalse(review_pin.returned_review(entry), "no pin: no opt-in")
                pin.write_text(self.CODEX, encoding="utf-8")
                self.assertTrue(review_pin.returned_review(entry))
                self.assertFalse(review_pin.returned_review({**entry, "writer": "claude", "cli": "claude"}))
                # A pin that only routes Claude (the rotation replay the opt-in must govern) counts no self-review.
                pin.write_text(ROTATION + "\n", encoding="utf-8")
                self.assertFalse(review_pin.returned_review(entry))
                self.assertEqual(review_pin.scheduled(load(ROTATION)["schedule"], "round", [entry], True),
                                 review_pin.scheduled(load(ROTATION)["schedule"], "round", [], True))
            finally:
                review_pin.PIN = saved

    def test_the_governing_pin_wins_over_the_working_tree_in_both_directions(self):
        entry = {"reviewer": "astra", "writer": "codex", "cli": "codex", "review": "ok\nOVERALL: approve"}
        with tempfile.TemporaryDirectory() as tmp:
            pin = Path(tmp) / "reviewers.toml"
            saved = review_pin.PIN
            review_pin.PIN = pin
            try:
                pin.write_text(self.CODEX, encoding="utf-8")  # the working tree opts in ...
                with review_pin.governed_by(()):  # ... but the section ran under a pin that did not
                    self.assertFalse(review_pin.returned_review(entry))
                pin.write_text(ROTATION + "\n", encoding="utf-8")  # the working tree dropped the opt-in ...
                with review_pin.governed_by(["codex"]):  # ... after the section ran under one that had it
                    self.assertTrue(review_pin.returned_review(entry))
                    with review_pin.governed_by(()):
                        self.assertFalse(review_pin.returned_review(entry), "the innermost governing pin wins")
                    self.assertTrue(review_pin.returned_review(entry))
                self.assertFalse(review_pin.returned_review(entry))
            finally:
                review_pin.PIN = saved


if __name__ == "__main__":
    unittest.main()
