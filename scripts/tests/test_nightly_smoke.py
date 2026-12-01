"""Nightly smoke verdict parsing and reporting tests for tools/nightly.ps1."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NIGHTLY = ROOT / "tools" / "nightly.ps1"


class NightlySmokeReportingTests(unittest.TestCase):
    def test_nightly_parses_verdicts_and_names_report_path(self) -> None:
        nightly_text = NIGHTLY.read_text(encoding="utf-8", errors="replace")
        self.assertIn(r"[\w-]+", nightly_text)
        self.assertGreaterEqual(nightly_text.count("$smokeReportPath"), 4)
        self.assertIn(r"sdk\scripts\smoke-run.py", nightly_text)

    def test_nightly_production_verdict_line_parses_every_verdict(self) -> None:
        nightly_src = NIGHTLY.read_text(encoding="utf-8", errors="replace")
        ps_line = next(
            (ln.strip() for ln in nightly_src.splitlines() if "Select-String -Path $smokeReportPath" in ln),
            "",
        )
        self.assertTrue(ps_line, "missing Select-String verdict line in tools/nightly.ps1")
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        for verdict in ("pass", "fail", "blocked", "refused", "stood-down"):
            with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as fh:
                fh.write(f"Suite verdict: **{verdict}**\n")
                report_file = fh.name
            try:
                snippet = (
                    f"$smokeReportPath = '{report_file}'; "
                    + ps_line
                    + "; if ($m) { $m.Matches[0].Groups[1].Value }"
                )
                ps = subprocess.run(
                    ["pwsh", "-NoProfile", "-Command", snippet],
                    capture_output=True,
                    text=True,
                    timeout=60,
                    creationflags=creationflags,
                )
                self.assertEqual(ps.returncode, 0, ps.stderr)
                self.assertEqual(ps.stdout.strip(), verdict)
            finally:
                Path(report_file).unlink(missing_ok=True)

    def test_nightly_reporting_block_names_verdict_path_and_failures(self) -> None:
        nightly_src = NIGHTLY.read_text(encoding="utf-8", errors="replace")
        block_lines = []
        in_block = False
        for line in nightly_src.splitlines():
            if "$smokeReportPath = " in line:
                in_block = True
            if in_block:
                block_lines.append(line)
            if in_block and "smoke run failed at $head" in line:
                break
        self.assertTrue(block_lines, "missing smoke reporting block in tools/nightly.ps1")
        block = "\n".join(block_lines)
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        for exit_code, verdict in (
            (0, "pass"),
            (2, "blocked"),
            (2, "refused"),
            (2, "stood-down"),
            (1, "fail"),
            (-1, "fail"),
        ):
            with tempfile.TemporaryDirectory() as td:
                wt = Path(td) / "wt"
                (wt / "build" / "smoke").mkdir(parents=True)
                (wt / "build" / "smoke" / "smoke-report.md").write_text(
                    f"Suite verdict: **{verdict}**\n", encoding="utf-8"
                )
                snippet = (
                    "function Note([string]$l) { $script:notes += $l }; $script:notes = @(); "
                    "$failures = [System.Collections.Generic.List[string]]::new(); "
                    f"$wt = '{wt}'; $smokeExit = {exit_code}; $head = 'abc123'; "
                    + block
                    + "; $script:notes -join '|'; 'FAILURES=' + $failures.Count"
                )
                ps = subprocess.run(
                    ["pwsh", "-NoProfile", "-Command", snippet],
                    capture_output=True,
                    text=True,
                    timeout=60,
                    creationflags=creationflags,
                )
                self.assertEqual(ps.returncode, 0, ps.stderr)
                want_fail = "FAILURES=1" if exit_code in (1, -1) else "FAILURES=0"
                self.assertIn(verdict, ps.stdout)
                self.assertIn(want_fail, ps.stdout)
                self.assertIn(str(wt), ps.stdout.replace("/", "\\"))


if __name__ == "__main__":
    unittest.main()
