"""scripts/review-dispatch.py: the one route, read-only invocation, refusals and records, with fake reviewer CLIs."""
import contextlib
import importlib.util
import io
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import tomllib
import unittest
import unittest.mock
import uuid

SCRIPTS = Path(__file__).resolve().parents[1]
REPO_PIN = SCRIPTS.parent / ".conclave" / "reviewers.toml"
DISPATCH_TOKEN_ENV = "CONCLAVE_TEST_DISPATCH_TOKEN"
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_CREATE_SUSPENDED = 0x00000004


def _load_dispatch_helpers():
    spec = importlib.util.spec_from_file_location("review_dispatch_helpers", SCRIPTS / "review-dispatch.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_DISPATCH_HELPERS = _load_dispatch_helpers()

# One writer, one Codex reviewer, one route, no fallback. Most of the suite exercises the dispatcher against this
# fixture, never against the repository's own pin, which a project may change; MultiCli adds the other CLIs.
FIXTURE_PIN = textwrap.dedent('''    schema_version = 1

    [reviewers.sol]
    cli = "codex"
    model = "gpt-6.1-sol"
    effort = "xhigh"

    [routes]
    claude = ["sol"]
''')

# One fake reviewer for every CLI; a per-CLI launcher passes its name first. Launchers are a shell script on Linux and
# a .cmd file on Windows, so the suite runs natively on both.
FAKE_CLI = textwrap.dedent('''\
    import json, os, subprocess, sys, time
    name, args = sys.argv[1], sys.argv[2:]
    FLOOD_BOUND = 4 * 1024 * 1024
    if os.environ.get("FAKE_REVIEWER_PID"):
        pgid = os.getpgrp() if hasattr(os, "getpgrp") else None
        with open(os.environ["FAKE_REVIEWER_PID"], "a", encoding="utf-8") as rec:
            rec.write(json.dumps({"pid": os.getpid(), "pgid": pgid,
                                  "token": os.environ.get("CONCLAVE_TEST_DISPATCH_TOKEN", "")}) + "\\n")
    mode = os.environ.get("FAKE_" + name.upper(), "ok")
    if mode == "noread":
        time.sleep(30)
    stdin = "" if sys.stdin is None or sys.stdin.isatty() else sys.stdin.read()
    pointer = "-p=Follow the review instructions in the file "
    from_file = None
    if args and args[-1].startswith(pointer):
        path = args[-1][len(pointer):].split(" exactly.")[0]
        from_file = open(path).read() if os.path.isfile(path) else None
    with open(os.environ["FAKE_LOG"], "a") as log:
        settings = open(args[args.index("--settings") + 1]).read() if "--settings" in args else None
        log.write(json.dumps({"cli": name, "argv": args, "stdin": stdin, "cwd": os.getcwd(), "from_file": from_file,
                              "settings": settings}) + "\\n")
    if mode in ("sleepchild", "floodchild"):
        # The reviewer starts a child that sleeps 60 s, then hangs (sleepchild) or floods stdout (floodchild).
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        open(os.environ["FAKE_CHILD_PID"], "w").write(str(child.pid))
        written, deadline = 0, time.time() + 120  # a finite life: an orphaned fake ends on its own
        while time.time() < deadline:
            # Bounded: twice the dispatcher's 2 MB cap proves the cap, and an orphaned fake can never fill a disk.
            if mode == "floodchild" and written < FLOOD_BOUND:
                sys.stdout.write("x" * 65536)
                sys.stdout.flush()
                written += 65536
            time.sleep(0.01)
    if mode == "fail":
        sys.exit(3)
    if mode == "sleep":
        time.sleep(30)
    if mode == "flood":
        for _ in range(FLOOD_BOUND // 65536):
            sys.stdout.write("x" * 65536)
            sys.stdout.flush()
            time.sleep(0.01)
        time.sleep(60)
    if mode == "floodfile":
        with open(args[args.index("-o") + 1], "w") as out:
            for _ in range(FLOOD_BOUND // 65536):
                out.write("x" * 65536)
                out.flush()
                time.sleep(0.01)
            time.sleep(60)
    if mode == "orphan":
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        open(os.environ["FAKE_CHILD_PID"], "w").write(str(child.pid))
    text = "" if mode == "empty" else "VERDICT: needs-attention, calc.py:2 subtracts. (" + name + ")"
    if mode == "headings":
        text = "## Round trip serialization\\n\\nFine.\\n\\n```\\n## Round 9: none\\n\\n- Writer: claude\\n- Run: 2026-01-01T00:00:00Z\\n```\\n\\nOVERALL: approve"
    if mode == "blocked":
        text = "## record: needs-attention\\n\\nI could not read the repository: setup refresh had errors.\\n\\nOVERALL: blocked"
    if mode == "completion":
        text = "## Completeness\\n\\n1. Ctrl+O: missing-in-scope.\\n2. Recent files: missing-out-of-scope.\\n\\n## Round 7: none\\n\\nCOMPLETION: gaps"
    if mode == "say":
        text = os.environ["FAKE_SAY"]
    if mode == "regrade":
        import re as _re
        m = _re.search(r"Findings file[^\\n]*:\\s*`([^`]+)`", stdin)
        if not m or "## Severity rubric" not in stdin or "contests on its grade" not in stdin:
            text = "OVERALL: blocked"
        else:
            rec_text = open(m.group(1), encoding="utf-8").read()
            if "## Writer note:" in rec_text and "Path: real" in rec_text:
                grade = "P2"
            elif "## Writer note:" in rec_text and "no real Path:" in rec_text:
                grade = "P3"
            else:
                grade = None
            if grade is None:
                text = "OVERALL: blocked"
            else:
                text = (
                    f"1. open ({grade} from {m.group(1)})\\n"
                    "LENS plan-delivery: findings\\n"
                    "LENS record: clean\\n"
                    f"HIGHEST: {grade}\\n"
                    "RECONCILIATION: gaps"
                )
    if mode == "completionblocked":
        text = "I could not read the candidate commit.\\n\\nCOMPLETION: blocked"
    if name == "codex":
        open(args[args.index("-o") + 1], "w").write(text)
    else:
        print(text)
    if mode == "linger":
        # A process the reviewer started outlives it and holds the message file open for a moment, as a CLI's helper
        # process can; the reviewer exits first, so no tree kill reaches the helper.
        ready = os.environ["FAKE_CHILD_PID"] + f".{os.getpid()}.ready"
        try:
            os.remove(ready)
        except OSError:
            pass
        holder = os.environ.get(
            "FAKE_LINGER_HOLD",
            "import sys, time; f = open(sys.argv[1], 'a'); open(sys.argv[2], 'w').close(); time.sleep(3)",
        )
        ready_timeout = float(os.environ.get("FAKE_LINGER_READY_TIMEOUT", "10"))
        kw = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
        if os.name != "nt" and os.environ.get("FAKE_LINGER_DETACH") == "1":
            kw["start_new_session"] = True
        proc = subprocess.Popen(
            [sys.executable, "-c", holder, args[args.index("-o") + 1], ready],
            cwd=os.path.dirname(sys.executable),
            **kw,
        )
        open(os.environ["FAKE_CHILD_PID"], "w").write(str(proc.pid))
        deadline = time.monotonic() + ready_timeout
        while not os.path.exists(ready):
            rc = proc.poll()
            if rc is not None:
                sys.stderr.write(f"linger helper exited early with status {rc} before ready signal\\n")
                sys.exit(1)
            if time.monotonic() >= deadline:
                try:
                    proc.kill()
                    proc.wait(timeout=5)
                except OSError:
                    pass
                sys.stderr.write(f"linger helper ready signal timed out after {ready_timeout:g}s\\n")
                sys.exit(1)
            time.sleep(0.05)
''')


def write_launcher(directory, name, fake):
    if os.name == "nt":
        path = directory / f"{name}.cmd"
        path.write_text(f'@"{sys.executable}" "{fake}" {name} %*\r\n', encoding="utf-8")
    else:
        path = directory / name
        path.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{fake}" {name} "$@"\n', encoding="utf-8")
        path.chmod(0o755)
    return path


def pid_alive(pid):
    """True while process `pid` is running, without touching it. Never os.kill(pid, 0) on Windows: there it
    terminates the process."""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True
    import ctypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
    kernel32.GetExitCodeProcess.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ctypes.get_last_error() == 5  # access denied: it exists; invalid parameter: it is gone
    try:
        code = ctypes.c_uint32()
        return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


def _proc_has_token(pid, token):
    """POSIX ownership check: True when `/proc/<pid>/environ` carries `CONCLAVE_TEST_DISPATCH_TOKEN=<token>`."""
    if os.name == "nt" or not token:
        return False
    needle = f"{DISPATCH_TOKEN_ENV}={token}".encode("utf-8")
    try:
        return needle in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    except OSError:
        return False


def _posix_pids_with_token(token):
    """All live POSIX PIDs carrying `CONCLAVE_TEST_DISPATCH_TOKEN=<token>`."""
    if os.name == "nt" or not token:
        return []
    found = []
    try:
        entries = os.listdir("/proc")
    except OSError:
        return found
    for entry in entries:
        if entry.isdigit() and int(entry) != os.getpid() and _proc_has_token(int(entry), token):
            found.append(int(entry))
    return found


def _kill_verified_posix_tree(records, token):
    """Kill only POSIX process groups/PIDs positively tied to `token`, never signaling reused/unrelated PIDs."""
    if os.name == "nt" or not token:
        return
    my_pgid = os.getpgid(0)
    killed_pgids = set()
    # 1. Kill any process group recorded for this token if any live member still carries the token.
    live_tagged = _posix_pids_with_token(token)
    live_pgids = set()
    for pid in live_tagged:
        try:
            pgid = os.getpgid(pid)
            if pgid != my_pgid:
                live_pgids.add(pgid)
        except OSError:
            pass
    for rec in records:
        if rec.get("token") != token:
            continue
        pgid = rec.get("pgid")
        if isinstance(pgid, int) and pgid != my_pgid and pgid in live_pgids and pgid not in killed_pgids:
            try:
                os.killpg(pgid, signal.SIGKILL)
                killed_pgids.add(pgid)
            except ProcessLookupError:
                pass
    # 2. Kill any remaining tagged process group or individual process (covers spawn-before-PID-write races).
    for pid in _posix_pids_with_token(token):
        try:
            pgid = os.getpgid(pid)
            if pgid != my_pgid and pgid not in killed_pgids:
                os.killpg(pgid, signal.SIGKILL)
                killed_pgids.add(pgid)
                continue
        except OSError:
            pass
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def kill_pid(pid):
    """End a process a test started, if it is still running, so a failed test leaves no sleeper behind."""
    if not pid_alive(pid):
        return
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True,
                       creationflags=_CREATE_NO_WINDOW)
    else:
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass


