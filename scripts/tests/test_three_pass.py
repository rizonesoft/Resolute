"""scripts/review-dispatch.py under policy = "three-pass": the pass order, the section's own pin, the caps, blocking
levels, lens verdict lines and conditional lenses, driven through the command line with a fake reviewer in a real git
repository."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import textwrap
import time
import unittest
import unittest.mock

# The scratch repository and the fake reviewer CLIs; unittest discovery puts this folder on sys.path.
from test_review_dispatch import Harness

SCRIPTS_DIR = Path(__file__).resolve().parents[1]

PIN = textwrap.dedent('''\
    schema_version = 1

    [reviewers.sol]
    cli = "codex"
    model = "gpt-6.1-sol"
    effort = "xhigh"

    [routes]
    claude = ["sol"]
    gemini = ["sol"]

    [schedule]
    policy = "three-pass"
    pass_cap = 5

    [schedule.lenses]
    concurrency = "Which lock or teardown order is wrong on two CPUs?"

    [schedule.plan]
    effort = "medium"
    lenses = ["plan"]

    [[schedule.rounds]]
    effort = "medium"
    lenses = ["adversarial", "integration"]

    [schedule.completion]
    effort = "medium"
    lenses = ["plan-delivery", "record"]

    [schedule.reconciliation]
    effort = "medium"
    lenses = ["adversarial", "plan-delivery", "record"]

    [[schedule.conditional]]
    lenses = ["concurrency"]
    passes = ["plan", "round"]
    paths = ["src/kernel/"]
''')
RECORD = "docs/reviews/00-core/D00-T01-s1.md"
TODO_FILE = """---
schema_version: 1
id: core
domain: 00-core
status: active
title: "TODO-01 -- Core"
---

# TODO-01 -- Core

> **Goal:** g.

> **Current state:** c.

## Inputs

- i

## Outcome

- o

**Adjacency:** all=not-applicable (fixture)

## Implementation Order

| Order | Section | Deliverable | Depends On | Status |
| ----- | ------- | ----------- | ---------- | ------ |
| 1 | §1 | Thing | -- | [ ] |

## 1. Thing

> **Started:** 2026-11-17T00:00Z

**Phase:** 0
**Needs:** none
**Surface:** no

**Build order:**

1. Do it. Done when: it shows.

- [x] Work.
- [ ] Commit: `x: thing`

**Test checkpoint:** `true` exits 0; {how}.

## Verification

- v
"""


def reply(kind, lenses, top="none", gaps=False):
    """A complete reply of one kind: a verdict line per lens, HIGHEST, and the kind's final lines."""
    lines = [f"LENS {name}: {'findings' if gaps else 'clean'}" for name in lenses] + [f"HIGHEST: {top}"]
    if kind == "plan":
        lines += ["PLAN: gaps" if gaps else "PLAN: complete"]
    if kind in ("plan", "round"):
        lines += ["OVERALL: needs-attention" if gaps else "OVERALL: approve"]
    else:
        lines += [f"{kind.upper()}: {'gaps' if gaps else 'complete'}"]
    return "\n".join(["1. P2 a.py:3 is wrong." if gaps else "Nothing found.", *lines])


LENSES = {"plan": ["plan"], "round": ["adversarial", "integration"], "completion": ["plan-delivery", "record"],
          "reconciliation": ["adversarial", "plan-delivery", "record"]}


class ThreePass(Harness):
    def setUp(self):
        super().setUp()
        self.git_dir = str(Path(shutil.which("git")).parent)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "T")
        self.git("config", "core.autocrlf", "false")
        self.record = self.repo / RECORD
        self.base = self.commit("pin", {".conclave/reviewers.toml": PIN})

    def git(self, *args):
        done = subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def commit(self, message, files=None):
        for name, text in (files or {}).items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def dispatch_env(self, **modes):
        # The dispatcher asks git for the section's pin and changed files, so git is on the fake PATH here.
        system_root = {"SYSTEMROOT": os.environ["SYSTEMROOT"]} if os.name == "nt" else {}
        return {"PATH": os.pathsep.join([str(self.bin), str(Path(sys.executable).parent), self.git_dir]),
                "FAKE_LOG": str(self.log), "FAKE_CHILD_PID": str(Path(self._tmp.name) / "child.pid"),
                "CONCLAVE_WRITER_MODEL": "claude-opus-4-6", **system_root,
                **{var: str(self.scratch) for var in ("TMP", "TEMP", "TMPDIR")},
                **{f"FAKE_{k.upper()}": v for k, v in modes.items()}}

    def dispatch(self, *args, **modes):
        result = subprocess.run([sys.executable, "-B", str(self.repo / "scripts/review-dispatch.py"), *args],
                                capture_output=True, text=True, env=self.dispatch_env(**modes), timeout=60,
                                cwd=str(self.repo))
        summary = json.loads(result.stdout) if result.stdout.strip().startswith("{") else None
        return result, summary

    def run_pass(self, kind, candidate, say=None, top="none", gaps=False, extra=(), record=True, writer="claude"):
        say = reply(kind, LENSES[kind], top, gaps) if say is None else say
        args = ["--kind", kind, "--writer", writer, "--prompt", str(self.prompt), *extra]
        args += ["--candidate", candidate] if candidate else []
        args += ["--record", str(self.record)] if record else []
        return self.dispatch(*args, codex="say", say=say)

    def refused(self, kind, candidate, needle, **kwargs):
        before = len(self.calls())
        result, _ = self.run_pass(kind, candidate, **kwargs)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn(needle, result.stderr)
        self.assertEqual(len(self.calls()), before, "a refused pass must not reach the reviewer")
        return result

    def ok(self, kind, candidate, **kwargs):
        result, summary = self.run_pass(kind, candidate, **kwargs)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return summary

    def findings(self):
        return self.module().read_findings(self.record.read_bytes().decode("utf-8"))

    def resolve(self, sha, note=None):
        """Append a writer resolution entry naming commit `sha` to `self.record`."""
        line = note if note is not None else f"- Implemented: gap 1, repaired gap, in {sha[:8]} at src/app/a.py:1; unittest -> 1 passed"
        with open(self.record, "a", encoding="utf-8", newline="") as handle:
            handle.write(f"\n{line}\n")

    def to_completion(self, top="P2", gaps=True):
        """Plan, build, round, then a completion review; returns the last candidate."""
        self.ok("plan", self.base)
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        self.ok("round", built)
        self.ok("completion", built, top=top, gaps=gaps)
        return built


