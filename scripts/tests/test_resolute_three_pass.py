"""Resolute three-pass migration tests: controlled-reviewer dispatch, in-flight marker, prompts, and legacy replay."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import tomllib
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
ROOT = SCRIPTS.parent
REPO_PIN = ROOT / ".conclave" / "reviewers.toml"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

FAKE_CODEX = textwrap.dedent(r"""\
import json, os, sys, time
args = sys.argv[1:]
mode = os.environ.get("FAKE_MODE", "ok")
log_path = os.environ["FAKE_LOG"]
marker_probe = os.environ.get("FAKE_MARKER_DIR")
seen_markers = sorted(os.listdir(marker_probe)) if marker_probe and os.path.isdir(marker_probe) else []
if os.environ.get("FAKE_HOLD_FILE"):
    Path_hold = os.environ["FAKE_HOLD_FILE"]
    open(Path_hold + ".ready", "w").close()
    dl = time.time() + 10
    while not os.path.exists(Path_hold) and time.time() < dl:
        time.sleep(0.02)
stdin_text = sys.stdin.read()
with open(log_path, "a", encoding="utf-8") as fh:
    fh.write(json.dumps({"argv": args, "stdin": stdin_text, "markers": seen_markers}) + "\n")
if mode == "fail":
    sys.exit(3)
reply = os.environ["FAKE_REPLY"]
if "-o" in args:
    out_path = args[args.index("-o") + 1]
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(reply)
else:
    print(reply)
