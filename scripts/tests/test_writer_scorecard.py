"""Tests for kits/reviewer/templates/scripts/writer-scorecard.py."""
from __future__ import annotations

import builtins
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "writer-scorecard.py"


def _load_scorecard():
    spec = importlib.util.spec_from_file_location("writer_scorecard_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _tree_snapshot(root):
    snap = {}
    for p in sorted(Path(root).rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink():
            snap[rel] = ("link", os.readlink(p))
        elif p.is_dir():
            snap[rel] = ("dir", "")
        elif p.is_file():
            snap[rel] = ("file", hashlib.sha256(p.read_bytes()).hexdigest())
    return snap


def _pass_block(heading, *, writer="claude", reviewer="astra", cli="codex", model="gpt-6.2-astra",
                run="2026-11-15T10:00:00Z", candidate="a" * 40, body="1. **P2.** Issue.\nLENS adversarial: findings\nHIGHEST: P2\nOVERALL: needs-attention",
                writer_model=None, tail=""):
    who = f"{reviewer} (`{model}` via `{cli}`)" if reviewer else "none"
    lines = [
        f"## {heading}: {who}",
        "",
        f"- Writer: {writer}",
    ]
    if writer_model:
        lines.append(f"- Writer model: {writer_model}")
    body_lines = body.splitlines()
    dig = hashlib.sha256("\n".join(line.rstrip() for line in body_lines).encode("utf-8")).hexdigest()[:16]
    lines.extend([
        f"- Run: {run}",
        f"- Candidate: {candidate}",
        "- Effort: medium",
        "- Lenses: adversarial",
        f"- Lines: {len(body_lines)}",
        f"- Digest: {dig}",
        "",
        body,
    ])
    if tail:
        lines.extend(["", tail])
    return "\n".join(lines) + "\n\n"


def _write(path, content):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding="utf-8")


class WriterScorecardTests(unittest.TestCase):
    def setUp(self):
        self.mod = _load_scorecard()

    def _run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
            rc = self.mod.main(list(args))
        return rc, out.getvalue(), err.getvalue()

    def test_layout_receipts_audits_handoff_and_first_attempt_denominators(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            # Non-default receipts layout.
            _write(repo / "todo" / "plan.json", json.dumps({"schema_version": 1, "layout": {"receipts": "custom/rev"}}))
            _write(repo / "todo" / "00-core" / "TODO-01-core.md",
                   "# TODO\n\n## 1. One\n\n> **Started:** 2026-11-15T08:00:00Z\n\n## 2. Two\n\n> **Started:** 2026-11-15T09:00:00Z\n")
            rev = repo / "custom" / "rev"
            # legacy-receipts.json and revoked receipt must be ignored as live receipts.
            _write(rev / "legacy-receipts.json", json.dumps({"schema_version": 1, "receipts": {}}))
            _write(rev / "d00-t01-s1.revoked-2026-11-14.json", json.dumps({"ref": "D00 T01 §1", "writer": "codex"}))
            _write(rev / "d00-t01-s1.json", json.dumps({
                "ref": "D00 T01 §1", "date": "2026-11-15", "writer": "agy",
                "completion": {"verdict": "reconciled", "filed": ["D00 T02 §1"]},
            }))

            # Section 1: Claude runs plan (P1) + failed attempt + round 1; Gemini (agy) runs clean plan retry,
            # completion (closed P1 + open P2 -> NOT completion P1 gap!), and 1 reconciliation (clean).
            chain1 = (
                "# Review findings\n\n"
                + _pass_block("Plan review", writer="claude", run="2026-11-15T09:00:00Z",
                              body="1. **P1.** Plan bug.\nLENS plan: findings\nHIGHEST: P1\nPLAN: gaps\nOVERALL: needs-attention")
                + _pass_block("Plan review", writer="claude", reviewer=None, run="2026-11-15T09:10:00Z",
                              body="No reviewer returned a plan review. This pass is not an approval.")
                + _pass_block("Round 1", writer="claude", run="2026-11-15T09:30:00Z",
                              body="1. **P1.** Round bug.\n2. **P2.** Minor.\nLENS adversarial: findings\nHIGHEST: P1\nOVERALL: needs-attention")
            )
            live = (
                "# Review findings\n\n"
                + _pass_block("Plan review", writer="agy", run="2026-11-15T10:00:00Z",
                              body="No issues.\nLENS plan: clean\nHIGHEST: none\nPLAN: complete\nOVERALL: approve")
                + _pass_block(
                    "Completion review", writer="agy", run="2026-11-15T10:30:00Z",
                    body="## Gap list\n\n1. **closed, P1.** Already fixed.\n2. **P2.** Real gap.\n   Class: gap-a\nLENS plan-delivery: findings\nHIGHEST: P2\nCOMPLETION: gaps",
                    tail="- Implemented: fixed gap in abc1234 at src/a.py:10; pytest passed.\n- Filed: D00 T02 §1 (gap A).\n- Filed: D00 T02 §1 (gap B).",
                )
                + _pass_block(
                    "Reconciliation review", writer="agy", run="2026-11-15T11:00:00Z",
                    body="1. **closed.** Fixed.\n   Class: gap-a\nLENS adversarial: clean\nHIGHEST: none\nRECONCILIATION: complete",
                )
            )
            _write(rev / "00-core" / "D00-T01-s1-chain1.md", chain1)
            _write(rev / "00-core" / "D00-T01-s1.md", live)

            # Standalone post-approval audit (heading says Round 1, must ONLY count in audit_passes, not round1!).
            _write(
                rev / "00-core" / "audit-d00-t01-s1.md",
                "# Audit\n\n" + _pass_block("Round 1", writer="agy", run="2026-11-15T12:00:00Z",
                                            body="1. **P1.** Audit finding.\nLENS adversarial: findings\nHIGHEST: P1\nOVERALL: needs-attention"),
            )

            # Section 2: Unstamped zero-cycle completed section by Claude.
            _write(
                rev / "00-core" / "D00-T01-s2.md",
                "# Review findings\n\n"
                + _pass_block("Completion review", writer="claude", run="2026-11-15T11:00:00Z",
                              body="Clean.\nLENS plan-delivery: clean\nHIGHEST: none\nCOMPLETION: complete"),
            )

            rc, out, err = self._run_cli("--repo", str(repo), "--reviewer-model", "gpt-6.2-astra", "--json")
            self.assertEqual(rc, 0, err)
            data = json.loads(out)
            cl = data["writers"]["claude"]
            gm = data["writers"]["gemini"]

            # Handoff attribution: Claude owns s2 (1 section, 0 stamped) + s1's plan & round 1; Gemini owns s1 (1 section, 1 stamped).
            self.assertEqual(cl["sections"], 1)
            self.assertEqual(cl["stamped_sections"], 0)
            self.assertEqual(cl["plan_passes"], 1)
            self.assertEqual(cl["first_try_plan_p1_share"], 1.0)
            self.assertEqual(cl["round1_passes"], 1)
            self.assertEqual(cl["round1_findings_per_pass"], 2.0)
            self.assertEqual(cl["round1_p1_share"], 1.0)
            self.assertEqual(cl["completion_first_time_pass_share"], 1.0)
            self.assertEqual(cl["gap_back_twice_known"], 1)
            self.assertEqual(cl["gap_back_twice_share"], 0.0)
            self.assertEqual(cl["median_hours"], 2.0)

            self.assertEqual(gm["sections"], 1)
            self.assertEqual(gm["stamped_sections"], 1)
            self.assertEqual(gm["plan_passes"], 1)
            self.assertIsNone(gm["first_try_plan_p1_share"])  # clean retry was NOT first try!
            self.assertEqual(gm["round1_passes"], 0)  # audit did NOT contaminate round1!
            self.assertEqual(gm["audit_passes"], 1)
            self.assertEqual(gm["audit_p1_share"], 1.0)
            self.assertEqual(gm["completion_p1_gap_share"], 0.0)  # closed P1 excluded!
            self.assertEqual(gm["completion_first_time_pass_share"], 0.0)
            self.assertEqual(gm["reconciliations"], 1)
            self.assertEqual(gm["fix_cycles_per_section"], 1.0)
            # Two - Filed: lines to D00 T02 §1 counted as 2; receipt completion.filed duplicate NOT double-counted!
            self.assertEqual(gm["filed_findings"], 2)
            self.assertEqual(gm["median_hours"], 3.0)  # 08:00Z -> 11:00Z
            self.assertEqual(data["untracked_measures"], ["tool_incidents", "commit_slips"])

    def test_gap_back_twice_evidence_combinations_and_filter_boundaries(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td) / "repo"
            _write(repo / "todo" / "00-core" / "TODO-01-core.md",
                   "# TODO\n\n## 1. Distinct\n\n> **Started:** 2026-11-15T10:00:00Z\n\n"
                   "## 2. Twice\n\n> **Started:** 2026-11-15T12:00:00Z\n\n"
                   "## 3. Unknown\n\n> **Started:** 2026-11-15T14:00:00Z\n")
            rev = repo / "docs" / "reviews" / "00-core"

            # s1: two distinct gaps (gap-a closed, gap-b opened) -> gap_back_twice = False.
            # Also tests all evidence combinations (0, 1, bare test mention, all 3 two-of-three, and all 3).
            ev_tail = "\n".join([
                "- Implemented: cleaned up helper.",  # 0
                "- Implemented: mentioned recorder tests without outcome.",  # 0 (no result!)
                "- Implemented: fixed in abc1234.",  # commit only
                "- Implemented: fixed at src/a.py:12.",  # loc only
                "- Implemented: unittest passed.",  # check+result only
                "- Implemented: fixed in abc1234 at src/a.py:12.",  # commit+loc (2 of 3)
                "- Implemented: fixed in abc1234; unittest passed.",  # commit+check (2 of 3)
                "- Implemented: fixed at src/a.py:12; unittest passed.",  # loc+check (2 of 3)
                "- Implemented: fixed in abc1234 at src/a.py:12; unittest passed.",  # all 3!
            ])
            _write(
                rev / "D00-T01-s1.md",
                "# Review findings\n\n"
                + _pass_block("Completion review", writer="claude", run="2026-11-15T10:30:00Z",
                              body="## Gap list\n\n1. **P2.** A.\n   Class: gap-a\nLENS plan-delivery: findings\nHIGHEST: P2\nCOMPLETION: gaps",
                              tail=ev_tail)
                + _pass_block("Reconciliation review", writer="claude", run="2026-11-15T11:00:00Z",
                              body="1. **closed.** A.\n   Class: gap-a\n2. **open, P2.** B.\n   Class: gap-b\nLENS adversarial: findings\nHIGHEST: P2\nRECONCILIATION: gaps")
                + _pass_block("Reconciliation review", writer="claude", run="2026-11-15T11:30:00Z",
                              body="1. **closed.** B.\n   Class: gap-b\nLENS adversarial: clean\nHIGHEST: none\nRECONCILIATION: complete"),
            )

            # s2: same class `gap-x` open in completion + recon 1 + recon 2 -> gap_back_twice = True!
            # Also has a negative duration if Started > Run? No, Started 12:00Z -> Run 13:00Z (1.0h).
            _write(
                rev / "D00-T01-s2.md",
                "# Review findings\n\n"
                + _pass_block("Completion review", writer="claude", run="2026-11-15T12:15:00Z",
                              body="## Gap list\n\n1. **P2.** X.\n   Class: gap-x\nLENS plan-delivery: findings\nHIGHEST: P2\nCOMPLETION: gaps")
                + _pass_block("Reconciliation review", writer="claude", run="2026-11-15T12:30:00Z",
                              body="1. **open, P2.** X again.\n   Class: gap-x\nLENS adversarial: findings\nHIGHEST: P2\nRECONCILIATION: gaps")
                + _pass_block("Reconciliation review", writer="claude", run="2026-11-15T13:00:00Z",
                              body="1. **open, P2.** X third.\n   Class: gap-x\nLENS adversarial: findings\nHIGHEST: P2\nRECONCILIATION: gaps"),
            )

            # s3: 2 unlinked historical reconciliations (no class, no gap number) -> gap_back_twice = unknown!
            # Also has negative duration (Started 14:00Z, Run 13:30Z) -> excluded from duration_sample_size!
            _write(
                rev / "D00-T01-s3.md",
                "# Review findings\n\n"
                + _pass_block("Completion review", writer="claude", run="2026-11-15T13:10:00Z",
                              body="## Gap list\n\n1. **P2.** Old.\nLENS plan-delivery: findings\nHIGHEST: P2\nCOMPLETION: gaps")
                + _pass_block("Reconciliation review", writer="claude", run="2026-11-15T13:20:00Z",
                              body="1. **P2.** Still something.\nLENS adversarial: findings\nHIGHEST: P2\nRECONCILIATION: gaps")
                + _pass_block("Reconciliation review", writer="claude", run="2026-11-15T13:30:00Z",
                              body="1. **P2.** Another.\nLENS adversarial: findings\nHIGHEST: P2\nRECONCILIATION: gaps"),
            )

            rc, out, err = self._run_cli("--repo", str(repo), "--json")
            self.assertEqual(rc, 0, err)
            cl = json.loads(out)["writers"]["claude"]
            self.assertEqual(cl["sections"], 3)
            self.assertEqual(cl["reconciliations"], 6)
            self.assertEqual(cl["fix_cycles_per_section"], 2.0)
            # Off-by-one mutation check: reconciliations must be exact (6, not 5 or 7).
            self.assertNotEqual(cl["fix_cycles_per_section"], round(5 / 3, 4))
            self.assertEqual(cl["gap_back_twice_known"], 2)
            self.assertEqual(cl["gap_back_twice_unknown"], 1)
            self.assertEqual(cl["gap_back_twice_share"], 0.5)
            # Evidence: 9 lines -> 7 any, 1 all_three.
            self.assertEqual(cl["implemented_lines"], 9)
            self.assertEqual(cl["evidence_any_share"], round(7 / 9, 4))
            self.assertEqual(cl["evidence_all_three_share"], round(1 / 9, 4))
            # Duration: s1=1.5h, s2=1.0h, s3=-0.5h (excluded) -> sample_size=2, median=1.25h.
            self.assertEqual(cl["duration_sample_size"], 2)
            self.assertEqual(cl["median_hours"], 1.25)

            # Filter cutoff before s2's final pass (13:00Z): s2 is unfinished -> duration excluded!
            rc2, out2, _ = self._run_cli("--repo", str(repo), "--since", "2026-11-15T12:00:00Z",
                                         "--until", "2026-11-15T12:45:00Z", "--json")
            self.assertEqual(rc2, 0)
            cl2 = json.loads(out2)["writers"]["claude"]
            self.assertEqual(cl2["duration_sample_size"], 0)
            self.assertIsNone(cl2["median_hours"])

            # Zero-match filter returns empty writers (never 0.0 rates).
            rc3, out3, _ = self._run_cli("--repo", str(repo), "--reviewer-model", "nonexistent-model", "--json")
            self.assertEqual(rc3, 0)
            self.assertEqual(json.loads(out3)["writers"], {})

    def test_matched_pooling_same_day_cutoffs_duplicate_repo_and_table_parity(self):
        with tempfile.TemporaryDirectory() as td:
            # repo_ab: Claude + agy (Gemini) -> INCLUDED by --matched; has D00 T01 §1.
            repo_ab = Path(td) / "repo_ab"
            _write(repo_ab / "docs" / "reviews" / "00-core" / "D00-T01-s1.md",
                   "# Findings\n\n" + _pass_block("Completion review", writer="claude", run="2026-11-20T09:00:00Z",
                                                  body="Clean.\nLENS plan-delivery: clean\nHIGHEST: none\nCOMPLETION: complete"))
            _write(repo_ab / "docs" / "reviews" / "00-core" / "D00-T01-s2.md",
                   "# Findings\n\n" + _pass_block("Completion review", writer="agy", run="2026-11-20T15:00:00Z",
                                                  body="Clean.\nLENS plan-delivery: clean\nHIGHEST: none\nCOMPLETION: complete"))

            # repo_ab2: Claude + Gemini, ALSO has D00 T01 §1 (overlapping ref must NOT collide!).
            repo_ab2 = Path(td) / "repo_ab2"
            _write(repo_ab2 / "docs" / "reviews" / "00-core" / "D00-T01-s1.md",
                   "# Findings\n\n"
                   + _pass_block("Completion review", writer="claude", run="2026-11-20T10:00:00Z",
                                 body="## Gap list\n\n1. **P1.** Gap.\nLENS plan-delivery: findings\nHIGHEST: P1\nCOMPLETION: gaps")
                   + _pass_block("Reconciliation review", writer="claude", run="2026-11-20T11:00:00Z",
                                 body="Clean.\nLENS adversarial: clean\nHIGHEST: none\nRECONCILIATION: complete"))
            _write(repo_ab2 / "docs" / "reviews" / "00-core" / "D00-T01-s2.md",
                   "# Findings\n\n" + _pass_block("Completion review", writer="gemini", run="2026-11-20T16:00:00Z",
                                                  body="Clean.\nLENS plan-delivery: clean\nHIGHEST: none\nCOMPLETION: complete"))

            # repo_cc: Claude + Codex (NO Gemini) -> EXCLUDED by --matched!
            repo_cc = Path(td) / "repo_cc"
            _write(repo_cc / "docs" / "reviews" / "00-core" / "D00-T01-s1.md",
                   "# Findings\n\n" + _pass_block("Completion review", writer="claude", run="2026-11-20T10:00:00Z",
                                                  body="Clean.\nLENS plan-delivery: clean\nHIGHEST: none\nCOMPLETION: complete"))
            _write(repo_cc / "docs" / "reviews" / "00-core" / "D00-T01-s2.md",
                   "# Findings\n\n" + _pass_block("Completion review", writer="codex", run="2026-11-20T10:00:00Z",
                                                  body="Clean.\nLENS plan-delivery: clean\nHIGHEST: none\nCOMPLETION: complete"))

            # Duplicate --repo must not double-count.
            rc, out_json, err = self._run_cli(
                "--repo", str(repo_ab), "--repo", str(repo_ab), "--repo", str(repo_ab2), "--repo", str(repo_cc),
                "--matched", "--json",
            )
            self.assertEqual(rc, 0, err)
            data = json.loads(out_json)
            self.assertEqual(len(data["repos"]), 2)
            self.assertEqual(data["excluded_by_matched"], [str(repo_cc)])
            # Pooled Claude: 2 sections (D00 T01 §1 in repo_ab + D00 T01 §1 in repo_ab2), 1 recon -> 0.5 cycles, 50% P1.
            self.assertEqual(data["writers"]["claude"]["sections"], 2)
            self.assertEqual(data["writers"]["claude"]["fix_cycles_per_section"], 0.5)
            self.assertEqual(data["writers"]["claude"]["completion_p1_gap_share"], 0.5)
            self.assertEqual(data["writers"]["gemini"]["sections"], 2)

            # Table output matches JSON values by exact column index.
            rc_t, out_table, _ = self._run_cli(
                "--repo", str(repo_ab), "--repo", str(repo_ab2), "--repo", str(repo_cc), "--matched"
            )
            self.assertEqual(rc_t, 0)
            self.assertIn("excluded by --matched: 1", out_table)
            table_lines = [ln for ln in out_table.splitlines() if ln.strip()]
            header_idx = next(i for i, ln in enumerate(table_lines) if ln.startswith("Writer ") and "Sec" in ln)
            cols = table_lines[header_idx].split()
            rows = {}
            for ln in table_lines[header_idx + 2:]:
                parts = ln.split()
                if len(parts) == len(cols):
                    rows[parts[0]] = dict(zip(cols, parts))
            self.assertEqual(rows["claude"]["Sec"], "2")
            self.assertEqual(rows["claude"]["1stPlP1"], "--")
            self.assertEqual(rows["claude"]["CompP1"], "50.0%")
            self.assertEqual(rows["claude"]["1stPass"], "50.0%")
            self.assertEqual(rows["claude"]["Cycles"], "0.50")
            self.assertEqual(rows["claude"]["ModKnwn"], "0.0%")
            self.assertEqual(rows["claude"]["AudP1"], "--")
            self.assertEqual(rows["gemini"]["Sec"], "2")
            self.assertEqual(rows["gemini"]["1stPlP1"], "--")
            self.assertEqual(rows["gemini"]["CompP1"], "0.0%")
            self.assertEqual(rows["gemini"]["1stPass"], "100.0%")
            self.assertEqual(rows["gemini"]["Cycles"], "0.00")
            self.assertEqual(rows["gemini"]["ModKnwn"], "0.0%")
            self.assertEqual(rows["gemini"]["AudP1"], "--")

            # Same-day timestamp cutoff splits 09:00Z (before 12:00Z) from 15:00Z (after 12:00Z).
            rc_pre, out_pre, _ = self._run_cli("--repo", str(repo_ab), "--until", "2026-11-20T12:00:00Z", "--json")
            self.assertEqual(rc_pre, 0)
            pre_w = json.loads(out_pre)["writers"]
            self.assertIn("claude", pre_w)
            self.assertNotIn("gemini", pre_w)

            # Invalid date exits 2.
            rc_bad, _, err_bad = self._run_cli("--repo", str(repo_ab), "--since", "not-a-date")
            self.assertEqual(rc_bad, 2)
            self.assertIn("invalid date/timestamp", err_bad)

    def test_partial_errors_read_only_and_zero_writes(self):
        with tempfile.TemporaryDirectory() as td:
            good = Path(td) / "good"
            _write(good / "docs" / "reviews" / "d00-t01-s1.json", "{truncated json")
            _write(good / "docs" / "reviews" / "00-core" / "D00-T01-s1.md",
                   "# Findings\n\n" + _pass_block("Completion review", writer="claude", run="2026-11-20T10:00:00Z",
                                                  body="Clean.\nLENS plan-delivery: clean\nHIGHEST: none\nCOMPLETION: complete"))
            (good / "docs" / "reviews" / "00-core" / "D00-T01-s2.md").write_bytes(b"\xff\xfeinvalid-utf8")

            bad_layout = Path(td) / "bad_layout"
            _write(bad_layout / "todo" / "plan.json", json.dumps({"schema_version": 1, "layout": {"receipts": "../outside"}}))

            # Copy scripts into `good/scripts/` so any accidental __pycache__ creation is caught in the snapshot.
            scripts_src = SCRIPT.parent
            scripts_dst = good / "scripts"
            scripts_dst.mkdir(parents=True, exist_ok=True)
            for fname in ("writer-scorecard.py", "review-census.py", "review-dispatch.py", "review_pin.py", "review_layout.py"):
                shutil.copy2(scripts_src / fname, scripts_dst / fname)

            before_good = _tree_snapshot(good)
            before_bad = _tree_snapshot(bad_layout)

            # Run as a real subprocess with PYTHONDONTWRITEBYTECODE unset to prove script itself sets dont_write_bytecode.
            env = {k: v for k, v in os.environ.items() if k != "PYTHONDONTWRITEBYTECODE"}
            proc = subprocess.run(
                [sys.executable, str(scripts_dst / "writer-scorecard.py"), "--repo", str(good), "--repo", str(bad_layout), "--json"],
                capture_output=True, text=True, encoding="utf-8", env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.assertEqual(proc.returncode, 2)
            data = json.loads(proc.stdout)
            # Surviving readable section from `good` is still reported!
            self.assertEqual(data["writers"]["claude"]["sections"], 1)
            self.assertGreaterEqual(len(data["refused"]), 3)
            self.assertIn("d00-t01-s1.json", proc.stderr)
            self.assertIn("D00-T01-s2.md", proc.stderr)
            self.assertIn("bad_layout", proc.stderr)
            # Both scanned trees (including scripts/ where __pycache__ would land) are byte-identical after execution!
            self.assertEqual(_tree_snapshot(good), before_good)
            self.assertEqual(_tree_snapshot(bad_layout), before_bad)

            # In-process write-interception check: scorecard must never open any file for writing
            # (covering builtins.open, io.open, Path.open, and os.open write flags).
            real_open = builtins.open
            real_io_open = io.open
            real_path_open = Path.open
            real_os_open = os.open
            write_flags = (
                getattr(os, "O_WRONLY", 0)
                | getattr(os, "O_RDWR", 0)
                | getattr(os, "O_CREAT", 0)
                | getattr(os, "O_TRUNC", 0)
                | getattr(os, "O_APPEND", 0)
            )

            def _check_mode(file, mode):
                if any(ch in str(mode) for ch in ("w", "a", "x", "+")):
                    raise AssertionError(f"unexpected write open({file!r}, {mode!r})")

            def guarded_open(file, mode="r", *args, **kwargs):
                _check_mode(file, mode)
                return real_open(file, mode, *args, **kwargs)

            def guarded_io_open(file, mode="r", *args, **kwargs):
                _check_mode(file, mode)
                return real_io_open(file, mode, *args, **kwargs)

            def guarded_path_open(self_path, mode="r", *args, **kwargs):
                _check_mode(self_path, mode)
                return real_path_open(self_path, mode, *args, **kwargs)

            def guarded_os_open(path, flags, *args, **kwargs):
                if flags & write_flags:
                    raise AssertionError(f"unexpected write os.open({path!r}, {flags!r})")
                return real_os_open(path, flags, *args, **kwargs)

            with (
                mock.patch("builtins.open", side_effect=guarded_open),
                mock.patch("io.open", side_effect=guarded_io_open),
                mock.patch.object(Path, "open", guarded_path_open),
                mock.patch("os.open", side_effect=guarded_os_open),
            ):
                rc_ro, _, _ = self._run_cli("--repo", str(good), "--json")
            self.assertEqual(rc_ro, 2)

    def test_round1_regressions(self):
        with tempfile.TemporaryDirectory() as td:
            # 1. Truncated/malformed findings and audit files must record refusals and exit 2.
            mal = Path(td) / "malformed"
            _write(mal / "docs" / "reviews" / "00-core" / "D00-T01-s1.md",
                   "# Review findings\n\n## Round 1: astra\n\n- Lines: 5\n\nonly 1 line\n")
            _write(mal / "docs" / "reviews" / "00-core" / "audit-d00-t01-s1.md",
                   "# Audit\n\n## Round 1: astra\n\n- Lines: 5\n\nonly 1 line\n")
            rc_m, out_m, err_m = self._run_cli("--repo", str(mal), "--json")
            self.assertEqual(rc_m, 2)
            ref_m = json.loads(out_m)["refused"]
            self.assertEqual(len(ref_m), 2)
            self.assertIn("D00-T01-s1.md", err_m)
            self.assertIn("audit-d00-t01-s1.md", err_m)

            # 2. Linked .conclave/reviewers.toml and linked TODO file must be refused with exit 2.
            lnk = Path(td) / "linked"
            _write(lnk / ".conclave" / "reviewers.toml", "schema = 1\n")
            _write(lnk / "todo" / "00-core" / "TODO-01-core.md", "# TODO\n\n## 1. One\n\n> **Started:** 2026-11-15T08:00:00Z\n")
            pin_file = lnk / ".conclave" / "reviewers.toml"
            todo_file = lnk / "todo" / "00-core" / "TODO-01-core.md"
            with mock.patch.object(self.mod.review_layout, "is_link", side_effect=lambda p: Path(p) == pin_file):
                rc_pin, out_pin, _ = self._run_cli("--repo", str(lnk), "--json")
            self.assertEqual(rc_pin, 2)
            self.assertIn("linked reviewer pin", json.loads(out_pin)["refused"][0]["refused"])
            with mock.patch.object(self.mod.review_layout, "is_link", side_effect=lambda p: Path(p) == todo_file):
                rc_td, out_td, _ = self._run_cli("--repo", str(lnk), "--json")
            self.assertEqual(rc_td, 2)
            self.assertIn("linked TODO file", json.loads(out_td)["refused"][0]["refused"])

            # 3. Handoff + --until: matched owner is claude (not excluded gemini), and claude does NOT borrow
            # gemini's receipt writer_model. Also tests filed_findings in exact-model bucket, 3 same-class findings
            # in 1 pass NOT counting as gap_back_twice, and peer heading inside completion review.
            ho = Path(td) / "handoff"
            _write(ho / "docs" / "reviews" / "d00-t01-s1.json", json.dumps({
                "ref": "D00 T01 §1", "date": "2026-11-15", "writer": "agy", "writer_model": "gemini-4-neon-medium",
            }))
            _write(
                ho / "docs" / "reviews" / "00-core" / "D00-T01-s1.md",
                "# Review findings\n\n"
                + _pass_block(
                    "Round 1", writer="claude", run="2026-11-15T10:00:00Z",
                    body="1. **P2.** First.\nLENS adversarial: findings\nHIGHEST: P2\nOVERALL: needs-attention",
                    tail="- Filed: D00 T02 §1 (deferred item).",
                )
                + _pass_block(
                    "Completion review", writer="agy", run="2026-11-15T14:00:00Z",
                    body=(
                        "## Gap list\n\n"
                        "1. **P2.** Symptom A.\n   Class: dup-c\n"
                        "2. **P2.** Symptom B.\n   Class: dup-c\n"
                        "3. **P2.** Symptom C.\n   Class: dup-c\n"
                        "## Notes\n\n1. **P1.** Not a gap finding.\n"
                        "LENS plan-delivery: findings\nHIGHEST: P2\nCOMPLETION: gaps"
                    ),
                )
                + _pass_block(
                    "Reconciliation review", writer="agy", run="2026-11-15T15:00:00Z",
                    body="1. **closed.** All fixed.\n   Class: dup-c\nLENS adversarial: clean\nHIGHEST: none\nRECONCILIATION: complete",
                ),
            )
            # With --until before 12:00Z: only Claude's Round 1 matches -> Claude owns the section and does NOT inherit
            # gemini-4-neon-medium!
            rc_h1, out_h1, err_h1 = self._run_cli("--repo", str(ho), "--until", "2026-11-15T12:00:00Z", "--json")
            self.assertEqual(rc_h1, 0, err_h1)
            d_h1 = json.loads(out_h1)
            self.assertEqual(d_h1["writers"]["claude"]["sections"], 1)
            self.assertNotIn("gemini", d_h1["writers"])
            self.assertNotIn("claude:gemini-4-neon-medium", d_h1["writer_models"])

            # Full history: 3 findings of `dup-c` in ONE completion pass -> gap_back_twice is False (0.0), not True!
            rc_h2, out_h2, err_h2 = self._run_cli("--repo", str(ho), "--json")
            self.assertEqual(rc_h2, 0, err_h2)
            d_h2 = json.loads(out_h2)
            self.assertEqual(d_h2["writers"]["gemini"]["gap_back_twice_share"], 0.0)
            # Peer heading `## Notes` must not leak a P1 into completion_p1_gap_share!
            self.assertEqual(d_h2["writers"]["gemini"]["completion_p1_gap_share"], 0.0)

            # 4. Filed findings on a pass with resolved writer_model populate the exact-model bucket too,
            # and format_table renders the exact writer-model table when present.
            fm_repo = Path(td) / "filed_model"
            _write(fm_repo / "docs" / "reviews" / "d00-t01-s1.json", json.dumps({
                "ref": "D00 T01 §1", "date": "2026-11-15", "writer": "claude", "writer_model": "claude-opus-4-6",
            }))
            _write(
                fm_repo / "docs" / "reviews" / "00-core" / "D00-T01-s1.md",
                "# Review findings\n\n"
                + _pass_block(
                    "Completion review", writer="claude", run="2026-11-15T10:00:00Z",
                    body="## Gap list\n\n1. **P2.** Minor.\nLENS plan-delivery: findings\nHIGHEST: P2\nCOMPLETION: gaps",
                    tail="- Filed: D00 T02 §1 (minor).",
                ),
            )
            rc_fm, out_fm, err_fm = self._run_cli("--repo", str(fm_repo), "--json")
            self.assertEqual(rc_fm, 0, err_fm)
            d_fm = json.loads(out_fm)
            self.assertEqual(d_fm["writers"]["claude"]["filed_findings"], 1)
            self.assertEqual(d_fm["writer_models"]["claude:claude-opus-4-6"]["filed_findings"], 1)

            rc_fmt, out_fmt, err_fmt = self._run_cli("--repo", str(fm_repo))
            self.assertEqual(rc_fmt, 0, err_fmt)
            self.assertIn("By writer model:", out_fmt)
            m_lines = [ln for ln in out_fmt.splitlines() if ln.strip()]
            m_idx = next(i for i, ln in enumerate(m_lines) if ln.startswith("Model ") and "1stPlP1" in ln)
            m_cols = m_lines[m_idx].split()
            m_rows = {}
            for ln in m_lines[m_idx + 2:]:
                parts = ln.split()
                if len(parts) == len(m_cols):
                    m_rows[parts[0]] = dict(zip(m_cols, parts))
            m_row = m_rows["claude:claude-opus-4-6"]
            self.assertEqual(m_row["Sec"], "1")
            self.assertEqual(m_row["1stPlP1"], "--")
            self.assertEqual(m_row["ModKnwn"], "100.0%")
            self.assertEqual(m_row["AudP1"], "--")
            self.assertEqual(m_row["Filed"], "100.0%")

            # --matched includes a handoff repo where both claude and gemini have qualifying passes
            # even when only gemini owns the single section.
            rc_hm, out_hm, err_hm = self._run_cli("--repo", str(ho), "--matched", "--json")
            self.assertEqual(rc_hm, 0, err_hm)
            d_hm = json.loads(out_hm)
            self.assertEqual(len(d_hm["repos"]), 1)
            self.assertEqual(d_hm["excluded_by_matched"], [])

            # 5. Default --repo uses Path.cwd(), not SCRIPT's parent repo.
            with mock.patch.object(Path, "cwd", return_value=fm_repo):
                rc_cwd, out_cwd, err_cwd = self._run_cli("--json")
            self.assertEqual(rc_cwd, 0, err_cwd)
            d_cwd = json.loads(out_cwd)
            self.assertEqual(len(d_cwd["repos"]), 1)
            self.assertEqual(d_cwd["repos"][0]["repo"], str(fm_repo))

            # 6. Archived kept-chain passes without Writer model must NOT inherit live receipt writer_model.
            kc = Path(td) / "kept_chain"
            _write(kc / "docs" / "reviews" / "d00-t01-s1.json", json.dumps({
                "ref": "D00 T01 §1", "date": "2026-11-15", "writer": "claude", "writer_model": "claude-opus-4-6",
            }))
            _write(
                kc / "docs" / "reviews" / "00-core" / "D00-T01-s1-chain1.md",
                "# Review findings\n\n"
                + _pass_block(
                    "Plan review", writer="claude", run="2026-11-15T09:00:00Z",
                    body="No issues.\nLENS plan: clean\nHIGHEST: none\nPLAN: complete\nOVERALL: approve",
                ),
            )
            _write(
                kc / "docs" / "reviews" / "00-core" / "D00-T01-s1.md",
                "# Review findings\n\n"
                + _pass_block(
                    "Completion review", writer="claude", writer_model="claude-opus-4-6", run="2026-11-15T10:00:00Z",
                    body="Clean.\nLENS plan-delivery: clean\nHIGHEST: none\nCOMPLETION: complete",
                ),
            )
            rc_kc, out_kc, err_kc = self._run_cli("--repo", str(kc), "--json")
            self.assertEqual(rc_kc, 0, err_kc)
            d_kc = json.loads(out_kc)
            self.assertEqual(d_kc["writers"]["claude"]["passes"], 2)
            self.assertEqual(d_kc["writers"]["claude"]["writer_model_known_share"], 0.5)
            self.assertEqual(d_kc["writer_models"]["claude:claude-opus-4-6"]["passes"], 1)

    def test_plan_classes_ranking_precedence_tie_break_filters_partial_errors_and_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            repo.mkdir()
            # 1. Empty repository with no findings files -> exit 0, empty list (never padded).
            rc_e, out_e, err_e = self._run_cli("--repo", str(repo), "--plan-classes", "--json")
            self.assertEqual(rc_e, 0, err_e)
            de = json.loads(out_e)
            self.assertEqual(de["plan_classes"], [])
            self.assertEqual(de["total_plan_p1"], 0)
            self.assertEqual(de["refused"], [])

            # 2. Mixed fixture: explicit Class: beats keyword match, ordered fallback, unmatched -> other-plan-p1,
            # non-P1 and non-plan passes ignored, stable tie-break (-count, slug), exact example refs.
            _write(
                repo / "docs" / "reviews" / "00-core" / "D00-T01-s1.md",
                "# Review findings\n\n"
                + _pass_block(
                    "Plan review", writer="claude", model="gpt-6.2-astra", run="2026-11-15T09:00:00Z",
                    body=(
                        "1. **P1.** Checkpoint passes without testing.\n"
                        "   Class: explicit-alpha\n"
                        "2. **P1.** Checkpoint is unfalsifiable on broken input.\n"
                        "3. **P1.** Missing refusal and rollback on full disk.\n"
                        "4. **P1.** Subtle semantic flaw with no taxonomy words.\n"
                        "5. **P2.** Non-P1 finding must be ignored.\n"
                        "LENS plan: findings\nHIGHEST: P1\nPLAN: gaps\nOVERALL: needs-attention"
                    ),
                )
                + _pass_block(
                    "Round 1", writer="claude", model="gpt-6.2-astra", run="2026-11-15T10:00:00Z",
                    body="1. **P1.** Round finding must be ignored.\nLENS adversarial: findings\nHIGHEST: P1\nOVERALL: needs-attention",
                ),
            )
            _write(
                repo / "docs" / "reviews" / "00-core" / "D00-T01-s2.md",
                "# Review findings\n\n"
                + _pass_block(
                    "Plan review", writer="agy", model="other-model", run="2026-11-20T09:00:00Z",
                    body=(
                        "1. **P1.** Checkpoint is hollow.\n"
                        "LENS plan: findings\nHIGHEST: P1\nPLAN: gaps\nOVERALL: needs-attention"
                    ),
                ),
            )
            rc_j, out_j, err_j = self._run_cli("--repo", str(repo), "--plan-classes", "--json")
            self.assertEqual(rc_j, 0, err_j)
            dj = json.loads(out_j)
            self.assertEqual(dj["plan_passes"], 2)
            self.assertEqual(dj["total_plan_p1"], 5)
            # 4 classes (< 10, never padded): unfalsifiable-or-weak-checkpoint (2), then 3 tied at 1 sorted alphabetically.
            self.assertEqual([(r["class"], r["count"]) for r in dj["plan_classes"]], [
                ("unfalsifiable-or-weak-checkpoint", 2),
                ("explicit-alpha", 1),
                ("missing-refusal-or-error-recovery", 1),
                ("other-plan-p1", 1),
            ])
            by_cls = {r["class"]: r for r in dj["plan_classes"]}
            self.assertEqual(by_cls["explicit-alpha"]["examples"], ["D00 T01 §1 (00-core/D00-T01-s1.md)"])
            self.assertEqual(by_cls["unfalsifiable-or-weak-checkpoint"]["examples"], [
                "D00 T01 §1 (00-core/D00-T01-s1.md)",
                "D00 T01 §2 (00-core/D00-T01-s2.md)",
            ])

            # Text output parity + model/date filter.
            rc_t, out_t, err_t = self._run_cli(
                "--repo", str(repo), "--plan-classes", "--reviewer-model", "gpt-6.2-astra",
                "--since", "2026-11-15", "--until", "2026-11-16",
            )
            self.assertEqual(rc_t, 0, err_t)
            self.assertIn("passes=1, total_plan_p1=4", out_t)
            self.assertIn("explicit-alpha", out_t)

            # 3. Stem matching (Migration, Validation) and leading-digit explicit slug (3way-locking).
            ws = _load_scorecard()
            self.assertEqual(ws.classify_plan_p1("Migration drops user settings."), "missing-backward-compat-or-migration")
            self.assertEqual(ws.classify_plan_p1("Validation accepts bad input."), "missing-validation-or-edge-case")
            self.assertEqual(ws.classify_plan_p1("1. **P1.** Lock bug.\n   Class: 3way-locking"), "3way-locking")

            # 4. Read-only subprocess check for --plan-classes (zero writes or bytecode in scanned repo).
            before_snap = _tree_snapshot(repo)
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), "--repo", str(repo), "--plan-classes", "--json"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(_tree_snapshot(repo), before_snap)

            # 5. Partial error recovery: one corrupt file alongside good files -> keeps good counts, exits 2.
            _write(repo / "docs" / "reviews" / "00-core" / "D00-T01-s3.md", "## Plan review: astra\n\nbroken\n")
            rc_p, out_p, err_p = self._run_cli("--repo", str(repo), "--plan-classes", "--json")
            self.assertEqual(rc_p, 2)
            dp = json.loads(out_p)
            self.assertEqual(dp["total_plan_p1"], 5)
            self.assertEqual(len(dp["refused"]), 1)
            self.assertIn("D00-T01-s3.md", err_p)

    def test_audit_count_and_p1_rate_per_writer_counts_distinct_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "repo"
            # Claude has 1 audited section with 2 audit passes (Round 1 P1, Round 2 clean) -> Aud=1, AudP1=100.0%
            _write(repo / "docs" / "reviews" / "d00-t01-s1.json", json.dumps({
                "ref": "D00 T01 §1", "date": "2026-12-01", "writer": "claude", "writer_model": "claude-opus-4-6",
            }))
            _write(
                repo / "docs" / "reviews" / "audit-d00-t01-s1.md",
                "# Audit\n\n"
                + _pass_block(
                    "Round 1", writer="claude", writer_model="claude-opus-4-6", run="2026-12-01T10:00:00Z",
                    body="1. **P1.** Missed regression.\nLENS adversarial: findings\nHIGHEST: P1\nOVERALL: needs-attention",
                )
                + _pass_block(
                    "Round 2", writer="claude", writer_model="claude-opus-4-6", run="2026-12-01T11:00:00Z",
                    body="Clean.\nLENS adversarial: clean\nHIGHEST: none\nOVERALL: approve",
                ),
            )
            # Gemini has 1 stamped section with 0 audits -> Aud=0, AudP1=--
            _write(repo / "docs" / "reviews" / "d00-t01-s2.json", json.dumps({
                "ref": "D00 T01 §2", "date": "2026-12-01", "writer": "agy", "writer_model": "gemini-4-neon-medium",
            }))
            _write(
                repo / "docs" / "reviews" / "00-core" / "D00-T01-s2.md",
                "# Review findings\n\n"
                + _pass_block(
                    "Completion review", writer="agy", writer_model="gemini-4-neon-medium", run="2026-12-01T12:00:00Z",
                    body="Clean.\nLENS plan-delivery: clean\nHIGHEST: none\nCOMPLETION: complete",
                ),
            )
            rc_j, out_j, err_j = self._run_cli("--repo", str(repo), "--json")
            self.assertEqual(rc_j, 0, err_j)
            dj = json.loads(out_j)
            self.assertEqual(dj["writers"]["claude"]["audit_passes"], 2)
            self.assertEqual(dj["writers"]["claude"]["audit_sections"], 1)
            self.assertEqual(dj["writers"]["claude"]["audit_p1_sections"], 1)
            self.assertEqual(dj["writers"]["claude"]["audit_p1_section_share"], 1.0)
            self.assertEqual(dj["writers"]["gemini"]["audit_sections"], 0)
            self.assertIsNone(dj["writers"]["gemini"]["audit_p1_section_share"])

            rc_t, out_t, err_t = self._run_cli("--repo", str(repo))
            self.assertEqual(rc_t, 0, err_t)
            lines = [ln for ln in out_t.splitlines() if ln.strip()]
            w_idx = next(i for i, ln in enumerate(lines) if ln.startswith("Writer ") and "Aud " in ln and "AudP1" in ln)
            cols = lines[w_idx].split()
            rows = {}
            for ln in lines[w_idx + 2:]:
                parts = ln.split()
                if len(parts) == len(cols):
                    rows[parts[0]] = dict(zip(cols, parts))
            self.assertEqual(rows["claude"]["Aud"], "1")
            self.assertEqual(rows["claude"]["AudP1"], "100.0%")
            self.assertEqual(rows["gemini"]["Aud"], "0")
            self.assertEqual(rows["gemini"]["AudP1"], "--")

            # Completion audit with a numbered P1 OUTSIDE `## Gap list` must not inflate AudP1.
            comp_repo = Path(tmp) / "comp_audit"
            _write(comp_repo / "docs" / "reviews" / "d00-t01-s1.json", json.dumps({
                "ref": "D00 T01 §1", "date": "2026-12-01", "writer": "claude", "writer_model": "claude-opus-4-6",
            }))
            _write(
                comp_repo / "docs" / "reviews" / "audit-d00-t01-s1.md",
                "# Audit\n\n"
                + _pass_block(
                    "Completion review", writer="claude", writer_model="claude-opus-4-6", run="2026-12-01T10:00:00Z",
                    body=(
                        "## Gap list\n\nNo gaps.\n\n"
                        "## Notes\n\n1. **P1.** Hypothetical discussion outside gap list.\n"
                        "LENS plan-delivery: clean\nHIGHEST: none\nCOMPLETION: complete"
                    ),
                ),
            )
            rc_c, out_c, err_c = self._run_cli("--repo", str(comp_repo), "--json")
            self.assertEqual(rc_c, 0, err_c)
            dc = json.loads(out_c)
            self.assertEqual(dc["writers"]["claude"]["audit_sections"], 1)
            self.assertEqual(dc["writers"]["claude"]["audit_p1_sections"], 0)
            self.assertEqual(dc["writers"]["claude"]["audit_p1_section_share"], 0.0)


if __name__ == "__main__":
    unittest.main()
