"""Exercise the installed runner against disposable test modules."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest


class RunnerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tests = self.root / "tests"
        self.tests.mkdir()
        self.script = self.root / "run-kit-tests.py"
        shutil.copyfile(Path(__file__).resolve().parents[1] / self.script.name, self.script)

    def module(self, body, name="test_sample.py"):
        (self.tests / name).write_text("import unittest, os, time, subprocess, sys\n" + textwrap.dedent(body),
                                      encoding="utf-8")

    def check(self, code, *args):
        result = subprocess.run([sys.executable, self.script, *args], cwd=self.root,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.assertEqual(result.returncode, code, result.stdout)
        return result.stdout

    def test_totals(self):
        self.module("""
            class Cases(unittest.TestCase):
                def test_pass(self): pass
                def test_fail(self): self.fail('assertion details')
                def test_error(self): raise ValueError('error details')
                def test_skip(self): self.skipTest('skip')
        """)
        self.module("raise ImportError('import details')", "test_bad.py")
        output = self.check(1, "--jobs", "2")
        for detail in ("assertion details", "error details", "import details",
                       "5 tests run, 1 failures, 2 errors, 1 skipped"):
            self.assertIn(detail, output)

    def test_a_project_test_imports_its_own_scripts(self):
        # FindCasino, 2026-12-24: "from scripts import x" worked with unittest at the root, and not here.
        home = self.root / "project" / "scripts"
        (home / "tests").mkdir(parents=True)
        shutil.copyfile(self.script, home / self.script.name)
        (home / "tool_of_mine.py").write_text("ANSWER = 42", encoding="utf-8")
        (home / "tests" / "test_mine.py").write_text(textwrap.dedent("""
            import unittest
            from scripts.tool_of_mine import ANSWER
            class Cases(unittest.TestCase):
                def test_it(self): self.assertEqual(ANSWER, 42)
        """), encoding="utf-8")
        self.script = home / self.script.name
        self.assertIn("1 tests run, 0 failures, 0 errors", self.check(0))

    def test_empty_and_crash(self):
        self.check(1)
        self.module("os._exit(0)")
        self.assertIn("crash", self.check(1))

    def test_what_a_test_leaves_in_its_temporary_folder_goes_with_the_run(self):
        # 2026-12-24: folders that tests left in /tmp had filled a disk with 122 GB.
        self.module("""
            import pathlib, tempfile
            class Cases(unittest.TestCase):
                def test_leaves(self):
                    made = tempfile.mkdtemp()
                    child = subprocess.run([sys.executable, "-c", "import tempfile; print(tempfile.mkdtemp())"],
                                           capture_output=True, text=True, check=True).stdout.strip()
                    pathlib.Path("made.txt").write_text(made + chr(10) + child)
        """)
        self.check(0)
        made = (self.root / "made.txt").read_text().splitlines()
        self.assertEqual(len(made), 2)
        self.assertEqual([path for path in made if os.path.exists(path)], [])

    def test_mismatch(self):
        self.module("""
            class Cases(unittest.TestCase):
                def test_missing(self): pass
                def run(self, result): return result
        """)
        self.assertIn("count mismatch", self.check(1))

    def test_split(self):
        self.module("""
            class Cases(unittest.TestCase):
                def check(self):
                    with open("seen", "a") as log:
                        print(self.id(), os.getpid(), file=log)
                for i in range(25):
                    locals()[f'test_{i}'] = check
        """, "test_run.py")
        self.module("raise ImportError")
        self.assertIn("25 tests run", self.check(0, "tests/test_run.py"))
        lines = (self.root / "seen").read_text().splitlines()
        self.assertEqual(len({line.split()[0] for line in lines}), 25)
        self.assertGreater(len({line.split()[1] for line in lines}), 1)

    @unittest.skipUnless(os.name == "posix", "send SIGINT to the runner by PID")
    def test_interrupt(self):
        self.module("""
            class Cases(unittest.TestCase):
                def test_interrupt(self):
                    import signal
                    subprocess.Popen([sys.executable, '-c',
                        "import time; time.sleep(0.5); open('escaped', 'w').close()"])
                    os.kill(os.getppid(), signal.SIGINT)
                    time.sleep(5)
        """)
        self.assertIn("Interrupted", self.check(1, "tests/test_sample.py"))
        time.sleep(0.7)
        self.assertFalse((self.root / "escaped").exists())

    def test_timeout_and_child_cleanup(self):
        for hang in (False, True):
            self.module(f"""
                class Cases(unittest.TestCase):
                    def test_child(self):
                        child = subprocess.Popen([sys.executable, '-c',
                            "import time; time.sleep(0.9); open('escaped', 'w').close()"])
                        if {hang}: time.sleep(5)
            """)
            output = self.check(int(hang), "tests/test_sample.py", "--timeout", "0.6" if hang else "10")
            if hang:
                self.assertIn("timeout", output)
            time.sleep(1)
            self.assertFalse((self.root / "escaped").exists())


if __name__ == "__main__":
    unittest.main()