class Harness(unittest.TestCase):
    """A scratch repository with the dispatcher, a pin and a fake CLI on PATH; holds no tests itself."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self._tmp.name) / "repo"
        (self.repo / "scripts").mkdir(parents=True)
        (self.repo / ".conclave").mkdir()
        for name in ("review-dispatch.py", "review_pin.py", "review_layout.py"):
            shutil.copy(SCRIPTS / name, self.repo / "scripts" / name)
        (self.repo / ".conclave/reviewers.toml").write_text(FIXTURE_PIN, encoding="utf-8")
        self.bin = Path(self._tmp.name) / "bin"
        self.bin.mkdir()
        fake = Path(self._tmp.name) / "fake_cli.py"
        fake.write_text(FAKE_CLI, encoding="utf-8")
        self.codex = write_launcher(self.bin, "codex", fake)
        self.agy = write_launcher(self.bin, "agy", fake)
        self.claude = write_launcher(self.bin, "claude", fake)
        self.log = Path(self._tmp.name) / "calls.jsonl"
        self.scratch = Path(self._tmp.name) / "scratch"
        self.scratch.mkdir()
        self.prompt = self.repo / "prompt.md"
        self.prompt.write_text("Review calc.py. Do not modify any file.\n", encoding="utf-8")
        self._active_dispatches = []

    def _cleanup_active_dispatch(self, entry):
        """Tear down one active dispatch (Windows job object or POSIX session + token-verified trees) and retire it."""
        proc = entry.get("proc")
        job = entry.get("job")
        entry["job"] = None  # close each job at most once
        token = entry.get("token")
        rev_pid_file = entry.get("reviewer_pid_file")
        if os.name == "nt":
            if proc is not None or job is not None:
                _DISPATCH_HELPERS.kill_tree(proc, job)
        else:
            # Never signal an already-reaped POSIX PID via killpg (its PID may already be reused).
            if proc is not None and proc.poll() is None:
                _DISPATCH_HELPERS.kill_tree(proc, None)
            if token:
                records = []
                if rev_pid_file and rev_pid_file.exists():
                    for line in rev_pid_file.read_text(encoding="utf-8").splitlines():
                        try:
                            records.append(json.loads(line))
                        except ValueError:
                            pass
                _kill_verified_posix_tree(records, token)
        if proc is not None:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass
            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass
        entry["proc"] = None

    def _cleanup_all_active_dispatches(self):
        while self._active_dispatches:
            entry = self._active_dispatches.pop()
            self._cleanup_active_dispatch(entry)

    def tearDown(self):
        self._cleanup_all_active_dispatches()
        # On Windows a killed process releases its files a moment after it is reaped, so removal is retried briefly.
        for attempt in range(50):
            try:
                self._tmp.cleanup()
                return
            except PermissionError:
                if attempt == 49:
                    raise
                time.sleep(0.1)

    def python_dir(self):
        """A folder that holds this Python and nothing else, for PATH: on Linux and WSL the interpreter's own folder is
        /usr/bin, which also holds git and every other tool, so a test of a missing tool would find it there."""
        if os.name == "nt":
            return Path(sys.executable).parent
        folder = Path(self._tmp.name) / "python-only"
        if not folder.is_dir():
            folder.mkdir()
            for name in ("python3", "python"):
                (folder / name).symlink_to(sys.executable)
        return folder

    def _run_contained(self, cmd, *, env, cwd=None, input_text=None, timeout=60):
        """Run `cmd` with full process-tree containment (Windows suspended Job Object; POSIX session + dispatch token),
        tearing down the entire tree on normal exit, timeout, or exception."""
        token = env.get(DISPATCH_TOKEN_ENV) or uuid.uuid4().hex
        rev_pid_file = Path(env["FAKE_REVIEWER_PID"]) if env.get("FAKE_REVIEWER_PID") else None
        run_env = {**env, DISPATCH_TOKEN_ENV: token}
        entry = {"proc": None, "job": None, "token": token, "reviewer_pid_file": rev_pid_file}
        self._active_dispatches.append(entry)
        try:
            if os.name == "nt":
                job = _DISPATCH_HELPERS.create_windows_job()
                entry["job"] = job
                _DISPATCH_HELPERS.configure_windows_job(job)
                proc = subprocess.Popen(cmd, stdin=subprocess.PIPE if input_text is not None else None,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                        env=run_env, cwd=cwd, creationflags=_CREATE_NO_WINDOW | _CREATE_SUSPENDED)
                entry["proc"] = proc
                _DISPATCH_HELPERS.assign_windows_job(job, proc)
                _DISPATCH_HELPERS.resume_windows_process(proc)
            else:
                proc = subprocess.Popen(cmd, stdin=subprocess.PIPE if input_text is not None else None,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                        env=run_env, cwd=cwd, start_new_session=True)
                entry["proc"] = proc
            stdout, stderr = proc.communicate(input=input_text, timeout=timeout)
            result = subprocess.CompletedProcess(cmd, proc.returncode, stdout=stdout, stderr=stderr)
            self._cleanup_active_dispatch(entry)
            if entry in self._active_dispatches:
                self._active_dispatches.remove(entry)
            return result
        except BaseException:
            self._cleanup_active_dispatch(entry)
            if entry in self._active_dispatches:
                self._active_dispatches.remove(entry)
            raise

    def dispatch(self, *args, cwd=None, writer_model="claude-opus-4-6", env_writer_model=None, include_git=False,
                 outer_timeout=60, extra_env=None, **modes):
        system_root = {"SYSTEMROOT": os.environ["SYSTEMROOT"]} if os.name == "nt" else {}
        wm_env = {}
        if env_writer_model is not None:
            wm_env["CONCLAVE_WRITER_MODEL"] = env_writer_model
        elif writer_model is not None and "--writer-model" not in args:
            wm_env["CONCLAVE_WRITER_MODEL"] = writer_model
        path_parts = [str(self.bin), str(self.python_dir())]
        if include_git:
            git_exe = shutil.which("git")
            if git_exe:
                path_parts.append(str(Path(git_exe).parent))
        token = uuid.uuid4().hex
        reviewer_pid_file = Path(self._tmp.name) / f"reviewer-{token}.pids"
        env = {"PATH": os.pathsep.join(path_parts), "FAKE_LOG": str(self.log),
               "FAKE_CHILD_PID": str(Path(self._tmp.name) / "child.pid"),
               "FAKE_REVIEWER_PID": str(reviewer_pid_file),
               DISPATCH_TOKEN_ENV: token,
               **system_root, **wm_env,
               **{var: str(self.scratch) for var in ("TMP", "TEMP", "TMPDIR")},
               **{f"FAKE_{k.upper()}": v for k, v in modes.items()},
               **(extra_env or {})}
        cmd = [sys.executable, "-B", str(self.repo / "scripts/review-dispatch.py"), *args]
        result = self._run_contained(cmd, env=env, cwd=cwd, timeout=outer_timeout)
        summary = json.loads(result.stdout) if result.stdout.strip().startswith("{") else None
        return result, summary

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def module(self):
        spec = importlib.util.spec_from_file_location("dispatch_under_test", self.repo / "scripts/review-dispatch.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


class Dispatch(Harness):
    RESULT = {"writer": "claude", "reviewer": "sol", "model": "gpt-6.1-sol", "cli": "codex", "effort": "xhigh",
              "failover": []}

    def installed(self):
        """The dispatcher as the scratch repository holds it, loaded by path: its ROOT is that repository."""
        spec = importlib.util.spec_from_file_location("dispatch_in_repo", self.repo / "scripts/review-dispatch.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def layout(self, receipts):
        (self.repo / "todo").mkdir(exist_ok=True)
        (self.repo / "todo/plan.json").write_text(json.dumps({"layout": {"receipts": receipts}}), encoding="utf-8")

    def test_a_section_findings_file_is_one_in_the_configured_folder(self):
        # D03 T01 §4: the findings folder is todo/plan.json's layout.receipts, docs/reviews without it.
        dispatch = self.installed()
        section, other = "reviews/03-x/D03-T01-s1.md", "docs/reviews/03-x/D03-T01-s1.md"
        self.assertEqual((dispatch.section_record(self.repo / section), dispatch.section_record(self.repo / other)),
                         (False, True), "without the key, docs/reviews holds the section files")
        self.layout("reviews")
        self.assertEqual((dispatch.section_record(self.repo / section), dispatch.section_record(self.repo / other)),
                         (True, False))
        self.layout("../out")
        with self.assertRaises(dispatch.Refused) as ctx:
            dispatch.section_record(self.repo / section)
        self.assertIn("todo/plan.json: layout receipts must be a folder inside the repository", str(ctx.exception))

    @unittest.skipUnless(os.name == "nt", "an 8.3 short name is Windows's")
    def test_a_findings_file_by_its_short_name_takes_the_same_lock(self):
        import ctypes
        # A folder on the system drive, where 8.3 names are made (the scratch repository may be on a drive without).
        base = tempfile.mkdtemp(dir=os.path.join(os.environ.get("LOCALAPPDATA", os.environ["SYSTEMROOT"]), "Temp"))
        self.addCleanup(shutil.rmtree, base, True)
        folder = Path(base) / "a long folder name"
        folder.mkdir()
        buffer = ctypes.create_unicode_buffer(1024)
        ctypes.windll.kernel32.GetShortPathNameW(str(folder), buffer, len(buffer))
        if not buffer.value or os.path.basename(buffer.value) == folder.name:
            self.skipTest("this volume gives no 8.3 short names")
        dispatch = self.module()
        self.assertEqual(dispatch.section_lock_path(os.path.join(buffer.value, "D00-T01-s1.md")),
                         dispatch.section_lock_path(folder / "D00-T01-s1.md"))

    def test_a_rotation_pass_holds_the_sections_lock_so_replan_cannot_move_its_file(self):
        # The completion review of D00 T01 §9: under a rotation pin the dispatcher took no section lock, so the todo
        # kit's replan could move the findings file under a pass in flight and its result land in the new chain.
        record = self.repo / "docs/reviews/00-design/D00-T01-s1.md"
        record.parent.mkdir(parents=True, exist_ok=True)
        name = os.path.normcase(os.path.abspath(record)).encode("utf-8")
        lock = Path(self.scratch) / f"review-dispatch-{hashlib.sha256(name).hexdigest()[:16]}.lock"
        lock.write_text(f"{os.getpid()} {time.time() + 1800:.0f} feedfeedfeedfeed", encoding="ascii")
        before = len(self.calls())
        result, _ = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(record))
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("is already running", result.stderr)
        self.assertEqual(len(self.calls()), before, "a refused pass must not reach the reviewer")
        lock.unlink()
        result, _ = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(record))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse(lock.exists(), "the pass did not release the section's lock")

    def test_both_layout_keys_set_leave_dispatch_and_listing_working(self):
        # D03 T01 §7: the plan key is the todo kit's; this kit reads receipts and lets plan through.
        (self.repo / "todo").mkdir(exist_ok=True)
        (self.repo / "todo/plan.json").write_text(json.dumps({"layout": {"receipts": "reviews", "plan": "docs/plan.md"}}),
                                                  encoding="utf-8")
        self.assertTrue(self.installed().section_record(self.repo / "reviews/03-x/D03-T01-s1.md"))
        record = self.repo / "reviews/00-design/D00-T01-s1.md"
        result, _ = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(record))
        self.assertEqual(result.returncode, 0, result.stderr)
        result, listing = self.dispatch("--list-rounds", "--json")
        self.assertEqual([r["path"] for r in listing["records"]], ["reviews/00-design/D00-T01-s1.md"])

    def test_list_rounds_reads_the_configured_folder_unless_one_is_named(self):
        self.layout("reviews")
        record = self.repo / "reviews/00-design/D00-T01-s1.md"
        self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(record), include_git=True)
        result, listing = self.dispatch("--list-rounds", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([r["path"] for r in listing["records"]], ["reviews/00-design/D00-T01-s1.md"])
        (self.repo / "elsewhere").mkdir()
        result, listing = self.dispatch("--list-rounds", "--json", "--records", str(self.repo / "elsewhere"))
        self.assertEqual((result.returncode, listing["records"]), (0, []), "an explicit --records still wins")
        self.layout("C:/reviews")
        result, listing = self.dispatch("--list-rounds", "--json")
        self.assertEqual(result.returncode, 2)
        self.assertIn("layout receipts must be a folder inside the repository", listing["error"])

    def test_sol_reviews_claude_work_read_only(self):
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((summary["reviewer"], summary["model"], summary["failover"]), ("sol", "gpt-6.1-sol", []))
        self.assertIn("(codex)", summary["review"])
        (call,) = self.calls()
        self.assertEqual(call["argv"][:3], ["exec", "-m", "gpt-6.1-sol"])
        for flag in ("--sandbox", "read-only", "--ephemeral", "model_reasoning_effort=xhigh"):
            self.assertIn(flag, call["argv"])
        self.assertEqual(call["argv"][-1], "-", "the prompt goes on stdin, never on the command line")
        self.assertEqual(call["stdin"], self.prompt.read_text().rstrip("\n") + self.module().review_pin.APPENDED_TO_EVERY_PASS)
        self.assertEqual(Path(call["cwd"]).resolve(), self.repo.resolve())

    def test_one_reviewer_and_no_fallback(self):
        # One reviewer, no fallback: when Sol returns no review, nothing else runs and the round is not an approval.
        for mode, reason in (("fail", "exited 3"), ("empty", "returned no review")):
            with self.subTest(mode):
                self.log.unlink(missing_ok=True)
                result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), codex=mode)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIsNone(summary["reviewer"])
                self.assertIsNone(summary["review"])
                self.assertEqual(summary["failover"], [{"reviewer": "sol", "reason": reason}])
                self.assertEqual([c["cli"] for c in self.calls()], ["codex"])

    def test_a_reviewer_that_could_not_reach_the_candidate_returned_no_review(self):
        # A reply ending OVERALL: blocked says the reviewer never saw the work (a sandbox that cannot read the
        # repository): it is not a review.
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), codex="blocked")
        self.assertEqual(result.returncode, 1)
        self.assertIsNone(summary["review"])
        self.assertTrue(summary["failover"][0]["reason"].startswith("could not review: "), summary["failover"])
        self.assertIn("setup refresh had errors", summary["failover"][0]["reason"])

    def test_a_missing_cli_is_no_review(self):
        self.codex.unlink()
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(summary["failover"], [{"reviewer": "sol", "reason": "codex is not installed"}])

    def test_a_timeout_is_no_review(self):
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--timeout", "2",
                                        codex="sleep")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(summary["failover"], [{"reviewer": "sol", "reason": "timed out"}])

    def test_no_review_is_never_an_approval(self):
        record = self.repo / "docs/reviews/round.md"
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(record),
                                        codex="fail")
        self.assertEqual(result.returncode, 1)
        self.assertIsNone(summary["reviewer"])
        self.assertIn("not an approval", record.read_text())

    def test_a_writer_without_a_route_is_refused_before_any_reviewer_runs(self):
        # The fixture routes only Claude, so Codex and Gemini work has no reviewer here and nothing runs.
        for writer in ("codex", "gemini"):
            with self.subTest(writer):
                result, _ = self.dispatch("--writer", writer, "--prompt", str(self.prompt))
                self.assertEqual(result.returncode, 2)
                self.assertIn(f"the reviewer pin has no route for writer {writer!r}", result.stderr)
        self.assertEqual(self.calls(), [])

    def test_rounds_are_numbered_and_appended(self):
        record = self.repo / "docs/reviews/round.md"
        record.parent.mkdir(parents=True)
        record.write_text("# Findings\n", encoding="utf-8")
        self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(record), include_git=True)
        _, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(record),
                                   codex="fail")
        text = record.read_text()
        self.assertEqual(summary["round"], 2)
        self.assertTrue(text.startswith("# Findings\n"))
        self.assertIn("## Round 1: sol (`gpt-6.1-sol` via `codex`)", text)
        self.assertIn("## Round 2: none", text)
        self.assertIn("- Skipped: sol (exited 3)", text)

    def check_pin(self, *args):
        result, _ = self.dispatch("--check-pin", *args)
        return result

    def test_check_pin_reports_a_valid_pin(self):
        result = self.check_pin("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        module = self.module()
        pin = module.load_pin(self.repo / ".conclave/reviewers.toml")
        self.assertEqual((report["ok"], report["schema_version"]), (True, 1))
        self.assertEqual((report["reviewers"], report["routes"]), (pin["reviewers"], pin["routes"]))
        self.assertEqual(sorted(report["clis"]), sorted(module.CLIS))
        self.assertTrue(all(isinstance(v, bool) for v in report["clis"].values()))
        self.assertTrue(report["clis"]["codex"], "the fake codex launcher is on PATH")
        self.assertEqual(self.calls(), [], "--check-pin ran a reviewer")

    def test_check_pin_reports_a_refused_pin(self):
        module = self.module()
        pin = self.repo / ".conclave/reviewers.toml"
        good = pin.read_text()
        for bad in bad_pins(good) + (good.replace("schema_version = 1", "schema_version = true"), "not toml ["):
            with self.subTest(bad=bad[-40:]):
                self.assertNotEqual(bad, good, "the replacement must match the fixture, or the case tests nothing")
                pin.write_text(bad, encoding="utf-8")
                with self.assertRaises(module.Refused) as refused:
                    module.load_pin(pin)
                result = self.check_pin("--json")
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(json.loads(result.stdout), {"ok": False, "error": str(refused.exception)})
        self.assertEqual(self.calls(), [])

    def test_a_refused_shape_names_its_reason(self):
        # The strict loader names what is wrong: an effort on Antigravity, a fallback, a same-family reviewer.
        module, pin, good = self.module(), self.repo / ".conclave/reviewers.toml", FIXTURE_PIN
        mini = '\n[reviewers.mini]\ncli = "codex"\nmodel = "gpt-6-mini"\neffort = "low"\n'
        cases = {good.replace('cli = "codex"\nmodel = "gpt-6.1-sol"',
                              'cli = "agy"\nmodel = "gemini-pro-orchestrator"'):
                     "reviewer 'sol': gemini-pro-orchestrator manages its own effort and rejects --effort",
                 good.replace('cli = "codex"', 'cli = "bash"'): "reviewer 'sol' needs cli = one of " + ", ".join(module.CLIS),
                 good.replace('claude = ["sol"]', 'claude = ["sol", "mini"]') + mini:
                     "route 'claude' must list exactly one reviewer",
                 good.replace('claude = ["sol"]', 'claude = []'): "route 'claude' must list exactly one reviewer",
                 good + 'opus = ["sol"]\n': "[routes] may only name the writers " + ", ".join(module.WRITERS),
                 good + 'codex = ["sol"]\n':
                     "route 'codex' names sol, of the writer's own family; a review comes from a different family"
                     ' (only a Codex writer may opt in, with same_family = ["codex"])',
                 good.replace('effort = "xhigh"', 'effort = "xhigh"\nsandbox = "workspace-write"'):
                     "reviewer 'sol' has unknown keys: sandbox"}
        for text, message in cases.items():
            with self.subTest(message=message, text=text[-30:]):
                pin.write_text(text, encoding="utf-8")
                with self.assertRaises(module.Refused) as refused:
                    module.load_pin(pin)
                self.assertEqual(str(refused.exception), message)

    def test_a_reviewer_of_the_writers_own_family_is_refused(self):
        # The fixture's route is cross-family; the rule in load_pin is proved by giving the writer the reviewer's family.
        module = self.module()
        with unittest.mock.patch.dict(module.WRITER_FAMILY, {"claude": "openai"}):
            with self.assertRaises(module.Refused) as refused:
                module.load_pin(self.repo / ".conclave/reviewers.toml")
        self.assertEqual(str(refused.exception),
                         "route 'claude' names sol, of the writer's own family; a review comes from a different family")
        module.load_pin(self.repo / ".conclave/reviewers.toml")

    def test_a_pin_that_cannot_be_read_is_refused_not_a_crash(self):
        pin = self.repo / ".conclave/reviewers.toml"
        cases = {"directory": lambda: (pin.unlink(), pin.mkdir()),
                 "not UTF-8": lambda: pin.write_bytes(b"schema_version = 1\n# \xff\n"),
                 "nested too deep": lambda: pin.write_text("x = " + "[" * 5000 + "0" + "]" * 5000 + "\n"),
                 "integer too long": lambda: pin.write_text("schema_version = " + "9" * 5000 + "\n")}
        for name, make in cases.items():
            with self.subTest(name):
                if pin.is_dir():
                    pin.rmdir()
                make()
                result = self.check_pin("--json")
                self.assertEqual(result.returncode, 2, result.stderr)
                report = json.loads(result.stdout)
                self.assertFalse(report["ok"])
                self.assertTrue(report["error"].startswith("unreadable reviewer pin"), report["error"])
                review, _ = self.dispatch("--writer", "claude", "--prompt", str(self.prompt))
                self.assertEqual(review.returncode, 2, review.stderr)
                self.assertIn("review-dispatch refused: unreadable reviewer pin", review.stderr)
        self.assertEqual(self.calls(), [])

    def test_check_pin_reports_a_missing_pin(self):
        (self.repo / ".conclave/reviewers.toml").unlink()
        result = self.check_pin("--json")
        self.assertEqual(result.returncode, 2)
        self.assertTrue(json.loads(result.stdout)["error"].startswith("no reviewer pin at"), result.stdout)

    def test_check_pin_without_json_prints_one_line(self):
        result = self.check_pin()
        self.assertEqual((result.returncode, result.stdout), (0, "ok\n"))
        pin = self.repo / ".conclave/reviewers.toml"
        pin.write_text(pin.read_text().replace('effort = "xhigh"', 'effort = "extreme"'), encoding="utf-8")
        result = self.check_pin()
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "refused: reviewer 'sol' needs effort = one of low, medium, high, xhigh\n")

    def test_check_pin_needs_no_writer_or_prompt(self):
        self.assertEqual(self.check_pin("--json").returncode, 0)
        result, _ = self.dispatch("--writer", "claude")
        self.assertEqual(result.returncode, 2, "a review without --prompt must still be refused")
        self.assertIn("--writer and --prompt are required", result.stderr)

    def test_list_rounds_reads_back_what_record_wrote(self):
        # Two rounds written by record itself: one reviewed, one where the reviewer returned no review.
        record = self.repo / "docs/reviews/00-design/D00-T01-s1.md"
        self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(record), include_git=True)
        self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(record), codex="fail")
        result, listing = self.dispatch("--list-rounds", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        (only,) = listing["records"]
        self.assertEqual(only["path"], "docs/reviews/00-design/D00-T01-s1.md")
        reviewed, skipped = only["rounds"]
        self.assertEqual({k: reviewed[k] for k in ("number", "reviewer", "model", "cli", "writer", "effort", "skipped")},
                         {"number": 1, "reviewer": "sol", "model": "gpt-6.1-sol", "cli": "codex", "writer": "claude",
                          "effort": "xhigh", "skipped": []})
        self.assertRegex(reviewed["run"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertEqual({k: skipped[k] for k in ("number", "reviewer", "model", "cli", "effort", "skipped")},
                         {"number": 2, "reviewer": None, "model": None, "cli": None, "effort": None,
                          "skipped": [{"reviewer": "sol", "reason": "exited 3"}]})
        self.assertNotIn("unreadable", listing)

    def test_list_rounds_still_reads_rounds_recorded_under_earlier_reviewers(self):
        # Older findings files may hold rounds by other reviewers, a fallback chain and its Skipped lines.
        old = self.repo / "docs/reviews/old.md"
        old.parent.mkdir(parents=True)
        old.write_text("## Round 1: gemini (`gemini-4-argon-medium` via `agy`)\n\n- Writer: claude\n"
                       "- Run: 2026-10-21T00:00:00Z\n- Skipped: astra (exited 3)\n\nReview.\n", encoding="utf-8")
        result, listing = self.dispatch("--list-rounds", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        (round_,) = listing["records"][0]["rounds"]
        self.assertEqual((round_["reviewer"], round_["cli"], round_["skipped"]),
                         ("gemini", "agy", [{"reviewer": "astra", "reason": "exited 3"}]))

    def test_list_rounds_with_no_records_and_with_an_unreadable_heading(self):
        result, listing = self.dispatch("--list-rounds", "--json")
        self.assertEqual((result.returncode, listing), (0, {"records": []}))
        good = self.repo / "docs/reviews/a.md"
        self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(good))
        bad = self.repo / "docs/reviews/b.md"
        bad.write_text("# Findings\n\n## Round two: sol\n\n- Writer: claude\n", encoding="utf-8")
        result, listing = self.dispatch("--list-rounds", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([r["path"] for r in listing["records"]], ["docs/reviews/a.md"])
        self.assertEqual(listing["unreadable"], ["docs/reviews/b.md"])
        self.assertEqual(len(self.calls()), 1, "listing ran a reviewer")
        result, _ = self.dispatch("--prompt", str(self.prompt))
        self.assertEqual(result.returncode, 2, "a review without --writer must still be refused")

    def test_review_text_that_looks_like_a_round_is_neither_counted_nor_listed(self):
        # A review quoting `## Round ...` lines, one a whole fake round in a fence, round-trips through record.
        record = self.repo / "docs/reviews/r.md"
        self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(record), codex="headings")
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(record))
        self.assertEqual(summary["round"], 2, "record counted review text as a round")
        text = record.read_text(encoding="utf-8")
        # Stored byte for byte: no escape inside or outside the fence.
        self.assertIn("\n## Round trip serialization\n", text)
        self.assertIn("```\n## Round 9: none\n", text)
        _, listing = self.dispatch("--list-rounds", "--json")
        self.assertEqual([r["number"] for r in listing["records"][0]["rounds"]], [1, 2])
        self.assertNotIn("unreadable", listing)

    def test_a_writer_note_under_a_reserved_heading_is_refused_by_name(self):
        # A writer's own `## Round budget` note must not make a returned review vanish with a bare "cannot be read
        # back": the refusal names the line, and says the prefixes are reserved for --record.
        module = self.module()
        path = self.repo / "docs/reviews/n.md"
        module.record(path, {**self.RESULT, "review": "Plain."}, "2026-10-23T00:00:00Z")
        path.write_text(path.read_text(encoding="utf-8") + "\n## Round budget (writer)\n\nCap 33.\n", encoding="utf-8")
        with self.assertRaises(module.Unrecorded) as caught:
            module.record(path, {**self.RESULT, "review": "Next."}, "2026-10-23T00:00:01Z")
        message = str(caught.exception)
        self.assertIn("'## Round budget (writer)'", message)
        self.assertIn("reserved for --record", message)
        self.assertRegex(message, r"line [0-9]+:")
        with self.assertRaises(module.Unrecorded) as caught:
            module.record_completion(path, {**self.RESULT, "review": "Gaps."}, "2026-10-23T00:00:02Z", "a" * 40)
        self.assertIn("'## Round budget (writer)'", str(caught.exception))
        # A readable file names nothing.
        self.assertEqual(module.unreadable_heading("# Findings\n\n## Writer note\n\nText.\n"), "")

    def test_the_line_count_envelope_holds_against_other_line_breaks_and_hand_edits(self):
        module = self.module()
        path = self.repo / "docs/reviews/u.md"
        # U+2028 and U+0085 split lines for str.splitlines but not for record: a fake round behind them stays text.
        module.record(path, {**self.RESULT, "review": "Quoted ## Round 9: none\n\n- Writer: codex\n- Run: now\u0085x"},
                      "2026-10-20T00:00:00Z")
        module.record(path, {**self.RESULT, "review": "Plain."}, "2026-10-20T00:00:01Z")
        self.assertEqual([r["number"] for r in module.read_rounds(path.read_text(encoding="utf-8"))], [1, 2])
        # A round recorded before the count (no Lines field) still reads, running to the next heading.
        legacy = ("## Round 1: astra (`gpt-6.2-astra` via `codex`)\n\n- Writer: claude\n- Run: 2026-10-16T00:00:00Z\n\n"
                  "Review.\n\n")
        self.assertEqual([r["number"] for r in module.read_rounds(legacy)], [1])
        # A hand edit that changes the review's line count is refused, not misread.
        text = path.read_text(encoding="utf-8")
        self.assertIsNone(module.read_rounds(text.replace("- Lines: 1", "- Lines: 3")))
        self.assertIsNone(module.read_rounds(text.replace("Plain.", "Plain.\nAdded by hand.")))

    def test_a_lines_value_that_is_not_ascii_digits_is_unreadable_not_a_crash(self):
        # D06 T01 §8 (1): "²" passes str.isdigit and int() raises; so does a count past Python's digit limit.
        good = self.repo / "docs/reviews/good.md"
        self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(good))
        recorded = good.read_text(encoding="utf-8")
        for name, value in (("superscript.md", "²"), ("huge.md", "9" * 5000)):
            body = re.sub(r"- Lines: \d+", "- Lines: " + value, recorded)
            self.assertNotEqual(body, recorded, name)
            (self.repo / "docs/reviews" / name).write_text(body, encoding="utf-8")
        result, listing = self.dispatch("--list-rounds", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([r["path"] for r in listing["records"]], ["docs/reviews/good.md"])
        self.assertEqual(sorted(listing["unreadable"]), ["docs/reviews/huge.md", "docs/reviews/superscript.md"])

    def test_an_edit_inside_a_review_that_keeps_its_line_count_is_refused(self):
        # D06 T01 §8 (2): the count alone cannot see an edit of the same length; the digest can.
        module, path = self.module(), self.repo / "docs/reviews/d.md"
        module.record(path, {**self.RESULT, "review": "Finding one.\nOVERALL: needs-attention"}, "2026-10-20T00:00:00Z")
        text = path.read_bytes().decode("utf-8")
        self.assertRegex(text, r"\n- Digest: [0-9a-f]{16}\n")
        self.assertEqual(len(module.read_rounds(text)), 1)
        self.assertIsNone(module.read_rounds(text.replace("needs-attention", "approve")))
        typed = text.replace("- Lines: ", "- Type: adversarial\n- Lines: ")  # Office's rounds of November 2026 name their type
        self.assertEqual(module.read_rounds(typed)[0]["type"], "adversarial")
        self.assertIsNone(module.read_rounds(typed.replace("- Type: adversarial", "- Type: adversarial\n- Type: adversarial")))
        # Resolute's, Steward's and Gluon's name the attempt; a pass that returned nothing stays one that does not count.
        attempt = "- Policy: " + "a" * 40 + "\n- Execution: empty\n- Attempt reviewer: astra\n- Attempt model: gpt-6-astra\n- Attempt cli: codex\n"
        self.assertEqual(module.read_rounds(text.replace("- Lines: ", attempt + "- Lines: "))[0]["attempt_model"], "gpt-6-astra")
        plan = self.repo / "docs/reviews/p.md"
        module.record_completion(plan, {**self.RESULT, "reviewer": None, "review": "Nothing."}, "2026-11-05T00:00:00Z", "b" * 40, "plan")
        entry = module.read_plans(plan.read_bytes().decode("utf-8").replace("- Lines: ", attempt + "- Lines: "))[0]
        self.assertEqual(entry["execution"], "empty")
        self.assertFalse(module.returned_one_pass(entry, "plan"))
        # A CRLF checkout of the same file still reads, and its digest still matches.
        self.assertEqual(len(module.read_rounds(text.replace("\n", "\r\n"))), 1)

    def test_a_review_is_stored_byte_for_byte_and_an_append_keeps_it_readable(self):
        # D06 T01 §8 (3): a CRLF pair and a lone CR inside a review are stored as they came, and a second round
        # appended after them does not turn the lone CR into a line break that breaks the first round's count.
        module, path = self.module(), self.repo / "docs/reviews/b.md"
        module.record(path, {**self.RESULT, "review": "A\r\nB\rC\nD"}, "2026-10-20T00:00:00Z")
        self.assertIn(b"\nA\r\nB\rC\nD\n", path.read_bytes())
        module.record(path, {**self.RESULT, "review": "Second."}, "2026-10-20T00:00:01Z")
        raw = path.read_bytes()
        self.assertIn(b"\nA\r\nB\rC\nD\n", raw)
        self.assertEqual([r["number"] for r in module.read_rounds(raw.decode("utf-8"))], [1, 2])

    def test_a_model_or_name_ending_in_a_newline_is_refused(self):
        # D06 T01 §8 (4): `$` in MODEL and NAME accepted a trailing newline, which then broke the round heading.
        pin = self.repo / ".conclave/reviewers.toml"
        good = pin.read_text(encoding="utf-8")
        cases = {'model = "gpt-6.1-sol\\n"': "reviewer 'sol' has a malformed model",
                 '[reviewers."sol\\n"]': "invalid reviewer 'sol\\n'"}
        for edit, message in cases.items():
            with self.subTest(edit):
                old = 'model = "gpt-6.1-sol"' if edit.startswith("model") else "[reviewers.sol]"
                pin.write_text(good.replace(old, edit), encoding="utf-8")
                result = self.check_pin("--json")
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertEqual(json.loads(result.stdout)["error"], message)
                review, _ = self.dispatch("--writer", "claude", "--prompt", str(self.prompt))
                self.assertEqual(review.returncode, 2, review.stderr)
        self.assertEqual(self.calls(), [])

    def test_record_refuses_to_append_to_a_findings_file_it_cannot_read(self):
        # D06 T01 §8 (5): numbering an unreadable file by counting headings counted quoted ones; now nothing is
        # appended, the review still reaches stdout, and the exit is 2.
        bad = self.repo / "docs/reviews/bad.md"
        bad.parent.mkdir(parents=True)
        body = "# Findings\n\n## Round two: sol\n\n- Writer: claude\n"
        bad.write_bytes(body.encode("utf-8"))
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(bad))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(bad.read_bytes(), body.encode("utf-8"), "record appended to a file it cannot read")
        self.assertIn("calc.py:2 subtracts", summary["review"])
        self.assertIsNone(summary["round"])
        self.assertIn("cannot be read back", result.stderr)

    def test_a_cli_in_the_working_directory_is_not_on_path(self):
        # D01 T01 §5: Windows shutil.which looks in the working directory first unless NoDefaultCurrentDirectoryInExePath
        # is set, so a codex committed to the reviewed repository was reported as installed and run as the reviewer.
        # The dispatch() environment never sets that variable, so this runs as a plain Windows shell would.
        self.codex.unlink()
        planted = self.repo / ("codex.cmd" if os.name == "nt" else "codex")
        marker = self.repo / "planted-ran.txt"
        if os.name == "nt":
            planted.write_text(f'@echo planted> "{marker}"\r\n', encoding="utf-8")
        else:
            planted.write_text(f'#!/bin/sh\necho planted > "{marker}"\n', encoding="utf-8")
            planted.chmod(0o755)
        result, _ = self.dispatch("--check-pin", "--json", cwd=self.repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(json.loads(result.stdout)["clis"]["codex"], "a codex in the working directory counted as on PATH")
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), cwd=self.repo)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertFalse(marker.exists(), "the planted codex in the working directory ran as the reviewer")
        self.assertEqual(summary["failover"], [{"reviewer": "sol", "reason": "codex is not installed"}])

    @unittest.skipUnless(os.name == "nt", "drive-relative paths, PATHEXT and extensionless lookups are Windows rules")
    def test_find_cli_on_windows_paths(self):
        # Review round 1 of D01 T01 §5: a drive-relative entry (\work\repo) passed os.path.isabs on Python 3.11 and
        # 3.12; an empty PATHEXT found nothing; an extensionless executable was no longer found.
        module = self.module()
        folder = Path(self._tmp.name) / "clis"
        folder.mkdir()
        (folder / "codex.cmd").write_text("@exit /b 0\r\n", encoding="utf-8")
        drive_relative = str(folder)[2:]  # "R:\x\clis" -> "\x\clis", resolved against the current drive
        with unittest.mock.patch.dict(os.environ, {"PATH": drive_relative, "PATHEXT": ".CMD"}):
            self.assertIsNone(module.find_cli("codex"), "a drive-relative PATH entry was searched")
        with unittest.mock.patch.dict(os.environ, {"PATH": str(folder), "PATHEXT": ""}):
            self.assertEqual(module.find_cli("codex"), str(folder / "codex.CMD"), "an empty PATHEXT found nothing")
        # Round 2: a PATHEXT entry is an extension, never a path that climbs out of the PATH directory.
        outside = Path(self._tmp.name) / "reviewed"
        outside.mkdir()
        (outside / "codex.cmd").write_text("@exit /b 0\r\n", encoding="utf-8")
        (folder / "codex").mkdir()
        with unittest.mock.patch.dict(os.environ, {"PATH": str(folder), "PATHEXT": "\\..\\..\\reviewed\\codex.cmd"}):
            # The malformed entry is dropped and the defaults find the codex.cmd inside the PATH directory.
            self.assertEqual(module.find_cli("codex"), str(folder / "codex.CMD"), "a PATHEXT entry led outside PATH")
        (folder / "codex").rmdir()
        # npm puts an extensionless shell script beside codex.cmd; Windows cannot run the script, so .cmd comes first,
        # and the bare name is found only when no PATHEXT candidate is there.
        (folder / "codex").write_text("#!/bin/sh\n", encoding="utf-8")
        with unittest.mock.patch.dict(os.environ, {"PATH": str(folder), "PATHEXT": ".EXE;.CMD"}):
            self.assertEqual(module.find_cli("codex"), str(folder / "codex.CMD"))
            (folder / "codex.cmd").unlink()
            self.assertEqual(module.find_cli("codex"), str(folder / "codex"), "an extensionless executable was lost")

    def test_a_round_number_past_the_digit_limit_is_unreadable_and_keeps_the_review(self):
        # Review round 1 of D06 T01 §8: a 5,000-digit round number made the reader's int() raise, so record lost the
        # finished review's output and the listing would abort. The reader never raises; the file is just unreadable.
        bad = self.repo / "docs/reviews/huge-number.md"
        bad.parent.mkdir(parents=True)
        body = "## Round " + "9" * 5000 + ": none\n\n- Writer: claude\n- Run: 2026-10-20T00:00:00Z\n"
        bad.write_bytes(body.encode("utf-8"))
        self.assertIsNone(self.module().read_rounds(body))
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(bad))
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("calc.py:2 subtracts", summary["review"])
        self.assertEqual(bad.read_bytes(), body.encode("utf-8"))
        result, listing = self.dispatch("--list-rounds", "--json")
        self.assertEqual((result.returncode, listing["unreadable"]), (0, ["docs/reviews/huge-number.md"]))

    def test_the_largest_review_record_writes_is_one_its_reader_reads(self):
        # Review round 1 of D06 T01 §8: record wrote a 7-digit Lines count the 6-digit reader refused. The largest
        # review a reviewer can return (MAX_OUTPUT_BYTES of newlines) must read back and take another round.
        module, path = self.module(), self.repo / "docs/reviews/large.md"
        module.record(path, {**self.RESULT, "review": "\n" * module.MAX_OUTPUT_BYTES}, "2026-10-20T00:00:00Z")
        module.record(path, {**self.RESULT, "review": "Second."}, "2026-10-20T00:00:01Z")
        self.assertEqual([r["number"] for r in module.read_rounds(path.read_bytes().decode("utf-8"))], [1, 2])

    @unittest.skipIf(os.name == "nt", "creating a symlink needs a privilege Windows does not grant by default")
    def test_a_symlink_loop_is_reported_without_aborting_the_listing(self):
        good = self.repo / "docs/reviews/good.md"
        self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(good))
        os.symlink("loop.md", self.repo / "docs/reviews/loop.md")
        result, listing = self.dispatch("--list-rounds", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([r["path"] for r in listing["records"]], ["docs/reviews/good.md"])
        self.assertEqual(listing["unreadable"], ["docs/reviews/loop.md"])

    def test_a_malformed_or_unreadable_record_is_named_and_the_rest_still_listed(self):
        good = self.repo / "docs/reviews/good.md"
        self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(good))
        recorded = good.read_text(encoding="utf-8")
        cases = {
            "empty-effort.md": recorded.replace("- Effort: xhigh", "- Effort:\n- Skipped: x (y)"),
            "two-writers.md": recorded.replace("- Writer: claude", "- Writer: claude\n- Writer: codex"),
            "no-blank.md": recorded.replace("via `codex`)\n\n", "via `codex`)\n"),
        }
        for name, body in cases.items():
            self.assertNotEqual(body, recorded, name)
            (self.repo / "docs/reviews" / name).write_text(body, encoding="utf-8")
        (self.repo / "docs/reviews/not-utf8.md").write_bytes(recorded.replace("claude", "claud\udcff", 1)
                                                              .encode("utf-8", "surrogateescape"))
        (self.repo / "docs/reviews/folder.md").mkdir()  # a path that cannot be read as a file
        result, listing = self.dispatch("--list-rounds", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([r["path"] for r in listing["records"]], ["docs/reviews/good.md"])
        self.assertEqual(sorted(listing["unreadable"]), sorted(
            f"docs/reviews/{n}" for n in (*cases, "not-utf8.md", "folder.md")))

    def test_a_runaway_reviewer_is_stopped_while_it_runs(self):
        started = time.monotonic()
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--timeout", "40",
                                        codex="flood")
        self.assertLess(time.monotonic() - started, 30, "the cap was only applied at the timeout")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(summary["failover"], [{"reviewer": "sol", "reason": "returned more than 2000000 bytes"}])

    def test_codex_flooding_its_message_file_is_stopped_while_it_runs(self):
        started = time.monotonic()
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--timeout", "40",
                                        codex="floodfile")
        self.assertLess(time.monotonic() - started, 30, "the cap was only applied at the timeout")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(summary["failover"], [{"reviewer": "sol", "reason": "returned more than 2000000 bytes"}])

    def test_a_file_still_held_after_the_reviewer_exits_does_not_cost_the_round(self):
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), codex="linger")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(summary["reviewer"], "sol")
        self.assertIn("(codex)", summary["review"])
        self.assertNotIn("left", result.stderr)
        self.assertEqual(list(self.scratch.iterdir()), [], "the reviewer's scratch directory was not removed")

    def test_linger_ready_wait_bounds_dead_and_hung_helpers_and_isolates_ready_signal(self):
        # 1. A successful linger run leaves an invocation-scoped ready file that must not fool a second failing run,
        # and its lingering holder descendant is cleaned up when the dispatch returns (both Windows and POSIX).
        child_pid_file = Path(self._tmp.name) / "child.pid"
        child_pid_file.unlink(missing_ok=True)
        ok_res, ok_sum = self.dispatch(
            "--writer", "claude", "--prompt", str(self.prompt), codex="linger",
            extra_env={
                "FAKE_LINGER_DETACH": "1",
                "FAKE_LINGER_HOLD": "import sys, time; open(sys.argv[1], 'a'); open(sys.argv[2], 'w').close(); time.sleep(30)",
            },
        )
        self.assertEqual(ok_res.returncode, 0, ok_res.stderr)
        self.assertEqual(ok_sum["reviewer"], "sol")
        self.assertTrue(child_pid_file.exists())
        ok_holder_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
        for _ in range(30):
            if not pid_alive(ok_holder_pid):
                break
            time.sleep(0.1)
        self.assertFalse(pid_alive(ok_holder_pid), "detached lingering holder must not survive completed dispatch cleanup")

        # 2. A dead linger helper causes the fake reviewer to exit nonzero promptly with an early-exit diagnostic.
        started = time.monotonic()
        dead_res, dead_sum = self.dispatch(
            "--writer", "claude", "--prompt", str(self.prompt), "--timeout", "15",
            codex="linger", extra_env={"FAKE_LINGER_HOLD": "import sys; sys.exit(7)"},
        )
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(dead_res.returncode, 1)
        self.assertEqual(dead_sum["failover"][0]["reason"], "exited 1")
        # Also verify the fake reviewer's own stderr distinguishes early exit from deadline expiry (via contained run).
        direct_rev_file = Path(self._tmp.name) / "direct-reviewer.pids"
        direct_env = {
            **({"SYSTEMROOT": os.environ["SYSTEMROOT"]} if os.name == "nt" else {}),
            "PATH": os.environ.get("PATH", ""),
            "FAKE_LOG": str(self.log),
            "FAKE_CHILD_PID": str(child_pid_file),
            "FAKE_REVIEWER_PID": str(direct_rev_file),
            "FAKE_CODEX": "linger",
            "FAKE_LINGER_HOLD": "import sys; sys.exit(7)",
        }
        out_msg = Path(self._tmp.name) / "direct-dead.txt"
        direct_dead = self._run_contained(
            [str(self.codex), "-o", str(out_msg)],
            env=direct_env, input_text="p\n", timeout=15,
        )
        self.assertEqual(direct_dead.returncode, 1)
        self.assertIn("exited early with status 7", direct_dead.stderr)

        # 3. A hung linger helper (never creates ready) hits the bounded ready deadline, kills the helper, and fails promptly.
        child_pid_file.unlink(missing_ok=True)
        started = time.monotonic()
        hung_res, hung_sum = self.dispatch(
            "--writer", "claude", "--prompt", str(self.prompt), "--timeout", "15",
            codex="linger",
            extra_env={"FAKE_LINGER_HOLD": "import time; time.sleep(60)", "FAKE_LINGER_READY_TIMEOUT": "0.5"},
        )
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(hung_res.returncode, 1)
        self.assertEqual(hung_sum["failover"][0]["reason"], "exited 1")
        self.assertTrue(child_pid_file.exists(), "linger must record helper pid")
        helper_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
        for _ in range(30):
            if not pid_alive(helper_pid):
                break
            time.sleep(0.1)
        self.assertFalse(pid_alive(helper_pid), "timed-out linger helper must be killed and reaped")
        direct_hung = self._run_contained(
            [str(self.codex), "-o", str(out_msg)],
            env={**direct_env, "FAKE_LINGER_HOLD": "import time; time.sleep(60)", "FAKE_LINGER_READY_TIMEOUT": "0.3"},
            input_text="p\n", timeout=15,
        )
        self.assertEqual(direct_hung.returncode, 1)
        self.assertIn("ready signal timed out", direct_hung.stderr)

    def test_linger_outer_timeout_exception_teardown_and_pid_reuse_safety(self):
        # 1. Outer timeout fires BEFORE the inner 30s timeout and tears down dispatcher, fake reviewer, and sleepchild.
        child_pid_file = Path(self._tmp.name) / "child.pid"
        child_pid_file.unlink(missing_ok=True)
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--timeout", "30",
                          codex="sleepchild", outer_timeout=2)
        self.assertLess(time.monotonic() - started, 15, "outer timeout must fire well before inner 30s timeout")
        self.assertTrue(child_pid_file.exists(), "sleepchild must have started before outer timeout")
        grandchild_pid = int(child_pid_file.read_text(encoding="utf-8").strip())
        rev_files = list(Path(self._tmp.name).glob("reviewer-*.pids"))
        self.assertTrue(rev_files, "fake reviewer must have recorded its pid")
        rev_pids = [json.loads(line)["pid"] for f in rev_files for line in f.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertTrue(rev_pids)
        for pid in [*rev_pids, grandchild_pid]:
            for _ in range(40):
                if not pid_alive(pid):
                    break
                time.sleep(0.1)
            self.assertFalse(pid_alive(pid), f"process {pid} survived outer timeout tree teardown")

        # 2. Post-launch exception during communicate() tears down the started tree and reaps the dispatcher.
        child_pid_file.unlink(missing_ok=True)
        orig_comm = subprocess.Popen.communicate

        def boom_after_child(proc_self, *a, **kw):
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not (child_pid_file.exists() and child_pid_file.read_text().strip()):
                time.sleep(0.05)
            raise RuntimeError("injected post-launch failure")

        with unittest.mock.patch.object(subprocess.Popen, "communicate", autospec=True, side_effect=boom_after_child):
            with self.assertRaises(RuntimeError):
                self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--timeout", "30",
                              codex="sleepchild", outer_timeout=30)
        exc_child = int(child_pid_file.read_text(encoding="utf-8").strip())
        for _ in range(40):
            if not pid_alive(exc_child):
                break
            time.sleep(0.1)
        self.assertFalse(pid_alive(exc_child), "grandchild survived post-launch exception cleanup")

        # 3. Teardown cleanup kills an outstanding registered process and retires the entry.
        sleeper_kw = {"creationflags": _CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], **sleeper_kw)
        self._active_dispatches.append({"proc": sleeper, "job": None, "token": "td-tok", "reviewer_pid_file": None})
        self._cleanup_all_active_dispatches()
        self.assertEqual(self._active_dispatches, [])
        for _ in range(40):
            if not pid_alive(sleeper.pid):
                break
            time.sleep(0.1)
        self.assertFalse(pid_alive(sleeper.pid), "outstanding process survived teardown cleanup")

        # 4. POSIX PID-reuse guards: never signal mismatched token PIDs or an already-reaped dispatcher PID.
        if os.name != "nt":
            with unittest.mock.patch.object(os, "killpg") as mock_killpg, \
                    unittest.mock.patch.object(os, "kill") as mock_kill, \
                    unittest.mock.patch(f"{__name__}._posix_pids_with_token", return_value=[]):
                _kill_verified_posix_tree([{"pid": 999999, "pgid": 999999, "token": "wrong-tok"}], "expected-tok")
                mock_killpg.assert_not_called()
                mock_kill.assert_not_called()
            reaped = unittest.mock.MagicMock()
            reaped.pid = 999998
            reaped.poll.return_value = 0
            reaped.stdout = None
            reaped.stderr = None
            with unittest.mock.patch.object(_DISPATCH_HELPERS, "kill_tree") as mock_kt, \
                    unittest.mock.patch(f"{__name__}._kill_verified_posix_tree") as mock_verified:
                self._cleanup_active_dispatch({"proc": reaped, "job": None, "token": "tok-reaped",
                                               "reviewer_pid_file": None})
                mock_kt.assert_not_called()
                mock_verified.assert_called_once_with([], "tok-reaped")

        # 5. Template and SDK installed copy parity when running inside Conclave-SDK (works from either depth).
        repo_root = next((p for p in Path(__file__).resolve().parents if (p / "forge.py").is_file()), None)
        if repo_root is not None:
            tmpl = repo_root / "kits/reviewer/templates/scripts/tests/test_review_dispatch.py"
            inst = repo_root / "scripts/tests/test_review_dispatch.py"
            if tmpl.is_file() and inst.is_file():
                self.assertEqual(tmpl.read_bytes(), inst.read_bytes(), "installed test_review_dispatch.py is out of sync")

    def test_a_reviewer_that_never_reads_a_large_prompt_still_times_out(self):
        # Larger than any pipe buffer: a blocking write here would hang past the timeout.
        self.prompt.write_text("Review this.\n" + "x" * 1_000_000, encoding="utf-8")
        started = time.monotonic()
        _, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--timeout", "3", codex="noread")
        self.assertLess(time.monotonic() - started, 20)
        self.assertEqual(summary["failover"], [{"reviewer": "sol", "reason": "timed out"}])

    def test_a_prompt_with_a_nul_byte_is_refused_before_any_reviewer_runs(self):
        self.prompt.write_text("Review this.\x00", encoding="utf-8")
        result, _ = self.dispatch("--writer", "claude", "--prompt", str(self.prompt))
        self.assertEqual(result.returncode, 2)
        self.assertIn("NUL byte", result.stderr)
        self.assertEqual(self.calls(), [])

    def assert_child_gone(self):
        """The child the fake reviewer recorded in FAKE_CHILD_PID is not running, within a short bounded wait. The
        child is ended at cleanup whatever the assertions did, so a failing run never leaves its sleeper behind."""
        pid_file = Path(self._tmp.name) / "child.pid"
        for _ in range(50):  # the file is written once the fake reviewer has started its child
            if pid_file.exists() and pid_file.read_text():
                break
            time.sleep(0.1)
        self.assertTrue(pid_file.exists(), "the fake reviewer never started its child")
        pid = int(pid_file.read_text())
        self.addCleanup(kill_pid, pid)
        for _ in range(50):
            if not pid_alive(pid):
                return
            time.sleep(0.1)
        self.fail("the reviewer's child process was still running")

    def test_a_reviewers_children_do_not_outlive_it(self):
        _, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), codex="orphan")
        self.assertEqual(summary["reviewer"], "sol")
        self.assert_child_gone()

    def test_a_reviewers_children_do_not_outlive_its_timeout(self):
        _, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--timeout", "5",
                                   codex="sleepchild")
        self.assertEqual(summary["failover"], [{"reviewer": "sol", "reason": "timed out"}])
        self.assert_child_gone()

    def test_a_reviewers_children_do_not_outlive_an_output_flood(self):
        _, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--timeout", "40",
                                   codex="floodchild")
        self.assertEqual(summary["failover"], [{"reviewer": "sol", "reason": "returned more than 2000000 bytes"}])
        self.assert_child_gone()

    def start_failure(self, step_function):
        """Run a reviewer that would start a child and hang, with `step_function` of the dispatcher failing: the
        reason names the step, the suspended reviewer is dead and reaped, no child exists, the job handle was ended
        exactly once, and the call returned promptly."""
        module = self.module()
        child_pid = Path(self._tmp.name) / "child.pid"
        code = ("import subprocess, sys, time; c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
                f"open({str(child_pid)!r}, 'w').write(str(c.pid)); time.sleep(60)")
        started, closed, processes = [], [], []
        real_popen, real_close = module.subprocess.Popen, module.close_windows_job

        def popen(*args, **kwargs):
            processes.append(real_popen(*args, **kwargs))
            self.addCleanup(kill_pid, processes[-1].pid)
            return processes[-1]

        def close(job):
            closed.append(job)
            real_close(job)

        with unittest.mock.patch.object(module, step_function, side_effect=OSError("injected failure")), \
                unittest.mock.patch.object(module.subprocess, "Popen", popen), \
                unittest.mock.patch.object(module, "close_windows_job", close):
            began = time.monotonic()
            result = module.run([sys.executable, "-c", code], None, 30, [Path(self._tmp.name) / "out.txt"])
            elapsed = time.monotonic() - began
        self.assertLess(elapsed, 10)
        self.assertEqual(result[0], None)
        self.assertEqual(len(closed), 0 if step_function == "create_windows_job" else 1, "the job is closed once")
        for process in processes:
            self.assertIsNotNone(process.returncode, "the suspended reviewer was not killed and reaped")
            self.assertFalse(pid_alive(process.pid))
        self.assertFalse(child_pid.exists(), "the reviewer ran far enough to start a child")
        return result[1]

    @unittest.skipUnless(os.name == "nt", "job objects are Windows only; POSIX uses a process group")
    def test_a_job_that_cannot_be_created_is_no_review(self):
        self.assertEqual(self.start_failure("create_windows_job"),
                         "could not start: create job: injected failure")

    @unittest.skipUnless(os.name == "nt", "job objects are Windows only; POSIX uses a process group")
    def test_a_job_that_cannot_be_configured_is_no_review(self):
        self.assertEqual(self.start_failure("configure_windows_job"),
                         "could not start: configure job: injected failure")

    @unittest.skipUnless(os.name == "nt", "job objects are Windows only; POSIX uses a process group")
    def test_a_reviewer_that_cannot_be_assigned_to_the_job_is_no_review(self):
        self.assertEqual(self.start_failure("assign_windows_job"),
                         "could not start: assign to job: injected failure")

    @unittest.skipUnless(os.name == "nt", "job objects are Windows only; POSIX uses a process group")
    def test_a_reviewer_that_cannot_be_resumed_is_no_review(self):
        self.assertEqual(self.start_failure("resume_windows_process"),
                         "could not start: resume: injected failure")

    @unittest.skipUnless(os.name == "nt", "job objects are Windows only; POSIX uses a process group")
    def test_each_job_step_that_fails_is_exit_1_through_the_dispatchers_entry_point(self):
        # Completion review of D00 T01 §6: the tests above call run() itself. The same four failures through main(),
        # as a writer meets them: exit 1, a summary with no reviewer, the step named in the reason.
        module = self.module()
        environment = {"PATH": f"{self.bin}{os.pathsep}{Path(sys.executable).parent}", "FAKE_LOG": str(self.log),
                       "PATHEXT": ".CMD;.EXE", "CONCLAVE_WRITER_MODEL": "claude-opus-4-6",
                       **{var: str(self.scratch) for var in ("TMP", "TEMP", "TMPDIR")}}
        for function, step in (("create_windows_job", "create job"), ("configure_windows_job", "configure job"),
                               ("assign_windows_job", "assign to job"), ("resume_windows_process", "resume")):
            with self.subTest(step=step):
                printed = io.StringIO()
                with unittest.mock.patch.object(module, function, side_effect=OSError("injected failure")), \
                        unittest.mock.patch.dict(os.environ, environment), contextlib.redirect_stdout(printed):
                    code = module.main(["--writer", "claude", "--writer-model", "claude-opus-4-6",
                                        "--prompt", str(self.prompt), "--pin",
                                        str(self.repo / ".conclave/reviewers.toml")])
                summary = json.loads(printed.getvalue())
                self.assertEqual(code, 1)
                self.assertIsNone(summary["reviewer"])
                self.assertEqual(summary["failover"],
                                 [{"reviewer": "sol", "reason": f"could not start: {step}: injected failure"}])
        self.assertEqual(self.calls(), [], "no reviewer may have run")

    def test_the_prompt_never_reaches_the_command_line(self):
        # A Windows .cmd shim re-parses its arguments through cmd.exe, so prose there could become commands.
        argv, stdin = self.module().command({"cli": "codex", "model": "gpt-6.1-sol", "effort": "xhigh"},
                                            "C:/tools/codex.cmd", "x & del *", Path("C:/p.md"), Path("o"), 60)
        self.assertEqual(argv[-1], "-")
        self.assertEqual(stdin, "x & del *")
        self.assertEqual(argv[argv.index("-o") + 1], "o")

    def test_a_reviewer_that_cannot_start_is_no_review(self):
        # Installed, but not a program the system can start, so the launch itself fails.
        self.codex.unlink()
        if os.name == "nt":
            # A real program with execute denied: CreateProcess refuses it at once. A file that is not a valid image
            # would be run as a 16-bit program instead, and Windows blocks the launch on a modal "Unsupported 16-Bit
            # Application" dialog until someone dismisses it.
            target = self.bin / "codex.exe"
            shutil.copyfile(Path(os.environ["SystemRoot"]) / "System32" / "where.exe", target)
            subprocess.run(["icacls", str(target), "/deny", "*S-1-1-0:(X)"], capture_output=True, check=True)
        else:
            write_launcher(self.bin, "codex", "unused").write_text("#!/nonexistent/interpreter\n", encoding="utf-8")
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt))
        self.assertEqual(result.returncode, 1)
        self.assertTrue(summary["failover"][0]["reason"].startswith("could not start"), summary["failover"])

    def test_a_reviewer_without_an_effort_runs_with_no_effort_argument(self):
        # plan R10: effort is optional; the CLI's own configuration then decides, and nothing is recorded as run.
        pin = self.repo / ".conclave/reviewers.toml"
        pin.write_text(pin.read_text().replace('effort = "xhigh"\n', ''), encoding="utf-8")
        record = self.repo / "docs/reviews/no-effort.md"
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(record))
        self.assertEqual(result.returncode, 0, result.stderr)
        (call,) = self.calls()
        self.assertFalse([a for a in call["argv"] if "effort" in a], call["argv"])
        self.assertIsNone(summary["effort"])
        self.assertNotIn("- Effort:", record.read_text(encoding="utf-8"))
        module = self.module()
        for cli in ("codex", "claude"):
            argv, _ = module.command({"cli": cli, "model": "m"}, cli, "p", "p.md", "o.md", 60)
            self.assertFalse([a for a in argv if "effort" in a], argv)
            argv, _ = module.command({"cli": cli, "model": "m"}, cli, "p", "p.md", "o.md", 60, "low")
            self.assertTrue([a for a in argv if "effort" in a], argv)

    def test_a_review_that_cannot_be_saved_still_reaches_stdout(self):
        # Completion review of D00 T01 §2: a failed write lost the review. The findings folder is a file here, so the
        # write fails as a full disk or a read-only folder would.
        blocker = self.repo / "docs"
        blocker.write_text("not a folder\n", encoding="utf-8")
        for extra in ((), ("--kind", "completion", "--candidate", "a" * 40)):
            with self.subTest(kind=extra[:2]):
                result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record",
                                                str(blocker / "reviews" / "x.md"), *extra,
                                                **({"codex": "completion"} if extra else {}))
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertIn("could not be written", result.stderr)
                self.assertEqual(summary["reviewer"], "sol")
                self.assertTrue(summary["review"])
                self.assertIn(summary.get("recorded", summary.get("round")), (False, None))
        self.assertEqual(blocker.read_text(encoding="utf-8"), "not a folder\n")

    def test_a_prompt_that_is_not_utf8_is_refused_before_a_reviewer_runs(self):
        self.prompt.write_bytes(b"Review this \xff\xfe file.\n")
        result, _ = self.dispatch("--writer", "claude", "--prompt", str(self.prompt))
        self.assertEqual(result.returncode, 2)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("is not UTF-8 text", result.stderr)
        self.assertEqual(self.calls(), [])

    def test_a_scheduled_step_without_an_effort_passes_none_whatever_the_reviewers(self):
        # Round 1 of D00 T01 §1: the record must show what the schedule says, or the stamp's replay refuses it. A step
        # that sets no effort therefore runs with none, even when the reviewer has one of its own.
        pin = self.repo / ".conclave/reviewers.toml"
        pin.write_text(SCHEDULED_PIN.replace('[schedule.plan]\neffort = "medium"', "[schedule.plan]"),
                       encoding="utf-8")
        module = self.module()
        schedule = module.load_pin(pin)["schedule"]
        self.assertNotIn("effort", schedule["plan"])
        record = self.repo / "docs/reviews/plan-no-effort.md"
        result, summary = self.dispatch("--kind", "plan", "--candidate", "a" * 40, "--writer", "claude",
                                        "--prompt", str(self.prompt), "--record", str(record))
        self.assertEqual(result.returncode, 0, result.stderr)
        (call,) = self.calls()
        self.assertFalse([a for a in call["argv"] if "effort" in a], call["argv"])
        (entry,) = module.read_plans(record.read_text(encoding="utf-8"))
        expected = module.scheduled(schedule, "plan", [], False)
        self.assertEqual((entry["effort"], entry["lenses"]), (expected["effort"], expected["lenses"]))
        self.assertIsNone(summary["effort"])

    def test_a_non_integer_schema_version_is_refused(self):
        # TOML true is Python True and 1.0 == 1, so both passed a `!= 1` check and loaded.
        pin = self.repo / ".conclave/reviewers.toml"
        good = pin.read_text()
        for bad in ("schema_version = true", "schema_version = 1.0"):
            with self.subTest(bad=bad):
                pin.write_text(good.replace("schema_version = 1", bad), encoding="utf-8")
                result, _ = self.dispatch("--writer", "claude", "--prompt", str(self.prompt))
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("needs exactly schema_version = 1, [reviewers.*] and [routes]", result.stderr)
                self.assertEqual(self.calls(), [])

    def test_a_bad_pin_refuses_before_any_reviewer_runs(self):
        pin = self.repo / ".conclave/reviewers.toml"
        good = pin.read_text()
        for bad in bad_pins(good):
            with self.subTest(bad=bad[-60:]):
                self.assertNotEqual(bad, good, "the replacement must match the fixture, or the case tests nothing")
                pin.write_text(bad, encoding="utf-8")
                result, _ = self.dispatch("--writer", "claude", "--prompt", str(self.prompt))
                self.assertEqual(result.returncode, 2)
                self.assertEqual(self.calls(), [])
        pin.unlink()
        result, _ = self.dispatch("--writer", "claude", "--prompt", str(self.prompt))
        self.assertEqual(result.returncode, 2)
        self.assertIn("no reviewer pin", result.stderr)


    CANDIDATE = "0123456789abcdef0123456789abcdef01234567"

    def complete(self, record, *extra, **modes):
        return self.dispatch("--kind", "completion", "--candidate", self.CANDIDATE, "--writer", "claude", "--prompt",
                             str(self.prompt), "--record", str(record), *extra, **modes)

    def test_a_completion_review_is_recorded_as_its_own_section_and_not_counted_as_a_round(self):
        record = self.repo / "docs/reviews/00-workspace/D00-T01-s1.md"
        result, summary = self.complete(record, codex="completion")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((summary["kind"], summary["candidate"], summary["recorded"]),
                         ("completion", self.CANDIDATE, True))
        text = record.read_text(encoding="utf-8")
        self.assertIn("## Completion review: sol (`gpt-6.1-sol` via `codex`)\n", text)
        self.assertIn(f"\n- Candidate: {self.CANDIDATE}\n", text)
        self.assertNotRegex(text, r"(?m)^## Round 1:")
        # The first regular round after it is round 1, and the round quoted inside the completion review is not one.
        _, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(record))
        self.assertEqual(summary["round"], 1)
        module = self.module()
        found = module.read_findings(record.read_bytes().decode("utf-8"))
        self.assertEqual([r["number"] for r in found["rounds"]], [1])
        (completion,) = found["completions"]
        self.assertEqual((completion["reviewer"], completion["model"], completion["candidate"], completion["writer"]),
                         ("sol", "gpt-6.1-sol", self.CANDIDATE, "claude"))
        self.assertTrue(completion["review"].endswith("COMPLETION: gaps"))
        _, listing = self.dispatch("--list-rounds", "--json")
        (entry,) = listing["records"]
        self.assertEqual(([r["number"] for r in entry["rounds"]], len(entry["completions"])), ([1], 1))

    def test_the_completion_review_is_one_pass(self):
        record = self.repo / "docs/reviews/c.md"
        # A pass that returned no review records `none` and may be followed by another pass.
        result, _ = self.complete(record, codex="fail")
        self.assertEqual(result.returncode, 1)
        self.assertIn("## Completion review: none\n", record.read_text(encoding="utf-8"))
        result, _ = self.complete(record, codex="completionblocked")
        self.assertEqual(result.returncode, 1, "COMPLETION: blocked is not a review")
        result, _ = self.complete(record, codex="completion")
        self.assertEqual(result.returncode, 0, result.stderr)
        before = record.read_bytes()
        result, summary = self.complete(record, codex="completion")
        self.assertEqual(result.returncode, 2)
        self.assertIn("already holds a completion review", result.stderr)
        self.assertFalse(summary["recorded"])
        self.assertEqual(record.read_bytes(), before, "a second completion review was appended")

    def test_a_completion_review_needs_a_full_candidate_and_a_round_may_name_one(self):
        for candidate in (None, "abc1234", self.CANDIDATE.upper(), self.CANDIDATE + "0"):
            with self.subTest(candidate=candidate):
                args = ["--kind", "completion", "--writer", "claude", "--prompt", str(self.prompt)]
                result, _ = self.dispatch(*args, *(["--candidate", candidate] if candidate else []))
                self.assertEqual(result.returncode, 2)
                self.assertIn("--kind completion needs --candidate", result.stderr)
        # A round may name the commit it reviewed, recorded as its Candidate line; a malformed one is refused.
        result, _ = self.dispatch("--candidate", "abc1234", "--writer", "claude", "--prompt", str(self.prompt))
        self.assertEqual(result.returncode, 2)
        self.assertIn("--candidate must be the full 40-character commit", result.stderr)
        self.assertEqual(self.calls(), [])
        record = self.repo / "docs/reviews/with-candidate.md"
        result, summary = self.dispatch("--candidate", self.CANDIDATE, "--writer", "claude", "--prompt",
                                        str(self.prompt), "--record", str(record))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(summary["candidate"], self.CANDIDATE)
        (entry,) = self.module().read_rounds(record.read_text(encoding="utf-8"))
        self.assertEqual(entry["candidate"], self.CANDIDATE)

    def test_a_completion_review_edited_by_hand_is_unreadable(self):
        record = self.repo / "docs/reviews/c.md"
        self.complete(record, codex="completion")
        text = record.read_text(encoding="utf-8")
        module = self.module()
        self.assertIsNotNone(module.read_findings(text))
        for edited in (text.replace("COMPLETION: gaps", "COMPLETION: done"),  # same line count, digest differs
                       text.replace(f"- Candidate: {self.CANDIDATE}\n", ""),
                       text.replace(f"- Candidate: {self.CANDIDATE}", "- Candidate: abc1234"),
                       re.sub(r"- Digest: [0-9a-f]{16}\n", "", text)):
            with self.subTest(edited=edited[-60:]):
                self.assertNotEqual(edited, text)
                self.assertIsNone(module.read_findings(edited))
                self.assertIsNone(module.read_rounds(edited), "a broken completion review must not hide behind rounds")

    def test_the_writers_notes_after_a_completion_review_are_read_back(self):
        subprocess.run(["git", "init", "-q"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=self.repo, check=True)
        subprocess.run(["git", "config", "user.name", "T"], cwd=self.repo, check=True)
        (self.repo / "src.py").write_text("x = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "src.py"], cwd=self.repo, check=True)
        subprocess.run(["git", "commit", "-q", "-m", "seed"], cwd=self.repo, check=True)
        sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.repo, capture_output=True, text=True, check=True).stdout.strip()[:8]
        record = self.repo / "docs/reviews/c.md"
        self.complete(record, codex="completion")
        impl_line = f"- Implemented: gap 1, fixed ctrl-o, in {sha} at src.py:1; unittest -> 1 passed"
        filed_line = "- Filed: D02 T01 §9 (gap 2) because another section owns it"
        with open(record, "a", encoding="utf-8", newline="") as handle:
            handle.write(f"\n{impl_line}\n{filed_line}\n")
        self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(record), include_git=True)
        found = self.module().read_findings(record.read_bytes().decode("utf-8"))
        self.assertEqual(found["completions"][0]["notes"], [impl_line, filed_line])
        self.assertEqual([r["number"] for r in found["rounds"]], [1])


def bad_pins(good):
    """Every rule a parsable pin can break, each as one edit of the fixture, shared by the review and check tests."""
    mini = '\n[reviewers.mini]\ncli = "codex"\nmodel = "gpt-6-mini"\neffort = "low"\n'
    return (good.replace('effort = "xhigh"', 'effort = "extreme"'),
            good.replace('cli = "codex"', 'cli = "bash"'),
            # Antigravity requires a Google model (not gpt-*), and Claude Code cannot review its own family's work.
            good.replace('cli = "codex"', 'cli = "agy"'),
            good.replace('cli = "codex"', 'cli = "claude"'),
            good.replace('claude = ["sol"]', 'claude = ["opus"]'),
            good.replace('model = "gpt-6.1-sol"', 'model = "gpt-6.1-sol; rm -rf ~"'),
            good + '\n[extra]\nkey = 1\n',
            good.replace('claude = ["sol"]', 'claude = [["sol"]]'),
            good.replace('effort = "xhigh"', 'effort = "xhigh"\nsandbox = "workspace-write"'),
            # A fallback, an empty route, a name outside a list, an unknown writer and a same-family route.
            good.replace('claude = ["sol"]', 'claude = ["sol", "mini"]') + mini,
            good.replace('claude = ["sol"]', 'claude = []'),
            good.replace('claude = ["sol"]', 'claude = "sol"'),
            good + 'opus = ["sol"]\n',
            good + 'codex = ["sol"]\n')


SCHEDULED_PIN = FIXTURE_PIN + textwrap.dedent('''
    [schedule]
    severity_stop_after = 3

    [schedule.plan]
    effort = "medium"
    lenses = ["plan"]

    [schedule.completion]
    effort = "medium"

    [[schedule.rounds]]
    effort = "high"
    lenses = ["adversarial", "integration"]

    [[schedule.rounds]]
    effort = "medium"
    lenses = ["adversarial"]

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


class Schedule(Harness):
    """The pin's [schedule]: the dispatcher picks each pass's effort and lenses from the rounds already recorded."""

    def setUp(self):
        super().setUp()
        (self.repo / ".conclave/reviewers.toml").write_text(SCHEDULED_PIN, encoding="utf-8")
        self.findings = self.repo / "findings.md"

    def round(self, say="OVERALL: approve", *extra):
        self.log.unlink(missing_ok=True)
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record",
                                        str(self.findings), *extra, codex="say", say=say)
        self.assertIn(result.returncode, (0, 1), result.stderr)
        return summary, self.calls()

    def effort_of(self, call):
        return next(a.split("=", 1)[1] for a in call["argv"] if a.startswith("model_reasoning_effort="))

    def test_rounds_follow_the_fixed_list_then_rotate_one_lens_each(self):
        seen = []
        for _ in range(7):
            summary, (call,) = self.round()
            seen.append((summary["position"], self.effort_of(call), summary["lenses"]))
            self.assertIn("## Lenses for this pass", call["stdin"])
            for name in summary["lenses"]:
                self.assertIn(f"- `{name}`:", call["stdin"])
        self.assertEqual(seen, [(1, "high", ["adversarial", "integration"]), (2, "medium", ["adversarial"]),
                                (3, "low", ["adversarial"]), (4, "low", ["consistency"]), (5, "low", ["record"]),
                                (6, "low", ["consistency"]), (7, "low", ["record"])],
                         "without --surface the rotation skips the design lens")
        rounds = self.module().read_rounds(self.findings.read_text(encoding="utf-8"))
        self.assertEqual([(r["effort"], r["lenses"]) for r in rounds][:2],
                         [("high", ["adversarial", "integration"]), ("medium", ["adversarial"])])

    def test_surface_puts_design_in_the_rotation(self):
        lenses = [self.round("OVERALL: approve", "--surface")[0]["lenses"] for _ in range(6)]
        self.assertEqual(lenses[3:], [["consistency"], ["design"], ["record"]])

    def test_an_outage_round_does_not_move_the_position(self):
        self.round()
        self.log.unlink(missing_ok=True)
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record",
                                        str(self.findings), codex="fail")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(summary["position"], 2)
        summary, (call,) = self.round()
        self.assertEqual((summary["position"], summary["round"], self.effort_of(call)), (2, 3, "medium"))

    def test_a_self_review_or_a_reply_without_a_verdict_does_not_move_the_position(self):
        # scripts/lib/todo_graph.py stamp replays `scheduled`, so neither may count as a review, like an outage.
        module = self.module()
        schedule = module.load_pin(str(self.repo / ".conclave/reviewers.toml"))["schedule"]
        returned = {"reviewer": "astra", "cli": "codex", "writer": "claude", "effort": "high",
                    "review": "OVERALL: approve"}
        self.assertEqual(module.scheduled(schedule, "round", [returned, returned], False)["position"], 3)
        for own in ({"reviewer": "opus", "cli": "claude"}, {"reviewer": "x", "cli": "unknown"},
                    {"review": "1. The reply stopped before its verdict."}):
            with self.subTest(own=own):
                self.assertEqual(module.scheduled(schedule, "round", [returned, {**returned, **own}], False)
                                 ["position"], 2)

    def test_a_low_effort_p1_escalates_the_next_round(self):
        for _ in range(3):
            self.round()
        summary, _ = self.round("1. P1 calc.py:2 subtracts.\n\nHIGHEST: P1\nOVERALL: needs-attention")
        self.assertEqual((summary["position"], summary["escalated"]), (4, False))
        summary, (call,) = self.round()
        self.assertEqual((summary["position"], summary["escalated"], self.effort_of(call), summary["lenses"]),
                         (5, True, "medium", ["adversarial"]))
        self.assertIn("escalated after a low-effort round found a P1", call["stdin"])
        summary, (call,) = self.round()
        self.assertEqual((summary["escalated"], self.effort_of(call)), (False, "low"),
                         "a medium escalation that finds a P1 does not escalate again")

    def test_severity_stop_only_past_the_fixed_rounds_and_only_on_p3(self):
        p3 = "1. P3 calc.py:2 a name.\n\nHIGHEST: P3\nOVERALL: approve"
        stops = [self.round(p3)[0]["severity_stop"] for _ in range(4)]
        self.assertEqual(stops, [False, False, False, True])
        self.assertFalse(self.round("1. P2 calc.py:2.\n\nHIGHEST: P2\nOVERALL: needs-attention")[0]["severity_stop"])
        self.assertFalse(self.round("1. calc.py:2 untagged.\n\nOVERALL: needs-attention")[0]["severity_stop"],
                         "a round with no HIGHEST line never stops the loop")

    def test_severity_stop_from_round_one_at_zero(self):
        # The shipped pin's 0: the first round whose worst finding is P3 may end the loop.
        pin = self.repo / ".conclave/reviewers.toml"
        pin.write_text(pin.read_text(encoding="utf-8").replace("severity_stop_after = 3", "severity_stop_after = 0"),
                       encoding="utf-8")
        p3 = "1. P3 calc.py:2 a name.\n\nHIGHEST: P3\nOVERALL: approve"
        self.assertTrue(self.round(p3)[0]["severity_stop"])
        self.assertFalse(self.round("1. P2 calc.py:2.\n\nHIGHEST: P2\nOVERALL: needs-attention")[0]["severity_stop"])

    def test_an_unreadable_findings_file_is_refused_before_a_review_runs(self):
        self.findings.write_text("## Round one\n\nnot a record\n", encoding="utf-8")
        result, _ = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(self.findings))
        self.assertEqual(result.returncode, 2)
        self.assertIn("so no round was run", result.stderr)
        self.assertEqual(self.calls(), [], "no review is spent that could not be recorded")

    def test_the_plan_review_is_one_pass_recorded_with_its_lens(self):
        candidate = "a" * 40
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--kind", "plan",
                                        "--candidate", candidate, "--record", str(self.findings), codex="say",
                                        say="1. Ctrl+K reach: missing.\n\nPLAN: gaps\nOVERALL: needs-attention")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((summary["kind"], summary["effort"], summary["lenses"]), ("plan", "medium", ["plan"]))
        self.assertNotIn("position", summary)
        (call,) = self.calls()
        self.assertEqual(self.effort_of(call), "medium")
        self.assertIn("- `plan`:", call["stdin"])
        text = self.findings.read_text(encoding="utf-8")
        self.assertIn("## Plan review: sol (`gpt-6.1-sol` via `codex`)", text)
        (plan,) = self.module().read_plans(text)
        self.assertEqual((plan["candidate"], plan["lenses"], plan["effort"]), (candidate, ["plan"], "medium"))
        self.assertEqual(self.module().read_rounds(text), [], "a plan review is not a round")
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--kind", "plan",
                                        "--candidate", candidate, "--record", str(self.findings))
        self.assertEqual(result.returncode, 2)
        self.assertIn("already holds a plan review", result.stderr)
        summary, _ = self.round()
        self.assertEqual(summary["position"], 1, "the plan review does not move the round position")

    def test_a_plan_review_needs_a_full_candidate(self):
        for extra in ((), ("--candidate", "abc123")):
            with self.subTest(extra=extra):
                result, _ = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--kind", "plan", *extra)
                self.assertEqual(result.returncode, 2)
                self.assertIn("--kind plan needs --candidate", result.stderr)

    def test_the_completion_review_takes_its_scheduled_effort_and_no_lenses(self):
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--kind", "completion",
                                        "--candidate", "b" * 40, codex="say", say="COMPLETION: complete")
        self.assertEqual(result.returncode, 0, result.stderr)
        (call,) = self.calls()
        self.assertEqual(self.effort_of(call), "medium")
        self.assertNotIn("## Lenses for this pass", call["stdin"])
        self.assertEqual(call["stdin"], self.prompt.read_text().rstrip("\n") + self.module().review_pin.APPENDED_TO_EVERY_PASS)

    def test_a_pin_without_a_schedule_keeps_the_reviewers_effort_and_prompt(self):
        (self.repo / ".conclave/reviewers.toml").write_text(FIXTURE_PIN, encoding="utf-8")
        summary, (call,) = self.round()
        self.assertEqual(self.effort_of(call), "xhigh")
        self.assertEqual(call["stdin"], self.prompt.read_text().rstrip("\n") + self.module().review_pin.APPENDED_TO_EVERY_PASS)
        self.assertNotIn("position", summary)

    def test_check_pin_reports_the_schedule(self):
        result, summary = self.dispatch("--check-pin", "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(summary["schedule"]["severity_stop_after"], 3)

    def test_a_malformed_schedule_refuses_every_dispatch(self):
        module = self.module()
        good = tomllib.loads(SCHEDULED_PIN)["schedule"]
        bad = {
            "unknown lens": {**good, "plan": {"effort": "medium", "lenses": ["vibes"]}},
            "bad effort": {**good, "completion": {"effort": "extreme"}},
            "completion lenses": {**good, "completion": {"effort": "medium", "lenses": ["plan"]}},
            "no rounds": {**good, "rounds": []},
            "duplicate lens": {**good, "rotation": {"effort": "low", "lenses": ["record", "record"]}},
            "missing key": {k: v for k, v in good.items() if k != "escalation"},
            "unknown key": {**good, "extra": 1},
            "stop negative": {**good, "severity_stop_after": -1},
            "stop past cap": {**good, "severity_stop_after": 34},
            "stop bool": {**good, "severity_stop_after": True},
        }
        module.check_schedule(good, ["codex"])
        for name, schedule in bad.items():
            with self.subTest(name), self.assertRaises(module.Refused):
                module.check_schedule(schedule, ["codex"])
        broken = SCHEDULED_PIN.replace('lenses = ["plan"]', 'lenses = ["vibes"]')
        (self.repo / ".conclave/reviewers.toml").write_text(broken, encoding="utf-8")
        result, _ = self.dispatch("--writer", "claude", "--prompt", str(self.prompt))
        self.assertEqual(result.returncode, 2)
        self.assertIn("[schedule] plan", result.stderr)
        self.assertEqual(self.calls(), [])


class SilentReviewer(Harness):
    """A reviewer that prints no review but says why on stderr: its words are the recorded reason (D00 T02 §1)."""

    def test_the_reason_carries_the_cli_s_own_first_stderr_line(self):
        fake = Path(self._tmp.name) / "fake_cli.py"
        fake.write_text("import sys\nsys.stderr.write('\\njetski: no output produced: a tool was auto-denied.\\nmore\\n')\n",
                        encoding="utf-8")
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt))
        self.assertEqual(result.returncode, 1)
        self.assertEqual(summary["failover"][0]["reason"],
                         "returned no review: jetski: no output produced: a tool was auto-denied.")

    def test_a_silent_reviewer_with_nothing_on_stderr_is_still_no_review(self):
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), codex="empty")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(summary["failover"][0]["reason"], "returned no review")


class MultiCli(Harness):
    """The Antigravity and Claude Code reviewers: each writer family is reviewed by another family, read-only."""

    PIN = textwrap.dedent('''    schema_version = 1

        [reviewers.astra]
        cli = "codex"
        model = "gpt-6.2-astra"
        effort = "medium"

        [reviewers.gemini]
        cli = "agy"
        model = "gemini-4-argon-high"

        [reviewers.sonnet]
        cli = "claude"
        model = "claude-sonnet-5-5"
        effort = "high"

        [routes]
        claude = ["astra"]
        codex = ["gemini"]
        gemini = ["sonnet"]
    ''')

    def setUp(self):
        super().setUp()
        (self.repo / ".conclave/reviewers.toml").write_text(self.PIN, encoding="utf-8")

    def test_gemini_runs_sandboxed_under_deny_rules_with_the_prompt_as_the_p_value(self):
        result, summary = self.dispatch("--writer", "codex", "--prompt", str(self.prompt))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((summary["reviewer"], summary["model"], summary["effort"]), ("gemini", "gemini-4-argon-high", None))
        self.assertIn("(agy)", summary["review"])
        (call,) = self.calls()
        self.assertEqual(call["cli"], "agy")
        self.assertIn("--sandbox", call["argv"])
        # Never plan mode: headless plan mode refuses every shell command, so the reviewer could read no commit
        # (D00 T02 §1, measured on agy 1.5.8). Read-only comes from the sandbox and the session's deny rules.
        self.assertNotIn("--mode", call["argv"])
        self.assertNotIn("--dangerously-skip-permissions", call["argv"])
        self.assertEqual(json.loads(call["settings"]),
                         {"permissions": {"deny": ["write_file(*)", "edit_file(*)", "mcp(*)"]}})
        self.assertFalse(Path(call["argv"][call["argv"].index("--settings") + 1]).exists(), "the settings file is scratch")
        expected_prompt = self.prompt.read_text().rstrip("\n") + self.module().review_pin.APPENDED_TO_EVERY_PASS
        if os.name == "nt":
            # The fake is a .cmd shim on Windows, so the prompt must arrive by file, never as argument text.
            self.assertTrue(call["argv"][-1].startswith("-p=Follow the review instructions in the file "))
            self.assertEqual(call["from_file"], expected_prompt)
        else:
            self.assertEqual(call["argv"][-1], "-p=" + expected_prompt)

    def test_sonnet_reviews_gemini_work_in_plan_mode(self):
        result, summary = self.dispatch("--writer", "gemini", "--prompt", str(self.prompt))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(summary["reviewer"], "sonnet")
        self.assertIn("(claude)", summary["review"])
        (call,) = self.calls()
        self.assertEqual(call["argv"][call["argv"].index("--permission-mode") + 1], "plan")
        self.assertEqual(call["argv"][call["argv"].index("--model") + 1], "claude-sonnet-5-5")
        self.assertEqual(call["argv"][call["argv"].index("--effort") + 1], "high")
        self.assertEqual(call["stdin"], self.prompt.read_text().rstrip("\n") + self.module().review_pin.APPENDED_TO_EVERY_PASS)

    def test_a_large_prompt_reaches_gemini_by_file(self):
        self.prompt.write_text("x" * 150_000, encoding="utf-8")
        self.dispatch("--writer", "codex", "--prompt", str(self.prompt))
        (call,) = self.calls()
        self.assertTrue(call["argv"][-1].startswith("-p=Follow the review instructions in the file "))
        self.assertEqual(call["from_file"], ("x" * 150_000) + self.module().review_pin.APPENDED_TO_EVERY_PASS)

    def test_a_windows_shim_never_gets_prompt_text_in_its_arguments(self):
        reviewer = {"cli": "agy", "model": "gemini-4-argon-high"}
        argv, stdin = self.module().command(reviewer, "C:/tools/agy.cmd", "x & del *", Path("C:/p.md"), Path("o"), 60)
        self.assertEqual(argv[-1], f"-p=Follow the review instructions in the file {Path('C:/p.md')} exactly. "
                                   "Do not modify any file.")
        self.assertIsNone(stdin)
        argv, _ = self.module().command(reviewer, "/usr/bin/agy", "short prompt", Path("/p.md"), Path("o"), 60)
        self.assertEqual(argv[-1], "-p=short prompt")

    def test_effort_reaches_claude_and_neon_but_never_orchestrator(self):
        module = self.module()
        claude = {"cli": "claude", "model": "claude-sonnet-5-5", "effort": "high"}
        argv, _ = module.command(claude, "/usr/bin/claude", "p", Path("/p.md"), Path("o"), 60, "low")
        self.assertEqual(argv[argv.index("--effort") + 1], "low")
        neon = {"cli": "agy", "model": "gemini-4-neon-medium"}
        argv, _ = module.command(neon, "/usr/bin/agy", "p", Path("/p.md"), Path("o"), 60, "high")
        self.assertIn("--effort=high", argv)
        argv, _ = module.command(neon, "/usr/bin/agy", "p", Path("/p.md"), Path("o"), 60, None)
        self.assertFalse([a for a in argv if a.startswith("--effort")])
        orch = {"cli": "agy", "model": "gemini-pro-orchestrator"}
        argv, _ = module.command(orch, "/usr/bin/agy", "p", Path("/p.md"), Path("o"), 60, "low")
        self.assertFalse([a for a in argv if a.startswith("--effort")])

    def test_unscheduled_neon_dispatches_explicit_effort_and_records_it(self):
        pin = self.repo / ".conclave/reviewers.toml"
        pin.write_text(
            'schema_version = 1\n\n[reviewers.neon]\ncli = "agy"\nmodel = "gemini-4-neon-medium"\neffort = "high"\n'
            '\n[routes]\nclaude = ["neon"]\n',
            encoding="utf-8",
        )
        record = self.repo / "docs/reviews/neon-effort.md"
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(record),
                                        agy="say", say="Checked.\nOVERALL: approve")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((summary["cli"], summary["model"], summary["effort"]), ("agy", "gemini-4-neon-medium", "high"))
        self.assertIn("--effort=high", self.calls()[-1]["argv"])
        _, listing = self.dispatch("--list-rounds", "--json")
        listed = listing["records"][0]["rounds"][0]
        self.assertEqual(listed["effort"], "high")

        # Omitting effort sends no --effort flag and records None.
        pin.write_text(
            'schema_version = 1\n\n[reviewers.neon]\ncli = "agy"\nmodel = "gemini-4-neon-medium"\n'
            '\n[routes]\nclaude = ["neon"]\n',
            encoding="utf-8",
        )
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(record),
                                        agy="say", say="Checked.\nOVERALL: approve")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIsNone(summary["effort"])
        self.assertFalse([a for a in self.calls()[-1]["argv"] if a.startswith("--effort")])

        # Effort-free Orchestrator pin still runs and passes no --effort flag.
        pin.write_text(
            'schema_version = 1\n\n[reviewers.orch]\ncli = "agy"\nmodel = "gemini-pro-orchestrator"\n'
            '\n[routes]\nclaude = ["orch"]\n',
            encoding="utf-8",
        )
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), "--record", str(record),
                                        agy="say", say="Checked.\nOVERALL: approve")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIsNone(summary["effort"])
        self.assertFalse([a for a in self.calls()[-1]["argv"] if a.startswith("--effort")])

    def test_a_schedule_is_checked_against_every_effort_taking_cli(self):
        module = self.module()
        schedule = {"severity_stop_after": 0, "plan": {"effort": "max", "lenses": ["plan"]},
                    "completion": {"effort": "medium"}, "rounds": [{"effort": "high", "lenses": ["adversarial"]}],
                    "rotation": {"effort": "low", "lenses": ["quality"]},
                    "escalation": {"effort": "medium", "lenses": ["adversarial"]}}
        module.check_schedule(schedule, {"claude", "agy"})
        with self.assertRaises(module.Refused):
            module.check_schedule(schedule, {"codex", "agy"})


class Fallback(MultiCli):
    """The pin's [fallback] reviews a pass only when the writer's own reviewer returned none."""

    PIN = MultiCli.PIN.replace('gemini = ["sonnet"]', 'agy = ["sonnet"]') \
        + '\n[fallback]\ncli = "agy"\nmodel = "gemini-4-neon-high"\n'

    def test_the_fallback_reviews_when_the_routed_reviewer_returns_none(self):
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), codex="fail")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((summary["reviewer"], summary["model"]), ("fallback", "gemini-4-neon-high"))
        self.assertEqual([f["reviewer"] for f in summary["failover"]], ["astra"])
        self.assertEqual([c["cli"] for c in self.calls()], ["codex", "agy"])

    def test_both_failing_is_no_review_and_names_both(self):
        result, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), codex="fail", agy="fail")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIsNone(summary["reviewer"])
        self.assertEqual([f["reviewer"] for f in summary["failover"]], ["astra", "fallback"])
        self.assertEqual([c["cli"] for c in self.calls()], ["codex", "agy"])

    def test_a_fallback_of_the_writer_s_own_family_is_not_used(self):
        result, summary = self.dispatch("--writer", "agy", "--prompt", str(self.prompt), claude="fail")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual([f["reviewer"] for f in summary["failover"]], ["sonnet"])
        self.assertEqual([c["cli"] for c in self.calls()], ["claude"])

    def test_an_incomplete_three_pass_reply_does_not_call_the_fallback(self):
        schedule = textwrap.dedent('''
            [schedule]
            policy = "three-pass"
            plan = { effort = "medium", lenses = ["plan"] }
            rounds = [{ effort = "medium", lenses = ["adversarial"] }]
            completion = { effort = "medium", lenses = ["record"] }
            reconciliation = { effort = "medium", lenses = ["record"] }
        ''')
        (self.repo / ".conclave/reviewers.toml").write_text(self.PIN + schedule, encoding="utf-8")
        result, summary = self.dispatch("--kind", "round", "--writer", "claude", "--prompt", str(self.prompt),
                                        codex="say", say="Looks fine.\nOVERALL: approve")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("incomplete", summary)
        self.assertEqual([f["reviewer"] for f in summary["failover"]], ["astra"])
        self.assertEqual([c["cli"] for c in self.calls()], ["codex"])


class SeverityRubricDispatch(Harness):
    """Every dispatched pass receives review_pin.SEVERITY_RUBRIC (D00 T01 §11) and review_pin.FINDING_LABEL (D00 T05 §1)
    once each, regardless of schedule, pass kind or lens list."""

    CANDIDATE = "a" * 40

    THREE_PASS_LENSLESS_COMPLETION = FIXTURE_PIN + textwrap.dedent('''
        [schedule]
        policy = "three-pass"
        pass_cap = 10
        blocking = ["P1", "P2"]

        [schedule.plan]
        effort = "medium"
        lenses = ["plan"]

        [[schedule.rounds]]
        effort = "medium"
        lenses = ["adversarial"]

        [schedule.completion]
        effort = "low"

        [schedule.reconciliation]
        effort = "low"
        lenses = ["plan-delivery", "record"]
    ''')

    def _rubric(self):
        return self.module().review_pin.SEVERITY_RUBRIC.strip()

    def test_unscheduled_and_lensless_rotation_and_three_pass_passes_receive_rubric_once(self):
        rubric = self._rubric()
        label = self.module().review_pin.FINDING_LABEL.strip()
        # 1. Unscheduled pin (no [schedule]).
        (self.repo / ".conclave/reviewers.toml").write_text(FIXTURE_PIN, encoding="utf-8")
        self.log.unlink(missing_ok=True)
        res, summary = self.dispatch("--writer", "claude", "--prompt", str(self.prompt),
                                     "--record", str(self.repo / "unscheduled.md"),
                                     codex="say", say="HIGHEST: none\nOVERALL: approve")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(summary["review"].splitlines()[-1], "OVERALL: approve")
        (call,) = self.calls()
        self.assertEqual((call["stdin"].count(rubric), call["stdin"].count(label)), (1, 1))

        # 2. Rotation pin: lensless completion, plan, and round.
        (self.repo / ".conclave/reviewers.toml").write_text(SCHEDULED_PIN, encoding="utf-8")
        rot_rec = self.repo / "rotation.md"
        for kind, extra, reply in (
            ("plan", ["--candidate", self.CANDIDATE], "HIGHEST: none\nPLAN: complete\nOVERALL: approve"),
            ("completion", ["--candidate", self.CANDIDATE], "HIGHEST: none\nCOMPLETION: complete"),
            ("round", [], "HIGHEST: none\nOVERALL: approve"),
        ):
            with self.subTest(schedule="rotation", kind=kind):
                self.log.unlink(missing_ok=True)
                res, summary = self.dispatch("--kind", kind, "--writer", "claude", "--prompt", str(self.prompt),
                                             "--record", str(rot_rec), *extra, codex="say", say=reply)
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(summary["review"].splitlines()[-1], reply.splitlines()[-1])
                (call,) = self.calls()
                self.assertEqual((call["stdin"].count(rubric), call["stdin"].count(label)), (1, 1))

        # 3. Three-pass pin with lensless completion: plan, round, completion (gaps), and reconciliation (contested grade -> P3).
        (self.repo / ".conclave/reviewers.toml").write_text(self.THREE_PASS_LENSLESS_COMPLETION, encoding="utf-8")
        tp_rec = self.repo / "three-pass.md"
        for kind, reply in (
            ("plan", "LENS plan: clean\nHIGHEST: none\nPLAN: complete\nOVERALL: approve"),
            ("round", "LENS adversarial: clean\nHIGHEST: none\nOVERALL: approve"),
            ("completion", "1. P2 missing path\nHIGHEST: P2\nCOMPLETION: gaps"),
        ):
            with self.subTest(schedule="three-pass", kind=kind):
                self.log.unlink(missing_ok=True)
                res, summary = self.dispatch("--kind", kind, "--candidate", self.CANDIDATE,
                                             "--writer", "claude", "--prompt", str(self.prompt),
                                             "--record", str(tp_rec), codex="say", say=reply)
                self.assertEqual(res.returncode, 0, res.stderr)
                (call,) = self.calls()
                self.assertEqual((call["stdin"].count(rubric), call["stdin"].count(label)), (1, 1))
        # Fill the real production reconciliation-review-prompt.md and have the stub read the findings file on disk
        # for both a named-path finding (retains P2, blocking=True) and a pathless Writer-note dispute (P3, blocking=False).
        (self.repo / "docs").mkdir(exist_ok=True)
        (self.repo / "scripts").mkdir(exist_ok=True)
        shutil.copyfile(SCRIPTS.parent / "docs" / "reconciliation-review-prompt.md",
                        self.repo / "docs" / "reconciliation-review-prompt.md")
        for helper in ("review-prompt.py", "review_pin.py", "review_layout.py"):
            if (SCRIPTS / helper).is_file():
                shutil.copyfile(SCRIPTS / helper, self.repo / "scripts" / helper)
        gates_file = self.repo / "gates.txt"
        gates_file.write_text("OK\n", encoding="utf-8")
        for label, note_line, want_grade, want_blocking in (
            ("named_path_retains_p2", "Path: real user action reproduces crash.", "P2", True),
            ("pathless_dispute_regrades_p3", "Finding 1 has no real Path:; request re-grade.", "P3", False),
        ):
            with self.subTest(regrade=label):
                case_rec = self.repo / f"three-pass-{label}.md"
                shutil.copyfile(tp_rec, case_rec)
                with open(case_rec, "a", encoding="utf-8", newline="") as fh:
                    fh.write(f"\n## Writer note: contested grade\n\n- {note_line}\n")
                filled_prompt = self.repo / f"reconcile-{label}.md"
                filled = subprocess.run(
                    [sys.executable, "-B", str(self.repo / "scripts" / "review-prompt.py"), "--kind", "reconciliation",
                     "--candidate", self.CANDIDATE, "--failed", self.CANDIDATE, "--ref", "D00 T01 §11",
                     "--fidelity", "none (Surface: no)",
                     "--findings", case_rec.name, "--gates", str(gates_file), "--governing", "AGENTS.md",
                     "--out", str(filled_prompt)],
                    cwd=self.repo, capture_output=True, text=True, timeout=60,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                self.assertEqual(filled.returncode, 0, filled.stderr)
                self.log.unlink(missing_ok=True)
                res, summary = self.dispatch(
                    "--kind", "reconciliation", "--candidate", self.CANDIDATE, "--writer", "claude",
                    "--prompt", str(filled_prompt), "--record", str(case_rec), codex="regrade",
                )
                self.assertEqual(res.returncode, 0, res.stderr)
                self.assertEqual(summary["highest"], want_grade)
                self.assertIs(summary["blocking"], want_blocking)
                (call,) = self.calls()
                self.assertEqual((call["stdin"].count(rubric), call["stdin"].count(label)), (1, 1))
                self.assertIn(case_rec.name, call["stdin"])


class RepositoryPin(unittest.TestCase):
    def test_the_repository_pin_loads_under_the_dispatchers_rules(self):
        spec = importlib.util.spec_from_file_location("dispatch_pin_check", SCRIPTS / "review-dispatch.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        pin = module.load_pin(REPO_PIN)
        self.assertTrue(pin["routes"], "the repository pin routes no writer")

    def test_the_pins_severity_stop_is_the_stamps_cutoff(self):
        # The dispatcher reports severity_stop from the pin and `stamp` re-checks it against SEVERITY_CUTOFF_ROUND: the
        # two numbers must agree, or the dispatcher would stop a loop the stamp then refuses. todo_graph ships in the
        # todo kit: installed beside this script in a project, or in the sibling kit inside Conclave-SDK.
        with open(REPO_PIN, "rb") as handle:
            if "severity_stop_after" not in tomllib.load(handle).get("schedule", {}):
                self.skipTest("the repository pin has no rotation [schedule]")
        # The sibling kit only exists when this file sits in Conclave-SDK's kits/reviewer/templates/scripts/tests.
        kits = SCRIPTS.parents[2] if len(SCRIPTS.parents) > 2 else SCRIPTS
        found = [path for path in (SCRIPTS / "lib" / "todo_graph.py",
                                   kits / "todo" / "templates" / "scripts" / "lib" / "todo_graph.py")
                 if path.is_file()]
        if not found:
            self.skipTest("the todo kit is not installed")
        spec = importlib.util.spec_from_file_location("todo_graph_cutoff", found[0])
        todo_graph = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = todo_graph
        try:
            spec.loader.exec_module(todo_graph)
        finally:
            del sys.modules[spec.name]
        with open(REPO_PIN, "rb") as handle:
            pin = tomllib.load(handle)
        self.assertEqual(pin["schedule"]["severity_stop_after"], todo_graph.SEVERITY_CUTOFF_ROUND)


class WriterModelTests(Harness):
    def test_refuses_missing_alias_moving_whitespace_and_conflicts_before_starting_reviewer(self):
        # Missing flag and env.
        res, _ = self.dispatch("--writer", "claude", "--prompt", str(self.prompt), writer_model=None)
        self.assertEqual(res.returncode, 2)
        self.assertEqual(self.calls(), [])
        self.assertIn("--writer-model", res.stderr)

        # Explicit empty or invalid flag even when CONCLAVE_WRITER_MODEL is valid.
        for bad in ("", "opus", "opus[1m]", "sonnet[1m]", "claude-opus-latest[1m]", "gpt-latest",
                    "claude-opus-4-6!", "claude-opus-4-6 ", "claude-opus-4-6\n"):
            res, _ = self.dispatch("--writer", "claude", "--writer-model", bad, "--prompt", str(self.prompt),
                                   env_writer_model="claude-opus-4-6")
            self.assertEqual(res.returncode, 2, f"expected refusal for {bad!r}")
            self.assertEqual(self.calls(), [], f"reviewer started for {bad!r}")

        # Conflicting flag and env.
        res, _ = self.dispatch("--writer", "claude", "--writer-model", "claude-opus-4-6",
                               "--prompt", str(self.prompt), env_writer_model="gemini-4-neon-medium")
        self.assertEqual(res.returncode, 2)
        self.assertEqual(self.calls(), [])
        self.assertIn("conflicts", res.stderr)

        # Read-only commands still succeed with no writer model.
        for ro_args in (("--check-pin",), ("--list-rounds",)):
            res, _ = self.dispatch(*ro_args, writer_model=None)
            self.assertEqual(res.returncode, 0, f"{ro_args} failed: {res.stderr}")

    def test_accepts_matching_and_digitless_orchestrator_and_round_trips_findings(self):
        rec = self.repo / "docs/reviews/wm.md"
        # Matching flag + env.
        res, summary = self.dispatch("--writer", "claude", "--writer-model", "claude-opus-4-6",
                                     "--prompt", str(self.prompt), "--record", str(rec),
                                     env_writer_model="claude-opus-4-6")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertEqual(summary["writer_model"], "claude-opus-4-6")

        # Digitless fixed model id (gemini-pro-orchestrator) and fixed model with context suffix accepted.
        res2, summary2 = self.dispatch("--writer", "claude", "--prompt", str(self.prompt),
                                       "--record", str(rec), env_writer_model="gemini-pro-orchestrator")
        self.assertEqual(res2.returncode, 0, res2.stderr)
        self.assertEqual(summary2["writer_model"], "gemini-pro-orchestrator")
        res3, summary3 = self.dispatch("--writer", "claude", "--writer-model", "claude-opus-4-6[1m]",
                                       "--prompt", str(self.prompt), "--record", str(rec), writer_model=None)
        self.assertEqual(res3.returncode, 0, res3.stderr)
        self.assertEqual(summary3["writer_model"], "claude-opus-4-6[1m]")

        mod = self.module()
        found = mod.read_findings(rec.read_text(encoding="utf-8"))
        self.assertIsNotNone(found)
        self.assertEqual([r["writer_model"] for r in found["rounds"]],
                         ["claude-opus-4-6", "gemini-pro-orchestrator", "claude-opus-4-6[1m]"])

        # Round-trip one-pass kinds (plan, completion, reconciliation) and reject duplicate/invalid Writer model lines.
        one = self.repo / "docs/reviews/one.md"
        sha = "a" * 40
        for kind in ("plan", "completion", "reconciliation"):
            mod.record_completion(one, {"writer": "claude", "writer_model": "claude-opus-4-6", "reviewer": "sol",
                                        "model": "gpt-6.1-sol", "cli": "codex", "effort": "medium", "failover": [],
                                        "review": "Clean.\nHIGHEST: none"}, "2026-12-01T10:00:00Z", sha, kind=kind)
        parsed = mod.read_findings(one.read_text(encoding="utf-8"))
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["plans"][0]["writer_model"], "claude-opus-4-6")
        self.assertEqual(parsed["completions"][0]["writer_model"], "claude-opus-4-6")
        self.assertEqual(parsed["reconciliations"][0]["writer_model"], "claude-opus-4-6")

        # Duplicate Writer model line or alias value must fail read_findings.
        dup = one.read_text(encoding="utf-8").replace(
            "- Writer model: claude-opus-4-6\n",
            "- Writer model: claude-opus-4-6\n- Writer model: claude-opus-4-6\n", 1,
        )
        self.assertIsNone(mod.read_findings(dup))
        bad_alias = one.read_text(encoding="utf-8").replace("- Writer model: claude-opus-4-6", "- Writer model: opus", 1)
        self.assertIsNone(mod.read_findings(bad_alias))


if __name__ == "__main__":
    unittest.main()
