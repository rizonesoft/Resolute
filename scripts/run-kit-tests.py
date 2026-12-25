"""Run installed kit tests in bounded, isolated processes."""
import argparse
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest


def windows_job():
    """Keep the only job handle in the worker, so even a crash ends its children."""
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    handle = wintypes.HANDLE(kernel.CreateJobObjectW(None, None))
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION starts with two LARGE_INTEGERs and LimitFlags.
    info = ctypes.create_string_buffer(144 if ctypes.sizeof(handle) == 8 else 112)
    ctypes.c_uint32.from_buffer(info, 16).value = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not (handle.value and kernel.SetInformationJobObject(handle, 9, info, len(info))
            and kernel.AssignProcessToJobObject(handle, wintypes.HANDLE(-1))):
        raise ctypes.WinError(ctypes.get_last_error())


def cases(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from cases(test)
        else:
            yield test


def worker(path, selection, report):
    if os.name == "nt":
        windows_job()
    # A project's test may import its own `scripts.x`: the project of the tests, which need not be this file's.
    sys.path.append(str((path if path.is_dir() else path.parent).resolve().parents[1]))
    if selection == "total":
        data = unittest.TestLoader().discover(str(path)).countTestCases()
    else:
        if not path.is_file():
            raise FileNotFoundError(path)
        suite = unittest.TestLoader().discover(str(path.parent), pattern=path.name)
        data = execute(suite, selection)
    tmp = report.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, report)


def execute(suite, selection):
    if selection == "discover":
        groups = []
        # Keep classes together except for the long chains of real tmux sessions.
        previous = None
        for index, test in enumerate(cases(suite)):
            if type(test) != previous or groups[-1][1] == 4:
                groups.append([index, 0])
            previous = type(test)
            groups[-1][1] += 1
        return suite.countTestCases(), groups
    count = suite.countTestCases()
    if selection != "all":
        start, count = map(int, selection.split(","))
        suite = unittest.TestSuite(list(cases(suite))[start:start + count])
    result = unittest.TextTestRunner().run(suite)
    return count, [result.testsRun, len(result.failures) + len(result.unexpectedSuccesses),
                   len(result.errors), len(result.skipped)]


def stop(proc):
    if os.name == "nt":
        proc.kill()
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    proc.wait()


def run(args, folder):
    root = Path(__file__).resolve().with_name("tests")
    files = args.files or list(root.glob("test*.py"))
    paths = sorted({p.resolve() for p in files},
                   key=lambda p: (p.name == "test_run.py", p.stat().st_size if p.is_file() else 0))
    pending = [(p, "discover" if p.name == "test_run.py" else "all") for p in paths]
    discovered = None
    if not args.files and files:
        pending.append((root, "total"))
    active = {}
    totals = [0, 0, 0, 0]
    expected = serial = 0
    interrupted = False

    def interrupt(*_):
        nonlocal interrupted
        interrupted = True

    # Defer cancellation until every newly launched group is registered for cleanup.
    signal.signal(signal.SIGINT, interrupt)
    signal.signal(signal.SIGTERM, interrupt)
    try:
        while (pending or active) and not interrupted:
            while pending and len(active) < args.jobs and not interrupted:
                path, selection = pending.pop()
                serial += 1
                report = folder / str(serial)
                log = report.with_suffix(".log")
                # Its own temporary folder, removed with it: tests that left theirs in /tmp filled a disk with 122 GB
                # by 2026-12-24 (Impossible OS).
                own = report.with_suffix(".d")
                own.mkdir()
                env = {**os.environ, "TMPDIR": str(own), "TEMP": str(own), "TMP": str(own)}
                with log.open("wb") as output:
                    proc = subprocess.Popen([sys.executable, "-u", __file__, "--worker", path, selection, report], env=env,
                                            stdout=output, stderr=subprocess.STDOUT, start_new_session=os.name != "nt",
                                            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0)
                active[proc] = (path, selection, report, log, time.monotonic() + args.timeout)
            for proc, (path, selection, report, log, deadline) in list(active.items()):
                running = proc.poll() is None
                if running and time.monotonic() < deadline:
                    continue
                stop(proc)
                del active[proc]
                shutil.rmtree(report.with_suffix(".d"), ignore_errors=True)
                problem = None
                if running or proc.returncode or not report.exists():
                    problem = "timeout" if running else f"worker crash (exit {proc.returncode})"
                    totals[2] += 1
                elif selection == "total":
                    discovered = json.loads(report.read_text(encoding="utf-8"))
                elif selection == "discover":
                    n, groups = json.loads(report.read_text(encoding="utf-8"))
                    expected += n
                    # Run full groups before the short tail of each class.
                    groups.sort(key=lambda group: group[1])
                    pending[0:0] = [(path, f"{i},{size}") for i, size in groups]
                else:
                    count, result = json.loads(report.read_text(encoding="utf-8"))
                    if selection == "all":
                        expected += count
                    totals = [a + b for a, b in zip(totals, result)]
                    if result[0] != count:
                        problem = f"count mismatch: discovered {count}, ran {result[0]}"
                        totals[2] += 1
                    elif result[1] or result[2]:
                        problem = "failed"
                if problem:
                    print(f"{path} ({selection}): {problem}", file=sys.stderr)
                    with log.open("r", encoding="utf-8", errors="replace") as stream:
                        for line in stream:
                            print(line, end="", file=sys.stderr)
            if active and (not pending or len(active) == args.jobs):
                time.sleep(0.025)
    finally:
        for proc in active:
            stop(proc)
    if discovered is not None:
        expected = discovered
    if totals[0] != expected:
        print(f"count mismatch: discovered {expected}, ran {totals[0]}", file=sys.stderr)
        if not totals[2]:
            totals[2] += 1
    if interrupted or (not expected and not totals[2]):
        print("Interrupted" if interrupted else "No tests found", file=sys.stderr)
        totals[2] += 1
    return totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="*", type=Path)
    parser.add_argument("--jobs", type=int, default=min(8, 2 * (os.cpu_count() or 1)))
    parser.add_argument("--timeout", type=float, default=900, help="seconds per process: a healthy file took 351 on a busy PC")
    args = parser.parse_args()
    if args.jobs < 1 or not 0 < args.timeout < float("inf"):
        parser.error("jobs and timeout must be positive and finite")
    start = time.monotonic()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        tests, failures, errors, skipped = run(args, Path(folder))
    print(f"{tests} tests run, {failures} failures, {errors} errors, {skipped} skipped, "
          f"{time.monotonic() - start:.2f} seconds")
    return int(bool(failures or errors or not tests))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--worker"]:
        worker(Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4]))
    else:
        sys.exit(main())