""")


def write_codex_launcher(directory: Path, script: Path) -> Path:
    if os.name == "nt":
        p = directory / "codex.cmd"
        p.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        p = directory / "codex"
        p.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        p.chmod(0o755)
    return p


class ResoluteThreePassTests(unittest.TestCase):
    def test_repository_pin_is_three_pass_with_design_by_path_and_cap_33(self):
        with open(REPO_PIN, "rb") as fh:
            pin = tomllib.load(fh)
        self.assertEqual(pin["reviewers"], {"astra": {"cli": "codex", "model": "gpt-6.2-astra", "effort": "medium"}})
        self.assertEqual(pin["routes"], {"claude": ["astra"], "gemini": ["astra"]})
        sch = pin["schedule"]
        self.assertEqual(sch["policy"], "three-pass")
        self.assertEqual(sch["pass_cap"], 33)
        self.assertEqual(sch["blocking"], ["P1", "P2"])
        self.assertEqual(sch["plan"], {"effort": "medium", "lenses": ["plan"]})
        self.assertEqual(sch["rounds"], [{"effort": "medium", "lenses": [
            "adversarial", "integration", "source-defect", "consistency", "quality", "optimization", "design"]}])
        self.assertEqual(sch["completion"], {"effort": "low", "lenses": ["plan-delivery", "record"]})
        self.assertEqual(sch["reconciliation"], {"effort": "low", "lenses": [
            "adversarial", "integration", "plan-delivery", "record"]})
        self.assertEqual(sch["conditional"], [
            {"lenses": ["design-plan"], "passes": ["plan"], "paths": ["src/", "DESIGN.md"]},
            {"lenses": ["design"], "passes": ["round", "reconciliation"], "paths": ["src/", "DESIGN.md"]},
            {"lenses": ["thread-safety", "memory-safety"], "passes": ["round", "reconciliation"], "paths": ["src/", "tests/"]},
        ])
        launcher = (SCRIPTS / "start-unattended-run.ps1").read_text(encoding="utf-8")
        self.assertIn("[ValidateSet('claude', 'agy')]", launcher)
        hooks = json.loads((ROOT / ".codex/hooks.json").read_text(encoding="utf-8"))
        self.assertNotIn("Stop", hooks["hooks"])

    def test_design_by_path_on_ui_and_non_ui_paths(self):
        def run_pin(*args):
            return subprocess.run(
                [sys.executable, "-B", str(SCRIPTS / "review_pin.py"), *args],
                capture_output=True, text=True, cwd=str(ROOT), timeout=30, creationflags=NO_WINDOW,
            )

        self.assertEqual(run_pin("--check", "--all").stdout.strip(), "ok")
        self.assertIn("pass_cap 33", run_pin("--caps").stdout)
        plan_ui = run_pin("--lenses", "plan", "--paths", "src/main.cpp")
        self.assertEqual(plan_ui.returncode, 0, plan_ui.stderr)
        self.assertIn("design-plan:", plan_ui.stdout)
        plan_doc = run_pin("--lenses", "plan", "--paths", "README.md")
        self.assertNotIn("design-plan:", plan_doc.stdout)
        round_ui = run_pin("--lenses", "round", "--no-surface", "--paths", "src/main.cpp")
        self.assertIn("design:", round_ui.stdout)
        round_doc = run_pin("--lenses", "round", "--no-surface", "--paths", "README.md")
        self.assertNotIn("design:", round_doc.stdout)
        rec_ui = run_pin("--lenses", "reconciliation", "--no-surface", "--paths", "DESIGN.md")
        self.assertIn("design:", rec_ui.stdout)
        rec_doc = run_pin("--lenses", "reconciliation", "--no-surface", "--paths", "README.md")
        self.assertNotIn("design:", rec_doc.stdout)

    def test_todo_graph_resolve_preserves_human_output_and_supports_json_for_review_prompt(self):
        human = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "todo-graph.py"), "resolve", "D00 T05 §4"],
            capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT), timeout=30, creationflags=NO_WINDOW,
        )
        self.assertIn("path       todo/", human.stdout)
        self.assertIn("section    §4 --", human.stdout)

        js = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "todo-graph.py"), "resolve", "--json", "D00 T05 §4"],
            capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT), timeout=30, creationflags=NO_WINDOW,
        )
        data = json.loads(js.stdout)
        self.assertEqual(data["ref"], "D00 T05 §4")
        self.assertTrue(data["path"].startswith("todo/"))
        self.assertTrue(data["body"].strip())

        head_sha = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            gates = td_path / "gates.txt"
            gates.write_text("all gates ok\n", encoding="utf-8")
            for kind, extra in (
                ("plan", ["--governing", "AGENTS.md", "--fidelity", "DESIGN.md"]),
                ("round", ["--purpose", "Check three-pass prompt.", "--governing", "AGENTS.md", "--fidelity", "DESIGN.md"]),
                ("completion", ["--purpose", "Check completion prompt.", "--governing", "AGENTS.md", "--fidelity", "DESIGN.md"]),
                ("reconciliation", ["--failed", head_sha, "--findings", "docs/reviews/00-workspace/D00-T05-s4.md",
                                    "--gates", str(gates), "--governing", "AGENTS.md", "--fidelity", "DESIGN.md"]),
            ):
                out_file = td_path / f"{kind}.md"
                res = subprocess.run(
                    [sys.executable, "-B", str(SCRIPTS / "review-prompt.py"), "--kind", kind,
                     "--candidate", head_sha, "--ref", "D00 T05 §4", *extra, "--out", str(out_file)],
                    capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT), timeout=30, creationflags=NO_WINDOW,
                )
                self.assertEqual(res.returncode, 0, f"{kind}: {res.stdout}\n{res.stderr}")
                rendered = out_file.read_text(encoding="utf-8")
                self.assertIn("D00 T05 §4", rendered)
                if kind in ("plan", "completion"):
                    self.assertIn(data["path"], rendered)
                if kind == "reconciliation":
                    self.assertIn("docs/reviews/00-workspace/D00-T05-s4.md", rendered)
                self.assertIn(head_sha, rendered)
                self.assertIn("Fidelity: `DESIGN.md`", rendered)

    def test_legacy_rotation_pin_and_open_chain_replay(self):
        legacy_pin = textwrap.dedent("""\
            schema_version = 1

            [reviewers.astra]
            cli = "codex"
            model = "gpt-6.2-astra"
            effort = "medium"

            [routes]
            claude = ["astra"]
            gemini = ["astra"]

            [schedule]
            completion_order = "last"
            max_low_rounds = 32
            severity_stop_after = 0

            [schedule.plan]
            effort = "medium"
            lenses = ["plan"]

            [[schedule.rounds]]
            effort = "medium"
            lenses = ["adversarial"]

            [schedule.rotation]
            effort = "low"
            lenses = ["consistency", "quality", "integration", "source-defect", "design", "optimization", "record", "plan-delivery"]

            [schedule.escalation]
            effort = "low"
            lenses = ["adversarial"]

            [schedule.completion]
            effort = "medium"
        """)
        with tempfile.TemporaryDirectory() as td:
            pin_file = Path(td) / "reviewers.toml"
            pin_file.write_text(legacy_pin, encoding="utf-8")
            chk = subprocess.run(
                [sys.executable, "-B", str(SCRIPTS / "review-dispatch.py"), "--check-pin", "--pin", str(pin_file)],
                capture_output=True, text=True, cwd=str(ROOT), timeout=30, creationflags=NO_WINDOW,
            )
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
            self.assertEqual(chk.stdout.strip(), "ok")

        spec = importlib.util.spec_from_file_location("resolute_dispatch_legacy", SCRIPTS / "review-dispatch.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        rec_path = ROOT / "docs/reviews/00-workspace/D00-T05-s4.md"
        text = rec_path.read_bytes().decode("utf-8")
        found = mod.read_findings(text)
        self.assertIsNotNone(found, "open legacy rotation findings file D00-T05-s4.md must remain readable")
        self.assertEqual(len(found["plans"]), 1)
        self.assertEqual(found["plans"][0]["candidate"], "8c44cbcb393f7ab15ae42ba3008a6d72b1ce9f46")
        self.assertEqual(found["plans"][0]["writer_model"], "claude-opus-5-5")
        # Production section_pin must select the initiating committed rotation pin (with models_by_effort on argon).
        selected = mod.section_pin(REPO_PIN, str(rec_path), "round", None)
        self.assertNotIn("policy", selected["schedule"])
        self.assertEqual(selected["schedule"]["completion_order"], "last")
        self.assertEqual(selected["schedule"]["max_low_rounds"], 32)
        # Audit records must be classified as section records so pass order and changed-path discovery apply.
        self.assertTrue(mod.section_record(str(ROOT / "docs/reviews/00-workspace/audit-d00-t05-s4.md")))

    def test_controlled_reviewer_three_pass_lifecycle_refusals_and_in_flight_marker(self):
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)
            repo = base / "repo"
            (repo / "scripts" / "lib").mkdir(parents=True)
            (repo / ".conclave").mkdir()
            (repo / "docs" / "reviews" / "00-workspace").mkdir(parents=True)
            for rel in ("scripts/review-dispatch.py", "scripts/review_pin.py", "scripts/review_layout.py",
                        "scripts/lib/win_job.py", "scripts/lib/run_guard.py", ".conclave/reviewers.toml"):
                shutil.copy2(ROOT / rel, repo / rel)
            (repo / "README.md").write_text("seed\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True, creationflags=NO_WINDOW)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True, creationflags=NO_WINDOW)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True, creationflags=NO_WINDOW)
            subprocess.run(["git", "-C", str(repo), "add", "."], check=True, creationflags=NO_WINDOW)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "seed"], check=True, creationflags=NO_WINDOW)
            sha1 = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
            (repo / "README.md").write_text("change 1\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "commit", "-aq", "-m", "c1"], check=True, creationflags=NO_WINDOW)
            sha2 = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
            (repo / "README.md").write_text("change 2\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "commit", "-aq", "-m", "c2"], check=True, creationflags=NO_WINDOW)
            sha3 = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()

            bin_dir = base / "bin"
            bin_dir.mkdir()
            fake_py = base / "fake_codex.py"
            fake_py.write_text(FAKE_CODEX, encoding="utf-8")
            write_codex_launcher(bin_dir, fake_py)
            log_file = base / "calls.jsonl"
            prompt_file = base / "prompt.md"
            prompt_file.write_text("Review the candidate.\n", encoding="utf-8")

            def call_dispatch(extra_args, reply="", mode="ok", extra_env=None):
                env = {
                    **os.environ,
                    "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
                    "FAKE_LOG": str(log_file),
                    "FAKE_REPLY": reply,
                    "FAKE_MODE": mode,
                    "FAKE_MARKER_DIR": str(repo / "build" / "review-in-flight"),
                }
                if extra_env:
                    env.update(extra_env)
                res = subprocess.run(
                    [sys.executable, "-B", str(repo / "scripts/review-dispatch.py"), *extra_args],
                    capture_output=True, text=True, cwd=str(repo), env=env, timeout=60, creationflags=NO_WINDOW,
                )
                parsed = json.loads(res.stdout) if res.stdout.strip().startswith("{") else None
                return res, parsed

            for writer, wmodel, rec_name, comp_grade in (
                ("claude", "claude-opus-5-5", "docs/reviews/00-workspace/D00-T01-s1.md", "P1"),
                ("gemini", "gemini-4-neon", "docs/reviews/00-workspace/D00-T01-s2.md", "P2"),
            ):
                # Refusals before invocation: missing --writer-model, retired writer, out-of-order round before plan.
                before_calls = len(log_file.read_text(encoding="utf-8").splitlines()) if log_file.exists() else 0
                r_nomodel, _ = call_dispatch(["--writer", writer, "--kind", "plan", "--candidate", sha1,
                                              "--prompt", str(prompt_file), "--record", rec_name])
                self.assertEqual(r_nomodel.returncode, 2)
                self.assertIn("--writer-model", r_nomodel.stderr)

                r_codex, _ = call_dispatch(["--writer", "codex", "--writer-model", wmodel, "--kind", "plan",
                                            "--candidate", sha1, "--prompt", str(prompt_file), "--record", rec_name])
                self.assertEqual(r_codex.returncode, 2)

                r_ooo, _ = call_dispatch(["--writer", writer, "--writer-model", wmodel, "--kind", "round",
                                          "--candidate", sha2, "--prompt", str(prompt_file), "--record", rec_name])
                self.assertEqual(r_ooo.returncode, 2)
                after_calls = len(log_file.read_text(encoding="utf-8").splitlines()) if log_file.exists() else 0
                self.assertEqual(before_calls, after_calls, "refusals must not invoke reviewer")

                # 1. Plan (medium)
                r1, s1 = call_dispatch(
                    ["--writer", writer, "--writer-model", wmodel, "--kind", "plan", "--candidate", sha1,
                     "--prompt", str(prompt_file), "--record", rec_name],
                    reply="Plan looks solid.\n\nLENS plan: clean\nHIGHEST: none\nPLAN: complete\nOVERALL: approve",
                )
                self.assertEqual(r1.returncode, 0, r1.stderr)
                self.assertEqual(s1["reviewer"], "astra")
                self.assertEqual(s1["effort"], "medium")
                self.assertEqual(s1["writer_model"], wmodel)
                self.assertFalse(s1["blocking"])

                # Refusal on changed --writer-model mid-chain before invoking reviewer.
                before_chg = len(log_file.read_text(encoding="utf-8").splitlines())
                r_chg, _ = call_dispatch(
                    ["--writer", writer, "--writer-model", "other-model-1", "--kind", "round",
                     "--candidate", sha2, "--prompt", str(prompt_file), "--record", rec_name],
                )
                self.assertEqual(r_chg.returncode, 2)
                self.assertEqual(len(log_file.read_text(encoding="utf-8").splitlines()), before_chg)

                # 2. Round (medium, 6 lenses without --surface on README.md)
                r2, s2 = call_dispatch(
                    ["--writer", writer, "--writer-model", wmodel, "--kind", "round", "--candidate", sha2,
                     "--prompt", str(prompt_file), "--record", rec_name],
                    reply=("All clear.\n\nLENS adversarial: clean\nLENS integration: clean\nLENS source-defect: clean\n"
                           "LENS consistency: clean\nLENS quality: clean\nLENS optimization: clean\nHIGHEST: none\nOVERALL: approve"),
                )
                self.assertEqual(r2.returncode, 0, r2.stderr)
                self.assertEqual(s2["effort"], "medium")
                self.assertFalse(s2["blocking"])

                # 3. Completion (low, returns P1 on claude / P2 on gemini -> blocking=True for both blocking grades)
                r3, s3 = call_dispatch(
                    ["--writer", writer, "--writer-model", wmodel, "--kind", "completion", "--candidate", sha2,
                     "--prompt", str(prompt_file), "--record", rec_name],
                    reply=f"1. **{comp_grade}. Missing test.**\n\nLENS plan-delivery: findings\nLENS record: clean\nHIGHEST: {comp_grade}\nCOMPLETION: gaps",
                )
                self.assertEqual(r3.returncode, 0, r3.stderr)
                self.assertEqual(s3["effort"], "low")
                self.assertEqual(s3["highest"], comp_grade)
                self.assertTrue(s3["blocking"])

                # Record resolution line on same findings file, then 4. Reconciliation (low, complete -> blocking=False)
                with open(repo / rec_name, "a", encoding="utf-8") as fh:
                    fh.write(f"\n- Implemented: added missing test in {sha3[:8]}\n")
                r4, s4 = call_dispatch(
                    ["--writer", writer, "--writer-model", wmodel, "--kind", "reconciliation", "--candidate", sha3,
                     "--prompt", str(prompt_file), "--record", rec_name],
                    reply=("Fixed.\n\nLENS adversarial: clean\nLENS integration: clean\nLENS plan-delivery: clean\n"
                           "LENS record: clean\nHIGHEST: none\nRECONCILIATION: complete"),
                )
                self.assertEqual(r4.returncode, 0, r4.stderr)
                self.assertEqual(s4["effort"], "low")
                self.assertFalse(s4["blocking"])
                # Verify marker cleaned up after success.
                self.assertEqual(list((repo / "build" / "review-in-flight").glob("*.json")), [])

            # Audit record must refuse completion before plan/round.
            audit_rec = "docs/reviews/00-workspace/audit-d00-t05-s4.md"
            r_audit, _ = call_dispatch(
                ["--writer", "claude", "--writer-model", "claude-opus-5-5", "--kind", "completion",
                 "--candidate", sha2, "--prompt", str(prompt_file), "--record", audit_rec],
            )
            self.assertEqual(r_audit.returncode, 2)

            # Live run_guard.review_running liveness probe at REVIEW_LOCK_AT while reviewer is paused mid-flight!
            spec_rg = importlib.util.spec_from_file_location("resolute_rg_probe", repo / "scripts" / "lib" / "run_guard.py")
            rg_mod = importlib.util.module_from_spec(spec_rg)
            sys.modules[spec_rg.name] = rg_mod
            spec_rg.loader.exec_module(rg_mod)
            hold_file = base / "release-reviewer.flag"
            live_env = {
                **os.environ,
                "PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}",
                "FAKE_LOG": str(log_file),
                "FAKE_REPLY": "Plan ok.\n\nLENS plan: clean\nHIGHEST: none\nPLAN: complete\nOVERALL: approve",
                "FAKE_MODE": "ok",
                "FAKE_HOLD_FILE": str(hold_file),
                "FAKE_MARKER_DIR": str(repo / "build" / "review-in-flight"),
            }
            live_proc = subprocess.Popen(
                [sys.executable, "-B", str(repo / "scripts/review-dispatch.py"),
                 "--writer", "claude", "--writer-model", "claude-opus-5-5", "--kind", "plan",
                 "--candidate", sha1, "--prompt", str(prompt_file),
                 "--record", "docs/reviews/00-workspace/D00-T01-s8.md"],
                cwd=str(repo), env=live_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, creationflags=NO_WINDOW,
            )
            try:
                dl = time.time() + 10
                while not (base / "release-reviewer.flag.ready").exists() and time.time() < dl:
                    time.sleep(0.02)
                self.assertTrue((base / "release-reviewer.flag.ready").exists(), "controlled reviewer did not start")
                # Backdate marker past REVIEW_SETTLE so run_guard.review_running actually probes REVIEW_LOCK_AT!
                markers = list((repo / "build" / "review-in-flight").glob("*.json"))
                self.assertEqual(len(markers), 1, f"expected 1 in-flight marker, got {markers}")
                live_marker = markers[0]
                past = time.time() - 60
                os.utime(live_marker, (past, past))
                self.assertTrue(rg_mod.review_running(live_marker),
                                "run_guard.review_running must see locked REVIEW_LOCK_AT while reviewer is live")
            finally:
                hold_file.write_text("go", encoding="utf-8")
                out_l, err_l = live_proc.communicate(timeout=30)
            self.assertEqual(live_proc.returncode, 0, out_l + err_l)
            self.assertFalse(rg_mod.review_running(live_marker),
                             "run_guard.review_running must be False after reviewer exits")

            # Reviewer failure must also remove the in-flight marker.
            r_fail, _ = call_dispatch(
                ["--writer", "claude", "--writer-model", "claude-opus-5-5", "--kind", "plan", "--candidate", sha1,
                 "--prompt", str(prompt_file), "--record", "docs/reviews/00-workspace/D00-T01-s9.md"],
                mode="fail",
            )
            self.assertEqual(r_fail.returncode, 1)
            self.assertEqual(list((repo / "build" / "review-in-flight").glob("*.json")), [],
                             "in-flight marker must be removed on reviewer failure")

            # Completion-last rotation pin must refuse premature completion and budget exhaustion (> 1 + max_low_rounds).
            rot_pin = repo / "rot-pin.toml"
            rot_pin.write_text(textwrap.dedent("""\
                schema_version = 1
                [reviewers.astra]
                cli = "codex"
                model = "gpt-6.2-astra"
                effort = "medium"
                [routes]
                claude = ["astra"]
                [schedule]
                completion_order = "last"
                max_low_rounds = 1
                severity_stop_after = 0
                [schedule.plan]
                effort = "medium"
                lenses = ["plan"]
                [[schedule.rounds]]
                effort = "medium"
                lenses = ["adversarial"]
                [schedule.rotation]
                effort = "low"
                lenses = ["quality"]
                [schedule.escalation]
                effort = "low"
                lenses = ["adversarial"]
                [schedule.completion]
                effort = "medium"
            """), encoding="utf-8")
            rot_rec = "docs/reviews/rot-legacy.md"
            rp1, _ = call_dispatch(
                ["--pin", str(rot_pin), "--writer", "claude", "--writer-model", "claude-opus-5-5",
                 "--kind", "plan", "--candidate", sha1, "--prompt", str(prompt_file), "--record", rot_rec],
                reply="PLAN: complete\nOVERALL: approve",
            )
            self.assertEqual(rp1.returncode, 0, rp1.stderr)
            # Completion before a clean round must be refused.
            rc_early, _ = call_dispatch(
                ["--pin", str(rot_pin), "--writer", "claude", "--writer-model", "claude-opus-5-5",
                 "--kind", "completion", "--candidate", sha2, "--prompt", str(prompt_file), "--record", rot_rec],
            )
            self.assertEqual(rc_early.returncode, 2)
            self.assertIn("clean terminal round", rc_early.stderr)
            # 2 non-clean rounds exhaust 1 + max_low_rounds (2); 3rd round must be refused.
            for _ in range(2):
                rr, _ = call_dispatch(
                    ["--pin", str(rot_pin), "--writer", "claude", "--writer-model", "claude-opus-5-5",
                     "--kind", "round", "--prompt", str(prompt_file), "--record", rot_rec],
                    reply="1. P1 bug\nHIGHEST: P1\nOVERALL: needs-attention",
                )
                self.assertEqual(rr.returncode, 0, rr.stderr)
            rr3, _ = call_dispatch(
                ["--pin", str(rot_pin), "--writer", "claude", "--writer-model", "claude-opus-5-5",
                 "--kind", "round", "--prompt", str(prompt_file), "--record", rot_rec],
            )
            self.assertEqual(rr3.returncode, 2)
            self.assertIn("budget exhausted", rr3.stderr)


if __name__ == "__main__":
    unittest.main()