class Chain(ThreePass):
    def test_a_whole_chain_runs_and_reads_back(self):
        plan = self.ok("plan", self.base, gaps=True, top="P2")
        self.assertEqual((plan["kind"], plan["candidate"], plan["lenses"], plan["effort"]),
                         ("plan", self.base, ["plan"], "medium"))
        self.assertEqual((plan["highest"], plan["blocking"]), ("P2", True))
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        rnd = self.ok("round", built)
        self.assertEqual((rnd["position"], rnd["severity_stop"], rnd["escalated"], rnd["round"], rnd["candidate"]),
                         (1, False, False, 1, built))
        self.assertEqual((rnd["highest"], rnd["blocking"]), ("none", False))
        completion = self.ok("completion", built, gaps=True, top="P2")
        self.assertEqual(completion["lenses"], ["plan-delivery", "record"])
        repaired = self.commit("repair", {"src/app/a.py": "x = 2\n"})
        self.resolve(repaired)
        done = self.ok("reconciliation", repaired)
        self.assertEqual((done["kind"], done["candidate"], done["recorded"]), ("reconciliation", repaired, True))
        found = self.findings()
        self.assertEqual([len(found[k]) for k in ("plans", "rounds", "completions", "reconciliations")], [1, 1, 1, 1])
        self.assertEqual(found["rounds"][0]["candidate"], built)
        self.assertEqual(found["reconciliations"][0]["lenses"], ["adversarial", "plan-delivery", "record"])
        listing, _ = self.dispatch("--list-rounds", "--records", str(self.repo / "docs/reviews"))
        self.assertIn("Reconciliation review: sol", listing.stdout)
        # The reviewer was given each lens's question and the verdict line it owes.
        prompt = self.calls()[1]["stdin"]
        self.assertIn("LENS adversarial: <clean|findings>", prompt)
        self.assertIn("- `integration`:", prompt)

    def test_a_kept_chain_is_refused_before_a_reviewer_runs_and_left_as_it_was(self):
        # D00 T01 §9: the todo kit's replan keeps a section's earlier chain as -chain<k>.md, closed to new passes.
        self.ok("plan", self.base)
        kept = self.record.with_name(self.record.stem + "-chain1.md")
        self.record.replace(kept)
        before = kept.read_bytes()
        self.record = kept
        for kind in ("plan", "round", "completion", "reconciliation"):
            with self.subTest(kind):
                self.refused(kind, self.base, "is a kept earlier review chain")
        # Round 1 of D00 T01 §9: Windows folds the case, so the same file by another spelling is the same chain.
        self.record = kept.with_name(kept.name.upper().replace(".MD", ".md"))
        self.refused("round", self.base, "is a kept earlier review chain")
        self.assertEqual(kept.read_bytes(), before, "a refused pass changed the kept chain")

    def test_a_pass_out_of_order_is_refused_before_a_reviewer_runs(self):
        self.refused("round", self.base, "needs the section's returned plan review first")
        self.refused("completion", self.base, "needs the section's returned plan review first")
        self.ok("plan", self.base)
        self.refused("plan", self.base, "the plan review runs once")
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        self.refused("round", None, "a section's round needs --candidate")
        self.refused("round", "0" * 40, "is not a commit in this repository")
        self.git("checkout", "-q", "--orphan", "other")
        unrelated = self.commit("unrelated", {"z.txt": "z\n"})
        self.git("checkout", "-q", "main")
        self.refused("round", unrelated, "does not descend from the plan review's")
        self.refused("completion", built, "after the section's returned round")
        self.refused("reconciliation", built, "a reconciliation follows one round and a completion")
        self.ok("round", built)
        self.refused("round", built, "allows one round")
        self.refused("completion", self.base, "does not descend from the round's")
        self.ok("completion", built, gaps=True, top="P2")
        self.refused("completion", built, "runs once")
        self.refused("reconciliation", self.base, "does not descend from the last pass's")
        repaired = self.commit("repair", {"src/app/a.py": "x = 2\n"})
        self.resolve(repaired)
        self.ok("reconciliation", repaired)
        self.refused("reconciliation", repaired, "already returned complete")

    def test_a_complete_reconciliation_on_a_changed_contract_takes_another(self):
        # D07 T02 §1, 2026-11-17: a reconciliation ended complete on a candidate whose section text had changed since
        # the failed completion; `stamp` refused it and the dispatcher refused every further pass, so the section
        # could never stamp. The todo kit's library, beside the dispatcher, now tells the dispatcher so.
        # Beside the dispatcher in an installed project; in the SDK, the todo kit's own copy (reached through
        # .parent, which stops at the drive, so a shallow installed copy is never asked for a parent it lacks).
        library = SCRIPTS_DIR / "lib/todo_graph.py"
        if not library.is_file():
            library = SCRIPTS_DIR.parent.parent.parent / "todo/templates/scripts/lib/todo_graph.py"
        if not library.is_file():
            library = None
        if library is None:
            self.skipTest("the todo kit's scripts/lib/todo_graph.py is not beside this reviewer kit")
        (self.repo / "scripts/lib").mkdir(exist_ok=True)
        shutil.copy(library, self.repo / "scripts/lib/todo_graph.py")
        todo = "todo/00-core/TODO-01-core.md"
        # A whole TODO file the stamp accepts: the section's checklist done but its Commit, its Started line at the
        # commit the plan review reads, and the indexes that list it.
        section = TODO_FILE.replace("{how}", "{how}")
        indexes = {"todo/00-core/INDEX.md": "# Index\n- TODO-01-core.md\n",
                   "todo/TODO-00-INDEX.md": "# Index\n- 00-core/TODO-01-core.md\n"}
        # Under a pin with blocking levels (plan review P1 of D01 T02 §11): the complete reconciliation declares
        # HIGHEST: none, which the blocking rule alone would also have refused to follow.
        blocking = PIN.replace("pass_cap = 5", 'pass_cap = 5\nblocking = ["P1", "P2"]')
        self.base = self.commit("section", {todo: section.format(how="a mutation fails it"),
                                            ".conclave/reviewers.toml": blocking, **indexes})
        built = self.to_completion()
        # Changed in its promise (the checkpoint), not by a dated note: the stamp would refuse this candidate.
        changed = self.commit("reworded", {todo: section.format(how="another mutation fails it")})
        self.resolve(changed)
        self.ok("reconciliation", changed)
        # Complete-but-unsettled contract recovery: no new resolution entry is required after a complete pass.
        restored = self.commit("restored", {todo: section.format(how="a mutation fails it").replace(
            "fails it.", "fails it. **Corrected 2026-11-17:** the mutation is named in the findings file.")})
        self.ok("reconciliation", restored)
        self.refused("reconciliation", restored, "already returned complete")
        self.assertNotEqual(built, restored)
        # And it goes on to stamp (completion review of D01 T02 §11): the library's own stamp, then the graph reads the
        # receipt back.
        import importlib.util
        spec = importlib.util.spec_from_file_location("todo_graph_under_test", self.repo / "scripts/lib/todo_graph.py")
        graph = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = graph
        spec.loader.exec_module(graph)
        record = RECORD
        receipt = graph.stamp(self.repo, "D00 T01 §1", restored, [{"round": 1, "report": record, "verdict": "clean"}],
                              ["true -> ok"], "2026-11-17", completion={"report": record, "verdict": "reconciled"},
                              plan=record)
        data = json.loads((self.repo / receipt).read_text(encoding="utf-8"))
        self.assertEqual((data["passes_spent"], data["completion"]["candidate"]), (5, restored))
        self.assertTrue(graph.graph(self.repo)["D00 T01 §1"].done)

    def test_a_repair_after_a_complete_pass_takes_one_more_reconciliation(self):
        # Impossible Fonts D02 T02 §2, 2026-12-19: the build of the reviewed commit was red and its repair could not be
        # reviewed. The todo kit's rule decides (`work_changed`), so its library is beside the dispatcher.
        library = SCRIPTS_DIR / "lib/todo_graph.py"
        if not library.is_file():
            library = SCRIPTS_DIR.parent.parent.parent / "todo/templates/scripts/lib/todo_graph.py"
        if not library.is_file():
            self.skipTest("the todo kit's scripts/lib/todo_graph.py is not beside this reviewer kit")
        (self.repo / "scripts/lib").mkdir(exist_ok=True)
        shutil.copy(library, self.repo / "scripts/lib/todo_graph.py")
        self.base = self.commit("section", {"todo/00-core/TODO-01-core.md": TODO_FILE.format(how="a mutation fails it")})
        built = self.to_completion(top="none", gaps=False)
        self.refused("reconciliation", built, "a complete one after which the work changed")
        noted = self.commit("a note", {"todo/00-core/notes.md": "a note\n"})
        self.refused("reconciliation", noted, "a complete one after which the work changed")
        repaired = self.commit("repair of a red build", {"src/app/a.py": "x = 2\n"})
        self.ok("reconciliation", repaired)
        self.refused("reconciliation", repaired, "already returned complete")
        self.ok("reconciliation", self.commit("another repair", {"src/app/a.py": "x = 3\n"}))

    def test_a_below_blocking_reconciliation_on_a_changed_contract_takes_another(self):
        # D00 T04 §1, 2026-11-26: a reconciliation ended with P3 gaps (below blocking = ["P1", "P2"]) on a
        # candidate whose section contract had changed since the failed completion; `stamp` refused `:filed` and
        # the dispatcher refused another reconciliation. Restoring the contract must take another reconciliation
        # and stamp cleanly.
        library = SCRIPTS_DIR / "lib/todo_graph.py"
        if not library.is_file():
            library = SCRIPTS_DIR.parent.parent.parent / "todo/templates/scripts/lib/todo_graph.py"
        if not library.is_file():
            self.skipTest("the todo kit's scripts/lib/todo_graph.py is not beside this reviewer kit")
        (self.repo / "scripts/lib").mkdir(exist_ok=True)
        shutil.copy(library, self.repo / "scripts/lib/todo_graph.py")
        todo = "todo/00-core/TODO-01-core.md"
        section = TODO_FILE.replace("{how}", "{how}")
        indexes = {"todo/00-core/INDEX.md": "# Index\n- TODO-01-core.md\n",
                   "todo/TODO-00-INDEX.md": "# Index\n- 00-core/TODO-01-core.md\n"}
        blocking = PIN.replace("pass_cap = 5", 'pass_cap = 5\nblocking = ["P1", "P2"]')
        self.base = self.commit("section", {todo: section.format(how="a mutation fails it"),
                                            ".conclave/reviewers.toml": blocking, **indexes})
        self.to_completion()
        changed = self.commit("reworded", {todo: section.format(how="another mutation fails it")})
        self.resolve(changed)
        self.ok("reconciliation", changed, top="P3", gaps=True)
        restored = self.commit("restored", {todo: section.format(how="a mutation fails it")})
        self.resolve(restored)
        self.ok("reconciliation", restored)
        self.refused("reconciliation", restored, "already returned complete")
        import importlib.util
        spec = importlib.util.spec_from_file_location("todo_graph_under_test_p3", self.repo / "scripts/lib/todo_graph.py")
        graph = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = graph
        spec.loader.exec_module(graph)
        record = RECORD
        receipt = graph.stamp(self.repo, "D00 T01 §1", restored, [{"round": 1, "report": record, "verdict": "clean"}],
                              ["true -> ok"], "2026-11-26", completion={"report": record, "verdict": "reconciled"},
                              plan=record)
        data = json.loads((self.repo / receipt).read_text(encoding="utf-8"))
        self.assertEqual((data["passes_spent"], data["completion"]["candidate"]), (5, restored))
        self.assertTrue(graph.graph(self.repo)["D00 T01 §1"].done)

    def test_an_older_todo_library_beside_the_dispatcher_never_crashes_it(self):
        # Round 1 of D01 T02 §11: the reviewer kit updates apart from the todo kit, so the library beside the
        # dispatcher may predate reconciliation_settles, or hold neither function.
        for library, takes_another in (
                ("def section_contract(root, sha, ref):\n    return sha\n", True),   # the promise differs per commit
                ("X = 1\n", False)):
            with self.subTest(library=library.splitlines()[0]):
                self.tearDown()
                self.setUp()
                (self.repo / "scripts/lib").mkdir(exist_ok=True)
                (self.repo / "scripts/lib/todo_graph.py").write_text(library, encoding="utf-8")
                self.to_completion()
                changed = self.commit("reworded", {"todo/x.md": "x\n"})
                self.resolve(changed)
                self.ok("reconciliation", changed)
                later = self.commit("later", {"todo/x.md": "y\n"})
                if takes_another:
                    self.ok("reconciliation", later)
                else:
                    self.refused("reconciliation", later, "already returned complete")

    def lock_path(self, record):
        module = self.module()
        with unittest.mock.patch.object(module.tempfile, "gettempdir", return_value=str(self.scratch)):
            return module.section_lock_path(str(record))

    def test_a_second_launch_of_a_sections_pass_is_refused_while_the_first_runs(self):
        # Rounds 2 and 3 of D00 T01 §2: two launches both passed the order check and both spent a review, and a
        # launch with a shorter timeout took a live review's lock.
        self.ok("plan", self.base)
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        lock = self.lock_path(self.record)
        live = f"{os.getpid()} {time.time() + 1800:.0f} feedfeedfeedfeed"  # a live owner: this test process
        lock.write_text(live, encoding="ascii")
        # The running review's own expiry decides, not this launch's timeout.
        self.refused("round", built, "is already running", extra=("--timeout", "1"))
        self.assertEqual(lock.read_text(encoding="ascii"), live, "a refused launch must leave the other run's lock")
        # A lock past the expiry its owner wrote belongs to a dead run: it is taken over, and released afterwards.
        lock.write_text(f"12345 {time.time() - 5:.0f} feedfeedfeedfeed", encoding="ascii")
        self.ok("round", built)
        self.assertFalse(lock.exists())
        self.assertFalse(lock.with_name(lock.name + ".takeover").exists())

    def test_an_expired_lock_is_taken_over_by_one_launch_at_a_time(self):
        self.ok("plan", self.base)
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        lock = self.lock_path(self.record)
        expired = f"12345 {time.time() - 5:.0f} feedfeedfeedfeed"
        lock.write_text(expired, encoding="ascii")
        takeover = lock.with_name(lock.name + ".takeover")
        takeover.write_text("another launch", encoding="ascii")
        self.refused("round", built, "is already running")
        self.assertEqual(lock.read_text(encoding="ascii"), expired)
        # An abandoned takeover is cleared, so the launch after it goes through.
        old = time.time() - 3600
        os.utime(takeover, (old, old))
        self.refused("round", built, "is already running")
        self.assertFalse(takeover.exists())
        self.ok("round", built)
        # A lock that cannot be read is believed for the grace period, then taken over.
        lock.write_text("garbage", encoding="ascii")
        self.refused("completion", built, "is already running")
        os.utime(lock, (old, old))
        self.ok("completion", built)

    def test_a_lock_whose_owner_was_killed_is_taken_over_before_its_expiry(self):
        # 2026-11-12: a dispatch ended with taskkill /F never released its lock, and the section's next pass was
        # refused for the rest of the dead run's half-hour expiry.
        self.ok("plan", self.base)
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        lock = self.lock_path(self.record)
        lock.write_text(f"{gone.pid} {time.time() + 1800:.0f} feedfeedfeedfeed", encoding="ascii")
        self.ok("round", built)
        self.assertFalse(lock.exists())
        # A lock that cannot be read is still believed: no owner can be checked.
        lock.write_text("garbage", encoding="ascii")
        self.refused("completion", built, "is already running")

    @unittest.skipUnless(os.name == "posix", "on Windows the reviewer's kill-on-close job ends with the dispatcher")
    def test_a_killed_dispatchers_live_reviewer_keeps_the_lock_until_its_group_ends(self):
        # Review of the dead-owner takeover: on Linux and WSL the reviewer runs in its own session, so a dispatcher
        # killed with SIGKILL leaves it running, and a takeover then would pay for a second review alongside it.
        import signal
        self.ok("plan", self.base)
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        child_pid = Path(self._tmp.name) / "child.pid"
        args = ["--kind", "round", "--writer", "claude", "--prompt", str(self.prompt), "--candidate", built,
                "--record", str(self.record), "--timeout", "120"]
        dispatcher = subprocess.Popen([sys.executable, "-B", str(self.repo / "scripts/review-dispatch.py"), *args],
                                      env=self.dispatch_env(codex="sleepchild"), cwd=str(self.repo),
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        group = None
        try:
            deadline = time.monotonic() + 30
            while not child_pid.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(child_pid.exists(), "the fake reviewer never started its child")
            os.kill(dispatcher.pid, signal.SIGKILL)
            dispatcher.wait(timeout=30)
            lock = self.lock_path(self.record)
            fields = lock.read_text(encoding="ascii").split()
            self.assertEqual(len(fields), 4, "the lock does not name the reviewer's process group")
            group = int(fields[3].partition(":")[0])
            self.refused("round", built, "is already running")  # its reviewer is still running
            os.killpg(group, signal.SIGKILL)
            child = int(child_pid.read_text())
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                try:
                    os.killpg(group, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.05)
            with self.assertRaises(ProcessLookupError):
                os.kill(child, 0)
            group = None
            self.ok("round", built)  # the dispatcher and its reviewer are both gone: the lock is free
            self.assertFalse(lock.exists())
        finally:
            if dispatcher.poll() is None:
                dispatcher.kill()
                dispatcher.wait()
            if group is not None:
                try:
                    os.killpg(group, signal.SIGKILL)
                except ProcessLookupError:
                    pass  # the group ended already

    def start_killed_review(self):
        """A round whose dispatcher was killed with SIGKILL while its reviewer (and the reviewer's child) runs on:
        returns (built, lock path, reviewer group, child pid)."""
        import signal
        self.ok("plan", self.base)
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        child_pid = Path(self._tmp.name) / "child.pid"
        args = ["--kind", "round", "--writer", "claude", "--prompt", str(self.prompt), "--candidate", built,
                "--record", str(self.record), "--timeout", "120"]
        dispatcher = subprocess.Popen([sys.executable, "-B", str(self.repo / "scripts/review-dispatch.py"), *args],
                                      env=self.dispatch_env(codex="sleepchild"), cwd=str(self.repo),
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 30
        while not child_pid.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        os.kill(dispatcher.pid, signal.SIGKILL)
        dispatcher.wait(timeout=30)
        self.assertTrue(child_pid.exists(), "the fake reviewer never started its child")
        lock = self.lock_path(self.record)
        group = int(lock.read_text(encoding="ascii").split()[3].partition(":")[0])
        self.addCleanup(self.end_group, group)
        return built, lock, group, int(child_pid.read_text())

    def end_group(self, group):
        import signal
        try:
            os.killpg(group, signal.SIGKILL)
        except ProcessLookupError:
            pass  # already ended by the test

    def expire(self, lock, started=None):
        fields = lock.read_text(encoding="ascii").split()
        fields[1] = f"{time.time() - 5:.0f}"
        if started is not None:
            fields[3] = f"{fields[3].partition(':')[0]}:{started}"
        lock.write_text(" ".join(fields), encoding="ascii")

    @unittest.skipUnless(os.name == "posix", "the reviewer group is recorded on Linux and WSL")
    def test_an_overdue_reviewer_of_a_killed_dispatcher_is_ended_before_the_takeover(self):
        # Review of the dead-owner takeover: past its expiry the killed dispatcher's reviewer still ran, and the
        # expiry alone admitted a second review beside it.
        built, lock, group, child = self.start_killed_review()
        self.expire(lock)
        self.ok("round", built)  # the overdue group is ended, then the pass runs
        with self.assertRaises(ProcessLookupError):
            os.killpg(group, 0)
        with self.assertRaises(ProcessLookupError):
            os.kill(child, 0)

    @unittest.skipUnless(os.name == "posix", "the reviewer group is recorded on Linux and WSL")
    def test_an_overdue_group_whose_leader_exited_is_still_ended_by_its_members(self):
        # Third review of the takeover: with the leader gone, /proc had no start time for it, the cleanup refused, and
        # the leader's surviving child blocked the section for ever.
        import signal
        built, lock, group, child = self.start_killed_review()
        os.kill(group, signal.SIGKILL)  # the reviewer itself; its child, in the same group, runs on
        deadline = time.monotonic() + 30
        while self.module()._start_time(group) != "0" and time.monotonic() < deadline:
            time.sleep(0.05)
        os.killpg(group, 0)  # the group lives on in the child
        self.expire(lock)
        self.ok("round", built)
        with self.assertRaises(ProcessLookupError):
            os.kill(child, 0)
    @unittest.skipUnless(os.name == "posix", "the reviewer group is recorded on Linux and WSL")
    def test_a_group_whose_start_time_differs_is_never_ended_and_keeps_the_lock(self):
        built, lock, group, child = self.start_killed_review()
        self.expire(lock, started="1")  # as if the id now named another process
        self.refused("round", built, "is already running")
        os.killpg(group, 0)  # untouched: still alive

    @unittest.skipUnless(os.name == "posix", "the gate is the POSIX launcher")
    def test_the_gate_runs_the_reviewer_only_after_go(self):
        module = self.module()
        for say, ran in ((b"go", True), (b"", False)):
            with self.subTest(say=say):
                marker = Path(self._tmp.name) / f"ran-{ran}"
                read, write = os.pipe()
                status, status_write = os.pipe()
                launcher = subprocess.Popen([sys.executable, "-c", module.REVIEWER_GATE, str(read), str(status_write),
                                             sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"],
                                            pass_fds=(read, status_write))
                os.close(read)
                os.close(status_write)
                os.write(write, say) if say else None
                os.close(write)
                self.assertEqual(launcher.wait(timeout=30), 0 if ran else 125)
                self.assertEqual(marker.exists(), ran)
                if ran:
                    self.assertEqual(module.read_exec_status(status), "", "a successful exec closes the status pipe")
                os.close(status)

    @unittest.skipUnless(os.name == "posix", "the reviewer group is recorded on Linux and WSL")
    def test_a_group_that_cannot_be_recorded_runs_no_reviewer(self):
        module = self.module()
        lock = Path(self._tmp.name) / "held.lock"
        lock.write_text("someone else's lock", encoding="ascii")
        marker = Path(self._tmp.name) / "reviewer-ran"
        out = Path(self._tmp.name) / "out.txt"
        real = module.note_reviewer_group

        def slow_refusal(group):
            time.sleep(1.5)  # long enough for a reviewer let through without the gate to have run
            real(group)
        with unittest.mock.patch.dict(module._HELD, {"path": lock, "owned": "this run's text"}), \
                unittest.mock.patch.object(module, "note_reviewer_group", slow_refusal):
            code, why = module.run([sys.executable, "-c", f"open({str(marker)!r}, 'w').close()"], None, 30, [out])
        self.assertIsNone(code)
        self.assertIn("could not start: record the reviewer's group", why)
        time.sleep(0.5)
        self.assertFalse(marker.exists(), "the reviewer ran although its group was not recorded")

    def test_the_lock_is_renewed_for_the_fallback(self):
        # The first reviewer used up its time and its group stands in the lock: neither may speak for the second one.
        module = self.module()
        lock = Path(self._tmp.name) / "held.lock"
        first = f"{os.getpid()} {time.time() - 1:.0f} token 999999:1"
        lock.write_text(first, encoding="ascii")
        with unittest.mock.patch.dict(module._HELD, {"path": lock, "owned": first}):
            module.renew_section_lock(120)
            pid, expiry, token = lock.read_text(encoding="ascii").split()
            self.assertEqual((pid, token), (str(os.getpid()), "token"))
            self.assertGreater(float(expiry), time.time() + 120)
            self.assertFalse(module._lock_free(lock), "a second launch could take the lock while the fallback reads")
            module.release_section(lock, module._HELD["owned"])
        self.assertFalse(lock.exists())
        module.renew_section_lock(120)  # a pass that holds no lock renews none

    @unittest.skipUnless(os.name == "nt", "the kill-on-close job is Windows only")
    def test_a_dispatcher_killed_on_windows_takes_its_reviewer_down_and_frees_the_lock(self):
        # taskkill /F is TerminateProcess: no finally runs, so the job's kill-on-close limit must end the reviewer.
        self.ok("plan", self.base)
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        child_pid = Path(self._tmp.name) / "child.pid"
        args = ["--kind", "round", "--writer", "claude", "--prompt", str(self.prompt), "--candidate", built,
                "--record", str(self.record), "--timeout", "120"]
        dispatcher = subprocess.Popen([sys.executable, "-B", str(self.repo / "scripts/review-dispatch.py"), *args],
                                      env=self.dispatch_env(codex="sleepchild"), cwd=str(self.repo),
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 30
            while not child_pid.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(child_pid.exists(), "the fake reviewer never started its child")
            dispatcher.kill()
            dispatcher.wait(timeout=30)
            child = int(child_pid.read_text())
            module = self.module()
            deadline = time.monotonic() + 30
            while not module._process_gone(child) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(module._process_gone(child), "the reviewer's child outlived the killed dispatcher")
            self.assertTrue(self.lock_path(self.record).exists(), "a killed dispatcher cannot release its lock")
            self.ok("round", built)
        finally:
            if dispatcher.poll() is None:
                dispatcher.kill()
                dispatcher.wait()
    def test_a_review_outside_a_section_takes_no_lock(self):
        self.record = self.repo / "docs/reviews/topic.md"
        other = self.lock_path(self.record)
        other.write_text(f"{os.getpid()} {time.time() + 1800:.0f} feedfeedfeedfeed", encoding="ascii")
        self.ok("round", None)

    def test_a_completion_that_is_complete_takes_no_reconciliation(self):
        built = self.to_completion(top="none", gaps=False)
        self.refused("reconciliation", built, "a completion review that returned gaps")

    def test_a_rotation_pin_has_no_reconciliation_and_takes_no_paths(self):
        rotation = PIN.partition("[schedule]")[0]
        base = self.commit("no schedule", {".conclave/reviewers.toml": rotation})
        self.record = self.repo / "docs/reviews/00-core/D00-T01-s2.md"
        self.refused("reconciliation", base, "only policy = \"three-pass\" takes one")
        self.refused("round", None, "--paths goes with a three-pass pin", extra=("--paths", "src/kernel/a.c"))


class Incomplete(ThreePass):
    def test_a_reply_missing_a_lens_line_is_recorded_as_no_review_and_can_be_rerun(self):
        self.ok("plan", self.base)
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        partial = reply("round", ["adversarial"])
        result, summary = self.run_pass("round", built, say=partial)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIsNone(summary["reviewer"])
        self.assertEqual(summary["incomplete"], ["integration"])
        self.assertIn("incomplete: no LENS verdict line for integration", summary["failover"][0]["reason"])
        self.assertEqual(summary["review"].splitlines(), partial.splitlines())
        text = self.record.read_text(encoding="utf-8")
        self.assertIn("## Round 1: none", text)
        self.assertIn("- Skipped: sol (incomplete: no LENS verdict line for integration)", text)
        self.assertIn("LENS adversarial: clean", text)
        # It did not count as the section's round: the round runs again, and only then may the completion follow.
        self.refused("completion", built, "after the section's returned round")
        again = self.ok("round", built)
        self.assertEqual((again["round"], again["position"]), (2, 1))
        self.ok("completion", built)

    def test_a_complete_verdict_that_declares_a_blocking_finding_is_not_a_review(self):
        # Round 1 of D00 T01 §3: HIGHEST: P1 then COMPLETION: complete was recorded as a complete completion.
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        self.ok("plan", self.base)
        self.ok("round", built)
        result, summary = self.run_pass("completion", built, top="P1", gaps=False)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("ends COMPLETION: complete but declares HIGHEST: P1", summary["failover"][0]["reason"])
        self.assertIn("COMPLETION: complete", summary["review"])
        # It did not count: the completion review runs again.
        self.ok("completion", built)

    def test_a_reply_without_its_final_verdict_lines_is_incomplete_for_every_kind(self):
        no_footer = "LENS plan: clean\nHIGHEST: none\nLooks fine."
        result, summary = self.run_pass("plan", self.base, say=no_footer)
        self.assertEqual(result.returncode, 1)
        self.assertIn("no final plan verdict line", summary["failover"][0]["reason"])
        self.ok("plan", self.base)
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        self.ok("round", built)
        result, summary = self.run_pass("completion", built, say="LENS plan-delivery: clean\nLENS record: clean\nfine")
        self.assertEqual(result.returncode, 1)
        self.assertIn("no final completion verdict line", summary["failover"][0]["reason"])
        self.ok("completion", built, gaps=True, top="P2")
        repaired = self.commit("repair", {"src/app/a.py": "x = 2\n"})
        self.resolve(repaired)
        result, _ = self.run_pass("reconciliation", repaired, say=reply("reconciliation", ["adversarial"]))
        self.assertEqual(result.returncode, 1)
        # Four returned passes so far under pass_cap 5: the failed attempts did not count, so this one still runs.
        self.ok("reconciliation", repaired)
        found = self.findings()
        self.assertEqual([len(found[k]) for k in ("plans", "completions", "reconciliations")], [2, 2, 2])


class Caps(ThreePass):
    def gaps_until_refused(self, tops):
        """Completion with gaps, then one reconciliation with gaps per severity in `tops`; returns the last commit."""
        built = self.to_completion(top=tops[0])
        for n, top in enumerate(tops[1:], 1):
            built = self.commit(f"repair {n}", {"src/app/a.py": f"x = {n + 1}\n"})
            self.resolve(built)
            self.ok("reconciliation", built, gaps=True, top=top)
        return built

    def test_a_section_that_has_spent_its_passes_is_refused(self):
        last = self.gaps_until_refused(["P2", "P2", "P2"])   # plan, round, completion, two reconciliations: five
        again = self.commit("repair again", {"src/app/a.py": "x = 9\n"})
        # A pin that does not say otherwise ships at the cap.
        self.refused("reconciliation", again, "has spent its 5 review passes (pass_cap) and ships (at_cap)")
        del last

    def test_a_pin_that_holds_at_the_cap_keeps_the_section_blocked(self):
        self.base = self.commit("hold", {".conclave/reviewers.toml": PIN.replace("pass_cap = 5",
                                                                                 'pass_cap = 4\nat_cap = "hold"')})
        self.gaps_until_refused(["P2", "P2"])
        self.refused("reconciliation", self.commit("again", {"src/app/a.py": "x = 9\n"}), "(pass_cap); it stays blocked")

    def test_the_cap_is_the_one_in_the_sections_own_pin(self):
        self.base = self.commit("cap 4", {".conclave/reviewers.toml": PIN.replace("pass_cap = 5", "pass_cap = 4")})
        self.gaps_until_refused(["P2", "P2"])
        # Raising the cap in a later commit does not reach a section whose plan review read the earlier pin.
        again = self.commit("cap 9", {".conclave/reviewers.toml": PIN.replace("pass_cap = 5", "pass_cap = 9")})
        self.refused("reconciliation", again, "has spent its 4 review passes (pass_cap)")

    def test_a_section_at_a_cap_that_ships_is_told_to_stamp_capped(self):
        self.base = self.commit("ship", {".conclave/reviewers.toml": PIN.replace("pass_cap = 5",
                                                                                 'pass_cap = 4')})
        self.gaps_until_refused(["P2", "P2"])
        again = self.commit("repair again", {"src/app/a.py": "x = 9\n"})
        self.refused("reconciliation", again, "has spent its 4 review passes (pass_cap) and ships (at_cap)")

    def test_a_later_pin_that_ships_lowers_the_cap_of_a_section_under_review(self):
        self.gaps_until_refused(["P2"])  # three of five passes spent
        lower = self.commit("ship at 3", {".conclave/reviewers.toml": PIN.replace("pass_cap = 5",
                                                                                  'pass_cap = 3')})
        self.refused("reconciliation", lower, "has spent its 3 review passes (pass_cap) and ships (at_cap)")

    def test_no_progress_cap_counts_reconciliations_that_got_no_less_severe(self):
        stalled = PIN.replace("pass_cap = 5", "pass_cap = 30\nno_progress_cap = 2")
        self.base = self.commit("stall 2", {".conclave/reviewers.toml": stalled})
        # P1, then P2 (progress), then P2 and P2: two in a row without progress.
        self.gaps_until_refused(["P1", "P2", "P2"])
        mid = self.commit("repair mid", {"src/app/a.py": "x = 50\n"})
        self.resolve(mid)
        # One stalled pass so far, and a failed attempt does not add to it.
        result, _ = self.run_pass("reconciliation", mid, say="no verdict lines at all")
        self.assertEqual(result.returncode, 1)
        self.ok("reconciliation", mid, gaps=True, top="P2")
        last = self.commit("repair last", {"src/app/a.py": "x = 51\n"})
        self.refused("reconciliation", last, "made no progress (no_progress_cap 2), so it ships (at_cap)")

    def test_without_no_progress_cap_only_pass_cap_stops_the_loop(self):
        self.base = self.commit("cap 8", {".conclave/reviewers.toml": PIN.replace("pass_cap = 5", "pass_cap = 8")})
        last = self.gaps_until_refused(["P2", "P2", "P2", "P2", "P2", "P2"])
        self.refused("reconciliation", self.commit("more", {"src/app/a.py": "x = 99\n"}), "pass_cap")
        del last


def recurring_reply(times, cite=True):
    """A reconciliation that ends gaps with a P2 finding reported open in `times` passes, its mark citing the
    completion and reconciliations 1 to times - 2 unless `cite` is False; `times` None leaves the line out."""
    text = reply("reconciliation", LENSES["reconciliation"], "P2", True)
    if times is None:
        return text
    body, last = text.rsplit("\n", 1)
    cited = ", ".join(["completion", *(f"reconciliation {n}" for n in range(1, times - 1))])
    mark = f"2. P2 b.py:4 again (recurring: {cited})\n" if cite and times > 1 else ""
    return f"{mark}{body}\nRECURRING: {'none' if times == 1 else times}\n{last}"


class Recurrence(ThreePass):
    """A finding the repairs keep bringing back stops the chain; new findings at one severity never do."""

    def setUp(self):
        super().setUp()
        self.base = self.commit("recurrence 3", {".conclave/reviewers.toml":
                                                 PIN.replace("pass_cap = 5", "pass_cap = 30\nrecurrence_cap = 3")})

    def reconcile(self, times, cite=True):
        self.n = getattr(self, "n", 0) + 1
        built = self.commit(f"repair {self.n}", {"src/app/a.py": f"x = {self.n + 1}\n"})
        self.resolve(built)
        self.ok("reconciliation", built, say=recurring_reply(times, cite))
        return built

    def next_candidate(self):
        return self.commit("repair next", {"src/app/a.py": "x = 99\n"})

    def test_a_finding_open_in_three_passes_stops_the_chain(self):
        self.to_completion()
        self.reconcile(2)
        self.reconcile(3)
        self.refused("reconciliation", self.next_candidate(), "(recurrence_cap 3), so the section ships (at_cap)")

    def test_new_findings_at_one_severity_keep_the_chain_running(self):
        self.to_completion()
        for _ in range(4):
            self.reconcile(1)
        nxt = self.next_candidate()
        self.resolve(nxt)
        self.ok("reconciliation", nxt, say=recurring_reply(1))

    def test_an_uncited_count_does_not_stop_the_chain(self):
        self.to_completion()
        self.reconcile(1)
        self.reconcile(3, cite=False)
        nxt = self.next_candidate()
        self.resolve(nxt)
        self.ok("reconciliation", nxt, say=recurring_reply(1))

    def test_a_reconciliation_without_its_line_is_incomplete_and_is_asked_for_it(self):
        self.to_completion()
        built = self.commit("repair", {"src/app/a.py": "x = 2\n"})
        self.resolve(built)
        result, summary = self.run_pass("reconciliation", built, say=recurring_reply(None))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("no single RECURRING line", summary["failover"][0]["reason"])
        self.assertIn("RECURRING: <n>", self.calls()[-1]["stdin"])
        self.assertIn("takes no number", self.calls()[-1]["stdin"])

        self.ok("reconciliation", built, say=recurring_reply(1))

    def test_a_pin_without_the_cap_never_asks_for_the_line(self):
        self.base = self.commit("no cap", {".conclave/reviewers.toml": PIN})
        self.to_completion()
        built = self.commit("repair", {"src/app/a.py": "x = 2\n"})
        self.resolve(built)
        self.ok("reconciliation", built, say=recurring_reply(None))

class Blocking(ThreePass):
    def setUp(self):
        super().setUp()
        pin = PIN.replace("pass_cap = 5", 'pass_cap = 9\nblocking = ["P1", "P2"]')
        self.base = self.commit("blocking", {".conclave/reviewers.toml": pin})

    def test_a_pass_below_the_blocking_levels_takes_no_further_pass(self):
        built = self.to_completion(top="P3")
        repaired = self.commit("repair", {"src/app/a.py": "x = 2\n"})
        self.refused("reconciliation", repaired, "worst finding is P3, below the pin's blocking levels (P1, P2)")
        del built

    def test_a_pin_without_blocking_never_ends_the_loop_on_severity(self):
        # Round 1 of D00 T01 §2: a reply ending HIGHEST: none then COMPLETION: gaps crashed on the missing key.
        self.base = self.commit("no blocking", {".conclave/reviewers.toml": PIN})
        self.to_completion(top="none")
        repaired = self.commit("repair", {"src/app/a.py": "x = 2\n"})
        self.resolve(repaired)
        self.ok("reconciliation", repaired)

    def test_a_blocking_pass_is_followed_by_a_reconciliation(self):
        self.to_completion(top="P2")
        repaired = self.commit("repair", {"src/app/a.py": "x = 2\n"})
        self.resolve(repaired)
        self.ok("reconciliation", repaired, gaps=True, top="P3")
        # That reconciliation ended below the blocking levels, so the loop ends there too.
        self.refused("reconciliation", self.commit("more", {"src/app/a.py": "x = 3\n"}), "below the pin's blocking")

    def test_the_summary_says_whether_the_worst_finding_blocks(self):
        for top, want in (("P2", ("P2", True)), ("P3", ("P3", False)), ("none", ("none", False))):
            with self.subTest(top=top):
                summary = self.ok("plan", self.base, top=top, gaps=top != "none", record=False)
                self.assertEqual((summary["highest"], summary["blocking"]), want)
        # Round 2 of D00 T01 §3: a reply with no HIGHEST line gave the blocking rule nothing to read. It is incomplete.
        silent = "LENS plan: findings\nPLAN: gaps\nOVERALL: needs-attention"
        result, summary = self.run_pass("plan", self.base, say=silent, record=False)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("no HIGHEST line", summary["failover"][0]["reason"])
        self.assertNotIn("blocking", summary)


class SectionPin(ThreePass):
    def test_a_section_finishes_under_the_pin_its_plan_review_read(self):
        self.ok("plan", self.base)
        changed = PIN.replace('model = "gpt-6.1-sol"', 'model = "gpt-9-other"').replace(
            'lenses = ["adversarial", "integration"]', 'lenses = ["quality"]')
        built = self.commit("pin moved", {".conclave/reviewers.toml": changed, "src/app/a.py": "x = 1\n"})
        summary = self.ok("round", built)
        self.assertEqual((summary["model"], summary["lenses"]), ("gpt-6.1-sol", ["adversarial", "integration"]))
        self.assertIn("gpt-6.1-sol", self.calls()[-1]["argv"])
        # A working-tree pin that no longer loads, or has switched policy, does not stop the section either.
        (self.repo / ".conclave/reviewers.toml").write_text("not toml [", encoding="utf-8")
        self.ok("completion", built)

    def test_a_section_whose_pin_has_no_fallback_borrows_the_working_tree_s(self):
        self.ok("plan", self.base)
        built = self.commit("fallback added", {
            ".conclave/reviewers.toml": PIN + '\n[fallback]\ncli = "agy"\nmodel = "gemini-4-neon-high"\n',
            "src/app/a.py": "x = 1\n"})
        result, summary = self.dispatch("--kind", "round", "--writer", "claude", "--prompt", str(self.prompt),
                                        "--candidate", built, "--record", str(self.record),
                                        codex="fail", agy="say", say=reply("round", LENSES["round"]))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((summary["reviewer"], summary["model"]), ("fallback", "gemini-4-neon-high"))
        (entry,) = self.findings()["rounds"]
        self.assertEqual([s["reviewer"] for s in entry["skipped"]], ["sol"])

    def test_a_fallback_that_cannot_run_the_section_s_own_efforts_is_not_borrowed(self):
        module = self.module()
        entry, held = {"cli": "agy", "model": "gemini-4-neon-high"}, {"schedule": {"plan": {"effort": "medium"}}}
        with unittest.mock.patch.object(module, "load_pin", return_value={"fallback": entry}):
            with unittest.mock.patch.object(module.review_pin, "check_fallback_efforts") as check:
                self.assertEqual(module.with_fallback(held, "pin"), {**held, "fallback": entry})
                check.assert_called_once_with(entry, held["schedule"])
            with unittest.mock.patch.object(module.review_pin, "check_fallback_efforts", side_effect=module.Refused("no")):
                self.assertEqual(module.with_fallback(held, "pin"), held)

    def test_a_plan_review_runs_under_the_pin_at_its_own_candidate(self):
        moved = self.commit("new route", {".conclave/reviewers.toml": PIN.replace("gpt-6.1-sol", "gpt-9-other")})
        summary = self.ok("plan", self.base)
        self.assertEqual(summary["model"], "gpt-6.1-sol")
        del moved

    def test_a_plan_candidate_without_a_loadable_pin_is_refused_naming_the_commit(self):
        self.git("rm", "-q", ".conclave/reviewers.toml")
        bare = self.commit("no pin")
        self.refused("plan", bare, "no reviewer pin at")
        broken = self.commit("broken pin", {".conclave/reviewers.toml": PIN.replace("pass_cap = 5", "pass_cap = 2")})
        self.refused("plan", broken, f"the reviewer pin at {broken} does not load: [schedule] pass_cap")

    def test_a_rotation_section_follows_the_working_tree_pin_as_it_always_did(self):
        # Round 1 of D00 T01 §2: keeping the plan review's pin is the three-pass rule; a rotation section is not bound.
        rotation = PIN.partition("[schedule]")[0]
        base = self.commit("rotation", {".conclave/reviewers.toml": rotation})
        self.ok("plan", base, say="x\nPLAN: complete\nOVERALL: approve")
        self.commit("new model", {".conclave/reviewers.toml": rotation.replace("gpt-6.1-sol", "gpt-9-other")})
        summary = self.ok("round", None, say="fine\nOVERALL: approve")
        self.assertEqual(summary["model"], "gpt-9-other")

    def test_a_three_pass_plan_review_needs_its_pin_committed_at_the_candidate(self):
        # Round 4 of D00 T01 §2: a pin that exists only in the working tree froze nothing for the section.
        rotation = PIN.partition("[schedule]")[0]
        for label, text in (("rotation pin committed", rotation), ("no pin committed", None)):
            with self.subTest(case=label):
                if text is None:
                    self.git("rm", "-q", "-f", ".conclave/reviewers.toml")
                    candidate = self.commit("no pin")
                else:
                    candidate = self.commit("rotation", {".conclave/reviewers.toml": text})
                (self.repo / ".conclave").mkdir(exist_ok=True)
                (self.repo / ".conclave/reviewers.toml").write_text(PIN, encoding="utf-8")
                self.refused("plan", candidate, f"the plan review's candidate {candidate} does not hold it")
                self.git("add", "-A")

    def test_a_section_that_began_under_rotation_finishes_under_it_after_the_switch(self):
        rotation = PIN.partition("[schedule]")[0]
        base = self.commit("rotation", {".conclave/reviewers.toml": rotation})
        self.ok("plan", base, say="x\nPLAN: complete\nOVERALL: approve")
        self.commit("switch to three-pass", {".conclave/reviewers.toml": PIN.replace("gpt-6.1-sol", "gpt-9-other")})
        # Under the three-pass pin this second round would be refused and the model would be the new one.
        for number in (1, 2):
            summary = self.ok("round", None, say="fine\nOVERALL: approve")
            self.assertEqual((summary["round"], summary["model"]), (number, "gpt-6.1-sol"))
            self.assertNotIn("blocking", summary)

    def test_a_respelled_findings_path_is_still_the_sections_on_windows(self):
        self.ok("plan", self.base)
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        self.ok("round", built)
        if os.name != "nt":
            self.skipTest("only Windows opens a differently cased path as the same file")
        self.record = self.repo / RECORD.replace("docs/reviews", "DOCS/Reviews")
        self.refused("round", built, "allows one round")

    def test_a_review_outside_a_section_uses_the_working_tree_pin(self):
        self.record = self.repo / "docs/reviews/topic.md"
        (self.repo / ".conclave/reviewers.toml").write_text(PIN.replace("gpt-6.1-sol", "gpt-9-other"),
                                                            encoding="utf-8")
        self.assertEqual(self.ok("round", None)["model"], "gpt-9-other")
        # No order outside a section: a second round is just another round.
        self.assertEqual(self.ok("round", None)["round"], 2)


class Conditional(ThreePass):
    def test_a_conditional_lens_joins_a_pass_whose_candidate_changed_a_matching_file(self):
        self.ok("plan", self.base)
        built = self.commit("kernel", {"src/kernel/schéd.c": "int x;\n", "README.md": "x\n"})
        both = LENSES["round"] + ["concurrency"]
        summary = self.ok("round", built, say=reply("round", both))
        self.assertEqual(summary["lenses"], both)
        self.assertIn("- `concurrency`: Which lock or teardown order is wrong on two CPUs?",
                      self.calls()[-1]["stdin"])
        self.assertEqual(self.findings()["rounds"][0]["lenses"], both)
        # Completion is not one of the entry's passes.
        self.assertEqual(self.ok("completion", built)["lenses"], LENSES["completion"])

    def test_a_failed_changed_file_lookup_is_a_refusal(self):
        # Round 5 of D00 T01 §2: the test below stops at the pin lookup, so the diff failure itself had no test.
        module = self.module()
        self.assertEqual(module.changed_paths(self.base, self.base), [])
        with self.assertRaises(module.Refused) as refused:
            module.changed_paths("0" * 40, self.base)
        self.assertIn("cannot list the files changed between", str(refused.exception))

    def test_a_missing_git_refuses_before_a_reviewer_runs(self):
        self.ok("plan", self.base)
        built = self.commit("build", {"src/kernel/a.c": "int x;\n"})
        before = len(self.calls())
        # The base harness's PATH holds the fake reviewers and Python only: git cannot be found.
        result, _ = Harness.dispatch(self, "--kind", "round", "--writer", "claude", "--prompt", str(self.prompt),
                                     "--candidate", built, "--record", str(self.record), codex="say",
                                     say=reply("round", LENSES["round"]))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("review-dispatch refused", result.stderr)
        self.assertEqual(len(self.calls()), before)
        self.assertEqual(len(self.findings()["rounds"]), 0)

    def test_a_file_moved_out_of_a_watched_folder_still_counts(self):
        self.base = self.commit("kernel file", {"src/kernel/a.c": "int x;\nint y;\nint z;\n"})
        self.ok("plan", self.base)
        (self.repo / "src/app").mkdir(parents=True, exist_ok=True)
        self.git("mv", "src/kernel/a.c", "src/app/a.c")
        moved = self.commit("moved out")
        both = LENSES["round"] + ["concurrency"]
        self.assertEqual(self.ok("round", moved, say=reply("round", both))["lenses"], both)

    def test_no_matching_file_means_no_conditional_lens(self):
        self.ok("plan", self.base)
        built = self.commit("app only", {"src/app/a.py": "x = 1\n", "src/kernelish.c": "int y;\n"})
        self.assertEqual(self.ok("round", built)["lenses"], LENSES["round"])

    def test_paths_serve_a_plan_review_and_a_standalone_review_only(self):
        summary = self.ok("plan", self.base, say=reply("plan", ["plan", "concurrency"]),
                          extra=("--paths", "src\\kernel\\a.c"))
        self.assertEqual(summary["lenses"], ["plan", "concurrency"])
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        self.refused("round", built, "--paths goes with a plan review or a review outside a section",
                     extra=("--paths", "src/kernel/a.c"))
        self.record = self.repo / "docs/reviews/topic.md"
        standalone = self.ok("round", None, say=reply("round", LENSES["round"] + ["concurrency"]),
                             extra=("--paths", "src/kernel/a.c", "docs/x.md"))
        self.assertEqual(standalone["lenses"], LENSES["round"] + ["concurrency"])

    def test_surface_still_gates_design_on_a_pin_without_conditional_entries(self):
        plain = PIN.partition("[[schedule.conditional]]")[0].replace(
            'lenses = ["adversarial", "integration"]', 'lenses = ["adversarial", "design"]')
        self.base = self.commit("design in the round", {".conclave/reviewers.toml": plain})
        self.ok("plan", self.base)
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        self.record = self.repo / "docs/reviews/topic.md"
        (self.repo / ".conclave/reviewers.toml").write_text(plain, encoding="utf-8")
        self.assertEqual(self.ok("round", None, say=reply("round", ["adversarial"]))["lenses"], ["adversarial"])
        with_surface = self.ok("round", None, say=reply("round", ["adversarial", "design"]), extra=("--surface",))
        self.assertEqual(with_surface["lenses"], ["adversarial", "design"])
        del built


class Writers(ThreePass):
    def test_agy_and_gemini_are_one_writer(self):
        # The fixture routes `gemini`; a review asked for as `agy` finds that route, and the other way round.
        self.assertEqual(self.ok("plan", self.base, writer="agy", record=False)["writer"], "agy")
        swapped = self.commit("agy route", {".conclave/reviewers.toml": PIN.replace('gemini = ["sol"]', 'agy = ["sol"]')})
        (self.repo / ".conclave/reviewers.toml").write_text(PIN.replace('gemini = ["sol"]', 'agy = ["sol"]'),
                                                            encoding="utf-8")
        self.assertEqual(self.ok("plan", swapped, writer="gemini", record=False)["reviewer"], "sol")
        module = self.module()
        both = PIN.replace('gemini = ["sol"]', 'gemini = ["sol"]\nagy = ["sol"]')
        with self.assertRaises(module.Refused) as refused:
            module.load_pin(data=both.encode("utf-8"))
        self.assertIn("names both agy and gemini, which are one writer", str(refused.exception))
        own = PIN.replace('cli = "codex"\nmodel = "gpt-6.1-sol"\neffort = "xhigh"',
                          'cli = "agy"\nmodel = "gemini-4-argon-medium"').replace(
            'claude = ["sol"]\ngemini = ["sol"]', 'agy = ["sol"]')
        with self.assertRaises(module.Refused) as refused:
            module.load_pin(data=own.encode("utf-8"))
        self.assertIn("route 'agy' names sol, of the writer's own family", str(refused.exception))
        # A recorded round by the agy writer counts as a review from another family.
        entry = {"reviewer": "sol", "writer": "agy", "cli": "codex", "review": "x\nOVERALL: approve"}
        self.assertTrue(module.returned_review(entry))


class NoLenses(ThreePass):
    def test_a_pass_with_no_lenses_is_still_asked_for_its_highest_line(self):
        # D00 T01 §4: a completion step without lenses (a pin from before completion had its own) got no appended
        # request, so its reply had no HIGHEST line and was recorded as incomplete.
        earlier = PIN.replace('[schedule.completion]\neffort = "medium"\nlenses = ["plan-delivery", "record"]',
                              '[schedule.completion]\neffort = "medium"')
        self.assertNotEqual(earlier, PIN)
        self.base = self.commit("completion without lenses", {".conclave/reviewers.toml": earlier})
        self.ok("plan", self.base)
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        self.ok("round", built)
        summary = self.ok("completion", built, say="Nothing missing.\nHIGHEST: none\nCOMPLETION: complete")
        self.assertEqual(summary["lenses"], [])
        prompt = self.calls()[-1]["stdin"]
        self.assertIn("write one line `HIGHEST: P1`", prompt)
        self.assertNotIn("LENS ", prompt)
        (entry,) = self.findings()["completions"]
        self.assertEqual(entry["reviewer"], "sol")


class Antigravity(ThreePass):
    def test_a_pass_reviewed_through_antigravity_passes_and_records_the_scheduled_effort(self):
        # Neon accepts explicit scheduled efforts (including mixed efforts and step-omitted overrides).
        neon = PIN.replace('cli = "codex"\nmodel = "gpt-6.1-sol"\neffort = "xhigh"',
                           'cli = "agy"\nmodel = "gemini-4-neon-medium"\neffort = "high"').replace(
            'gemini = ["sol"]\n', "").replace(
            '[schedule.completion]\neffort = "medium"', '[schedule.completion]\neffort = "low"')
        self.base = self.commit("antigravity reviewer", {".conclave/reviewers.toml": neon})
        module = self.module()
        schedule = module.load_pin(self.repo / ".conclave/reviewers.toml")["schedule"]
        say = reply("plan", LENSES["plan"])
        result, summary = self.dispatch("--kind", "plan", "--writer", "claude", "--prompt", str(self.prompt),
                                        "--candidate", self.base, "--record", str(self.record), agy="say", say=say)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((summary["cli"], summary["effort"]), ("agy", "medium"))
        self.assertIn("--effort=medium", self.calls()[-1]["argv"])
        (entry,) = self.findings()["plans"]
        expected = module.scheduled(schedule, "plan", [], False)
        self.assertEqual((entry["effort"], entry["lenses"]), (expected["effort"], expected["lenses"]))

        # A step without effort overrides the reviewer-level default and passes no --effort flag.
        omitted = neon.replace('[schedule.plan]\neffort = "medium"\n', '[schedule.plan]\n')
        base2 = self.commit("antigravity omitted step effort", {".conclave/reviewers.toml": omitted})
        rec2 = self.repo / "docs/reviews/01-x/D01-T01-s2.md"
        result2, summary2 = self.dispatch("--kind", "plan", "--writer", "claude", "--prompt", str(self.prompt),
                                          "--candidate", base2, "--record", str(rec2), agy="say", say=say)
        self.assertEqual(result2.returncode, 0, result2.stdout + result2.stderr)
        self.assertIsNone(summary2["effort"])
        self.assertFalse([a for a in self.calls()[-1]["argv"] if a.startswith("--effort")])


class Decoding(ThreePass):
    def test_a_reply_is_utf8_or_windows_1252_and_never_raises(self):
        module = self.module()
        self.assertEqual(module.decode_reply("it’s é".encode("utf-8")), "it’s é")
        self.assertEqual(module.decode_reply(b"it\x92s"), "it’s")
        self.assertEqual(module.decode_reply(b"a\x81b"), "a�b")


class ResolutionGuard(ThreePass):
    """D00 T01 §12: reconciliation after a returned gaps pass refuses before invoking the reviewer unless a valid
    resolution entry appears in writer-authored text after that pass."""

    def test_reconciliation_refuses_missing_or_incomplete_resolution_before_calling_reviewer(self):
        built = self.to_completion(top="P2", gaps=True)
        repaired = self.commit("repair the guard", {"src/app/a.py": "x = 2\n"})
        (self.repo / ".git" / "FETCH_HEAD").write_text(f"{repaired}\t\tbranch 'main' of .\n", encoding="utf-8")
        baseline = self.record.read_bytes()
        bad_notes = (
            ("empty", None),
            ("unprefixed prose", f"- Fixed the gap in {repaired[:8]}"),
            ("missing commit SHA", "- Implemented: fixed the gap without a commit"),
            ("nonexistent commit SHA", "- Implemented: fixed the gap in deadbeef"),
            ("bare SHA with no description", f"- Implemented: `{repaired[:8]}`"),
            ("two pasted SHAs with no description", f"- Implemented: {built[:8]} {repaired[:8]}"),
            ("two SHAs separated by HTML br with no description", f"- Implemented: {built[:8]} <br> {repaired[:8]}"),
            ("two SHAs separated by HTML comment containing backticked prose",
             f"- Implemented: {built[:8]} <!-- `hidden` --> {repaired[:8]}"),
            ("two SHAs separated by HTML entity nbsp with no description",
             f"- Implemented: {built[:8]} &nbsp; {repaired[:8]}"),
            ("two SHAs separated by empty-alt Markdown image with no description",
             f"- Implemented: {built[:8]} ![](icon.png) {repaired[:8]}"),
            ("two SHAs separated by linked status badge with no description",
             f'- Implemented: {built[:8]} [![](badge.svg)](build "Build status") {repaired[:8]}'),
            ("two SHAs separated by linked platform badge with bracketed alt text",
             f'- Implemented: {built[:8]} [![CI [linux]](badge.svg)](build "Build status") {repaired[:8]}'),
            ("SHA plus slash-separated backticked SHAs with no description",
             f"- Implemented: {repaired[:8]} `{built[:8]}`/`{repaired[:8]}`"),
            ("SHA plus arrow-separated commit pair with no description",
             f"- Implemented: {repaired[:8]} {built[:8]}\u2192{repaired[:8]}"),
            ("SHA plus git range with no description", f"- Implemented: {repaired[:8]} {built[:8]}..{repaired[:8]}"),
            ("SHA plus branch range with no description", f"- Implemented: {repaired[:8]} {built[:8]}..main"),
            ("SHA plus reflog selector with no description", f"- Implemented: {repaired[:8]} HEAD@{{0}}"),
            ("SHA plus parent-set selector HEAD^@ with no description", f"- Implemented: {repaired[:8]} HEAD^@"),
            ("SHA plus FETCH_HEAD pseudoref with no description", f"- Implemented: {repaired[:8]} FETCH_HEAD"),
            ("SHA plus date reflog selector with spaces and no description",
             f"- Implemented: {repaired[:8]} HEAD@{{1 minute ago}}"),
            ("SHA plus backticked date reflog selector with no description",
             f"- Implemented: {repaired[:8]} `HEAD@{{1 minute ago}}`"),
            ("SHA plus two date reflog selectors with no description",
             f"- Implemented: {repaired[:8]} HEAD@{{1 minute ago}} HEAD@{{2 minutes ago}}"),
            ("SHA plus commit-message search selector with no description",
             f"- Implemented: {repaired[:8]} :/repair"),
            ("SHA plus multiword commit-message search selector with no description",
             f"- Implemented: {repaired[:8]} :/repair the guard"),
            ("SHA plus two multiword commit-message search selectors with no description",
             f"- Implemented: {repaired[:8]} :/repair the guard :/build"),
            ("SHA plus interleaved search selectors and HEAD with no description",
             f"- Implemented: {repaired[:8]} :/repair the guard HEAD :/build"),
            ("SHA plus triple-dot range and HEAD with no description",
             f"- Implemented: {repaired[:8]} {built[:8]}...HEAD"),
            ("SHA plus bare commit URL with no description",
             f"- Implemented: {repaired[:8]} https://example.com/commit/{built[:8]}"),
            ("SHA plus repo-qualified commit ref with no description",
             f"- Implemented: {repaired[:8]} owner/repo@{built[:8]}"),
            ("SHA plus www.github.com commit permalink with no description",
             f"- Implemented: {repaired[:8]} www.github.com/owner/repo/commit/{built}"),
            ("SHA plus ported www commit permalink with no description",
             f"- Implemented: {repaired[:8]} www.git.example.com:8443/project/commit/{built[:8]}"),
            ("SHA plus URL with Unicode punctuation in path and no description",
             f"- Implemented: {repaired[:8]} https://git.example.com/cgit/fix\u2013tools/commit/?id={built[:8]}"),
            ("SHA plus www URL with Unicode punctuation in path and no description",
             f"- Implemented: {repaired[:8]} www.git.example.com:8443/cgit/fix\u2013tools/commit/{built[:8]}"),
            ("SHA plus IDN www commit permalink with no description",
             f"- Implemented: {repaired[:8]} www.m\u00fcnchen.de/project/commit/{built[:8]}"),
            ("SHA plus zero-padded-port www commit permalink with no description",
             f"- Implemented: {repaired[:8]} www.git.example.com:000443/commit/{built[:8]}"),
            ("SHA plus protocol-relative commit URL with no description",
             f"- Implemented: {repaired[:8]} //git.example.com/commit/{built[:8]}"),
            ("SHA plus localhost protocol-relative commit URL with no description",
             f"- Implemented: {repaired[:8]} //localhost/commit/{built[:8]}"),
            ("SHA plus generic commit-labeled link with no description",
             f"- Implemented: {repaired[:8]} [commit](https://example.com/commit/{built[:8]})"),
            ("SHA plus View on GitHub link with no plain-text description outside links",
             f"- Implemented: {repaired[:8]} [View on GitHub](https://github.com/o/r/commit/{built[:8]})"),
            ("SHA plus angle-bracket email autolink with no description",
             f"- Implemented: <owner@example.com> {repaired[:8]}"),
            ("SHA plus mailto URI autolink with no description",
             f"- Implemented: <mailto:owner@example.com> {repaired[:8]}"),
            ("SHA plus bare email autolink with no description",
             f"- Implemented: owner@example.com {repaired[:8]}"),
            ("SHA plus angle-bracket URN autolink with no description",
             f"- Implemented: <urn:isbn:0451450523> {repaired[:8]}"),
            ("multiline wrapped link covering entire description and SHA",
             f"- Implemented: [Corrected parser {repaired[:8]}\n  here](diff)"),
            ("fenced code block quoting Implemented entry refused",
             f"```text\n- Implemented: corrected parser {repaired[:8]}\n```"),
            ("tilde fenced code block quoting Filed entry refused",
             "~~~\n- Filed: D00 T01 §2\n~~~"),
            ("fenced code block quoting Writer note refused",
             "```\n## Writer note: quoted example\n```"),
            ("HTML comment quoting Writer note refused",
             "<!--\n## Writer note: draft only\n-->"),
            ("HTML comment quoting Implemented entry refused",
             f"<!--\n- Implemented: corrected parser {repaired[:8]}\n-->"),
            ("HTML comment quoting Filed entry refused",
             "<!--\n- Filed: D00 T01 §2\n-->"),
            ("empty Writer note followed only by HTML comment refused",
             "## Writer note:\n\n<!-- draft only -->"),
            ("Writer note with comment-only title refused",
             "## Writer note: <!-- draft only -->"),
            ("Writer note with comment-only title and closing ATX hashes refused",
             "## Writer note: <!-- draft only --> ##"),
            ("Writer note with adjacent closed and multiline HTML comments refused",
             "## Writer note:\n<!-- obsolete --> <!--\ndraft only\n-->"),
            ("Writer note with superseded heading inside second adjacent HTML comment refused",
             "## Writer note:\n<!-- obsolete --> <!--\n## Writer note: superseded\n-->"),
            ("Writer note body with only empty HTML span around comment refused",
             "## Writer note:\n<span><!-- draft only --></span>"),
            ("Writer note body with multiline empty HTML span around comment refused",
             '## Writer note:\n<span\n  class="draft"><!-- draft --></span>'),
            ("Writer note body with heading inside multiline HTML attribute refused",
             '## Writer note:\n<div title="draft\n## obsolete\n"></div>'),
            ("Writer note body with raw HTML img widget without prose refused",
             '## Writer note:\n\n<img src="proof.png" alt="Screenshot of the repaired dialog">'),
            ("Writer note body with raw HTML progress indicator without prose refused",
             '## Writer note:\n\n<progress value="8" max="8"></progress>'),
            ("Writer note body with CSS-styled progress indicator without prose refused",
             '## Writer note:\n\n<progress style="display:none; display:block" value="8" max="8"></progress>'),
            ("Writer note body with CSS custom-property progress indicator without prose refused",
             '## Writer note:\n<progress style="--state:none;display:var(--state)"></progress>'),
            ("Writer note body with hidden HTML progress indicator refused",
             '## Writer note:\n<progress hidden value="8" max="8"></progress>'),
            ("Writer note body with hidden ancestor wrapping progress indicator refused",
             '## Writer note:\n<div hidden><progress value="8" max="8"></progress></div>'),
            ("Empty Writer note with closed div cannot borrow following section text",
             "## Writer note:\n<div></div>\n## Other work\nUnrelated text."),
            ("Empty Writer note with unclosed paragraph cannot borrow following section text",
             "## Writer note:\n<p>\n\n## Other work\nUnrelated text."),
            ("Empty Writer note with open div ends at following heading",
             "## Writer note:\n<div>\n## Repair verified\n</div>"),
            ("Writer note body with script block only refused",
             "## Writer note:\n<script>\n## Repair verified\n</script>"),
            ("Writer note body with multiline script opener containing Writer note refused",
             '## Writer note:\n<script\n type="text/javascript">\n## Writer note: draft\n</script>'),
            ("Writer note body with multiline CDATA containing heading refused",
             "## Writer note:\n<![CDATA[\n## Other work\n]]>"),
            ("Writer note body with multiline processing instruction containing heading refused",
             "## Writer note:\n<?draft\n## Other work\n?>"),
            ("Writer note body with image unquoted attribute containing nonbreaking space refused",
             "## Writer note:\n<img alt=Figure\u00a01>"),
            ("Writer note body with style block only refused",
             "## Writer note:\n<style>body { color: red; }</style>"),
            ("Writer note body with whitespace entity only refused",
             "## Writer note:\n\n&nbsp;"),
            ("Writer note body with hidden HTML input refused",
             '## Writer note:\n<input type="hidden" value="draft">'),
            ("paired link-only description refused when prose sits only inside link label",
             f"- Implemented: [Corrected parser](diff) {repaired[:8]}"),
            ("Git rev:path expression with linked hash filename refused",
             f"- Implemented: fixed HEAD:[{repaired[:8]}](diff)"),
            ("Git branch:path expression with linked hash filename refused",
             f"- Implemented: fixed main:[{repaired[:8]}](diff)"),
            ("Git commit:path expression with linked hash filename refused",
             f"- Implemented: fixed {built[:8]}:[{repaired[:8]}](diff)"),
            ("dotfile prefix before linked SHA refused",
             f"- Implemented: fixed .[{repaired[:8]}](diff)"),
            ("Git range operator before linked SHA refused",
             f"- Implemented: fixed {built[:8]}..[{repaired[:8]}](diff)"),
            ("localized filename containing SHA is not a standalone repair SHA",
             f"- Implemented: fixed src/\u4fee\u5fa9{repaired[:8]}"),
            ("unpaired tilde parent shorthand", f"- Implemented: fixed {repaired[:8]}~"),
            ("emphasis must not pair across link label boundary",
             f"- Implemented: fixed src/*.py in [{repaired[:8]}*](diff)"),
            ("token cleanup must not pair asterisk across link boundary",
             f"- Implemented: fixed *[{repaired[:8]}*](diff)"),
            ("CJK prose with malformed asterisk across link boundary",
             f"- Implemented: 修復於*[{repaired[:8]}*](diff)。"),
            ("backticked SHA with trailing tilde parent selector", f"- Implemented: fixed `{repaired[:8]}`~"),
            ("linked SHA with no description",
             f"- Implemented: [{repaired[:8]}](https://example.com/commit/{repaired[:8]})"),
            ("bold linked SHA with no description",
             f"- Implemented: [**{repaired[:8]}**](https://example.com/commit/{repaired[:8]})"),
            ("reference-linked SHA with no description",
             f"- Implemented: [{repaired[:8]}][repair]\n\n[repair]: https://example.com/commit/{repaired[:8]}"),
            ("undefined backticked reference-linked SHA with no description",
             f"- Implemented: [`{repaired[:8]}`][repair]"),
            ("undefined full reference-linked SHA", f"- Implemented: fixed [{repaired[:8]}][missing]"),
            ("undefined collapsed reference-linked SHA", f"- Implemented: fixed [{repaired[:8]}][]"),
            ("undefined shortcut reference-linked SHA", f"- Implemented: fixed [{repaired[:8]}]"),
            ("reference definition inside fenced code block",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n```markdown\n"
             f"[repair]: https://example.com/commit/{repaired[:8]}\n```"),
            ("reference definition inside fenced block after blockquoted backticks",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n```markdown\n> ```\n"
             f"[repair]: https://example.com/commit/{repaired[:8]}\n```"),
            ("reference definition tab-indented inside list-item fence",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n- ```\n\t[repair]: https://example.com/commit/{repaired[:8]}\n  ```"),
            ("reference definition inside second list-item fence after space-plus-tab close",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n- ```\n  example\n  \t```\n\n  ```\n"
             f"  [repair]: https://example.com/commit/{repaired[:8]}\n  ```"),
            ("reference definition inside outer fence after tab-marked list item",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n-\t~~~\n  ~~~\n\n"
             f"[repair]: https://example.com/commit/{repaired[:8]}"),
            ("reference definition indented as code inside list item",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n-     [repair]: https://example.com/commit/{repaired[:8]}"),
            ("reference definition on four-space paragraph continuation in list item",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n- example\n"
             f"    [repair]: https://example.com/commit/{repaired[:8]}"),
            ("reference definition inside fenced block after blank line in list item",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n- example\n\n    ~~~\n"
             f"  [repair]: https://example.com/commit/{repaired[:8]}\n  ~~~"),
            ("reference definition after indented thematic break inside list-item fence",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n- ~~~\n  ---\n"
             f"  [repair]: https://example.com/commit/{repaired[:8]}\n  ~~~"),
            ("reference definition after blank line inside nested-list fence",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n- - ~~~\n\n"
             f"    [repair]: https://example.com/commit/{repaired[:8]}\n    ~~~"),
            ("reference definition indented as code after spaced thematic break",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n* * *\n\n"
             f"    [repair]: https://example.com/commit/{repaired[:8]}"),
            ("reference definition inside multiline HTML comment",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n<!--\n"
             f"[repair]: https://example.com/commit/{repaired[:8]}\n-->"),
            ("reference definition after thematic break inside HTML div block",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n<div>\n---\n"
             f"[repair]: https://example.com/commit/{repaired[:8]}\n</div>"),
            ("reference definition after nonbreaking-space line inside HTML div block",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n<div>\n\u00a0\n"
             f"[repair]: https://example.com/commit/{repaired[:8]}\n</div>"),
            ("malformed angle-bracket reference definition",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n[repair]: <unterminated"),
            ("reference destination with backslash-space escape",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n[repair]: /commit\\ withspace"),
            ("multiline title interrupted by zero-padded ordered list start 01",
             f'- Implemented: fixed [{repaired[:8]}][repair]\n\n[repair]: /commit "example\n01. item"'),
            ("blank line before reference destination",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n[repair]:\n\n  https://example.com/commit/{repaired[:8]}"),
            ("thematic break after destinationless reference label",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n- [repair]:\n---"),
            ("titled linked SHA with no description",
             f'- Implemented: [{repaired[:8]}](https://example.com/commit/{repaired[:8]} "repair")'),
            ("parenthesized titled linked SHA with no description",
             f"- Implemented: [{repaired[:8]}](https://example.com/commit/{repaired[:8]} (repair))"),
            ("malformed identifier suffix", f"- Implemented: {repaired[:8]}oops"),
            ("SHA split across visible space inside code span",
             f"- Implemented: fixed {repaired[:3]}` {repaired[3:8]}`"),
            ("SHA split across inline HTML img element",
             f'- Implemented: fixed {repaired[:3]}<img src="icon.png">{repaired[3:8]}'),
            ("identifier joined to SHA across inline HTML comment",
             f"- Implemented: fixed build<!-- split -->{repaired[:8]}"),
            ("SHA split across numeric control character entity",
             f"- Implemented: fixed {repaired[:3]}&#11;{repaired[3:8]}"),
            ("bare commit URL", f"- Implemented: https://example.com/commit/{repaired[:8]}"),
            ("root-relative path keyed by two SHAs", f"- Implemented: fixed /{built[:8]}/{repaired[:8]}"),
            ("bare Filed without ref", "- Filed: later"),
            ("Filed with double space", "- Filed:  D00 T01 §2 (extra space mismatches stamp)"),
            ("empty Writer note", "## Writer note:"),
        )
        for label, note in bad_notes:
            with self.subTest(case=label):
                self.record.write_bytes(baseline)
                if note is not None:
                    self.resolve(repaired, note)
                before_bytes = self.record.read_bytes()
                res = self.refused("reconciliation", repaired, "review-dispatch refused:")
                self.assertIn("- Implemented: gap <N>, <what>, in <sha> at <file:line>; <check> -> <result>", res.stderr)
                self.assertIn("## Writer note: <plain-text reason>", res.stderr)
                self.assertEqual(self.record.read_bytes(), before_bytes, "refusal must leave findings file unchanged")
        if subprocess.run(["git", "rev-parse", "--verify", "--quiet", "fetch_head^{commit}"],
                          cwd=self.repo, capture_output=True).returncode == 0:
            self.record.write_bytes(baseline)
            self.resolve(repaired, f"- Implemented: {repaired[:8]} fetch_head at src/app/a.py:1; unittest -> 1 passed")
            before_bytes = self.record.read_bytes()
            self.refused("reconciliation", repaired, "missing plain-text description")
            self.assertEqual(self.record.read_bytes(), before_bytes, "refusal must leave findings file unchanged")
        short4 = self.git("rev-parse", "--short=4", repaired)
        good_impl_cases = (
            ("backticked short SHA", f"- Implemented: fixed the gap in `{repaired[:8]}`"),
            ("SHA inside inline code command",
             f"- Implemented: verified `git show {repaired[:8]} --stat`"),
            ("SHA last inside inline code command",
             f"- Implemented: verified `git show {repaired[:8]}`"),
            ("prose with literal opening brace before SHA",
             f"- Implemented: handled literal `{{` in {repaired[:8]}"),
            ("prose with literal @{{ and }} code spans around SHA",
             f"- Implemented: documented `@{{` in {repaired[:8]} and its closing `}}`"),
            ("Markdown-linked SHA",
             f"- Implemented: repaired the guard in [{repaired[:8]}](https://example.com/commit/{repaired[:8]})"),
            ("bold Markdown-linked SHA",
             f"- Implemented: fixed [**{repaired[:8]}**](https://example.com/commit/{repaired[:8]})"),
            ("bold multi-word linked repair description ending in SHA",
             f"- Implemented: repaired [**fixed in {repaired[:8]}**](https://example.com/commit/{repaired[:8]})"),
            ("paired plain-text description accepted when prose sits outside link label",
             f"- Implemented: Corrected parser {repaired[:8]}"),
            ("linked SHA immediately after sentence-ending period",
             f"- Implemented: Corrected parser.[{repaired[:8]}](diff)"),
            ("documented SKILL.md implemented format",
             f"- Implemented: repaired gap 1 in {repaired[:8]}"),
            ("multiline wrapped implemented item with plain-text description and linked SHA",
             f"- Implemented: fixed the bug in\n  [{repaired[:8]}](diff)"),
            ("linked SHA followed by sentence-ending exclamation mark",
             f"- Implemented: Fixed the crash in [{repaired[:8]}](diff)!"),
            ("full reference-linked SHA",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n[repair]: https://example.com/commit/{repaired[:8]}"),
            ("reference-linked SHA with escaped closing bracket in label",
             f"- Implemented: fixed [{repaired[:8]}][ticket\\]]\n\n"
             f"[ticket\\]]: https://example.com/commit/{repaired[:8]}"),
            ("reference-linked SHA with wrapped multiline label definition",
             f"- Implemented: fixed [{repaired[:8]}][release notes]\n\n"
             f"[release\n notes]: https://example.com/commit/{repaired[:8]}"),
            ("escaped exclamation mark before linked SHA",
             f"- Implemented: fixed \\![{repaired[:8]}](diff)"),
            ("linked repair description with bracketed platform label",
             f"- Implemented: fixed [fix [Windows] in {repaired[:8]}](diff)"),
            ("linked SHA with image syntax in literal destination filename",
             f"- Implemented: fixed [{repaired[:8]}](docs/![](icon).md)"),
            ("blockquoted reference-linked SHA",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n> [repair]: https://example.com/commit/{repaired[:8]}"),
            ("list-item reference-linked SHA",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n- [repair]: https://example.com/commit/{repaired[:8]}"),
            ("unindented reference definition after unclosed list-item fence",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n- ```\n  example\n\n"
             f"[repair]: https://example.com/commit/{repaired[:8]}"),
            ("reference definition after list-item fence closed by tab-indented fence",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n- ```\n  example\n\t```\n\n"
             f"[repair]: https://example.com/commit/{repaired[:8]}"),
            ("reference definition in list item after space-plus-tab closing fence",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n- ```\n  example\n  \t```\n\n"
             f"  [repair]: https://example.com/commit/{repaired[:8]}"),
            ("reference definition outside tab-marked list-item fence",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n-\t~~~\n"
             f"  [repair]: https://example.com/commit/{repaired[:8]}"),
            ("reference definition indented in list item after blank line",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n- example\n\n"
             f"    [repair]: https://example.com/commit/{repaired[:8]}"),
            ("reference definition immediately below thematic break",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n---\n"
             f"[repair]: https://example.com/commit/{repaired[:8]}"),
            ("reference definition immediately below single-line HTML pre block",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n<pre>example</pre>\n"
             f"[repair]: https://example.com/commit/{repaired[:8]}"),
            ("reference definition in top-level blockquote after list-quoted HTML block",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n- > <div>\n"
             f"> [repair]: https://example.com/commit/{repaired[:8]}"),
            ("reference definition indented in nested list item after blank line",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n- - example\n\n"
             f"      [repair]: https://example.com/commit/{repaired[:8]}"),
            ("multiline reference definition inside nested list blockquote",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n- - > [repair]:\n"
             f"    > https://example.com/commit/{repaired[:8]}"),
            ("multiline reference-linked SHA",
             f"- Implemented: fixed [{repaired[:8]}][repair]\n\n[repair]:\n  https://example.com/commit/{repaired[:8]}"),
            ("multiline quoted title reference-linked SHA",
             f'- Implemented: fixed [{repaired[:8]}][repair]\n\n[repair]: https://example.com/commit/{repaired[:8]} '
             f'"Repair of\nthe guard"'),
            ("multiline quoted title with numbered second line starting at 2",
             f'- Implemented: fixed [{repaired[:8]}][repair]\n\n[repair]: https://example.com/commit/{repaired[:8]} '
             f'"example\n2. item"'),
            ("SHA contiguous across inline HTML comment",
             f"- Implemented: fixed {repaired[:3]}<!-- comment -->{repaired[3:8]}"),
            ("collapsed reference-linked SHA",
             f"- Implemented: fixed [{repaired[:8]}][]\n\n[{repaired[:8]}]: https://example.com/commit/{repaired[:8]}"),
            ("shortcut reference-linked SHA",
             f"- Implemented: fixed [{repaired[:8]}]\n\n[{repaired[:8]}]: https://example.com/commit/{repaired[:8]}"),
            ("double-quoted titled Markdown-linked SHA",
             f'- Implemented: fixed [{repaired[:8]}](https://example.com/commit/{repaired[:8]} "repair")'),
            ("single-quoted titled Markdown-linked SHA",
             f"- Implemented: fixed [{repaired[:8]}](https://example.com/commit/{repaired[:8]} 'repair')"),
            ("parenthesized titled Markdown-linked SHA",
             f"- Implemented: fixed [{repaired[:8]}](https://example.com/commit/{repaired[:8]} (repair))"),
            ("angle-bracket destination Markdown-linked SHA",
             f"- Implemented: fixed [{repaired[:8]}](<https://example.com/commit/{repaired[:8]}> (repair))"),
            ("Markdown-linked backticked SHA",
             f"- Implemented: repaired the guard in [`{repaired[:8]}`](https://example.com/commit/{repaired[:8]})."),
            ("comma-separated Markdown-linked backticked SHAs",
             f"- Implemented: fixed [`{repaired[:8]}`](https://example.com/commit/{repaired[:8]}),"
             f"[`{repaired}`](https://example.com/commit/{repaired})"),
            ("short=4 SHA", f"- Implemented: fixed in {short4}"),
            ("uppercase SHA", f"- Implemented: fixed in {repaired[:8].upper()}"),
            ("non-ASCII Unicode description", f"- Implemented: 修復 {repaired[:8]}"),
            ("linked SHA followed by CJK full stop", f"- Implemented: 修復 [{repaired[:8]}](diff)。"),
            ("linked SHA directly adjacent to preceding CJK prose", f"- Implemented: 修復於[{repaired[:8]}](diff)。"),
            ("linked SHA directly adjacent to mixed CJK and ASCII prose", f"- Implemented: 修復API[{repaired[:8]}](diff)。"),
            ("linked backticked SHA directly adjacent to mixed prose", f"- Implemented: 修復API[`{repaired[:8]}`](diff)。"),
            ("linked SHA directly adjacent to Thai word ending in combining tone mark",
             f"- Implemented: \u0e41\u0e01\u0e49[{repaired[:8]}](diff)"),
            ("linked SHA directly adjacent to decomposed-accent prose",
             f"- Implemented: corrig\u0065\u0301[{repaired[:8]}](diff)"),
            ("linked SHA directly after prose colon",
             f"- Implemented: fixed:[{repaired[:8]}](diff)"),
            ("linked SHA directly adjacent to following CJK prose", f"- Implemented: [{repaired[:8]}](diff)已修復。"),
        )
        for label, note in good_impl_cases:
            with self.subTest(good_impl=label):
                self.record.write_bytes(baseline)
                ev = " at src/app/a.py:1; unittest -> 1 passed"
                head, sep, tail = note.partition("\n\n")
                full_note = f"{head}{ev}{sep}{tail}" if sep else f"{note}{ev}"
                self.resolve(repaired, full_note)
                before_calls = len(self.calls())
                self.ok("reconciliation", repaired)
                self.assertEqual(len(self.calls()), before_calls + 1)

    def test_empty_writer_note_cannot_borrow_body_across_retry_and_git_lookups_deduplicate(self):
        self.to_completion(top="P2", gaps=True)
        repaired = self.commit("repair", {"src/app/a.py": "x = 2\n"})
        self.resolve(repaired, "## Writer note:")
        module = self.module()
        module.record_completion(
            self.record,
            {"writer": "claude", "reviewer": None, "failover": [{"reviewer": "sol", "reason": "timed out"}],
             "review": None, "effort": "medium", "lenses": LENSES["reconciliation"]},
            "2026-11-22T00:00:00Z", repaired, "reconciliation",
        )
        self.resolve(repaired, "ordinary retry log")
        before_bytes = self.record.read_bytes()
        self.refused("reconciliation", repaired, "has no resolution entry")
        self.assertEqual(self.record.read_bytes(), before_bytes)

        calls = []
        real_git = module.git

        def counting_git(*args):
            calls.append(args)
            return real_git(*args)

        with unittest.mock.patch.object(module, "ROOT", self.repo), unittest.mock.patch.object(module, "git", counting_git):
            line = "- Implemented: fixed " + " ".join(["deadbeef"] * 12) + " at src/app/a.py:1; unittest -> 1 passed"
            self.assertFalse(module._has_resolution_entry([line]))
        self.assertEqual(len(calls), 1, f"expected 1 deduplicated git lookup, got {len(calls)}")
        # The limits below are this process's own time, and four times what an idle machine needs: a busy one ran 0.70 s
        # against 0.45 s on the clock (2026-12-25), while a quadratic scan takes many times the limit.
        # Linear-time reference definition collection (no quadratic rescan across adjacent definitions).
        many = [f"[r{k}]: /commit/{k}" for k in range(2000)]
        t0 = time.process_time()
        defs = module._collect_ref_defs(many)
        elapsed = time.process_time() - t0
        self.assertEqual(len(defs), 2000)
        self.assertLess(elapsed, 1.0, f"_collect_ref_defs took {elapsed:.3f}s on 2000 consecutive definitions")
        # Iterative reference check must not hit RecursionError on a long reference list.
        with unittest.mock.patch.object(module, "ROOT", self.repo):
            long_refs = f"- Implemented: {repaired[:8]} " + " ".join(["HEAD"] * 1050)
            self.assertFalse(module._has_resolution_entry([long_refs]))
            nested_qual = f"- Implemented: {repaired[:8]} " + ("a/b@" * 600) + "HEAD"
            self.assertIsInstance(module._has_resolution_entry([nested_qual]), bool)
        # Linear-time bracket scanning on deeply nested literal brackets (fails quadratic copy regression).
        small_brackets = "[" * 16000 + "x" + "]" * 16000
        t0 = time.process_time()
        self.assertEqual(module._unwrap_markdown_links(small_brackets, set()), small_brackets)
        t_small = time.process_time() - t0
        nested_brackets = "[" * 128000 + "x" + "]" * 128000
        t0 = time.process_time()
        self.assertEqual(module._unwrap_markdown_links(nested_brackets, set()), nested_brackets)
        t_large = time.process_time() - t0
        self.assertLess(t_large, 1.8, f"_unwrap_markdown_links took {t_large:.3f}s on 128k nested brackets")
        self.assertLess(
            t_large,
            max(t_small * 16, 1.0),
            f"_unwrap_markdown_links scaled super-linearly: 16k={t_small:.4f}s, 128k={t_large:.4f}s",
        )
        # Linear-time www. prefix detection on repeated embedded "www." tokens (fails quadratic slice regression).
        www_repeat = "x" + ("www." * 16000)
        t0 = time.process_time()
        self.assertEqual(module._split_plain_revspecs(www_repeat), [www_repeat])
        t_www = time.process_time() - t0
        self.assertLess(t_www, 0.4, f"_split_plain_revspecs took {t_www:.3f}s on 16k repeated www. tokens")
        # Linear-time opener deactivation when unmatched "[" or "![" precede repeated links.
        for prefix in ("[", "!["):
            many_links = (prefix * 8000) + ("[x](d)" * 8000)
            t0 = time.process_time()
            self.assertEqual(module._unwrap_markdown_links(many_links, set()), (prefix * 8000) + ("x" * 8000))
            t_links = time.process_time() - t0
            self.assertLess(t_links, 1.0, f"_unwrap_markdown_links took {t_links:.3f}s on 8k {prefix}+links")

    def test_reconciliation_accepts_filed_and_writer_note_including_stamp_exemption(self):
        cases = (
            ("filed out-of-scope", "- Filed: D00 T01 §2 (out-of-scope gap) because this belongs to another kit"),
            ("writer note titled", "## Writer note: contested grade\n\n- Finding 1 has no real Path:."),
            ("writer note body for stamp checkbox rule",
             "## Writer note:\n\n- Finding only reports pending stamp checkbox, exempt per "
             "docs/reconciliation-review-prompt.md:26."),
            ("documented SKILL.md copyable stamp-only writer note",
             "## Writer note: open Commit item and Implementation Order row are ticked by stamp per "
             "docs/reconciliation-review-prompt.md"),
            ("writer note body with visible prose after inline HTML comment",
             "## Writer note:\n\n<!-- internal --> The pending stamp accounts for this gap."),
            ("writer note body with prose between short HTML comment and trailing comment",
             "## Writer note:\n<!-->Repair verified<!-- later -->"),
            ("writer note body with prose after multiline script containing heading",
             '## Writer note:\n<script\n type="text/javascript">\n## internal\n</script>\nRepair verified'),
            ("writer note body with nonbreaking space after tag name stays literal text",
             "## Writer note:\n<div\u00a0hidden>"),
            ("writer note body with plain-text prose inside CSS-styled span",
             '## Writer note:\n\n<span style="display:none">Repair verified</span>'),
            ("writer note body with indented code block showing literal img tag",
             '## Writer note:\n\n    <img src="proof.png">'),
            ("writer note body with fenced code block showing literal img tag",
             '## Writer note:\n\n```\n<img src="proof.png">\n```'),
            ("writer note title with inline code span showing literal img tag",
             '## Writer note: `<img src="proof.png">`'),
            ("writer note title with literal underscore placeholder",
             "## Writer note: <repair_commit>"),
            ("writer note title with literal hashes directly after colon",
             "## Writer note:###"),
        )
        for label, note in cases:
            with self.subTest(case=label):
                self.tearDown()
                self.setUp()
                self.to_completion(top="P2", gaps=True)
                repaired = self.commit("repair", {"src/app/a.py": "x = 2\n"})
                self.resolve(repaired, note)
                before_calls = len(self.calls())
                self.ok("reconciliation", repaired)
                self.assertEqual(len(self.calls()), before_calls + 1)

    @staticmethod
    def _skill_candidates(scripts_dir):
        candidates = [scripts_dir.parent / ".claude/skills/review-todo-section/SKILL.md"]
        if len(scripts_dir.parents) > 2:
            candidates.append(scripts_dir.parents[2] / "todo/templates/.claude/skills/review-todo-section/SKILL.md")
        return candidates

    def test_documented_skill_examples_are_read_from_skill_and_accepted(self):
        # Installing directly under a drive root (e.g. D:/project/scripts) has only 2 parents and must not crash.
        shallow = Path("D:/project/scripts") if os.name == "nt" else Path("/project/scripts")
        self.assertEqual(len(self._skill_candidates(shallow)), 1)
        skill_path = next((p for p in self._skill_candidates(SCRIPTS_DIR) if p.is_file()), None)
        if skill_path is None:
            self.skipTest("review-todo-section/SKILL.md not present in standalone reviewer-only install")
        text = skill_path.read_text(encoding="utf-8")
        m_note = re.search(r"\(`(## Writer note: [^`]+)`\)", text)
        m_impl = re.search(r"\(`(- Implemented: [^`]+)`\)", text)
        self.assertIsNotNone(m_note, f"missing copyable ## Writer note: example in {skill_path}")
        self.assertIsNotNone(m_impl, f"missing copyable - Implemented: example in {skill_path}")
        for label, template in (("skill Writer note example", m_note.group(1)),
                                ("skill Implemented example", m_impl.group(1))):
            with self.subTest(case=label):
                self.tearDown()
                self.setUp()
                self.to_completion(top="P2", gaps=True)
                repaired = self.commit("repair", {"src/app/a.py": "x = 2\n"})
                entry = (template
                         .replace("<N>", "1")
                         .replace("<what>", "repaired guard")
                         .replace("<gap>", "gap 1")
                         .replace("<sha>", repaired[:8])
                         .replace("<commit>", repaired[:8])
                         .replace("<file:line>", "src/app/a.py:1")
                         .replace("<check>", "unittest")
                         .replace("<result>", "1 passed"))
                self.resolve(repaired, entry)
                before_calls = len(self.calls())
                self.ok("reconciliation", repaired)
                self.assertEqual(len(self.calls()), before_calls + 1)

    def test_markers_in_review_body_or_earlier_pass_do_not_satisfy_current_pass(self):
        self.ok("plan", self.base)
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        self.ok("round", built)
        repaired = self.commit("repair 1", {"src/app/a.py": "x = 2\n"})
        quoted_reply = (
            f"1. P2 record: quote `- Implemented: fixed in {repaired[:8]}` and `- Filed: D00 T01 §2`.\n"
            f"- Implemented: fixed in {repaired[:8]}\n"
            f"- Filed: D00 T01 §2 (quoted inside review body)\n"
            f"## Writer note: quoted inside review body\n"
            + "\n".join(f"LENS {n}: findings" for n in LENSES["completion"])
            + "\nHIGHEST: P2\nCOMPLETION: gaps"
        )
        self.ok("completion", built, say=quoted_reply)
        before_bytes = self.record.read_bytes()
        self.refused("reconciliation", repaired, "has no resolution entry")
        self.assertEqual(self.record.read_bytes(), before_bytes)
        self.resolve(repaired, f"- Implemented: fixed gap 1 in {repaired[:8]} at src/app/a.py:1; unittest -> 1 passed")
        self.ok("reconciliation", repaired, gaps=True, top="P2")
        repaired2 = self.commit("repair 2", {"src/app/a.py": "x = 3\n"})
        # Completion's resolution entry must not satisfy Reconciliation 1's gaps.
        before_bytes = self.record.read_bytes()
        self.refused("reconciliation", repaired2, "has no resolution entry")
        self.assertEqual(self.record.read_bytes(), before_bytes)
        self.resolve(repaired2, f"- Implemented: fixed gap 2 in {repaired2[:8]} at src/app/a.py:1; unittest -> 1 passed")
        before_calls = len(self.calls())
        self.ok("reconciliation", repaired2)
        self.assertEqual(len(self.calls()), before_calls + 1)

    def test_document_level_ref_def_from_earlier_pass_resolves_in_later_reconciliation(self):
        self.to_completion(top="P2", gaps=True)
        repaired = self.commit("repair1", {"src/app/a.py": "x = 2\n"})
        self.resolve(repaired, f"- Implemented: fixed gap 1 in {repaired[:8]} at src/app/a.py:1; unittest -> 1 passed\n\n[repair]: /diff")
        self.ok("reconciliation", repaired, top="P2", gaps=True)
        repaired2 = self.commit("repair2", {"src/app/a.py": "x = 3\n"})
        self.resolve(repaired2, f"- Implemented: [repair] {repaired2[:8]} at src/app/a.py:1; unittest -> 1 passed")
        before_bytes = self.record.read_bytes()
        res = self.refused("reconciliation", repaired2, "missing plain-text description")
        self.assertIn("- Implemented: gap <N>, <what>, in <sha> at <file:line>; <check> -> <result>", res.stderr)
        self.assertEqual(self.record.read_bytes(), before_bytes)

    def test_retry_after_no_review_reconciliation_keeps_resolution_and_accepts_post_attempt_note(self):
        self.to_completion(top="P2", gaps=True)
        repaired = self.commit("repair", {"src/app/a.py": "x = 2\n"})
        self.resolve(repaired, f"- Implemented: fixed gap in {repaired[:8]} at src/app/a.py:1; unittest -> 1 passed")
        res, _ = self.run_pass("reconciliation", repaired, say="no verdict lines")
        self.assertEqual(res.returncode, 1)
        # Retry still sees the resolution written before the failed no-review attempt.
        before_calls = len(self.calls())
        self.ok("reconciliation", repaired)
        self.assertEqual(len(self.calls()), before_calls + 1)

        # And if a historical no-review attempt existed without prior notes, notes added after it are also accepted.
        self.tearDown()
        self.setUp()
        self.to_completion(top="P2", gaps=True)
        repaired = self.commit("repair", {"src/app/a.py": "x = 2\n"})
        module = self.module()
        module.record_completion(
            self.record,
            {"writer": "claude", "reviewer": None, "failover": [{"reviewer": "sol", "reason": "timed out"}],
             "review": None, "effort": "medium", "lenses": LENSES["reconciliation"]},
            "2026-11-22T00:00:00Z", repaired, "reconciliation",
        )
        self.refused("reconciliation", repaired, "has no resolution entry")
        self.resolve(repaired, f"- Implemented: fixed gap in {repaired[:8]} at src/app/a.py:1; unittest -> 1 passed")
        before_calls = len(self.calls())
        self.ok("reconciliation", repaired)
        self.assertEqual(len(self.calls()), before_calls + 1)


def _class_pin(*, recurrence_cap=3, at_cap="ship", finding_classes=True, pass_cap=12):
    extra = [f"pass_cap = {pass_cap}", f'at_cap = "{at_cap}"', 'blocking = ["P1", "P2"]']
    if finding_classes:
        extra.append("finding_classes = true")
    if recurrence_cap is not None:
        extra.append(f"recurrence_cap = {recurrence_cap}")
    return PIN.replace("pass_cap = 5", "\n".join(extra))


def _class_reply(kind, items, highest="P2", gaps=True, recurring=None):
    lines = []
    if kind == "completion":
        lines.append("## Gap list")
        lines.append("")
    lines.extend(items)
    lines.append("")
    lines.extend(f"LENS {lens}: {'findings' if gaps else 'clean'}" for lens in LENSES[kind])
    lines.append(f"HIGHEST: {highest}")
    if kind == "reconciliation" and recurring is not None:
        lines.append(f"RECURRING: {recurring}")
    lines.append(f"{kind.upper()}: {'gaps' if gaps else 'complete'}")
    return "\n".join(lines) + "\n"


class LedgerRecurrenceAndRedesign(ThreePass):
    def _setup_pin(self, pin_text):
        self.base = self.commit("pin-classes", {".conclave/reviewers.toml": pin_text})

    def _run_to_completion(self, files, comp_items, highest="P2"):
        self.ok("plan", self.base)
        built = self.commit("build", files)
        self.ok("round", built)
        self.ok("completion", built, say=_class_reply("completion", comp_items, highest=highest, gaps=True))
        return built

    def test_blame_attributes_reworded_slug_across_ledger_refusal_and_reconciliation(self):
        self._setup_pin(_class_pin(recurrence_cap=3, at_cap="ship"))
        self._run_to_completion(
            {"src/app/a.py": "a = 1\nb = 2\n"},
            ["1. **P2.** Initial bug at `src/app/a.py:1`.\n   Class: orig-class"],
        )
        rep1 = self.commit("repair 1", {"src/app/a.py": "a = 10\nb = 2\n"})
        self.resolve(rep1, f"- Implemented: gap 1, updated a, in {rep1[:8]} at src/app/a.py:1; unittest -> 1 passed")
        # Reconciliation 1 closes orig-class on the old case and opens a reworded slug on line 1 added by rep1.
        self.ok("reconciliation", rep1, say=_class_reply(
            "reconciliation",
            [
                "1. **closed.** Narrow case fixed.\n   Class: orig-class",
                "2. **open, P2.** Reworded bug at `src/app/a.py:1`.\n   Class: reworded-a",
            ],
            recurring="none",
        ))
        # Mutate the live working tree without committing and run --ledger to prove blame reads the committed candidate.
        (self.repo / "src/app/a.py").write_text("totally different working tree\n", encoding="utf-8")
        res_mid, data_mid = self.dispatch("--ledger", str(self.record), "--json")
        self.assertEqual(res_mid.returncode, 0, res_mid.stderr)
        self.assertEqual(data_mid["classes"]["orig-class"]["open_in"], ["completion", "reconciliation 1"])
        rep2 = self.commit("repair 2", {"src/app/a.py": "a = 20\nb = 2\n"})
        self.resolve(rep2, f"- Implemented: gap 2, updated a, in {rep2[:8]} at src/app/a.py:1; unittest -> 1 passed")
        self.ok("reconciliation", rep2, say=_class_reply(
            "reconciliation",
            [
                "1. **closed.** Previous reworded case fixed.\n   Class: orig-class",
                "2. **open, P2.** Third wording at `src/app/a.py:1`.\n   Class: reworded-b",
            ],
            recurring="none",
        ))
        # --ledger, dispatch refusal, and reconciliation must all agree on `orig-class` with aliases retained.
        res, data = self.dispatch("--ledger", str(self.record), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("orig-class", data["classes"])
        self.assertEqual(len(data["classes"]["orig-class"]["open_in"]), 3)
        self.assertEqual(set(data["classes"]["orig-class"]["aliases"]), {"reworded-a", "reworded-b"})
        rep3 = self.commit("repair 3", {"src/app/a.py": "a = 30\nb = 2\n"})
        self.resolve(rep3, f"- Implemented: gap 1, updated a, in {rep3[:8]} at src/app/a.py:1; unittest -> 1 passed")
        self.refused("reconciliation", rep3, "`orig-class` (open in completion, reconciliation 1, reconciliation 2)")
        # Adding the valid ## Redesign: orig-class note clears the refusal and grants the verification pass.
        self.resolve(rep3, "## Redesign: orig-class\nMechanism: replaced ad-hoc assignment with state machine\nRegression: `tests/test_app.py::test_state_machine`")
        self.ok("reconciliation", rep3, say=_class_reply(
            "reconciliation",
            ["1. **closed.** Fixed after redesign.\n   Class: orig-class"],
            highest="none", gaps=False, recurring="none",
        ))

    def test_blame_falls_back_on_shared_commit_conflicting_citations_unrelated_and_invalid_citations(self):
        self._setup_pin(_class_pin(recurrence_cap=None))
        self._run_to_completion(
            {"src/app/a.py": "a = 1\nb = 2\nc = 3\n"},
            [
                "1. **P2.** Bug A at `src/app/a.py:1`.\n   Class: class-a",
                "2. **P2.** Bug B at `src/app/a.py:2`.\n   Class: class-b",
            ],
        )
        # Shared repair commit fixes BOTH class-a and class-b in one commit.
        shared = self.commit("shared repair", {"src/app/a.py": "a = 10\nb = 20\nc = 3\n"})
        self.resolve(shared, f"- Implemented: gap 1 and gap 2, shared fix, in {shared[:8]} at src/app/a.py:1; unittest -> 1 passed")
        # Separate single-class repairs for class-a and class-b to test conflicting citations.
        fix_a = self.commit("fix a", {"src/app/a.py": "a = 11\nb = 20\nc = 3\n"})
        fix_b = self.commit("fix b", {"src/app/a.py": "a = 11\nb = 21\nc = 3\n"})
        self.resolve(fix_a, f"- Implemented: gap 1, fixed a, in {fix_a[:8]} at src/app/a.py:1; unittest -> 1 passed")
        self.resolve(fix_b, f"- Implemented: gap 2, fixed b, in {fix_b[:8]} at src/app/a.py:2; unittest -> 1 passed")
        self.ok("reconciliation", fix_b, say=_class_reply(
            "reconciliation",
            [
                "1. **closed.** Closed A.\n   Class: class-a",
                "2. **closed.** Closed B.\n   Class: class-b",
                # Cites both fix_a (line 1) and fix_b (line 2) -> conflicting classes -> must stay `conflict-slug`.
                "3. **open, P2.** Conflicting lines `src/app/a.py:1` and `src/app/a.py:2`.\n   Class: conflict-slug",
                # Cites line 3 from initial unrelated build commit + invalid/missing/abs paths -> stays `invalid-slug`.
                "4. **open, P2.** Unrelated `src/app/a.py:3`, missing `no/such.py:9`, out-of-range `src/app/a.py:999`, "
                "abs `/etc/passwd:1`, traversal `../x.py:1`, Evidence: ran without path.\n   Class: invalid-slug",
            ],
        ))
        res, data = self.dispatch("--ledger", str(self.record), "--json")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("conflict-slug", data["classes"])
        self.assertIn("invalid-slug", data["classes"])
        self.assertEqual(data["classes"]["class-a"]["open_in"], ["completion"])
        self.assertEqual(data["classes"]["class-b"]["open_in"], ["completion"])

        # Also test a purely shared repair commit (no separate fix_a/fix_b): must NOT guess between class-a/class-b.
        self.tearDown()
        self.setUp()
        self._setup_pin(_class_pin(recurrence_cap=None))
        self._run_to_completion(
            {"src/app/a.py": "a = 1\nb = 2\n"},
            [
                "1. **P2.** Bug A.\n   Class: class-a",
                "2. **P2.** Bug B.\n   Class: class-b",
            ],
        )
        shared2 = self.commit("shared only", {"src/app/a.py": "a = 10\nb = 20\n"})
        self.resolve(shared2, f"- Implemented: gap 1 and gap 2, shared fix, in {shared2[:8]} at src/app/a.py:1; unittest -> 1 passed")
        self.ok("reconciliation", shared2, say=_class_reply(
            "reconciliation",
            [
                "1. **closed.** Closed A.\n   Class: class-a",
                "2. **closed.** Closed B.\n   Class: class-b",
                "3. **open, P2.** New finding at `src/app/a.py:1`.\n   Class: fresh-slug",
            ],
        ))
        res2, data2 = self.dispatch("--ledger", str(self.record), "--json")
        self.assertEqual(res2.returncode, 0, res2.stderr)
        self.assertIn("fresh-slug", data2["classes"])
        self.assertEqual(data2["classes"]["class-a"]["state"], "closed")

    def test_continuous_chain_refusal_redesign_redispatch_and_terminal_stop_both_at_cap_policies(self):
        for at_cap, close_then_reopen, terminal_needle in (
            ("ship", False, "stamp it capped"),
            ("hold", False, "stays blocked for a redesign"),
            ("ship", True, "stamp it capped"),
            ("hold", True, "stays blocked for a redesign"),
        ):
            with self.subTest(at_cap=at_cap, close_then_reopen=close_then_reopen):
                self.tearDown()
                self.setUp()
                self._setup_pin(_class_pin(recurrence_cap=3, at_cap=at_cap))
                self._run_to_completion(
                    {"src/app/a.py": "x = 1\n"},
                    ["1. **P2.** Bug.\n   Class: flaky-io"],
                )
                r1 = self.commit("r1", {"src/app/a.py": "x = 2\n"})
                self.resolve(r1, f"- Implemented: gap 1, fixed flaky, in {r1[:8]} at src/app/a.py:1; unittest -> 1 passed")
                if close_then_reopen:
                    # Close flaky-io in rec 1 while keeping another class open, then reopen in rec 2 and rec 3.
                    self.ok("reconciliation", r1, say=_class_reply(
                        "reconciliation",
                        [
                            "1. **closed.** Fixed flaky.\n   Class: flaky-io",
                            "2. **open, P2.** Other.\n   Class: other-one",
                        ],
                        recurring="none",
                    ))
                    r1b = self.commit("r1b", {"src/app/a.py": "x = 25\n"})
                    self.resolve(r1b, f"- Implemented: gap 2, fixed other, in {r1b[:8]} at src/app/a.py:1; unittest -> 1 passed")
                    self.ok("reconciliation", r1b, say=_class_reply(
                        "reconciliation",
                        [
                            "1. **open, P2.** Reopened once.\n   Class: flaky-io",
                            "2. **closed.** Closed other.\n   Class: other-one",
                        ],
                        recurring="none",
                    ))
                else:
                    self.ok("reconciliation", r1, say=_class_reply(
                        "reconciliation",
                        ["1. **open, P2.** Still open.\n   Class: flaky-io"],
                        recurring="none",
                    ))
                r2 = self.commit("r2", {"src/app/a.py": "x = 3\n"})
                self.resolve(r2, f"- Implemented: gap 1, fixed flaky, in {r2[:8]} at src/app/a.py:1; unittest -> 1 passed")
                # 3rd open report (2nd reopen): reviewer marks RECURRING: none.
                self.ok("reconciliation", r2, say=_class_reply(
                    "reconciliation",
                    ["1. **open, P2.** Open a third time.\n   Class: flaky-io"],
                    recurring="none",
                ))
                r3 = self.commit("r3", {"src/app/a.py": "x = 4\n"})
                self.resolve(r3, f"- Implemented: gap 1, fixed flaky, in {r3[:8]} at src/app/a.py:1; unittest -> 1 passed")
                # Refused until ## Redesign: flaky-io is written.
                self.refused("reconciliation", r3, "reopened twice without a redesign note")
                self.resolve(r3, "## Redesign: flaky-io\nMechanism: atomic temp-file swap\nRegression: `tests/test_io.py`")
                # Redispatch succeeds and reports flaky-io open a 4th time (3rd reopen).
                self.ok("reconciliation", r3, say=_class_reply(
                    "reconciliation",
                    ["1. **open, P2.** Still open after redesign.\n   Class: flaky-io"],
                    recurring="none",
                ))
                r4 = self.commit("r4", {"src/app/a.py": "x = 5\n"})
                self.resolve(r4, f"- Implemented: gap 1, fixed flaky, in {r4[:8]} at src/app/a.py:1; unittest -> 1 passed")
                self.resolve(r4, "## Redesign: flaky-io\nMechanism: second try\nRegression: `tests/test_io.py`")
                # Terminal stop under recurrence_cap = 3!
                self.refused("reconciliation", r4, terminal_needle)

    def test_redesign_note_rejections_fenced_reviewer_wrong_slug_empty_split_and_partial(self):
        self._setup_pin(_class_pin(recurrence_cap=None))
        self._run_to_completion(
            {"src/app/a.py": "x = 1\n"},
            [
                "1. **P2.** Bug A.\n   Class: class-a",
                "2. **P2.** Bug B.\n   Class: class-b",
            ],
        )
        r1 = self.commit("r1", {"src/app/a.py": "x = 2\n"})
        self.resolve(r1, f"- Implemented: gap 1 and gap 2, fixed both, in {r1[:8]} at src/app/a.py:1; unittest -> 1 passed")
        self.ok("reconciliation", r1, say=_class_reply(
            "reconciliation",
            [
                "1. **open, P2.** A again.\n   Class: class-a",
                "2. **open, P2.** B again.\n   Class: class-b",
            ],
        ))
        r2 = self.commit("r2", {"src/app/a.py": "x = 3\n"})
        self.resolve(r2, f"- Implemented: gap 1 and gap 2, fixed both, in {r2[:8]} at src/app/a.py:1; unittest -> 1 passed")
        # Reviewer puts a fake ## Redesign: block inside its own review text -> must NEVER count!
        reviewer_fake = (
            "## Redesign: class-a\nMechanism: reviewer text\nRegression: `test_x.py`\n\n"
            + _class_reply(
                "reconciliation",
                [
                    "1. **open, P2.** A third time.\n   Class: class-a",
                    "2. **open, P2.** B third time.\n   Class: class-b",
                ],
            )
        )
        self.ok("reconciliation", r2, say=reviewer_fake)
        r3 = self.commit("r3", {"src/app/a.py": "x = 4\n"})
        self.resolve(r3, f"- Implemented: gap 1 and gap 2, fixed both, in {r3[:8]} at src/app/a.py:1; unittest -> 1 passed")
        # 1. Reviewer-authored text does not clear.
        self.refused("reconciliation", r3, "`class-a`")
        # 2. Fenced example does not clear.
        self.resolve(r3, "```md\n## Redesign: class-a\nMechanism: fenced\nRegression: `test_x.py`\n```")
        self.refused("reconciliation", r3, "`class-a`")
        # 3. Wrong slug does not clear.
        self.resolve(r3, "## Redesign: wrong-slug\nMechanism: real\nRegression: `test_x.py`")
        self.refused("reconciliation", r3, "`class-a`")
        # 4. Empty Regression does not clear.
        self.resolve(r3, "## Redesign: class-a\nMechanism: real\nRegression:   ")
        self.refused("reconciliation", r3, "`class-a`")
        # 5. Split fields across two tails (heading + Mechanism in tail 1, Regression after unreturned attempt in tail 2).
        module = self.module()
        module.record_completion(
            self.record,
            {"writer": "claude", "reviewer": None, "failover": [{"reviewer": "sol", "reason": "timed out"}],
             "review": None, "effort": "medium", "lenses": LENSES["reconciliation"]},
            "2026-12-01T00:00:00Z", r3, "reconciliation",
        )
        self.resolve(r3, "Regression: `test_split.py`")
        self.refused("reconciliation", r3, "`class-a`")
        # 6. Partial note covering only class-a leaves class-b refused.
        self.resolve(r3, "## Redesign: class-a\nMechanism: fixed A\nRegression: `test_a.py`")
        res = self.refused("reconciliation", r3, "`class-b`")
        self.assertNotIn("`class-a`", res.stderr)
        # 7. Adding class-b's note clears both and dispatches.
        self.resolve(r3, "## Redesign: class-b\nMechanism: fixed B\nRegression: `test_b.py`")
        self.ok("reconciliation", r3, say=_class_reply(
            "reconciliation",
            [
                "1. **closed.** Fixed A.\n   Class: class-a",
                "2. **closed.** Fixed B.\n   Class: class-b",
            ],
            highest="none", gaps=False,
        ))

    def test_legacy_plan_pin_vs_working_pin_preserves_mark_only_behavior(self):
        # Plan under a legacy pin (finding_classes absent, recurrence_cap = 3), then enable finding_classes on disk.
        self._setup_pin(_class_pin(recurrence_cap=3, finding_classes=False))
        self.ok("plan", self.base)
        built = self.commit("build-and-new-pin", {
            "src/app/a.py": "x = 1\n",
            ".conclave/reviewers.toml": _class_pin(recurrence_cap=3, finding_classes=True),
        })
        self.ok("round", built)
        self.ok("completion", built, top="P2", gaps=True)
        def legacy_recon(top, gaps):
            lines = [f"1. text.", *[f"LENS {l}: {'findings' if gaps else 'clean'}" for l in LENSES["reconciliation"]],
                     f"HIGHEST: {top}", "RECURRING: none", f"RECONCILIATION: {'gaps' if gaps else 'complete'}"]
            return "\n".join(lines) + "\n"

        r1 = self.commit("r1", {"src/app/a.py": "x = 2\n"})
        self.resolve(r1)
        self.ok("reconciliation", r1, say=legacy_recon("P2", True))
        r2 = self.commit("r2", {"src/app/a.py": "x = 3\n"})
        self.resolve(r2)
        self.ok("reconciliation", r2, say=legacy_recon("P2", True))
        r3 = self.commit("r3", {"src/app/a.py": "x = 4\n"})
        self.resolve(r3)
        # Legacy pin has no finding_classes, so no redesign refusal fires when reviewer marked RECURRING: none.
        self.ok("reconciliation", r3, say=legacy_recon("none", False))

    def test_round1_regressions_comments_headings_citations_dispositions_aliases_and_cache(self):
        m = self.module()
        # Finding 1: HTML comments and indented ATX heading boundaries cannot clear the redesign gate.
        commented = [([], ["<!--", "## Redesign: alpha", "Mechanism: hidden", "Regression: test_a", "-->"])]
        self.assertEqual(m.valid_redesign_notes(commented), set())
        indented = [([], ["## Redesign: alpha", "Mechanism: real", "  ## Redesign: beta", "Regression: test_b"])]
        self.assertEqual(m.valid_redesign_notes(indented), set())
        # Finding 2 & 9: Oversized line number never raises ValueError; extensionless Dockerfile:1 is accepted.
        self.assertEqual(m._item_citations({"lines": ["src/test.py:" + "9" * 4301]}), [])
        self.assertEqual(m._item_citations({"lines": ["See `Dockerfile:1` and `Makefile:12`."]}),
                         [("Dockerfile", 1), ("Makefile", 12)])
        # Finding 4: Closing `beta` when `beta` is both an alias of `alpha` AND its own open class does NOT account for `alpha`.
        ledger = {
            "passes": [],
            "classes": {
                "alpha": {"state": "open", "open_in": ["completion"], "reopened": 0, "closed_at": None, "aliases": ["beta"]},
                "beta": {"state": "open", "open_in": ["reconciliation 1"], "reopened": 0, "closed_at": None},
            },
        }
        review = "1. **closed.** Fixed beta.\n   Class: beta\n\nHIGHEST: none\nRECONCILIATION: complete\n"
        probs = m.class_problems(review, "reconciliation", ["P1", "P2"], ledger)
        self.assertTrue(any("alpha" in p for p in probs), probs)
        # Finding 6, 7 & 10: Plural lists, explanatory historical SHAs, and multiline - Implemented: continuations.
        old_sha = self.commit("old-intro", {"Dockerfile": "FROM scratch\n"})
        fix_sha = self.commit("fix-commit", {"Dockerfile": "FROM alpine\n"})
        pass_items = [
            {"number": 1, "effective_class": "class-a"},
            {"number": 2, "effective_class": "class-b"},
        ]
        found_plural = {
            "completions": [{"writer_lines": [], "writer_raw": [
                f"- Implemented: gaps 1 and 2 in {fix_sha[:8]}",
            ]}],
            "reconciliations": [],
        }
        cc_plural = {}
        m._record_repair_commits(found_plural, found_plural["completions"][0], None, pass_items, self.repo, cc_plural, {})
        self.assertEqual(cc_plural.get(fix_sha), {"class-a", "class-b"})

        found_hist = {
            "completions": [{"writer_lines": [], "writer_raw": [
                f"- Implemented: gap 1 corrected regression from {old_sha[:8]}",
                f"  in {fix_sha[:8]}",
            ]}],
            "reconciliations": [],
        }
        cc_hist = {}
        m._record_repair_commits(found_hist, found_hist["completions"][0], None, pass_items, self.repo, cc_hist, {})
        self.assertEqual(cc_hist.get(fix_sha), {"class-a"})
        self.assertNotIn(old_sha, cc_hist)

        # Finding 8 & 9: Single-class Dockerfile:1 blames to class-a; adding missing.py:1 triggers conservative fallback.
        blames = {}
        self.assertEqual(m._blame_item_class({"lines": ["Bug at `Dockerfile:1`."]}, fix_sha, cc_hist, self.repo, blames),
                         "class-a")
        self.assertIsNone(m._blame_item_class({"lines": ["Bug at `Dockerfile:1` and `missing.py:1`."]},
                                              fix_sha, cc_hist, self.repo, blames))
        # Gap 3 (completion): 4-space-indented closing fence inside a fenced example does NOT close the fence.
        indented_fence = [([], ["~~~md", "    ~~~", "## Redesign: flaky-io", "Mechanism: hidden", "Regression: test_f", "~~~"])]
        self.assertEqual(m.valid_redesign_notes(indented_fence), set())
        # Gap 1 & 2 (completion): tracked dot-directories blame cleanly; mixed valid + out-of-repo falls back to None.
        self.assertEqual(m._item_citations({"lines": ["See `.github/workflows/tests.yml:3` and `good.py:1`."]}),
                         [(".github/workflows/tests.yml", 3), ("good.py", 1)])
        wf_sha = self.commit("fix-workflow", {".github/workflows/tests.yml": "name: CI\non: push\n"})
        cc_wf = {wf_sha: {"ci-class"}}
        self.assertEqual(
            m._blame_item_class({"lines": ["Bug at `.github/workflows/tests.yml:1`."]}, wf_sha, cc_wf, self.repo, {}),
            "ci-class",
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ["Bug at `.github/workflows/tests.yml:1` and `../outside.py:2`."]},
                                wf_sha, cc_wf, self.repo, {}),
        )
        # Reconciliation 2 redesign (gaps 2 & 6): tokenizer + wrapper-strip + right-parse handles every combination of
        # Markdown emphasis/delimiters with invalid/drive paths, plus single-letter filenames with :line:col.
        for bad_cite in (
            "**../outside.py:2**",
            "**../outside.py:2**?",
            "_../outside.py:2_!",
            "_../outside.py:2_",
            "C:/outside/foo.py:2",
            "_C:/outside/foo.py:2_",
            "(**_C:\\outside\\foo.py:2:5_.**)",
            "[/etc/passwd:1]",
            "`C:/other/old Dockerfile:1`",
            "bad\x00.py:1",
        ):
            self.assertIsNone(
                m._blame_item_class({"lines": [f"Does .github/workflows/tests.yml:1 also affect {bad_cite}"]},
                                    wf_sha, cc_wf, self.repo, {}),
                f"expected conservative fallback for mixed citation with {bad_cite!r}",
            )
        self.assertIsNone(
            m._blame_item_class({"lines": ["See `Dockerfile:1` and `old Dockerfile:1`."]},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ["See `Dockerfile:1` and `old (backup) Dockerfile:1`."]},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ["See `C:/backup/archive,Dockerfile:1`."]},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ['Evidence: traced "C:/backup/copy of Dockerfile:1": error']},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ["See `old Dockerfile:1`."]}, fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ["/tmp/old Dockerfile:1: error"]}, fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ["C:/other/old Dockerfile:1: error: invalid option"]},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ["See `C:/Program Files (x86)/old Dockerfile:1`."]},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ["See `C:/other/old Dockerfile:1`."]}, fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ["See `C:/other/old Dockerfile:1.`"]}, fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ["See `C:/other/old Dockerfile:1: error: invalid option`."]},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ["See `other/old Dockerfile:1: error: invalid option`."]},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ["See `[archive] Dockerfile:1`."]},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ["See `[ERROR] Dockerfile:1`."]},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertEqual(
            m._blame_item_class({"lines": ["See `ERROR Dockerfile:1: invalid option`."]},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class({"lines": ["See `[ERROR] Dockerfile:1: invalid option`."]},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class({"lines": ["See `(WARNING) Dockerfile:1: invalid option`."]},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class({"lines": ["See `[ERROR] [parser] Dockerfile:1: invalid option`."]},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._parse_item_citations({"lines": ["See `debug-forge.py:1` and `error-handler.py:2`."]}),
            ([("debug-forge.py", 1), ("error-handler.py", 2)], False),
        )
        self.assertEqual(
            m._blame_item_class({"lines": ["When the repo lives under /tmp/foo and Dockerfile:1 runs."]},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class({"lines": ["Under C:/work the failure is in Dockerfile:1."]},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class({"lines": ["Under C:/work inspect Dockerfile:1."]},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class({"lines": ["Under C:/work inspect Dockerfile:1: the check fails."]},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class({"lines": ["C:/work is the checkout. The failure is in Dockerfile:1."]},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ["Evidence: traced C:/backup/copy of Dockerfile:1"]},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ["Evidence: traced C:/backup/copy of Dockerfile:1: error"]},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ['Evidence: traced "C:/backup/Smith, John/copy of Dockerfile:1"']},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ['The diagnostic cites "C:/backup/copy of Dockerfile:1".']},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ['The diagnostic cites "C:/backup/archived, copy of Dockerfile:1".']},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ['The diagnostic cites "C:/backup/December 2026, copy of Dockerfile:1".']},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ['The diagnostic cites "C:/December 2026, copy of Dockerfile:1".']},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertEqual(
            m._blame_item_class({"lines": ['Evidence: traced "C:/work, inspect Dockerfile:1"']},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        repo_posix = str(self.repo.resolve()).replace("\\", "/")
        self.assertEqual(
            m._blame_item_class({"lines": [f'Evidence: traced "{repo_posix}, revisit Dockerfile:1"']},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class({"lines": [f'Evidence: traced "{repo_posix}/, revisit Dockerfile:1"']},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertIsNone(
            m._blame_item_class({"lines": [f'The diagnostic cites "{repo_posix}.backup/old Dockerfile:1".']},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertEqual(
            m._blame_item_class({"lines": [f'Evidence: traced "{repo_posix} (current checkout), revisit Dockerfile:1"']},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class({"lines": [f'Evidence: traced "{repo_posix}, revisit .github/workflows/tests.yml:1"']},
                                wf_sha, cc_wf, self.repo, {}),
            "ci-class",
        )
        self.assertIsNone(
            m._blame_item_class({"lines": [f'The diagnostic cites "{repo_posix} - Copy/old Dockerfile:1".']},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": [f'The diagnostic cites "{repo_posix}, backup/old Dockerfile:1".']},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": [f'The diagnostic cites "{repo_posix} (archive), backup/old Dockerfile:1".']},
                                fix_sha, cc_hist, self.repo, {}),
        )
        self.assertEqual(
            m._blame_item_class({"lines": ["See `ERROR:parser:Dockerfile:1: invalid option`"]},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class({"lines": ["See `2026-12-01 10:55:53,227 ERROR parser: Dockerfile:1: invalid option`"]},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class(
                {"lines": ["See `2026-12-01 10:55:53,227 - parser - ERROR - Dockerfile:1: invalid option`"]},
                fix_sha, cc_hist, self.repo, {},
            ),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class(
                {"lines": ["See `2026-12-01T09:11:17,859+0000 ERROR parser: Dockerfile:1: invalid option`"]},
                fix_sha, cc_hist, self.repo, {},
            ),
            "class-a",
        )
        self.assertEqual(
            m._parse_item_citations({"lines": ["See `Dockerfile:7,3rdparty/parser.py:12`."]}),
            ([("Dockerfile", 7), ("3rdparty/parser.py", 12)], False),
        )
        self.assertEqual(
            m._blame_item_class({"lines": ['Evidence: traced "C:/work is the checkout, inspect .github/workflows/tests.yml:1"']},
                                wf_sha, cc_wf, self.repo, {}),
            "ci-class",
        )
        self.assertEqual(
            m._blame_item_class({"lines": ["See `In file included from Dockerfile:1:`"]},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class({"lines": ["See `In file included from Dockerfile:1,`"]},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class({"lines": ["See `from Dockerfile:1,`"]},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class({"lines": ['Evidence: traced "C:/work is the checkout, inspect Dockerfile:1"']},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class({"lines": ['The reviewer wrote "C:/work is the checkout. Inspect Dockerfile:1."']},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class({"lines": ['The reviewer wrote "C:/work is the checkout, inspect Dockerfile:1."']},
                                fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._blame_item_class(
                {"lines": ['The reviewer wrote "C:/work contains the checkout and the failure is in Dockerfile:1."']},
                fix_sha, cc_hist, self.repo, {},
            ),
            "class-a",
        )
        # Gap 12 (Reconciliation 11/12): _split_code_span_list must stay O(n) on comma-heavy spans (fails quadratic).
        t0 = time.process_time()
        self.assertEqual(len(m._split_code_span_list("," * 80000)), 1)
        self.assertLess(time.process_time() - t0, 1.0, "_split_code_span_list regressed to quadratic scanning")
        self.assertEqual(
            m._parse_item_citations({"lines": ["Both `Dockerfile:12, .github/workflows/tests.yml:1` fail."]}),
            ([("Dockerfile", 12), (".github/workflows/tests.yml", 1)], False),
        )
        self.assertEqual(
            m._blame_item_class({"lines": ["See `Dockerfile:1, Dockerfile:1`."]}, fix_sha, cc_hist, self.repo, {}),
            "class-a",
        )
        self.assertEqual(
            m._parse_item_citations({"lines": ["See `.github/workflows/tests.yml:1:5`, `Dockerfile:1:2:`, `a:1:5`, `__init__.py:1`."]}),
            ([(".github/workflows/tests.yml", 1), ("Dockerfile", 1), ("a", 1), ("__init__.py", 1)], False),
        )
        single_sha = self.commit("fix-single", {"a": "x = 1\n"})
        self.assertEqual(
            m._blame_item_class({"lines": ["Diagnostic at a:1:5"]}, single_sha, {single_sha: {"short-class"}}, self.repo, {}),
            "short-class",
        )
        self.assertEqual(
            m._blame_item_class({"lines": ["Diagnostic at .github/workflows/tests.yml:1:5"]},
                                wf_sha, cc_wf, self.repo, {}),
            "ci-class",
        )
        self.assertEqual(
            m._parse_item_citations({"lines": ["bad\x00.py:1"]}),
            ([], True),
        )
        self.assertIsNone(
            m._blame_item_class({"lines": ["bad\x00.py:1"]}, wf_sha, cc_wf, self.repo, {}),
        )
        # Finding 12: Shared blame_cache avoids duplicate git blame launches on repeated lookups.
        git_calls = [0]
        real_git_in = m._git_in

        def spy_git_in(*args, **kwargs):
            git_calls[0] += 1
            return real_git_in(*args, **kwargs)

        with unittest.mock.patch.object(m, "_git_in", side_effect=spy_git_in):
            m._blame_item_class({"lines": ["Bug at `Dockerfile:1`."]}, fix_sha, cc_hist, self.repo, blames)
        self.assertEqual(git_calls[0], 0, "cached blame result must not re-invoke git")

    def test_quoted_external_citations_and_declined_redesign_gate(self):
        m = self.module()
        repo_posix = str(self.repo.resolve()).replace("\\", "/")
        forge_sha = self.commit("fix-forge", {"forge.py": "\n".join(f"line_{i} = {i}" for i in range(1, 10)) + "\n"})
        spaced_sha = self.commit(
            "fix-spaced",
            {"folder name/old forge.py": "\n".join(f"spaced_{i} = {i}" for i in range(1, 10)) + "\n"},
        )
        stripped_sha = self.commit(
            "fix-stripped",
            {"data/forge.py": "\n".join(f"stripped_{i} = {i}" for i in range(1, 10)) + "\n"},
        )
        literal_sha = self.commit(
            "fix-literal",
            {"test data/forge.py": "\n".join(f"literal_{i} = {i}" for i in range(1, 10)) + "\n"},
        )
        wf_sha = self.commit("fix-wf", {".github/workflows/tests.yml": "name: ci\n"})
        cc = {
            forge_sha: {"base-class"},
            spaced_sha: {"spaced-class"},
            stripped_sha: {"stripped-class"},
            literal_sha: {"literal-class"},
            wf_sha: {"ci-class"},
        }

        # 1. Sibling archive across double quotes, single quotes, backticks, `is` in dir name, apostrophe inside
        #    double quotes, `<repo_root> is archived/...`, and Windows backslash + forward-slash UNC paths:
        #    has_invalid=True, cites=[], and blame returns None even though forge.py:7 maps to base-class.
        for ext_line in (
            'The diagnostic cites "C:/backup/December is archived/old forge.py:7".',
            "The diagnostic cites 'C:/backup/December archive/old forge.py:7'.",
            'The diagnostic cites `C:/backup/December archive/old forge.py:7`.',
            'See "C:/backup/O\'Brien archive/old forge.py:7".',
            f'See "{repo_posix} is archived/old forge.py:7".',
            r'The diagnostic cites "\\server\share\December archive\old forge.py:7".',
            'See "//server/share/December archive/old forge.py:7".',
        ):
            ext_item = {"lines": [ext_line]}
            cites, has_invalid = m._parse_item_citations(ext_item, repo_root=self.repo, candidate=wf_sha)
            self.assertTrue(has_invalid, f"expected invalid for: {ext_line}")
            self.assertEqual(cites, [], f"expected no cites for: {ext_line}")
            self.assertIsNone(m._blame_item_class(ext_item, wf_sha, cc, self.repo, {}), ext_line)

        # 2. Quoted <repo_root>, December archive/old forge.py:7 emits full path (never basename forge.py:7) so blame
        #    returns None even though forge.py:7 maps to base-class.
        arch_item = {"lines": [f'The diagnostic cites "{repo_posix}, December archive/old forge.py:7".']}
        cites, has_invalid = m._parse_item_citations(arch_item, repo_root=self.repo, candidate=wf_sha)
        self.assertEqual(cites, [("December archive/old forge.py", 7)])
        self.assertFalse(has_invalid)
        self.assertIsNone(m._blame_item_class(arch_item, wf_sha, cc, self.repo, {}))

        # 3. Quoted <repo_root>, tracked relative path without verb blames cleanly across all three quote delimiters.
        for q in ('"', "'", "`"):
            rel_item = {"lines": [f"Evidence: traced {q}{repo_posix}, .github/workflows/tests.yml:1{q}"]}
            self.assertEqual(m._blame_item_class(rel_item, wf_sha, cc, self.repo, {}), "ci-class")

        # 4. Tracked file with spaces (double quote, single quote, backtick; comma/slash and semicolon/backslash)
        #    blames full path (spaced-class), NOT forge.py.
        for q in ('"', "'", "`"):
            for sep, rel in ((",", "folder name/old forge.py"), (";", r"folder name\old forge.py")):
                spaced_item = {"lines": [f"Evidence: traced {q}{repo_posix}{sep} {rel}:7{q}"]}
                self.assertEqual(m._blame_item_class(spaced_item, wf_sha, cc, self.repo, {}), "spaced-class")

        # 5. Literal path precedence over leading verb stripping: both `test data/forge.py` and `data/forge.py` exist
        #    at wf_sha with different blame commits; literal path wins, non-zero git read error refuses fallback,
        #    trailing-space directory segment is not vetoed, PermissionError on Path.resolve does not abort, and
        #    repeated copies invoke git ls-tree only once.
        lit_item = {"lines": [f'Evidence: traced "{repo_posix}, test data/forge.py:7"']}
        self.assertEqual(m._blame_item_class(lit_item, wf_sha, cc, self.repo, {}), "literal-class")
        bad_git = subprocess.CompletedProcess(["git"], 128, "", "fatal: unable to read object")
        with unittest.mock.patch.object(m.subprocess, "run", return_value=bad_git):
            self.assertEqual(m._parse_item_citations(lit_item, repo_root=self.repo, candidate=wf_sha), ([], True))
        self.assertEqual(
            m._parse_item_citations({"lines": [f'See "{repo_posix}, docs/Example /forge.py:7".']},
                                    repo_root=self.repo, candidate=wf_sha),
            ([("docs/Example /forge.py", 7)], False),
        )
        # Zero live filesystem probes during quoted-path normalization (including symlink-spelled checkout roots).
        with unittest.mock.patch.object(Path, "resolve", side_effect=AssertionError("must not call Path.resolve")):
            cites_p, inv_p = m._parse_item_citations(
                {"lines": ['See "C:/backup/O\'Brien archive/old forge.py:7".']}, repo_root=self.repo, candidate=wf_sha
            )
            self.assertEqual((cites_p, inv_p), ([], True))
            fake_link = self.repo.parent / "symlink-spelling-checkout"
            fake_link_posix = str(fake_link).replace("\\", "/")
            cites_sym, inv_sym = m._parse_item_citations(
                {"lines": [f'Evidence: traced "{fake_link_posix}, .github/workflows/tests.yml:1"']},
                repo_root=fake_link,
                candidate=wf_sha,
            )
            self.assertEqual((cites_sym, inv_sym), ([(".github/workflows/tests.yml", 1)], False))
        ls_calls = [0]
        real_run = m.subprocess.run
        def count_ls(*args, **kwargs):
            if args and isinstance(args[0], list) and "ls-tree" in args[0]:
                ls_calls[0] += 1
            return real_run(*args, **kwargs)
        repeated = {"lines": [f'Evidence: traced "{repo_posix}, inspect forge.py:7"'] * 10}
        with unittest.mock.patch.object(m.subprocess, "run", side_effect=count_ls):
            cites_r, inv_r = m._parse_item_citations(repeated, repo_root=self.repo, candidate=wf_sha)
        self.assertEqual((cites_r, inv_r), ([("forge.py", 7)], False))
        self.assertEqual(ls_calls[0], 1)

        # 6. Historical replay after rename in a newer commit still resolves spaced-class at the older candidate wf_sha.
        (self.repo / "folder name/old forge.py").unlink()
        self.commit("rename-spaced", {"folder name/renamed forge.py": "moved = 1\n"})
        spaced_item = {"lines": [f'Evidence: traced "{repo_posix}, folder name/old forge.py:7"']}
        self.assertEqual(m._blame_item_class(spaced_item, wf_sha, cc, self.repo, {}), "spaced-class")

        # 7. Git/OS read failure at subprocess.run boundary preserves the exact reported slug in ledger_from_findings.
        meta = {"writer": "agy", "reviewer": "astra", "cli": "codex"}
        comp_for_err = "## Gap list\n\n1. **P2.** Initial.\n   Class: spaced-class\nLENS plan-delivery: findings\nLENS record: clean\nHIGHEST: P2\nCOMPLETION: gaps"
        rec_for_err = (
            f'## Gap list\n\n1. **open, P2.** Reworded at "{repo_posix}, folder name/old forge.py:7".\n'
            "   Class: reworded-slug\n"
            "LENS adversarial: findings\nLENS integration: clean\nLENS plan-delivery: clean\nLENS record: clean\n"
            "HIGHEST: P2\nRECURRING: 0\nRECONCILIATION: gaps"
        )
        found_err = {
            "plans": [],
            "rounds": [],
            "completions": [{**meta, "review": comp_for_err, "candidate": forge_sha,
                             "writer_lines": [f"- Implemented: gap 1 in {spaced_sha}"],
                             "writer_raw": [f"- Implemented: gap 1 in {spaced_sha}"]}],
            "reconciliations": [{**meta, "review": rec_for_err, "candidate": wf_sha,
                                 "writer_lines": [], "writer_raw": []}],
        }
        # Without failure, blame maps reworded-slug -> spaced-class.
        ok_ledger = m.ledger_from_findings(found_err, ["P1", "P2"], repo_root=self.repo)
        self.assertIn("spaced-class", ok_ledger["classes"])
        self.assertEqual(ok_ledger["classes"]["spaced-class"]["state"], "open")
        self.assertNotIn("reworded-slug", ok_ledger["classes"])
        # With subprocess.run raising OSError, the ledger preserves the exact reported slug.
        shutil.rmtree(self.repo / ".git/conclave-blame")  # what git answered above is kept, and needs no git
        with unittest.mock.patch.object(m.subprocess, "run", side_effect=OSError("git unavailable")):
            err_ledger = m.ledger_from_findings(found_err, ["P1", "P2"], repo_root=self.repo)
        self.assertIn("reworded-slug", err_ledger["classes"])
        self.assertEqual(err_ledger["classes"]["reworded-slug"]["state"], "open")

        # 8. Shared redesign_needed gate rejects freeze, decline, Markdown-emphasized decline, first-person deferral,
        #    and no-change mechanisms (both with recurrence_cap and cap-disabled, during dispatch AND prefix replay),
        #    while accepting affirmative mechanisms mentioning `frozen-set` or `code-freeze flag`.
        sched_capped = {"policy": "three-pass", "blocking": ["P1", "P2"], "finding_classes": True, "recurrence_cap": 3}
        sched_uncapped = {"policy": "three-pass", "blocking": ["P1", "P2"], "finding_classes": True}

        def found_with_mechanism(mech_text):
            comp_rev = "## Gap list\n\n1. **P2.** First.\n   Class: alpha-bug\nLENS plan-delivery: findings\nLENS record: clean\nHIGHEST: P2\nCOMPLETION: gaps"
            rec_rev = "## Gap list\n\n1. **open, P2.** Again.\n   Class: alpha-bug\nLENS adversarial: findings\nLENS integration: clean\nLENS plan-delivery: clean\nLENS record: clean\nHIGHEST: P2\nRECURRING: 1\nRECONCILIATION: gaps"
            tail_raw = [
                "## Redesign: alpha-bug",
                f"- Mechanism: {mech_text}",
                "- Regression: test_alpha_bug_class covers the whole class.",
            ]
            return {
                "plans": [],
                "rounds": [],
                "completions": [{**meta, "review": comp_rev, "candidate": forge_sha, "writer_lines": [], "writer_raw": []}],
                "reconciliations": [
                    {**meta, "review": rec_rev, "candidate": spaced_sha, "writer_lines": [], "writer_raw": []},
                    {**meta, "review": rec_rev, "candidate": wf_sha, "writer_lines": tail_raw, "writer_raw": tail_raw},
                ],
            }

        for rejected_mech in (
            "Frozen at `2495e6f7` for final pass (`pass_cap = 33`).",
            "Declined further heuristic edits to keep the parser simple.",
            "**Declined** further heuristic edits.",
            "We deferred the redesign to the next section.",
            "Deferred the redesign. Added a regression test.",
            "We will defer the redesign until the next pass.",
            "We will defer further heuristic edits until the next pass.",
            "We decided to leave the mechanism unchanged.",
            "We made no changes.",
            "We made no changes this pass.",
            "We did not change the mechanism.",
            "We did not change the `parser`.",
            "We have not replaced the parser.",
            "Deferred to D00 T05 §9 follow-up.",
            "No mechanism change; existing tests pass.",
            "Code freeze; leaving parser unchanged.",
        ):
            for sched in (sched_capped, sched_uncapped):
                for plen in (None, 3):
                    due, _ledger, redesigned = m.redesign_needed(
                        found_with_mechanism(rejected_mech), sched, prefix_len=plen, repo_root=self.repo
                    )
                    self.assertEqual([slug for slug, _ in due], ["alpha-bug"],
                                     f"must reject ({sched}, plen={plen}): {rejected_mech}")
                    self.assertNotIn("alpha-bug", redesigned)

        for accepted_mech in (
            "Replaced frozen-set cache with normalized dict lookup in `review-dispatch.py`.",
            "Frozen-set lookup replaced the mutable class cache.",
            "Replaced the code-freeze flag with a revision comparison.",
            "Code-freeze flag now gates writes by revision.",
            "Replaced the parser with a state machine that will skip fenced blocks.",
            "Replaced the parser with a state machine that will skip change records inside fenced blocks.",
            "A state machine now drives the parser and will skip change records inside fenced blocks.",
            "The new parser will defer the work item until its parent record arrives.",
            "Replaced the parser with a state machine and made no changes to its public API.",
            "Replaced the parser and made no changes to the parser API.",
            "A state machine replaces the parser with no changes to its public API.",
            "`str.split() -> shlex.split()`",
            "Replaced the whitelist with a clause grammar so examples like `Deferred the redesign.` are rejected.",
        ):
            due_ok, _ledger, redesigned_ok = m.redesign_needed(
                found_with_mechanism(accepted_mech), sched_capped, repo_root=self.repo
            )
            self.assertEqual(due_ok, [], f"must accept: {accepted_mech}")
            self.assertIn("alpha-bug", redesigned_ok)


class KeptBlameTests(ThreePass):
    """git is asked once for the blame of a path at a commit: the answer never changes (2026-12-25)."""

    def asked(self, m, *look):
        with unittest.mock.patch.object(m, "_ask_blame", wraps=m._ask_blame) as ask:
            return m._blame_file_lines(*look), ask.call_count

    def test_a_blame_is_asked_once_and_never_where_it_could_be_another(self):
        m = self.module()
        candidate = self.git("rev-parse", "HEAD")
        name = self.git("ls-files").splitlines()[0]
        first, asked = self.asked(m, self.repo, candidate, name)
        self.assertTrue(first)
        self.assertEqual((asked, set(first.values())), (1, {self.git("log", "-1", "--format=%H", "--", name)}))
        self.assertEqual(self.asked(m, self.repo, candidate, name), (first, 0))
        (self.repo / "own.txt").write_text("one line\n", encoding="utf-8")
        self.git("add", "own.txt")
        self.git("commit", "-q", "-m", "a line")
        (self.repo / "own.txt").write_text("one line, changed\n", encoding="utf-8")
        self.git("commit", "-q", "-am", "the line changed")
        changed = self.git("rev-parse", "HEAD")
        (self.repo / ".git/ignored").write_text(changed + "\n", encoding="utf-8")
        self.git("config", "blame.ignoreRevsFile", ".git/ignored")  # a person's own blame settings change no answer
        self.assertEqual(m._blame_file_lines(self.repo, changed, "own.txt"), {1: changed})
        self.git("config", "--unset", "blame.ignoreRevsFile")
        (self.repo.parent / "person").write_text("[blame]\n\tignoreRevsFile = .git-blame-ignore-revs\n", encoding="utf-8")
        with unittest.mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(self.repo.parent / "person")}):  # and this repository has no such file
            self.assertEqual(m._ask_blame(self.repo, changed, "own.txt"), {1: changed})
        tree = self.repo.parent / "tree"
        self.git("worktree", "add", "-q", "--detach", str(tree))
        self.assertEqual(self.asked(m, tree, candidate, name), (first, 0))  # a worktree shares the answers
        self.git("worktree", "remove", "--force", str(tree))
        self.assertEqual(self.asked(m, self.repo, "HEAD", name)[1], 1)  # a name moves on
        kept = m._kept_blame(self.repo, candidate, name)
        kept.write_text("{", encoding="utf-8")
        self.assertEqual(self.asked(m, self.repo, candidate, name), (first, 1))
        with unittest.mock.patch.object(Path, "mkdir", side_effect=PermissionError):  # a read-only sandbox
            kept.unlink()
            self.assertEqual(self.asked(m, self.repo, candidate, name), (first, 1))
        (self.repo / ".git/shallow").write_text("", encoding="utf-8")
        self.assertIsNone(m._kept_blame(self.repo, candidate, name))


class ThreatModelDispatchTests(ThreePass):
    TM_PIN = PIN.replace('policy = "three-pass"', 'policy = "three-pass"\nblocking = ["P1", "P2"]\nthreat_model = true')
    TODO_PATH = "todo/00-core/TODO-01-core.md"
    TM_INITIAL = "Windows and Linux Python 3.11+; single writer; normal repo files; CLI and repo TODO inputs."
    TM_WIDENED = "Windows and Linux Python 3.11+; single writer; atomic temp writes; normal repo files; CLI and untrusted Markdown replies."
    TM_NARROWED = "Linux only."

    def _todo_with(self, s1_extra="", s2_extra=""):
        text = TODO_FILE.replace(
            "| 1 | §1 | Thing | -- | [ ] |\n",
            "| 1 | §1 | Thing | -- | [ ] |\n| 2 | §2 | Sibling | -- | [ ] |\n",
            1,
        ).replace(
            "**Surface:** no\n",
            f"**Surface:** no\n{s1_extra}",
            1,
        )
        sibling = f"## 2. Sibling\n\n**Phase:** 0\n**Needs:** none\n**Surface:** no\n{s2_extra}\n**Build order:**\n\n1. Do it. Done when: ok.\n\n- [ ] Work.\n- [ ] Commit: `x: sibling`\n\n**Test checkpoint:** `true` exits 0.\n\n## Verification\n"
        return text.replace("## Verification\n", sibling, 1)

    def test_default_pin_allows_model_free_section(self):
        sha = self.commit("model-free", {self.TODO_PATH: TODO_FILE})
        self.ok("plan", sha)
        sent = self.calls()[-1]["stdin"]
        self.assertNotIn("Threat model rule", sent)
        self.assertNotIn("## Accepted threat model", sent)

    def test_enabled_pin_refuses_missing_blank_duplicate_sibling_and_working_tree_only_before_launch(self):
        cases = {
            "missing": self._todo_with(""),
            "blank": self._todo_with("**Threat model:**   \n"),
            "placeholder": self._todo_with("**Threat model:** CHANGEME: platforms and interpreter versions; concurrent writers; hostile or special filesystem objects; input origin.\n"),
            "fenced-only": self._todo_with("```markdown\n**Threat model:** Windows and Linux.\n```\n"),
            "fenced-indented-close": self._todo_with("~~~markdown\n    ~~~\n**Threat model:** example\n~~~\n"),
            "duplicate": self._todo_with(f"**Threat model:** {self.TM_INITIAL}\n**Threat model:** {self.TM_WIDENED}\n"),
            "sibling-only": self._todo_with("", f"**Threat model:** {self.TM_INITIAL}\n"),
        }
        for label, content in cases.items():
            with self.subTest(case=label):
                sha = self.commit(f"case-{label}", {".conclave/reviewers.toml": self.TM_PIN, self.TODO_PATH: content})
                self.refused("plan", sha, "Threat model")
        # Working-tree-only Threat model (committed file lacks it) must refuse before launch.
        sha = self.commit("wt-only", {".conclave/reviewers.toml": self.TM_PIN, self.TODO_PATH: self._todo_with("")})
        (self.repo / self.TODO_PATH).write_text(self._todo_with(f"**Threat model:** {self.TM_INITIAL}\n"), encoding="utf-8")
        self.refused("plan", sha, "Threat model")
        # Committed Threat model (even alongside a fenced example) removed in working tree must still succeed.
        real_plus_fenced = (
            f"**Threat model:** {self.TM_INITIAL}\n"
            "```markdown\n## 2. Fake heading\n**Threat model:** Fake fenced example.\n```\n"
        )
        sha_good = self.commit("committed-tm", {".conclave/reviewers.toml": self.TM_PIN,
                                                self.TODO_PATH: self._todo_with(real_plus_fenced)})
        (self.repo / self.TODO_PATH).write_text(self._todo_with(""), encoding="utf-8")
        self.ok("plan", sha_good)
        sent = self.calls()[-1]["stdin"]
        self.assertIn("at plan review, grade the adequacy", sent)
        self.assertIn("hostile input from outside the project stays in every model", sent)

    def test_plan_locked_across_round_completion_reconciliation_direct_prompt_and_replan(self):
        indexes = {"todo/00-core/INDEX.md": "# Index\n- TODO-01-core.md\n",
                   "todo/TODO-00-INDEX.md": "# Index\n- 00-core/TODO-01-core.md\n"}
        plan_sha = self.commit("plan-tm", {".conclave/reviewers.toml": self.TM_PIN,
                                           self.TODO_PATH: self._todo_with(f"**Threat model:** {self.TM_INITIAL}\n"),
                                           **indexes})
        # Direct --prompt on --kind plan with contradicting text still binds the reviewer to the committed model.
        bad_plan_prompt = self.scratch / "direct-plan.md"
        bad_plan_prompt.write_text("Plan review.\n- Threat model: Linux only.\n", encoding="utf-8")
        res_plan, _ = self.dispatch("--writer", "claude", "--prompt", str(bad_plan_prompt), "--kind", "plan",
                                    "--candidate", plan_sha, "--record", str(self.record),
                                    codex="say", say=reply("plan", LENSES["plan"], "none", False))
        self.assertEqual(res_plan.returncode, 0, res_plan.stderr)
        sent_plan = self.calls()[-1]["stdin"]
        self.assertIn("## Proposed threat model", sent_plan)
        self.assertIn(self.TM_INITIAL, sent_plan)
        # Narrowing or altering threat model before round must be refused before launching reviewer.
        narrowed_round = self.commit("narrowed-round", {self.TODO_PATH: self._todo_with(f"**Threat model:** {self.TM_NARROWED}\n"),
                                                        "src.py": "x = 1\n"})
        self.refused("round", narrowed_round, "differs from the plan-reviewed threat model")
        # Restoring plan-reviewed threat model succeeds on round; direct --prompt with contradicting text still gets
        # authoritative accepted threat model appended.
        round_sha = self.commit("round-tm", {self.TODO_PATH: self._todo_with(f"**Threat model:** {self.TM_INITIAL}\n"),
                                             "src.py": "x = 1\n"})
        bad_prompt = self.scratch / "direct.md"
        bad_prompt.write_text("Review this.\n- Threat model: Linux only.\n", encoding="utf-8")
        res, _ = self.dispatch("--writer", "claude", "--prompt", str(bad_prompt), "--kind", "round",
                               "--candidate", round_sha, "--record", str(self.record),
                               codex="say", say=reply("round", LENSES["round"], "none", False))
        self.assertEqual(res.returncode, 0, res.stderr)
        sent_round = self.calls()[-1]["stdin"]
        self.assertIn("## Accepted threat model", sent_round)
        self.assertIn(self.TM_INITIAL, sent_round)
        self.assertIn("outside the section's accepted threat model is `P3`", sent_round)
        self.assertIn("hostile input from outside the project stays in every model", sent_round)
        # Narrowing threat model before completion must be refused before launching reviewer.
        narrowed_sha = self.commit("narrowed", {self.TODO_PATH: self._todo_with(f"**Threat model:** {self.TM_NARROWED}\n"),
                                                "src.py": "x = 2\n"})
        self.refused("completion", narrowed_sha, "differs from the plan-reviewed threat model")
        # Restoring accepted threat model succeeds on completion (returning gaps) and reconciliation.
        comp_sha = self.commit("comp-tm", {self.TODO_PATH: self._todo_with(f"**Threat model:** {self.TM_INITIAL}\n"),
                                           "src.py": "x = 3\n"})
        self.ok("completion", comp_sha, top="P2", gaps=True)
        sent_comp = self.calls()[-1]["stdin"]
        self.assertIn(self.TM_INITIAL, sent_comp)
        # Narrowing during repair before reconciliation is also refused.
        bad_repair = self.commit("bad-repair", {self.TODO_PATH: self._todo_with(f"**Threat model:** {self.TM_NARROWED}\n"),
                                                "src.py": "x = 4\n"})
        with self.record.open("a", encoding="utf-8") as fh:
            fh.write(f"\n- Implemented: fixed bug in {bad_repair} at src.py:1; unittest -> 1 passed\n")
        self.refused("reconciliation", bad_repair, "differs from the plan-reviewed threat model")
        # Permitted replan through the real todo_graph.replan command archives chain1 and accepts a widened model.
        library = SCRIPTS_DIR / "lib/todo_graph.py"
        if not library.is_file():
            library = SCRIPTS_DIR.parent.parent.parent / "todo/templates/scripts/lib/todo_graph.py"
        if not library.is_file():
            self.skipTest("the todo kit's scripts/lib/todo_graph.py is not beside this reviewer kit")
        (self.repo / "scripts/lib").mkdir(exist_ok=True)
        shutil.copy(library, self.repo / "scripts/lib/todo_graph.py")
        import importlib.util
        spec = importlib.util.spec_from_file_location("todo_graph_tm_replan", self.repo / "scripts/lib/todo_graph.py")
        graph = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = graph
        spec.loader.exec_module(graph)
        archived = graph.replan(self.repo, "D00 T01 §1", "2026-12-01", "2026-12-01T12:00Z")["kept"]
        self.assertTrue((self.repo / archived).is_file())
        self.assertFalse(self.record.exists())
        updated_todo = (self.repo / self.TODO_PATH).read_text(encoding="utf-8").replace(
            f"**Threat model:** {self.TM_NARROWED}", f"**Threat model:** {self.TM_WIDENED}"
        )
        replan_sha = self.commit("replan-tm", {self.TODO_PATH: updated_todo})
        self.ok("plan", replan_sha)
        self.assertIn(self.TM_WIDENED, self.calls()[-1]["stdin"])
        replan_round = self.commit("replan-round", {"src.py": "x = 5\n"})
        self.ok("round", replan_round)
        self.assertIn(self.TM_WIDENED, self.calls()[-1]["stdin"])


class PlanSelfCheckTests(ThreePass):
    def setUp(self):
        super().setUp()
        self.pin_text = PIN.replace('policy = "three-pass"', 'policy = "three-pass"\nplan_self_check = true')
        (self.repo / ".conclave/reviewers.toml").write_text(self.pin_text, encoding="utf-8")
        self.plan_sha = self.commit("enable-plan-self-check")

    def _valid_block(self, overrides=None):
        overrides = overrides or {}
        lines = ["## Plan self-check:", ""]
        for n in range(1, 14):
            ans = overrides.get(n, f"Verified item {n} against repository files and tests.")
            if ans is not None:
                lines.append(f"{n}. {ans}")
        return "\n".join(lines) + "\n"

    def test_plan_self_check_refusals_and_retry_readback(self):
        # 1. Omitted --record refused with zero reviewer calls.
        self.refused("plan", self.plan_sha, "requires --record", record=False)
        self.assertEqual(self.calls(), [])

        # 2. Missing findings file refused with zero reviewer calls.
        self.refused("plan", self.plan_sha, "does not exist")
        self.assertEqual(self.calls(), [])

        # 3. Invalid UTF-8 bytes refused with zero reviewer calls and unchanged bytes.
        self.record.parent.mkdir(parents=True, exist_ok=True)
        bad_bytes = b"\xff\xfe## Plan self-check:\n"
        self.record.write_bytes(bad_bytes)
        self.refused("plan", self.plan_sha, "utf-8")
        self.assertEqual(self.record.read_bytes(), bad_bytes)
        self.assertEqual(self.calls(), [])

        # 4. Missing heading, duplicate heading, heading hidden in fence/comment, borrowed items after ## Notes,
        # missing item number, duplicate item number, and placeholder/empty answers are all refused.
        cases = [
            ("missing_heading", "Just notes.\n", "missing `## Plan self-check:`"),
            ("duplicate_heading", self._valid_block() + "\n" + self._valid_block(), "duplicate `## Plan self-check:`"),
            ("fenced_heading", "```markdown\n" + self._valid_block() + "```\n", "missing `## Plan self-check:`"),
            ("fenced_answers",
             "## Plan self-check:\n\n~~~\n" + "\n".join(f"{n}. Verified item {n}." for n in range(1, 14)) + "\n~~~\n",
             "missing item(s): 1"),
            ("indented_fence_close",
             "## Plan self-check:\n\n```\n    ```\n" + "\n".join(f"{n}. Verified item {n}." for n in range(1, 14)) + "\n```\n",
             "missing item(s): 1"),
            ("commented_heading", "<!--\n" + self._valid_block() + "-->\n", "missing `## Plan self-check:`"),
            ("multi_comment_opener", "<!-- one --> <!--\n" + self._valid_block() + "-->\n", "missing `## Plan self-check:`"),
            ("borrowed_after_notes",
             self._valid_block({12: None, 13: None}) + "\n## Notes\n\n12. Borrowed answer.\n13. Borrowed answer.\n",
             "missing item(s): 12, 13"),
            ("missing_item_7", self._valid_block({7: None}), "missing item(s): 7"),
            ("duplicate_item_3", self._valid_block() + "3. Duplicate answer for item 3.\n", "duplicate item number(s): 3"),
            ("out_of_range_100", self._valid_block() + "100. Extra out-of-range item.\n", "out-of-range item number(s): 100"),
            ("oversized_5000_digits", self._valid_block() + ("9" * 5000) + ". Oversized marker.\n", "out-of-range item number(s):"),
            ("placeholder_item_5", self._valid_block({5: "TBD"}), "empty or placeholder answer(s) for item(s): 5"),
            ("punctuated_placeholder_6", self._valid_block({6: "TBD."}), "empty or placeholder answer(s) for item(s): 6"),
            ("emphasized_placeholder_8", self._valid_block({8: "**TODO**"}), "empty or placeholder answer(s) for item(s): 8"),
            ("split_emphasis_placeholder_8", self._valid_block({8: "**TO**DO"}), "empty or placeholder answer(s) for item(s): 8"),
            ("linked_placeholder_8", self._valid_block({8: "[TODO](#task)"}), "empty or placeholder answer(s) for item(s): 8"),
            ("balanced_paren_linked_placeholder_8", self._valid_block({8: "[TODO](docs/API_(v2).md)"}), "empty or placeholder answer(s) for item(s): 8"),
            ("quoted_title_paren_linked_placeholder_8", self._valid_block({8: '[TODO](docs.md "Version (2")'}), "empty or placeholder answer(s) for item(s): 8"),
            ("angle_dest_linked_placeholder_8", self._valid_block({8: "[TODO](<docs/API_(v2.md>)"}), "empty or placeholder answer(s) for item(s): 8"),
            ("nested_image_link_escaped_placeholder_8", self._valid_block({8: "[![N\\/A](img_(1).png)](docs/API_(v2).md)"}), "empty or placeholder answer(s) for item(s): 8"),
            ("escaped_punct_placeholder_8", self._valid_block({8: "N\\/A"}), "empty or placeholder answer(s) for item(s): 8"),
            ("html_entity_placeholder_8", self._valid_block({8: "T&#79;DO"}), "empty or placeholder answer(s) for item(s): 8"),
            ("html_entity_slash_placeholder_8", self._valid_block({8: "N&#47;A"}), "empty or placeholder answer(s) for item(s): 8"),
            ("inline_html_placeholder_8", self._valid_block({8: "<b>TO</b>DO"}), "empty or placeholder answer(s) for item(s): 8"),
            ("code_span_placeholder_8", self._valid_block({8: "`` TODO ``"}), "empty or placeholder answer(s) for item(s): 8"),
            ("nested_linked_placeholder_8", self._valid_block({8: "[**N/A**](#ref)"}), "empty or placeholder answer(s) for item(s): 8"),
            ("empty_item_9", self._valid_block({9: ""}), "empty or placeholder answer(s) for item(s): 9"),
        ]
        for label, content, needle in cases:
            with self.subTest(case=label):
                self.record.write_text(content, encoding="utf-8")
                before = self.record.read_bytes()
                self.refused("plan", self.plan_sha, needle)
                self.assertEqual(self.record.read_bytes(), before)
                self.assertEqual(self.calls(), [])

        # 5. Retry after fixing the findings file (including an angle-bracketed path `<src/review.py>` on item 12 and
        # a substantive Unicode-only answer on item 13) invokes the reviewer once, preserves the writer block, appends
        # exactly one plan pass, and reads back cleanly.
        valid_text = self._valid_block({
            12: "<src/review.py>",
            13: "已核对所有平台与文件系统威胁模型并补充回归测试",
        })
        self.record.write_text(valid_text, encoding="utf-8")
        res = self.ok("plan", self.plan_sha)
        self.assertEqual(res["kind"], "plan")
        self.assertEqual(len(self.calls()), 1)
        recorded = self.record.read_text(encoding="utf-8")
        self.assertIn("## Plan self-check:", recorded)
        self.assertIn("12. <src/review.py>", recorded)
        self.assertIn("13. 已核对所有平台与文件系统威胁模型并补充回归测试", recorded)
        import importlib.util
        spec = importlib.util.spec_from_file_location("rd_check", self.repo / "scripts/review-dispatch.py")
        rd = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rd)
        parsed = rd.read_findings(recorded)
        self.assertIsNotNone(parsed)
        self.assertEqual(len(parsed["plans"]), 1)
        self.assertEqual(parsed["plans"][0]["candidate"], self.plan_sha)

    def test_plan_self_check_off_preserves_existing_behavior(self):
        (self.repo / ".conclave/reviewers.toml").write_text(PIN, encoding="utf-8")
        sha = self.commit("disable-plan-self-check")
        self.assertFalse(self.record.exists())
        self.ok("plan", sha)
        self.assertEqual(len(self.calls()), 1)

    def test_visible_markdown_text_linear_time(self):
        import importlib.util
        import time
        spec = importlib.util.spec_from_file_location("rd_linear", self.repo / "scripts/review-dispatch.py")
        rd = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rd)
        adversarial = [
            ("unmatched_open_brackets_16k", "[" * 16000),
            ("unmatched_link_openers_16k", "[](" * 5500),
            ("nested_links_4k", ("[" * 4000) + "TODO" + ("]()" * 4000)),
            ("unmatched_backticks_increasing", " ".join("`" * k for k in range(1, 180))),
        ]
        for label, payload in adversarial:
            with self.subTest(payload=label):
                t0 = time.process_time()
                out = rd._visible_markdown_text(payload)
                elapsed = time.process_time() - t0
                self.assertLess(elapsed, 2.0, f"{label} took {elapsed:.3f}s")
                if label == "nested_links_4k":
                    self.assertEqual(out, "TODO")


class DoneWhenCheckTests(ThreePass):
    TODO_PATH = "todo/00-core/TODO-01-demo.md"
    TODO_TEXT = (
        "# Demo\n\n"
        "## 1. Demo section\n\n"
        "**Phase:** 0\n**Needs:** none\n**Surface:** no\n\n"
        "- [x] Add `forge.py` alpha parser validation. Done when: alpha unit test passes.\n"
        "- [x] Add `forge.py` beta emitter serializer. Done when: beta unit test passes.\n"
        "- [ ] Commit: `demo: add alpha and beta`\n"
    )

    def setUp(self):
        super().setUp()
        self.pin_text = PIN.replace('policy = "three-pass"', 'policy = "three-pass"\ndone_when_check = true')
        (self.repo / ".conclave/reviewers.toml").write_text(self.pin_text, encoding="utf-8")
        (self.repo / self.TODO_PATH).parent.mkdir(parents=True, exist_ok=True)
        self.plan_sha = self.commit("setup-done-when", {self.TODO_PATH: self.TODO_TEXT})
        self.ok("plan", self.plan_sha)
        self.round_sha = self.commit("impl-round", {"src.py": "x = 1\n"})
        self.ok("round", self.round_sha)
        self.comp_sha = self.commit("impl-comp", {"src.py": "x = 2\n"})
        self.base_calls = len(self.calls())

    def _valid_block(self, sha=None, overrides=None):
        sha = sha or self.comp_sha
        overrides = overrides or {}
        lines = ["## Done-when check:", "", f"- Candidate: {sha}"]
        defaults = {
            1: "[PASS] alpha parser validation -> python -m unittest test_alpha -> Ran 3 tests OK (0 failures, 0 errors)",
            2: "[PASS] beta emitter serializer -> python -m unittest test_beta -> Ran 2 tests OK",
        }
        for n in (1, 2):
            val = overrides.get(n, defaults[n])
            if val is not None:
                lines.append(f"{n}. {val}")
        return "\n".join(lines) + "\n"

    def _write_dw(self, block_text, record=None):
        src = self.repo / "scratch_dw.md"
        src.write_bytes(block_text.encode("utf-8"))
        cmd = [sys.executable, str(self.repo / "scripts/review-dispatch.py"),
               "--record", str(record or self.record), "--write-done-when", str(src)]
        return subprocess.run(cmd, cwd=self.repo, capture_output=True, text=True, encoding="utf-8")

    def test_done_when_refusals_atomic_write_and_stale_prompt_handoff(self):
        # 1. Pre-lock refusals: omitted --record and non-section --record.
        self.refused("completion", self.comp_sha, "requires --record", record=False)
        standalone = self.repo / "docs/reviews/standalone.md"
        standalone.parent.mkdir(parents=True, exist_ok=True)
        standalone.write_text("standalone notes\n", encoding="utf-8")
        saved_rec = self.record
        try:
            self.record = standalone
            self.refused("completion", self.comp_sha, "requires a section findings file")
        finally:
            self.record = saved_rec
        self.assertEqual(standalone.read_text(encoding="utf-8"), "standalone notes\n")
        self.assertEqual(len(self.calls()), self.base_calls)

        # 2. Missing Done-when block refused without mutating prior receipts.
        orig_receipts = self.record.read_bytes()
        self.refused("completion", self.comp_sha, "missing `## Done-when check:`")
        self.assertEqual(self.record.read_bytes(), orig_receipts)
        self.assertEqual(len(self.calls()), self.base_calls)

        # 3. Atomic --write-done-when refuses malformed block file without mutating findings.
        bad_write = self._write_dw("Not a done-when heading\n")
        self.assertEqual(bad_write.returncode, 2)
        self.assertEqual(self.record.read_bytes(), orig_receipts)

        # 4. Comprehensive refusal cases under the section lock.
        cases = [
            ("wrong_candidate_sha", self._valid_block(sha=self.round_sha), "is bound to candidate"),
            ("missing_candidate_line", "## Done-when check:\n\n1. [PASS] alpha parser -> cmd -> 1 OK\n2. [PASS] beta emitter -> cmd -> 1 OK\n", "missing `- Candidate:"),
            ("duplicate_heading", self._valid_block() + "\n" + self._valid_block(), "duplicate `## Done-when check:`"),
            ("fenced_heading", "```markdown\n" + self._valid_block() + "```\n", "missing `## Done-when check:`"),
            ("commented_heading", "<!--\n" + self._valid_block() + "-->\n", "missing `## Done-when check:`"),
            ("missing_item_2", self._valid_block(overrides={2: None}), "missing item(s): 2"),
            ("borrowed_after_notes", self._valid_block(overrides={2: None}) + "\n## Notes\n\n2. [PASS] beta emitter -> cmd -> OK\n", "missing item(s): 2"),
            ("duplicate_item_1", self._valid_block() + "1. [PASS] alpha parser -> cmd -> OK\n", "duplicate item number(s): 1"),
            ("extra_row_3", self._valid_block() + "3. [PASS] extra row -> cmd -> OK\n", "out-of-range item number(s): 3"),
            ("malformed_beside_valid", self._valid_block() + "- [x] stray bullet\n", "malformed non-item line"),
            ("shared_anchor_only", self._valid_block(overrides={2: "[PASS] forge.py -> python -m unittest -> Ran 2 tests OK"}), "distinguishing ordered phrase"),
            ("copied_both_item_tokens", self._valid_block(overrides={
                1: "[PASS] alpha beta -> probe -> ok",
                2: "[PASS] alpha beta -> probe -> ok",
            }), "does not match checklist item 1 in word order"),
            ("nonzero_exit_code", self._valid_block(overrides={1: "[PASS] alpha parser -> probe -> exit code 1"}), "records a failure"),
            ("negative_signal_exit_code", self._valid_block(overrides={1: "[PASS] alpha parser -> probe -> exit code -9"}), "records a failure"),
            ("negative_returncode", self._valid_block(overrides={2: "[PASS] beta emitter -> probe -> returncode=-15"}), "records a failure"),
            ("nonzero_returncode", self._valid_block(overrides={2: "[PASS] beta emitter -> probe -> returncode=2"}), "records a failure"),
            ("missing_result_field", self._valid_block(overrides={1: "[PASS] alpha parser -> python -m unittest"}), "must follow"),
            ("fail_status_marker", self._valid_block(overrides={1: "[FAIL] alpha parser -> python -m unittest -> 1 failure"}), "non-passing status"),
            ("fail_in_result", self._valid_block(overrides={1: "[PASS] alpha parser -> python -m unittest -> FAILED (failures=1)"}), "records a failure"),
            ("placeholder_result", self._valid_block(overrides={2: "[PASS] beta emitter -> python -m unittest -> TBD"}), "placeholder observed result"),
        ]
        for label, block, needle in cases:
            with self.subTest(case=label):
                self.record.write_bytes(orig_receipts + b"\n" + block.encode("utf-8"))
                before = self.record.read_bytes()
                self.refused("completion", self.comp_sha, needle)
                self.assertEqual(self.record.read_bytes(), before)
                self.assertEqual(len(self.calls()), self.base_calls)

        # Restore exact original receipts (with CRLF) before testing atomic --write-done-when + stale-prompt retry.
        crlf_receipts = orig_receipts.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        self.record.write_bytes(crlf_receipts)

        # 5. Atomic append, then atomic replace preserving prior CRLF receipt bytes as an exact byte-for-byte prefix.
        stale_block = self._valid_block(sha=self.round_sha)
        w1 = self._write_dw(stale_block)
        self.assertEqual(w1.returncode, 0, w1.stderr)
        self.assertEqual(json.loads(w1.stdout)["action"], "appended")
        self.assertTrue(self.record.read_bytes().startswith(crlf_receipts))
        self.refused("completion", self.comp_sha, "is bound to candidate")

        fresh_block = (
            "  ## Done-when check:\r\n"
            "\r\n"
            f"- Candidate: {self.comp_sha}\r\n"
            "1. [PASS] alpha parser validation -> python -m unittest test_alpha -> 0 failed, 0 skipped\r\n"
            "2. [PASS] beta emitter serializer -> python -m unittest test_beta -> Ran 2 tests OK (failed=0)\r\n"
        )
        w2 = self._write_dw(fresh_block)
        self.assertEqual(w2.returncode, 0, w2.stderr)
        self.assertEqual(json.loads(w2.stdout)["action"], "replaced")
        self.assertTrue(self.record.read_bytes().startswith(crlf_receipts))

        # 6. Retry with a stale prompt (holding no Done-when block) still delivers the lock-validated block verbatim
        # (including leading heading indentation and CRLF) to the stub reviewer, accepts `0 failed`, records
        # completion cleanly, and reads back all 3 passes via read_findings.
        res = self.ok("completion", self.comp_sha)
        self.assertEqual(res["kind"], "completion")
        self.assertEqual(len(self.calls()), self.base_calls + 1)
        delivered_prompt = self.calls()[-1]["stdin"]
        self.assertIn("## Writer's Done-when check (verified by dispatcher)", delivered_prompt)
        self.assertIn("  ## Done-when check:", delivered_prompt)
        self.assertIn("0 failed, 0 skipped", delivered_prompt)
        self.assertIn(fresh_block.replace("\r\n", "\n"), delivered_prompt.replace("\r\n", "\n"))

        import importlib.util
        spec = importlib.util.spec_from_file_location("rd_dw_check", self.repo / "scripts/review-dispatch.py")
        rd = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rd)
        err, verbatim = rd.check_done_when_check(
            self.record.read_bytes().decode("utf-8"),
            rd._extract_section_checklist(self.TODO_TEXT),
            self.comp_sha,
        )
        self.assertIsNone(err)
        self.assertEqual(verbatim, fresh_block)
        parsed = rd.read_findings(self.record.read_text(encoding="utf-8"))
        self.assertIsNotNone(parsed)
        self.assertEqual(len(parsed["plans"]), 1)
        self.assertEqual(len(parsed["rounds"]), 1)
        self.assertEqual(len(parsed["completions"]), 1)

    def test_malformed_todo_checkbox_is_refused(self):
        bad_todo = (
            "# Demo\n\n"
            "## 1. Demo section\n\n"
            "**Phase:** 0\n**Needs:** none\n**Surface:** no\n\n"
            "- [README](README.md) link bullet is allowed\n"
            "- [x] Add `forge.py` alpha parser validation. Done when: alpha unit test passes.\n"
            "- [x Add `forge.py` beta emitter serializer. Done when: beta unit test passes.\n"
            "- [ ] Commit: `demo: add alpha and beta`\n"
        )
        sha = self.commit("malformed-checkbox", {self.TODO_PATH: bad_todo})
        w = self._write_dw(self._valid_block(sha=sha))
        self.assertEqual(w.returncode, 0, w.stderr)
        self.refused("completion", sha, "malformed checklist item")
        self.assertEqual(len(self.calls()), self.base_calls)

    def test_write_done_when_acquires_lock_before_source_validation_and_survives_replace_failure(self):
        import importlib.util
        from unittest import mock
        spec = importlib.util.spec_from_file_location("rd_dw_lock", self.repo / "scripts/review-dispatch.py")
        rd = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rd)
        rd.ROOT = self.repo

        orig_bytes = self.record.read_bytes()
        bad_src = self.repo / "bad_dw.md"
        bad_src.write_text("Not a done-when heading\n", encoding="utf-8")
        with mock.patch.object(rd, "lock_section", side_effect=rd.Refused("section lock held by another pass")):
            with self.assertRaises(rd.Refused) as ctx:
                rd.write_done_when_block(str(self.record), str(bad_src), 10)
        self.assertIn("section lock held", str(ctx.exception))
        self.assertEqual(self.record.read_bytes(), orig_bytes)

        good_src = self.repo / "good_dw.md"
        good_src.write_text(self._valid_block(sha=self.comp_sha), encoding="utf-8")
        before_files = set(self.record.parent.iterdir())
        with mock.patch.object(rd, "lock_section", return_value=None), \
             mock.patch.object(rd.os, "replace", side_effect=PermissionError("sharing violation")):
            with self.assertRaises(PermissionError):
                rd.write_done_when_block(str(self.record), str(good_src), 10)
        self.assertEqual(self.record.read_bytes(), orig_bytes)
        self.assertEqual(set(self.record.parent.iterdir()), before_files)

    def test_shared_vocabulary_word_order_requires_unambiguous_phrase(self):
        swap_todo = (
            "# Demo\n\n"
            "## 1. Demo section\n\n"
            "**Phase:** 0\n**Needs:** none\n**Surface:** no\n\n"
            "- [x] Convert JSON to YAML. Done when: JSON to YAML round-trip passes.\n"
            "- [x] Convert YAML to JSON. Done when: YAML to JSON round-trip passes.\n"
            "- [ ] Commit: `demo: add converters`\n"
        )
        sha = self.commit("shared-vocab-items", {self.TODO_PATH: swap_todo})
        ambiguous = (
            "## Done-when check:\n\n"
            f"- Candidate: {sha}\n"
            "1. [PASS] JSON -> python -m unittest test_j2y -> Ran 1 test OK\n"
            "2. [PASS] YAML -> python -m unittest test_y2j -> Ran 1 test OK\n"
        )
        w1 = self._write_dw(ambiguous)
        self.assertEqual(w1.returncode, 0, w1.stderr)
        before = self.record.read_bytes()
        self.refused("completion", sha, "ambiguous across checklist item")
        self.assertEqual(self.record.read_bytes(), before)
        self.assertEqual(len(self.calls()), self.base_calls)

        swapped = (
            "## Done-when check:\n\n"
            f"- Candidate: {sha}\n"
            "1. [PASS] Convert YAML to JSON -> python -m unittest test_j2y -> Ran 1 test OK\n"
            "2. [PASS] Convert JSON to YAML -> python -m unittest test_y2j -> Ran 1 test OK\n"
        )
        w2 = self._write_dw(swapped)
        self.assertEqual(w2.returncode, 0, w2.stderr)
        self.refused("completion", sha, "does not match checklist item 1 in word order")
        self.assertEqual(len(self.calls()), self.base_calls)

        unambiguous = (
            "## Done-when check:\n\n"
            f"- Candidate: {sha}\n"
            "1. [PASS] Convert JSON to YAML -> python -m unittest test_j2y -> Ran 1 test OK\n"
            "2. [PASS] Convert YAML to JSON -> python -m unittest test_y2j -> Ran 1 test OK\n"
        )
        w3 = self._write_dw(unambiguous)
        self.assertEqual(w3.returncode, 0, w3.stderr)
        res = self.ok("completion", sha)
        self.assertEqual(res["kind"], "completion")
        self.assertEqual(len(self.calls()), self.base_calls + 1)

    def test_contained_checklist_item_requires_full_action_anchor(self):
        contained_todo = (
            "# Demo\n\n"
            "## 1. Demo section\n\n"
            "**Phase:** 0\n**Needs:** none\n**Surface:** no\n\n"
            "- [x] Convert JSON to YAML. Done when: output round-trips to JSON.\n"
            "- [x] Convert JSON to YAML recursively. Done when: conversion passes.\n"
            "- [ ] Commit: `demo: add recursive converter`\n"
        )
        sha = self.commit("contained-items", {self.TODO_PATH: contained_todo})
        partial = (
            "## Done-when check:\n\n"
            f"- Candidate: {sha}\n"
            "1. [PASS] JSON -> probe -> ok\n"
            "2. [PASS] recursively -> probe -> ok\n"
        )
        w1 = self._write_dw(partial)
        self.assertEqual(w1.returncode, 0, w1.stderr)
        before = self.record.read_bytes()
        self.refused("completion", sha, "ambiguous across checklist item")
        self.assertEqual(self.record.read_bytes(), before)
        self.assertEqual(len(self.calls()), self.base_calls)

        reversed_order = (
            "## Done-when check:\n\n"
            f"- Candidate: {sha}\n"
            "1. [PASS] Convert YAML to JSON -> probe -> ok\n"
            "2. [PASS] recursively -> probe -> ok\n"
        )
        w_rev = self._write_dw(reversed_order)
        self.assertEqual(w_rev.returncode, 0, w_rev.stderr)
        self.refused("completion", sha, "does not match checklist item 1 in word order")
        self.assertEqual(len(self.calls()), self.base_calls)

        leaking_other = (
            "## Done-when check:\n\n"
            f"- Candidate: {sha}\n"
            "1. [PASS] Convert JSON to YAML recursively -> probe -> ok\n"
            "2. [PASS] recursively -> probe -> ok\n"
        )
        w2 = self._write_dw(leaking_other)
        self.assertEqual(w2.returncode, 0, w2.stderr)
        self.refused("completion", sha, "does not match checklist item 1 in word order")
        self.assertEqual(len(self.calls()), self.base_calls)

        full_action = (
            "## Done-when check:\n\n"
            f"- Candidate: {sha}\n"
            "1. [PASS] Convert JSON to YAML -> probe -> ok\n"
            "2. [PASS] Convert JSON to YAML recursively -> probe -> ok\n"
        )
        w3 = self._write_dw(full_action)
        self.assertEqual(w3.returncode, 0, w3.stderr)
        res = self.ok("completion", sha)
        self.assertEqual(res["kind"], "completion")
        self.assertEqual(len(self.calls()), self.base_calls + 1)

    def test_empty_committed_checklist_is_refused(self):
        empty_todo = "# Demo\n\n## 1. Empty section\n\n**Phase:** 0\n**Needs:** none\n**Surface:** no\n\n- [ ] Commit: `demo: empty`\n"
        sha = self.commit("empty-checklist", {self.TODO_PATH: empty_todo})
        w = self._write_dw(self._valid_block(sha=sha))
        self.assertEqual(w.returncode, 0, w.stderr)
        self.refused("completion", sha, "no non-Commit checklist items")
        self.assertEqual(len(self.calls()), self.base_calls)

    def test_done_when_check_off_preserves_existing_behavior(self):
        (self.repo / ".conclave/reviewers.toml").write_text(PIN, encoding="utf-8")
        plan_sha = self.commit("disable-done-when")
        self.record = self.repo / "docs/reviews/00-core/D00-T01-s2.md"
        self.ok("plan", plan_sha)
        r_sha = self.commit("off-round", {"src.py": "x = 3\n"})
        self.ok("round", r_sha)
        c_sha = self.commit("off-comp", {"src.py": "x = 4\n"})
        res = self.ok("completion", c_sha)
        self.assertEqual(res["kind"], "completion")


class FiledBecauseResolutionTests(ThreePass):
    def test_filed_because_refusals_mixed_entries_and_fenced_examples(self):
        c1 = self.commit("plan-filed-check", {"work.py": "v = 0\n"})
        self.ok("plan", c1)
        c2 = self.commit("round-filed-check", {"work.py": "v = 1\n"})
        self.ok("round", c2)
        c3 = self.commit("comp-filed-check", {"work.py": "v = 2\n"})
        self.ok("completion", c3, gaps=True)
        repair = self.commit("repair-for-filed-check", {"work.py": "v = 3\n"})
        base = self.record.read_bytes()
        base_calls = len(self.calls())

        bad_cases = (
            ("missing_because", "- Filed: D00 T01 §2 (gap 1, out-of-scope)"),
            ("empty_because", "- Filed: D00 T01 §2 (gap 1, out-of-scope) because   "),
            ("placeholder_because", "- Filed: D00 T01 §2 (gap 1, out-of-scope) because TBD"),
            ("because_inside_parens", "- Filed: D00 T01 §2 (gap 1, because another kit owns it)"),
            ("reason_only_inside_parens", "- Filed: D00 T01 §2 (gap 1, out-of-scope) because (another kit owns it)"),
            ("second_paren_because", "- Filed: D00 T01 §2 (gap 1, out-of-scope) (because another kit owns it)"),
            ("keyword_synthesis_across_paren", "- Filed: D00 T01 §2 (gap 1) be(note)cause another kit owns it"),
            ("keyword_synthesis_unmatched_rparen", "- Filed: D00 T01 §2 (gap 1) be)cause another kit owns it"),
            ("keyword_synthesis_html_comment", "- Filed: D00 T01 §2 (gap 1) be<!-- note -->cause another kit owns it"),
            ("keyword_synthesis_hidden_comment_plus_emphasis",
             "- Filed: D00 T01 §2 (gap 1) <!-- because --> be**ca**use another kit owns it"),
            ("link_with_quoted_title_paren",
             '- Filed: D00 T01 §2 [because another kit owns it](https://example.org "owner (team")'),
            ("placeholder_split_by_comment", "- Filed: D00 T01 §2 because T<!--hidden-->BD"),
            ("email_autolink_single_label", "- Filed: D00 T01 §2 because <dev@localhost>"),
            ("link_only_because", "- Filed: D00 T01 §2 (gap 1, out-of-scope) because [link](https://example.com)"),
            ("comment_only_because", "- Filed: D00 T01 §2 (gap 1, out-of-scope) because <!-- hidden -->"),
            ("mixed_impl_then_bad_filed",
             f"- Implemented: fixed gap 1 in {repair[:8]} at src/app/a.py:1; unittest -> 1 passed\n- Filed: D00 T01 §2 (gap 2, no reason)"),
            ("mixed_bad_filed_then_impl",
             f"- Filed: D00 T01 §2 (gap 2, no reason)\n- Implemented: fixed gap 1 in {repair[:8]} at src/app/a.py:1; unittest -> 1 passed"),
            ("mixed_malformed_filed_beside_valid",
             "- Filed: bad target\n- Filed: D00 T01 §2 (gap 1, out-of-scope) because another module owns it"),
        )
        for label, tail in bad_cases:
            with self.subTest(case=label):
                self.record.write_bytes(base + ("\n" + tail + "\n").encode("utf-8"))
                self.refused("reconciliation", repair, "because")
                self.assertEqual(len(self.calls()), base_calls)

        # Fenced example without because alongside a valid filing with a visible substantive reason is accepted.
        valid_tail = (
            "\n```markdown\n- Filed: D00 T01 §2 (fenced example without reason)\n```\n"
            "- Filed: D00 T01 §2 (gap 1, out-of-scope) because the unattended kit owns heartbeat scheduling\n"
        )
        self.record.write_bytes(base + valid_tail.encode("utf-8"))
        res = self.ok("reconciliation", repair)
        self.assertEqual(res["kind"], "reconciliation")
        self.assertEqual(len(self.calls()), base_calls + 1)

        # Linear-time refusal on long unmatched `[` runs (no quadratic rescan).
        import importlib.util
        import time
        spec = importlib.util.spec_from_file_location("rd_filed_lin", self.repo / "scripts/review-dispatch.py")
        rd = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rd)
        t0 = time.process_time()
        self.assertFalse(rd._filed_line_has_because("- Filed: D00 T01 §2 " + ("[" * 16000)))
        self.assertLess(time.process_time() - t0, 2.0)


class ImplementedEvidenceTests(ThreePass):
    """D00 T06 §6: every unfenced `- Implemented:` item carries a distinct plain-text description, exact commit-typed
    git SHA, commit-verified blob `file:line` location(s), and a passing `; <check> -> <result>` clause."""

    def test_evidence_fields_hidden_tags_checks_and_diagnostics(self):
        self.to_completion(top="P2", gaps=True)
        repair = self.commit("repair", {"src/app/a.py": "x = 1\ny = 2\n", "src/app/empty.py": ""})
        # Create an annotated tag pointing to `repair` (its object type is `tag`, not `commit`).
        self.git("tag", "-a", "v1.0-fix", "-m", "annotated release tag", repair)
        tag_sha = self.git("rev-parse", "v1.0-fix")
        self.assertNotEqual(tag_sha, repair)
        base = self.record.read_bytes()
        base_calls = len(self.calls())

        # Every bad case must be refused with zero reviewer calls and a diagnostic identifying the failing field.
        bad_cases = (
            ("missing_sha", "- Implemented: gap 1, fixed bug at src/app/a.py:1; unittest -> 1 passed", "non-commit SHA"),
            ("unknown_sha", "- Implemented: gap 1, fixed bug in deadbeef at src/app/a.py:1; unittest -> 1 passed", "non-commit SHA"),
            ("annotated_tag_sha", f"- Implemented: gap 1, fixed bug in {tag_sha[:8]} at src/app/a.py:1; unittest -> 1 passed", "non-commit SHA"),
            ("hidden_sha_comment", f"- Implemented: gap 1, fixed bug <!-- {repair[:8]} --> at src/app/a.py:1; unittest -> 1 passed", "non-commit SHA"),
            ("hidden_sha_link_url", f"- Implemented: gap 1, [fixed bug](https://example.com/{repair[:8]}) at src/app/a.py:1; unittest -> 1 passed", "non-commit SHA"),
            ("missing_file_line", f"- Implemented: gap 1, fixed bug in {repair[:8]}; unittest -> 1 passed", "file:line"),
            ("hidden_file_line_link", f"- Implemented: gap 1, fixed bug in {repair[:8]} at [src/app/a.py:1](https://example.com); unittest -> 1 passed", "file:line"),
            ("hidden_file_line_comment", f"- Implemented: gap 1, fixed bug in {repair[:8]} <!-- src/app/a.py:1 -->; unittest -> 1 passed", "file:line"),
            ("hidden_file_line_parens", f"- Implemented: gap 1, fixed bug in {repair[:8]} (src/app/a.py:1); unittest -> 1 passed", "file:line"),
            ("missing_check_clause", f"- Implemented: gap 1, fixed bug in {repair[:8]} at src/app/a.py:1", "'; <check> -> <result>'"),
            ("hidden_check_in_parens", f"- Implemented: gap 1, fixed bug in {repair[:8]} at src/app/a.py:1 (; unittest -> 1 passed)", "'; <check> -> <result>'"),
            ("missing_arrow", f"- Implemented: gap 1, fixed bug in {repair[:8]} at src/app/a.py:1; unittest passed", "'-> <result>'"),
            ("empty_check_name", f"- Implemented: gap 1, fixed bug in {repair[:8]} at src/app/a.py:1; -> passed", "check command"),
            ("placeholder_check", f"- Implemented: gap 1, fixed bug in {repair[:8]} at src/app/a.py:1; TBD -> passed", "check command"),
            ("placeholder_split_comment", f"- Implemented: gap 1, fixed bug in {repair[:8]} at src/app/a.py:1; unittest -> T<!--x-->BD", "check result"),
            ("link_only_result", f"- Implemented: gap 1, fixed bug in {repair[:8]} at src/app/a.py:1; unittest -> [passed](https://example.com)", "check result"),
            ("comment_only_result", f"- Implemented: gap 1, fixed bug in {repair[:8]} at src/app/a.py:1; unittest -> <!-- passed -->", "check result"),
            ("explicit_failure", f"- Implemented: gap 1, fixed bug in {repair[:8]} at src/app/a.py:1; unittest -> 2 failed", "failure"),
            ("mixed_pass_then_fail", f"- Implemented: gap 1, fixed bug in {repair[:8]} at src/app/a.py:1; unittest -> 12 passed, 1 failed", "failure"),
            ("mixed_fail_then_pass", f"- Implemented: gap 1, fixed bug in {repair[:8]} at src/app/a.py:1; unittest -> 1 failed, 12 passed", "failure"),
            ("leading_zero_exit_01", f"- Implemented: gap 1, fixed bug in {repair[:8]} at src/app/a.py:1; unittest -> 12 passed, exit 01", "nonzero exit"),
            ("neutral_non_passing", f"- Implemented: gap 1, fixed bug in {repair[:8]} at src/app/a.py:1; unittest -> ran tests", "passed"),
            ("description_omitted_with_gap_prefix", f"- Implemented: gap 1, in {repair[:8]} at src/app/a.py:1; unittest -> 1 passed", "plain-text description"),
            ("bare_marker_beside_valid_filed",
             "- Implemented:\n- Filed: D00 T01 §2 (gap 1, deferred) because another module owns it", "missing description"),
            ("mixed_valid_then_invalid_same_tail",
             f"- Implemented: gap 1, fixed bug, in {repair[:8]} at src/app/a.py:1; unittest -> 1 passed\n"
             f"- Implemented: gap 2, commit only in {repair[:8]}", "'; <check> -> <result>'"),
            ("mixed_invalid_then_valid_same_tail",
             f"- Implemented: gap 2, commit only in {repair[:8]}\n"
             f"- Implemented: gap 1, fixed bug, in {repair[:8]} at src/app/a.py:1; unittest -> 1 passed", "'; <check> -> <result>'"),
            ("hidden_desc_in_parens", f"- Implemented: (fixed) in {repair[:8]} at src/app/a.py:1; unittest -> passed", "plain-text description"),
            ("hidden_sha_in_parens", f"- Implemented: fixed in ({repair[:8]}) at src/app/a.py:1; unittest -> passed", "non-commit SHA"),
            ("hidden_check_only_in_parens", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1; (unittest) -> passed", "check command"),
            ("hidden_result_only_in_parens", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1; unittest -> (passed)", "check result"),
            ("negated_pass_result", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1; unittest -> not passed", "negated non-passing"),
            ("negative_exit_code", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1; unittest -> passed, exit -1", "nonzero exit"),
            ("exited_with_code_1", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1; unittest -> passed, exited with code 1", "nonzero exit"),
            ("return_code_1", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1; unittest -> passed, return code 1", "nonzero exit"),
            ("exit_plus_1", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1; unittest -> passed, exit +1", "nonzero exit"),
            ("hex_exit_code_windows", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1; unittest -> exit code 0xC0000005", "nonzero exit"),
            ("exit_code_was_1", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1; unittest -> passed, exit code was 1", "nonzero exit"),
            ("hex_exit_code_1", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1; unittest -> passed, exit 0x1", "nonzero exit"),
            ("process_returned_1", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1; unittest -> 12 passed, process returned 1", "nonzero exit"),
            ("hyphenated_exit_code_1", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1; unittest -> 12 passed, exit-code: 1", "nonzero exit"),
            ("underscored_return_status_2", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1; unittest -> 12 passed, return_status=2", "nonzero exit"),
            ("exited_with_signal_9", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1; unittest -> 12 passed, exited with signal 9", "nonzero exit"),
            ("windows_errorlevel_1", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1; unittest -> 12 passed, ERRORLEVEL=1", "nonzero exit"),
            ("called_process_error_no_hang", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1; unittest -> returned non-zero exit status 1", "nonzero exit"),
            ("status_unknown_after_0_tests", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1; unittest -> status unknown after 0 tests", "passed"),
            ("oversized_line_number", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:" + ("9" * 4301) + "; unittest -> passed", "past EOF"),
            ("genuine_commit_hiding_unknown_sha", f"- Implemented: fixed parsing in deadbeef and {repair[:8]} at src/app/a.py:1; unittest -> passed", "unknown or non-commit SHA"),
            ("extensionless_missing_second_file", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1 and MISSING:99; unittest -> passed", "does not exist"),
            ("malformed_line_suffix", f"- Implemented: fixed in {repair[:8]} at src/app/a.py:1abc; unittest -> passed", "malformed file:line"),
        )
        for label, tail, needle in bad_cases:
            with self.subTest(case=label):
                self.record.write_bytes(base + ("\n" + tail + "\n").encode("utf-8"))
                res = self.refused("reconciliation", repair, needle)
                self.assertIn("- Implemented: gap <N>, <what>, in <sha> at <file:line>; <check> -> <result>", res.stderr)
                self.assertEqual(len(self.calls()), base_calls)

        # `Ed25519` is seven letters and digits, and no commit (Updates, 2026-12-25).
        self.assertEqual(self.module()._extract_implemented_shas(f"checks the Ed25519 signature in {repair}", repo_root=self.repo)[::2], ([repair], []))

        # Following the advertised diagnostic format (including adding description after gap 1, bare marker with
        # continuation, and 0 failed / exit 0) clears the refusal.
        good_cases = (
            ("full_format", f"- Implemented: gap 1, fixed parser, in {repair[:8]} at src/app/a.py:2; unittest -> 12 passed, 0 failed"),
            ("exit_zero", f"- Implemented: gap 1, fixed parser, in {repair[:8]} at src/app/a.py:1; pytest -> exit 0"),
            ("exit_zero_with_duration", f"- Implemented: gap 1, fixed parser, in {repair[:8]} at src/app/a.py:1; pytest -> exit 0 in 1.2s"),
            ("hex_exit_zero", f"- Implemented: gap 1, fixed parser, in {repair[:8]} at src/app/a.py:1; pytest -> exit code 0x0"),
            ("wide_zero_exit", f"- Implemented: gap 1, fixed parser, in {repair[:8]} at src/app/a.py:1; pytest -> exit 00000000000"),
            ("git_status_clean_after_2_checks", f"- Implemented: gap 1, fixed parser, in {repair[:8]} at src/app/a.py:1; git status -> git status clean after 2 checks"),
            ("bare_marker_continuation", f"- Implemented:\n  gap 1, fixed parser, in {repair[:8]} at src/app/a.py:1; unittest -> ok"),
            ("fenced_invalid_plus_valid",
             "```md\n- Implemented: commit only in deadbeef\n```\n"
             f"- Implemented: gap 1, fixed parser, in {repair[:8]} at src/app/a.py:1; unittest -> passed"),
            ("inline_multiline_html_comment_marker_ignored",
             "ordinary prose <!--\n- Implemented:\n-->\n"
             f"- Implemented: gap 1, fixed parser, in {repair[:8]} at src/app/a.py:1; unittest -> passed"),
        )
        for label, tail in good_cases:
            with self.subTest(good=label):
                self.record.write_bytes(base + ("\n" + tail + "\n").encode("utf-8"))
                before = len(self.calls())
                self.ok("reconciliation", repair)
                self.assertEqual(len(self.calls()), before + 1)

    def test_file_line_commit_revision_paths_submodules_and_blob_read_failure(self):
        self.to_completion(top="P2", gaps=True)
        # Commit a 2-line file, a 5-line file, an empty 0-line blob, a directory, and a gitlink (submodule) entry.
        short_commit = self.commit("short commit", {
            "src/app/short.py": "a = 1\nb = 2\n",
            "src/app/long.py": "1\n2\n3\n4\n5\n",
            "src/app/empty.py": "",
        })
        self.git("update-index", "--add", "--cacheinfo", f"160000,{short_commit},submod")
        self.git("commit", "-m", "add gitlink submodule")
        repair = self.git("rev-parse", "HEAD")
        # Now mutate the working tree in BOTH directions: make short.py 10 lines, and shrink long.py to 1 line!
        (self.repo / "src/app/short.py").write_text("\n".join(f"line{i}" for i in range(1, 11)) + "\n", encoding="utf-8")
        (self.repo / "src/app/long.py").write_text("only_one\n", encoding="utf-8")
        base = self.record.read_bytes()
        base_calls = len(self.calls())

        bad_locs = (
            ("past_commit_eof_even_though_worktree_longer", "src/app/short.py:5", "past EOF"),
            ("line_zero", "src/app/short.py:0", ">= 1"),
            ("negative_line", "src/app/short.py:-2", ">= 1"),
            ("empty_blob_line_1", "src/app/empty.py:1", "past EOF (0 lines)"),
            ("missing_path", "src/app/nope.py:1", "does not exist"),
            ("directory_tree", "src/app:1", "not a file blob"),
            ("submodule_gitlink", "submod:1", "not a file blob"),
            ("posix_absolute", "/etc/passwd:1", "not absolute"),
            ("windows_drive_backslash", r"C:\work\a.py:1", "not absolute"),
            ("windows_drive_slash", "C:/work/a.py:1", "not absolute"),
            ("windows_unc", r"\\server\share\a.py:1", "not absolute"),
            ("traversal", "../escape.py:1", "traversal"),
            ("mixed_valid_and_invalid_loc", "src/app/short.py:1 and src/app/short.py:99", "past EOF"),
        )
        for label, loc, needle in bad_locs:
            with self.subTest(loc_case=label):
                note = f"- Implemented: gap 1, fixed parser, in {repair[:8]} at {loc}; unittest -> 1 passed"
                self.record.write_bytes(base + ("\n" + note + "\n").encode("utf-8"))
                self.refused("reconciliation", repair, needle)
                self.assertEqual(len(self.calls()), base_calls)

        # Longer in commit (5 lines), shorter in working tree (1 line): line 5 MUST be accepted against commit!
        good_note = f"- Implemented: gap 1, fixed parser, in {repair[:8]} at src/app/long.py:5; unittest -> 1 passed"
        self.record.write_bytes(base + ("\n" + good_note + "\n").encode("utf-8"))
        self.ok("reconciliation", repair)
        self.assertEqual(len(self.calls()), base_calls + 1)

        # Simulated git blob-read failure via module monkeypatch: refuses before calling reviewer, recovers on retry.
        self.record.write_bytes(base + ("\n" + good_note + "\n").encode("utf-8"))
        module = self.module()
        orig_git = module.git

        def failing_blob_git(*args):
            if len(args) >= 2 and args[0] == "cat-file" and args[1] == "blob":
                return subprocess.CompletedProcess(["git", *args], 128, b"", b"fatal: unable to read object\n")
            return orig_git(*args)

        module.git = failing_blob_git
        try:
            with self.assertRaises(module.Refused) as ctx:
                module.check_three_pass_order("reconciliation", self.record, repair, module.load_pin(self.repo / ".conclave/reviewers.toml")["schedule"])
            self.assertIn("could not verify file:line evidence", str(ctx.exception))
        finally:
            module.git = orig_git
        # Once access returns, the exact same note succeeds.
        before = len(self.calls())
        self.ok("reconciliation", repair)
        self.assertEqual(len(self.calls()), before + 1)

    def test_separate_retry_tails_in_both_orders_and_rotation_round_dispatch(self):
        self.to_completion(top="P2", gaps=True)
        repair = self.commit("repair", {"src/app/a.py": "x = 2\n"})
        valid_note = f"- Implemented: gap 1, fixed bug, in {repair[:8]} at src/app/a.py:1; unittest -> 1 passed"
        invalid_note = f"- Implemented: gap 2, commit only in {repair[:8]}"
        module = self.module()
        base = self.record.read_bytes()
        base_calls = len(self.calls())

        for order, first_tail, second_tail in (
            ("valid_then_invalid", valid_note, invalid_note),
            ("invalid_then_valid", invalid_note, valid_note),
        ):
            with self.subTest(retry_order=order):
                self.record.write_bytes(base + ("\n" + first_tail + "\n").encode("utf-8"))
                module.record_completion(
                    self.record,
                    {"writer": "claude", "reviewer": None, "failover": [{"reviewer": "sol", "reason": "timed out"}],
                     "review": None, "effort": "medium", "lenses": LENSES["reconciliation"]},
                    "2026-12-03T00:00:00Z", repair, "reconciliation",
                )
                with open(self.record, "a", encoding="utf-8", newline="") as handle:
                    handle.write("\n" + second_tail + "\n")
                self.refused("reconciliation", repair, "invalid `- Implemented:` entry")
                self.assertEqual(len(self.calls()), base_calls)

        # Rotation pin: commit-only `- Implemented:` under completion refuses regular-round dispatch with zero calls,
        # and fixing it allows the round.
        self.tearDown()
        self.setUp()
        rot_pin = PIN.partition("[schedule]")[0]
        self.base = self.commit("rot-pin", {".conclave/reviewers.toml": rot_pin})
        built = self.commit("build", {"src/app/a.py": "x = 1\n"})
        self.ok("completion", built, say="1. **P2.** Fix `src/app/a.py:1`.\nCOMPLETION: gaps")
        rot_fix = self.commit("rot-fix", {"src/app/a.py": "x = 2\n"})
        rot_base = self.record.read_bytes()
        rot_calls = len(self.calls())
        self.record.write_bytes(rot_base + f"\n- Implemented: gap 1, commit only in {rot_fix[:8]}\n".encode("utf-8"))
        self.refused("round", None, "invalid `- Implemented:` entry")
        self.assertEqual(len(self.calls()), rot_calls)
        self.record.write_bytes(
            rot_base + f"\n- Implemented: gap 1, fixed bug, in {rot_fix[:8]} at src/app/a.py:1; unittest -> 1 passed\n".encode("utf-8")
        )
        self.ok("round", None, say="Nothing found.\nOVERALL: approve")
        self.assertEqual(len(self.calls()), rot_calls + 1)


if __name__ == "__main__":
    unittest.main()
