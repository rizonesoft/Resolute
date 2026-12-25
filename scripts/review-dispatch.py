#!/usr/bin/env python3
"""Run one independent review round with the reviewer pinned in .conclave/reviewers.toml.

    python3 scripts/review-dispatch.py --writer claude --prompt review-prompt.md --record docs/reviews/x.md
    python3 scripts/review-dispatch.py --kind completion --candidate <40-char SHA> --writer claude \
        --prompt completion-prompt.md --record docs/reviews/x.md     the one-pass completion and excellence review
    python3 scripts/review-dispatch.py --check-pin [--json] [--pin <path>]     the pin's verdict; runs no reviewer
    python3 scripts/review-dispatch.py --list-rounds [--json] [--records <dir>]  recorded rounds; runs no reviewer

`--writer` is the agent whose work is under review (claude, codex or agy, with gemini as another name for agy, so a
route under either name serves both); its route in the pin names exactly one
reviewer, of a different model family, with no fallback unless the pin has a [fallback]. A reviewer that is not
installed, exits non-zero, times out, returns nothing, or ends its reply `OVERALL: blocked` (it could not reach the
candidate, for example a sandbox that cannot read the repository) returned no review, and the reason is recorded under
`failover`. The pin's [fallback] then reviews that pass, unless it is of the writer's own family (never for an
incomplete reply). When no review came back: exit 1, which never counts as approval, and no other reviewer runs. A
review that finds problems is still a review (exit 0).

`--check-pin` loads the pin with `load_pin`, the only place the rules live, and reports without running anything:
with `--json`, `{"ok": true, "schema_version", "reviewers", "routes", "schedule", "clis": {cli: on PATH}}` (the
`schedule` key only when the pin has one) and exit 0, or `{"ok": false, "error": "<the Refused message>"}` and exit 2;
without `--json`, `ok` or `refused: <message>`.

Reviewers run read-only in the repository root: Codex in its read-only sandbox, Antigravity inside its sandbox with
its file-writing and MCP tools denied by session-only settings (never plan mode, which refuses it every command),
Claude Code in plan mode. The script prints a JSON summary; `--record` also appends a `## Round N` section to
the findings file with an atomic write, and writes nothing (exit 2, the summary still printed) to a findings file it
cannot read back. Works the same from PowerShell and from WSL. Stdlib only.

`--kind completion` runs the one-pass completion and excellence review (`docs/completion-review-prompt.md`) on the
built section before its regular rounds. With `--record` it appends a `## Completion review` section naming the
reviewer, its model and the `--candidate` commit instead of a `## Round N` section, and it is not counted as a round.
A findings file holds one returned completion review: a second is refused (exit 2) and nothing is appended, while a
pass that returned no review (`## Completion review: none`) may be followed by another.

`--kind plan` runs the one-pass plan review (`docs/plan-review-prompt.md`) on the section as written, before the build:
it asks whether building the section exactly as planned produces a 100% complete feature. It is recorded as a
`## Plan review` section with the same one-pass rule, and it is not counted as a round.

When the pin has a `[schedule]`, the dispatcher owns each pass's effort and lenses: the
plan and completion passes take their scheduled effort, and a round's place in `[[schedule.rounds]]` comes from the
rounds that returned a review already recorded in the `--record` file. Rounds past that list rotate one lens per round
through `[schedule.rotation]` (the design lens only with `--surface`), and a low-effort round whose review reads
`HIGHEST: P1` is followed by the `[schedule.escalation]` step. The scheduled lenses are appended to the prompt and
recorded on an `- Lenses:` line. The JSON summary carries `position`, `escalated` and `severity_stop` (true when a
returned round past `severity_stop_after` reads `HIGHEST: P3`: the loop may stop there; with 0, from round 1).

With `policy = "three-pass"` in the pin's `[schedule]` a section takes one plan review before the build, one round
after it, one completion review of the final candidate, and then `--kind reconciliation`
(`docs/reconciliation-review-prompt.md`) only after a completion that returned gaps, again after each reconciliation
that returned gaps. For a findings file named for a section (`<receipts>/<NN-domain>/D<NN>-T<NN>-s<N>.md`, `<receipts>` being `todo/plan.json`'s `layout.receipts`, `docs/reviews` by default) that
order is checked before a reviewer runs, each candidate must be a commit descending from the pass before, and a
reconciliation is refused once the section has spent its `pass_cap` returned passes, after `no_progress_cap`
reconciliations in a row with no less severe a worst finding, after a pass that reports one stamp-holding finding
open in `recurrence_cap` passes (its `RECURRING:` line, backed by the earlier passes its mark cites), and after a pass
whose worst finding is below the pin's `blocking` levels. A three-pass section runs under the pin committed at its plan review's candidate, schedule
and route both; when that three-pass pin no longer loads the pass is refused, never run under the working tree's,
and a plan review is refused while the working tree's three-pass pin is not committed at its candidate. A rotation
section follows the working tree's pin as it always did, with one exception that keeps it on the rules it began
under: once the working tree's pin has become three-pass, it finishes under the rotation pin committed at its plan
review's candidate, and is refused when that commit holds no pin.

Under three-pass every scheduled lens is appended with its question and owes one line `LENS <name>: clean` or
`LENS <name>: findings`. A reply missing a lens line, its `HIGHEST:` line or the final verdict lines of its kind, or
one that ends complete while declaring a severity that holds the stamp, is recorded with no
reviewer (`## Round N: none`, the reason on its `- Skipped:` line, its text kept), exits 1 and never counts as a pass;
the JSON summary names the lenses in `incomplete`. A `[[schedule.conditional]]` entry's lenses join a pass when a file
changed between the plan review's candidate and the pass's candidate starts with one of its paths; a plan review, and
a review outside a section, take the files from `--paths`. The summary of a returned three-pass review carries
`highest` and `blocking` (whether that severity holds the stamp).
"""
import argparse
import unicodedata
import atexit
import contextlib
import ctypes
from datetime import datetime, timezone
import hashlib
import html
import importlib.util
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import unicodedata
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
# The dispatcher writes only the findings file it is asked to record into, never a bytecode cache in the checkout.
sys.dont_write_bytecode = True


def _load_beside(name):
    """scripts/<name>.py, loaded from this file's own folder by path: the dispatcher is itself loaded by path (its
    name is not importable), and nothing on sys.path decides which copy runs."""
    path = Path(__file__).resolve().with_name(f"{name}.py")
    if not path.is_file():
        sys.exit(f"review-dispatch: {path} is missing; the reviewer kit installs it beside this script")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_review_pin():
    """scripts/review_pin.py, the one place the pin's rules live."""
    return _load_beside("review_pin")


review_pin = _load_review_pin()
review_layout = _load_beside("review_layout")  # the findings folder, todo/plan.json's layout.receipts
# The pin's rules, under the names this module has always offered them by (the todo kit's stamp reads them here).
Refused, load_pin, PIN = review_pin.Refused, review_pin.load_pin, review_pin.PIN
WRITERS, CLIS, FAMILY, WRITER_FAMILY = review_pin.WRITERS, review_pin.CLIS, review_pin.FAMILY, review_pin.WRITER_FAMILY
EFFORTS, LENSES, THREE_PASS = review_pin.EFFORTS, review_pin.LENSES, review_pin.THREE_PASS
highest, returned_review, scheduled = review_pin.highest, review_pin.returned_review, review_pin.scheduled
lens_block, check_schedule, check_step = review_pin.lens_block, review_pin.check_schedule, review_pin.check_step
declared_highest = review_pin.declared_highest
# Antigravity takes the prompt only as the -p value. Past this size it gets a pointer to the prompt file instead.
# Windows caps a whole command line at 32,767 characters; Linux caps one argument at 128 KiB.
ARGV_PROMPT_LIMIT = 24_000 if os.name == "nt" else 100_000
# A review is prose. Output past this size is a runaway reviewer, not a review.
MAX_OUTPUT_BYTES = 2_000_000
# The prompt's reply format ends with an OVERALL line; `blocked` means the reviewer never saw the work.
BLOCKED = re.compile(r"^\s*(?:OVERALL|COMPLETION):\s*blocked\b", re.IGNORECASE)
POLL_SECONDS = 0.2
# A section's earlier review chain, kept beside its findings file (`D<NN>-T<NN>-s<N>-chain<k>.md`, the todo kit's
# `replan`): closed to new passes.
KEPT_CHAIN = re.compile(r"-s[1-9]\d*-chain[1-9]\d*\.md$", re.IGNORECASE)  # Windows folds the case
CLEANUP_SECONDS = 10
# The last lines each one-pass review owes, by --kind: what makes a reply a returned review of that kind.
FOOTERS = {"completion": ("COMPLETION: complete", "COMPLETION: gaps"),
           "reconciliation": ("RECONCILIATION: complete", "RECONCILIATION: gaps")}
OVERALL = ("OVERALL: approve", "OVERALL: needs-attention")


def valid_one_pass_footer(text, kind):
    """True when a one-pass reply (`completion`, `reconciliation` or `plan`) ends with the verdict lines its prompt
    asks for. The todo kit's stamp requires the same lines."""
    lines = [x.strip() for x in (text or "").splitlines() if x.strip()]
    if kind == "plan":
        return len(lines) >= 2 and lines[-2] in ("PLAN: complete", "PLAN: gaps") and lines[-1] in OVERALL
    return bool(lines) and lines[-1] in FOOTERS.get(kind, ())


def returned_one_pass(entry, kind):
    """A recorded completion, reconciliation or plan pass that is a review: returned by a reviewer of another model
    family than the writer and ending in that kind's verdict lines. The todo kit's stamp uses this same predicate."""
    return bool(entry.get("reviewer")) and review_pin.counts_as_review(entry.get("writer"), entry.get("cli")) \
        and valid_one_pass_footer(entry.get("review"), kind)


def ended_gaps(entry):
    """True for a completion or reconciliation whose final line is its `gaps` verdict."""
    lines = [x.strip() for x in (entry.get("review") or "").splitlines() if x.strip()]
    return bool(lines) and lines[-1] in ("COMPLETION: gaps", "RECONCILIATION: gaps")


def decode_reply(data):
    """A reviewer's reply as text: strict UTF-8 when it is, otherwise Windows-1252, the code page a CLI on Windows
    may write its file in, so a curly quote is kept instead of becoming a replacement character. The same on every
    platform, and it never raises: the five bytes Windows-1252 leaves undefined become replacement characters."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


EXTENSION = re.compile(r"\.[A-Za-z0-9]+")


def find_cli(name):
    """A reviewer CLI's path, from the absolute directories on PATH only, or None.

    Reviews run from the reviewed repository's root, and Windows `shutil.which` looks in the working directory first
    (always on Python 3.11, and on later ones unless NoDefaultCurrentDirectoryInExePath is set), so a `codex.cmd`
    committed to that repository would be reported as installed and run as the reviewer. Relative PATH entries are
    dropped for the same reason. On Windows the search is done here, by PATHEXT, so no Python version adds the directory.
    """
    directories = [d for d in os.environ.get("PATH", "").split(os.pathsep) if fully_qualified(d)]
    if os.name != "nt":
        return shutil.which(name, path=os.pathsep.join(directories))
    # An empty PATHEXT gets the defaults too, as shutil.which does. The bare name is the last candidate in each
    # directory: npm puts an extensionless shell script beside codex.cmd, and Windows can run only the .cmd.
    # Only entries shaped like an extension: one that holds a separator or ".." would lead out of the PATH directory.
    extensions = [e for e in os.environ.get("PATHEXT", "").split(os.pathsep) if EXTENSION.fullmatch(e)] \
        or [".COM", ".EXE", ".BAT", ".CMD"]
    for directory in directories:
        for candidate in [os.path.join(directory, name + e) for e in extensions] + [os.path.join(directory, name)]:
            if os.path.isfile(candidate):
                return candidate
    return None


def fully_qualified(directory):
    """True for a PATH entry that names one place whatever the working directory: on Windows a drive and a root
    (`C:\\x`) or a UNC share, never `\\x` (the current drive's) or `C:x` (that drive's current directory), which
    os.path.isabs accepts on Python 3.11 and 3.12."""
    if os.name != "nt":
        return os.path.isabs(directory)
    drive, rest = os.path.splitdrive(directory)
    return drive.startswith(("\\\\", "//")) or (len(drive) == 2 and rest[:1] in ("\\", "/"))


def _agy_uses_prompt_file(executable, prompt):
    """Whether an Antigravity invocation passes a prompt-file pointer rather than inline `-p=` text."""
    shim = Path(executable).suffix.lower() in (".cmd", ".bat")
    return shim or len(prompt.encode()) > ARGV_PROMPT_LIMIT or len(prompt) > ARGV_PROMPT_LIMIT


def command(reviewer, executable, prompt, prompt_path, output_path, timeout, effort=None):
    """The argv and stdin for one read-only review. The model comes only from the pin, and the effort from the pin's
    reviewer or, when the pin has a [schedule], from the step it schedules for this pass (Antigravity Orchestrator
    models reject `--effort` and never receive one). When neither sets one, no effort argument is passed and the CLI's
    own configuration decides."""
    cli, model = reviewer["cli"], reviewer["model"]
    if cli == "codex":
        return [executable, "exec", "-m", model, *(["-c", f"model_reasoning_effort={effort}"] if effort else []),
                "--sandbox", "read-only", "--ephemeral", "--skip-git-repo-check", "-o", str(output_path), "-"], prompt
    if cli == "claude":
        return [executable, "-p", "--model", model, *(["--effort", effort] if effort else []),
                "--permission-mode", "plan"], prompt
    text = prompt
    # A Windows .cmd or .bat shim re-parses its arguments through cmd.exe, so prose there could become commands:
    # it only ever gets a pointer to the prompt file. So does a prompt too long for a command line.
    if _agy_uses_prompt_file(executable, prompt):
        text = f"Follow the review instructions in the file {prompt_path} exactly. Do not modify any file."
    model_flag, sandbox_flag, settings_flag, timeout_flag, prompt_flag = AGY_FLAGS
    effort_args = [f"{AGY_EFFORT_FLAG}={effort}"] if effort and not review_pin.is_agy_orchestrator(model) else []
    return [executable, model_flag, model, *effort_args, sandbox_flag, settings_flag, str(agy_settings_path(output_path)),
            timeout_flag, f"{timeout}s", f"{prompt_flag}={text}"], None


# Every flag the dispatcher passes to the Antigravity CLI, in the order `command` uses them. `forge.py doctor` holds
# each against the installed CLI's own --help (D00 T02 §2), so a release that renames one is seen at once instead of
# turning every Antigravity review into "no review".
AGY_FLAGS = ("--model", "--sandbox", "--settings", "--print-timeout", "-p")
AGY_EFFORT_FLAG = "--effort"


def agy_flags_missing(help_text, *, need_effort=False):
    """The flags of AGY_FLAGS (plus AGY_EFFORT_FLAG when need_effort is True) that the CLI's --help text does not list
    as whole words (`--print` is not `--print-timeout`)."""
    flags = AGY_FLAGS + ((AGY_EFFORT_FLAG,) if need_effort else ())
    return [flag for flag in flags
            if re.search(r"(?<![\w-])" + re.escape(flag) + r"(?![\w-])", help_text) is None]


# An Antigravity reviewer is read-only by its sandbox and these session-only rules, never by plan mode: headless plan
# mode refuses every shell command, `git show` included, whatever allow-rule, trusted workspace or hook says (measured
# on agy 1.5.8, D00 T02 §1), so a reviewer there can read no commit and prints nothing. In the sandbox a command runs
# but cannot write inside or outside the repository (a commit, a tag and a file write were each refused; only the temp
# folder takes a write), and the deny rules refuse the agent's own file-writing, file-editing and MCP tools.
# `--settings` is never saved; it is a file, so a Windows .cmd shim never re-parses JSON as commands.
AGY_REVIEW_SETTINGS = {"permissions": {"deny": ["write_file(*)", "edit_file(*)", "mcp(*)"]}}


def agy_settings_path(output_path):
    """Where the dispatcher writes AGY_REVIEW_SETTINGS for one review: beside the reviewer's other scratch files."""
    return Path(output_path).with_name("agy-settings.json")


# Win32 job objects, by ctypes (standard library): a reviewer started suspended and assigned to a job set to kill on
# close has every descendant it starts in the job, so ending the job ends the whole tree, even a child that outlives
# a reviewer which exited by itself.
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
CREATE_SUSPENDED = 0x00000004
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [("ReadOperationCount", ctypes.c_uint64), ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64), ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64), ("OtherTransferCount", ctypes.c_uint64)]


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", ctypes.c_uint32), ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", ctypes.c_uint32),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", ctypes.c_uint32),
                ("SchedulingClass", ctypes.c_uint32)]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION), ("IoInfo", _IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


_WIN32 = None


def _win32_apis():
    """kernel32 and ntdll with every function this module calls declared, loaded once (Windows only)."""
    global _WIN32
    if _WIN32 is None:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
        kernel32.CreateJobObjectW.restype = ctypes.c_void_p
        kernel32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
        kernel32.SetInformationJobObject.restype = ctypes.c_int
        kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        kernel32.AssignProcessToJobObject.restype = ctypes.c_int
        kernel32.TerminateJobObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel32.TerminateJobObject.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtResumeProcess.argtypes = [ctypes.c_void_p]
        ntdll.NtResumeProcess.restype = ctypes.c_int32
        _WIN32 = kernel32, ntdll
    return _WIN32


def create_windows_job():
    """A new, unconfigured Win32 job object handle; raises OSError."""
    kernel32, _ = _win32_apis()
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    return job


def configure_windows_job(job):
    """Set JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE on `job`, so every process in it ends when the job ends or its last
    handle closes; raises OSError."""
    kernel32, _ = _win32_apis()
    info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel32.SetInformationJobObject(job, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS, ctypes.byref(info),
                                            ctypes.sizeof(info)):
        raise ctypes.WinError(ctypes.get_last_error())


def assign_windows_job(job, process):
    """Put the suspended `process` in `job`, before it has run an instruction; raises OSError."""
    kernel32, _ = _win32_apis()
    if not kernel32.AssignProcessToJobObject(job, ctypes.c_void_p(int(process._handle))):
        raise ctypes.WinError(ctypes.get_last_error())


def resume_windows_process(process):
    """Let the suspended, already assigned `process` run; raises OSError."""
    _, ntdll = _win32_apis()
    status = ntdll.NtResumeProcess(ctypes.c_void_p(int(process._handle)))
    if status != 0:
        raise OSError(f"NtResumeProcess returned 0x{status & 0xFFFFFFFF:08x}")


def close_windows_job(job):
    """Terminate every process in `job` and close its handle. Called once per job."""
    kernel32, _ = _win32_apis()
    kernel32.TerminateJobObject(job, 1)
    kernel32.CloseHandle(job)


def kill_tree(process, job=None):
    """End a reviewer and everything it started, whether it is still running or has already exited. On Windows that is
    the job the reviewer was started in (see `run`), ended here and its handle closed; on Linux and WSL it is the
    reviewer's whole session. `process` is None when the reviewer never started."""
    if os.name == "nt":
        if job is not None:
            close_windows_job(job)
        if process is not None:
            try:
                process.kill()
            except OSError:
                pass  # already exited
    elif process is not None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass  # nothing in the group is left to kill


def remove_scratch(path):
    """Remove a reviewer's scratch directory. The reviewer's whole process tree has ended by now, but on Windows a
    file lock can lag a moment behind a process's exit, so a failed removal is retried for a bounded time. A directory
    that still cannot be removed is left behind with a note: the round's outcome is already decided."""
    deadline = time.monotonic() + CLEANUP_SECONDS
    while True:
        try:
            shutil.rmtree(path)
            return
        except FileNotFoundError:
            return
        except OSError as exc:
            if time.monotonic() > deadline:
                print(f"review-dispatch: left {path} behind ({exc.strerror or type(exc).__name__})", file=sys.stderr)
                return
            time.sleep(POLL_SECONDS)


def feed(pipe, text):
    try:
        pipe.write(text.encode("utf-8"))
        pipe.close()
    except (BrokenPipeError, OSError):
        pass  # the reviewer stopped reading or exited; its exit code and output decide the round


# The launcher a POSIX reviewer starts as: it waits for "go" on its gate pipe, then becomes the reviewer. Its status
# pipe closes when the exec succeeds and carries the error when it fails, as subprocess does for its own children.
REVIEWER_GATE = ("import os, sys\n"
                 "gate, status = int(sys.argv[1]), int(sys.argv[2])\n"
                 "go = os.read(gate, 2) == b'go'\n"
                 "os.close(gate)\n"
                 "if not go:\n"
                 "    sys.exit(125)\n"
                 "os.set_inheritable(status, False)\n"
                 "try:\n"
                 "    os.execvp(sys.argv[3], sys.argv[3:])\n"
                 "except OSError as exc:\n"
                 "    os.write(status, (exc.strerror or str(exc)).encode('utf-8', 'replace'))\n"
                 "    sys.exit(127)\n")


def read_exec_status(fd, limit=CLEANUP_SECONDS):
    """What the gate wrote on its status pipe: empty once the reviewer's exec succeeded (the pipe closed on exec),
    the error text when it failed. A launcher that neither execs nor writes within `limit` reads as a failure."""
    chunks, deadline = [], time.monotonic() + limit
    while True:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            return "the reviewer's launcher did not start it in time"
        chunk = os.read(fd, 4096)
        if not chunk:
            return b"".join(chunks).decode("utf-8", "replace")
        chunks.append(chunk)


def run(argv, stdin_text, timeout, watched):
    """Run one reviewer in its own process group (on Windows, suspended inside a kill-on-close job object and resumed
    once it is in the job), watching the size of every file it writes while it runs, so neither a hang nor a flood of
    output can take the dispatcher or the disk down. The group or job, with every descendant, is ended afterwards
    whatever happened. Returns (exit code, None) or (None, the reason it returned no review)."""
    windows = os.name == "nt"
    group = {"creationflags": CREATE_NEW_PROCESS_GROUP | CREATE_SUSPENDED} if windows else {"start_new_session": True}
    stdout_path = watched[0]
    # stderr is kept only when the caller watches a third file for it (bounded like the others); otherwise discarded.
    errors = open(watched[2], "wb") if len(watched) > 2 else None
    with open(stdout_path, "wb") as output:
        job = process = gate = status = None
        step = "create job"
        try:
            try:
                if windows:
                    job = create_windows_job()
                    step = "configure job"
                    configure_windows_job(job)
                step = "start"
                launch, passed = argv, ()
                if not windows:
                    # The reviewer starts behind a gate: a launcher that waits on a pipe and runs the reviewer only
                    # once its group is in the section lock. A dispatcher killed before then closes the pipe, and the
                    # launcher exits without running a reviewer nobody would account for.
                    if shutil.which(argv[0]) is None:
                        raise FileNotFoundError(2, "No such file or directory", argv[0])
                    gate_read, gate = os.pipe()
                    status, status_write = os.pipe()
                    launch = [sys.executable, "-c", REVIEWER_GATE, str(gate_read), str(status_write), *argv]
                    passed = (gate_read, status_write)
                try:
                    process = subprocess.Popen(launch, cwd=ROOT,
                                               stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
                                               stdout=output, stderr=errors or subprocess.DEVNULL, pass_fds=passed,
                                               **group)
                finally:
                    for fd in passed:
                        os.close(fd)
                if not windows:
                    step = "record the reviewer's group"
                    note_reviewer_group(process.pid)  # start_new_session: its process group id is its pid
                    os.write(gate, b"go")
                    os.close(gate)
                    gate = None
                    step = "start"
                    failure = read_exec_status(status)
                    if failure:
                        raise OSError(failure)
                if windows:
                    step = "assign to job"
                    assign_windows_job(job, process)
                    step = "resume"
                    resume_windows_process(process)
            except (OSError, ValueError) as exc:
                why = getattr(exc, "strerror", None) or str(exc) or type(exc).__name__
                return None, f"could not start: {why}" if step == "start" else f"could not start: {step}: {why}"
            if stdin_text is not None:
                # Fed from a thread: a reviewer that never reads would otherwise block this write past any timeout.
                threading.Thread(target=feed, args=(process.stdin, stdin_text), daemon=True).start()
            deadline = time.monotonic() + timeout
            while process.poll() is None:
                if any(path.is_file() and path.stat().st_size > MAX_OUTPUT_BYTES for path in watched):
                    return None, f"returned more than {MAX_OUTPUT_BYTES} bytes"
                if time.monotonic() > deadline:
                    return None, "timed out"
                try:
                    # Wakes the moment the reviewer exits, and otherwise after one poll interval.
                    process.wait(timeout=POLL_SECONDS)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if gate is not None:
                os.close(gate)  # the launcher reads no "go" and exits without running the reviewer
            if status is not None:
                os.close(status)
            # The job is ended and closed here exactly once, on every path, then the reviewer itself is reaped.
            kill_tree(process, job)
            if process is not None:
                process.wait()
                if process.stdin is not None:
                    try:
                        process.stdin.close()
                    except OSError:
                        pass
            if errors is not None:
                errors.close()
    if process.returncode != 0:
        return None, f"exited {process.returncode}"
    if any(path.is_file() and path.stat().st_size > MAX_OUTPUT_BYTES for path in watched):
        return None, f"returned more than {MAX_OUTPUT_BYTES} bytes"
    return process.returncode, None


def review(pin, writer, prompt_path, timeout, plan=None, kind="round", ledger=None, threat_model_text=None,
           done_when_text=None, stand_in=None, returned=0):
    """Run the writer's one reviewer, and the pin's [fallback] when that one returned no review (`stand_in` says which
    of the two a call is; None, for both in turn). Returns the summary dict: `reviewer` is None when no review came
    back, and `failover` names each reviewer that returned none and why. `plan` is the scheduled step (see `scheduled`):
    its effort replaces the reviewer's, and its lenses are appended to the prompt and recorded. `returned` is how many
    reconciliations the section's chain holds: a long one is asked whether the mechanism is wrong.

    Under the three-pass policy a reply is a review only when it is complete: it ends with the verdict lines of its
    kind and carries one `LENS <name>:` line per scheduled lens. An incomplete reply is returned with `reviewer` None
    like an outage, the reason in `failover`, the missing lenses in `incomplete` and its text kept in `review`, so it
    is recorded and can be read but never counts as a pass."""
    if stand_in:
        name = review_pin.FALLBACK
    else:
        name = review_pin.route_for(pin, writer)
        if name is None:
            raise Refused(f"the reviewer pin has no route for writer {writer!r}")
        first = review(pin, writer, prompt_path, timeout, plan, kind, ledger, threat_model_text, done_when_text,
                       stand_in=False, returned=returned) if stand_in is None else None
        if first is not None:
            # The pin's [fallback] reads the pass only when its own reviewer returned none: an incomplete reply is
            # that reviewer's to send again.
            if first["reviewer"] or "incomplete" in first or review_pin.fallback_for(pin, writer) is None:
                return first
            renew_section_lock(timeout)
            second = review(pin, writer, prompt_path, timeout, plan, kind, ledger, threat_model_text, done_when_text,
                            stand_in=True, returned=returned)
            return {**second, "failover": first["failover"] + second["failover"]}
    try:
        prompt = Path(prompt_path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        raise Refused(f"the review prompt {prompt_path} is not UTF-8 text; save it as UTF-8 and run again") from None
    if not prompt.strip():
        raise Refused("the review prompt is empty")
    if "\0" in prompt:
        raise Refused("the review prompt contains a NUL byte; no reviewer can be given it")
    reviewer = pin["fallback"] if stand_in else pin["reviewers"][name]
    # With a schedule the step alone decides, so the record always shows what the schedule says and the stamp can
    # replay it: a step without an effort passes none, whatever the reviewer's own. Without a schedule the reviewer's
    # effort runs. With neither, no effort is passed and the CLI's own configuration decides.
    effort = plan["effort"] if plan else reviewer.get("effort")
    if reviewer["cli"] == "agy" and review_pin.is_agy_orchestrator(reviewer["model"]):
        # Orchestrator models manage effort internally and reject --effort; never pass or claim one.
        effort = None
    lenses = plan["lenses"] if plan else []
    schedule = pin.get("schedule", {})
    three_pass = schedule.get("policy") == THREE_PASS
    # Under three-pass every scheduled pass gets the block, also one with no lenses: it asks for the HIGHEST line.
    appended = bool(lenses) or (three_pass and plan is not None)
    if appended:
        prompt = prompt.rstrip("\n") + lens_block(plan, schedule)
    # A reconciliation under a recurrence_cap pin also says how often its worst repeat has been reported open.
    recurrence = three_pass and kind == "reconciliation" and review_pin.recurrence_cap(schedule) is not None
    if recurrence:
        prompt = prompt.rstrip("\n") + review_pin.recurrence_block(schedule)
    # Under a pin with finding classes a completion and a reconciliation name each blocking finding's class, and a
    # reconciliation sees the ledger it must account for (D00 T05 §2).
    classes = three_pass and kind in ("completion", "reconciliation") and review_pin.finding_classes(schedule)
    if classes:
        prompt = prompt.rstrip("\n") + review_pin.class_rule(schedule)
        if kind == "reconciliation":
            prompt = prompt.rstrip("\n") + ledger_block(ledger or empty_ledger())
    if three_pass and kind == "reconciliation":
        prompt = prompt.rstrip("\n") + review_pin.mechanism_block(returned)
    if kind in ("plan", "round", "completion", "reconciliation") and threat_model_text:
        prompt = prompt.rstrip("\n") + review_pin.threat_model_block(threat_model_text, kind=kind)
    if kind == "completion" and done_when_text:
        suffix = "" if done_when_text.endswith(("\n", "\r")) else "\n"
        prompt = prompt.rstrip("\n") + "\n\n## Writer's Done-when check (verified by dispatcher)\n\n" \
                 + done_when_text + suffix
    # Every dispatched pass receives the single likelihood-weighted severity rubric (with the threat-model rule when
    # enabled on the pin) and the finding label rule once, outside the schedule gate.
    prompt = prompt.rstrip("\n") + review_pin.severity_rubric(schedule) + review_pin.FINDING_LABEL
    scheduled_fields = {"effort": effort, "lenses": lenses} if plan else {}

    def none(reason):
        return {"writer": writer, "reviewer": None, "failover": [{"reviewer": name, "reason": reason}], "review": None,
                **scheduled_fields}

    # The resolved path, not the bare name: on Windows a CLI is often a .cmd shim that Popen cannot find by name.
    executable = find_cli(reviewer["cli"])
    if executable is None:
        return none(f"{reviewer['cli']} is not installed")
    text = None
    tmp = Path(tempfile.mkdtemp())
    try:
        stdout_path, message_path = tmp / "stdout.txt", tmp / "last-message.md"
        prompt_file = Path(prompt_path).resolve()
        if reviewer["cli"] == "agy" and _agy_uses_prompt_file(executable, prompt):
            # Only file-pointer Antigravity invocations read prompt_file; write it atomically with the rubric.
            prompt_file = tmp / "prompt.md"
            stage = tmp / "prompt.md.tmp"
            stage.write_text(prompt, encoding="utf-8", newline="\n")
            os.replace(stage, prompt_file)
        argv, stdin_text = command(reviewer, executable, prompt, prompt_file, message_path, timeout, effort)
        if reviewer["cli"] == "agy":
            agy_settings_path(message_path).write_text(json.dumps(AGY_REVIEW_SETTINGS), encoding="utf-8")
        stderr_path = tmp / "stderr.txt"
        _, problem = run(argv, stdin_text, timeout, [stdout_path, message_path, stderr_path])
        said = ""
        if problem is None:
            # Codex writes its final message to the -o file; stdout carries its progress, not the review.
            source = message_path if reviewer["cli"] == "codex" else stdout_path
            text = decode_reply(source.read_bytes()) if source.is_file() else ""
            if not text.strip() and stderr_path.is_file():
                # A CLI that printed no review often says why on stderr (a denied tool, a sign-in): its first line.
                lines = [x.strip() for x in stderr_path.read_bytes().decode("utf-8", "replace").splitlines() if x.strip()]
                said = lines[0][:300] if lines else ""
    finally:
        remove_scratch(tmp)
    if problem is None and not (text or "").strip():
        problem = "returned no review" + (f": {said}" if said else "")
    if problem is None:
        problem = blocked(text)
    if problem:
        return none(problem)
    if three_pass:
        final = valid_one_pass_footer(text, kind) if kind in PASSES else \
            ([x.strip() for x in text.splitlines() if x.strip()] or [""])[-1] in OVERALL
        missing = review_pin.missing_lens_verdicts(lenses, text)
        # A completion or reconciliation that ends complete while declaring a finding that holds the stamp
        # contradicts itself: it is not a verdict the section can be closed on.
        worst = declared_highest(text)
        contradicts = kind in FOOTERS and final and not ended_gaps({"review": text}) \
            and worst in review_pin.SEVERITIES and review_pin.blocks(schedule, worst)
        # The severity line is what blocking levels, the no-progress count and the stamp read: without it the reply
        # says nothing they can act on.
        undeclared = worst is None
        # Without its RECURRING line a reconciliation would hide a repeating finding from the recurrence stop.
        unrecurring = recurrence and review_pin.declared_recurring(text) is None
        # Without a class on each blocking finding, or with a class the ledger holds open left unaccounted for, the
        # ledger could not follow the chain.
        unclassed = class_problems(text, kind, schedule.get("blocking", list(review_pin.SEVERITIES)),
                                   ledger or empty_ledger()) if classes else []
        if not final or missing or contradicts or undeclared or unrecurring or unclassed:
            why = ([f"no final {kind} verdict line"] if not final else []) \
                + ([f"no LENS verdict line for {', '.join(missing)}"] if missing else []) \
                + (["no HIGHEST line"] if undeclared else []) \
                + (["no single RECURRING line"] if unrecurring else []) \
                + unclassed \
                + ([f"it ends {kind.upper()}: complete but declares HIGHEST: {worst}, which holds the stamp"]
                   if contradicts else [])
            return {**none(f"incomplete: {' and '.join(why)}"), "review": text.strip(), "incomplete": missing}
    return {"writer": writer, "reviewer": name, "cli": reviewer["cli"], "model": reviewer["model"],
            "effort": effort, "failover": [], "review": text.strip(), **({"lenses": lenses} if plan else {})}


def blocked(text):
    """Why a reply is not a review, when its last line is `OVERALL: blocked` (or `COMPLETION: blocked`); None for a
    review."""
    lines = [line for line in text.strip().splitlines() if line.strip()]
    if not lines or not BLOCKED.match(lines[-1]):
        return None
    reason = next((line.strip() for line in lines[:-1] if not line.lstrip().startswith("#")), "no reason given")
    return f"could not review: {reason[:300]}"


def atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        # newline="": the text is written as given, so a review's own "\r" bytes are stored and nothing is translated.
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.chmod(temporary, 0o644)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


# A findings file is read back by `list_rounds`, so the envelope `record` writes around each review is unambiguous:
# the metadata states how many lines the review has (`- Lines: N`, lines split on "\n" only) and a digest of them
# (`- Digest:`, the first 16 hex digits of the SHA-256 of the canonical lines joined with "\n"). The reader skips
# exactly N lines and checks the digest, so neither a quoted heading nor an edit of the same length passes for a round.
# The review is stored byte for byte; a line's trailing "\r" is dropped only to compare, so a CRLF checkout reads the
# same. Rounds recorded before the count have no Lines field and run to the next round heading; rounds recorded
# before the digest have Lines without Digest and are read by their count alone.
# Numbers are ASCII digits of bounded length, so the reader's int() can never raise (`\d` also takes "²", and a number
# past Python's digit limit raises). A review is at most MAX_OUTPUT_BYTES, so it has at most MAX_OUTPUT_BYTES + 1 lines,
# and the count's width follows from that: whatever `record` writes, the reader reads.
ROUND_HEADING = re.compile(r"^## Round ([0-9]{1,6}): (none|([a-z0-9][a-z0-9-]*) \(`([^`]+)` via `([a-z]+)`\))$")
# Fields that projects' own dispatchers of November 2026 wrote before they took this one: read as they stand, at most
# once each, never written and never what makes a pass count. Without them those files take no further round.
FORMER = "Type|Policy|Execution|Attempt reviewer|Attempt model|Attempt cli"
FORMER_KEYS = {name.lower().replace(" ", "_") for name in FORMER.split("|")}
ROUND_LINE = re.compile(rf"^- (Writer|Writer model|Run|Candidate|Effort|Lenses|Lines|Digest|Skipped|{FORMER}): (\S.*)$")
# The one-pass completion review, recorded beside the rounds and never counted as one. It always carries Lines, Digest
# and the Candidate commit it reviewed; the writer's notes after it (its `- Filed:` lines) run to the next `## ` line.
COMPLETION_HEADING = re.compile(r"^## Completion review: (none|([a-z0-9][a-z0-9-]*) \(`([^`]+)` via `([a-z]+)`\))$")
PLAN_HEADING = re.compile(r"^## Plan review: (none|([a-z0-9][a-z0-9-]*) \(`([^`]+)` via `([a-z]+)`\))$")
RECONCILIATION_HEADING = re.compile(
    r"^## Reconciliation review: (none|([a-z0-9][a-z0-9-]*) \(`([^`]+)` via `([a-z]+)`\))$")
COMPLETION_LINE = re.compile(rf"^- (Writer|Writer model|Run|Candidate|Effort|Lenses|Lines|Digest|Skipped|{FORMER}): (\S.*)$")
WRITER_MODEL_ENV = "CONCLAVE_WRITER_MODEL"
WRITER_MODEL = re.compile(r"\A[A-Za-z0-9][A-Za-z0-9._:/@+\[\]-]{0,127}\Z")
WRITER_MODEL_CONTEXT_SUFFIX = re.compile(r"\[[0-9]+[kKmM]\]\Z")
WRITER_MODEL_ALIASES = frozenset({
    "opus", "sonnet", "haiku", "claude", "gemini", "agy", "codex",
    "gpt", "o1", "o3", "o4", "default", "auto", "latest",
})
WRITER_MODEL_MOVING_SUFFIXES = ("-latest", ":latest", "/latest", "-current", "-default", "-auto")


def valid_writer_model(value):
    """True when `value` is an exact, non-moving model identifier (raw string, no surrounding whitespace)."""
    if not isinstance(value, str) or not WRITER_MODEL.fullmatch(value):
        return False
    base = WRITER_MODEL_CONTEXT_SUFFIX.sub("", value)
    if not base or "[" in base or "]" in base:
        return False
    low = base.lower()
    if low in WRITER_MODEL_ALIASES:
        return False
    if any(low.endswith(sfx) for sfx in WRITER_MODEL_MOVING_SUFFIXES):
        return False
    return "-" in base or any(ch.isdigit() for ch in base)


def resolve_writer_model(flag_value, env=None):
    """Resolve the exact writer model from `--writer-model` and `CONCLAVE_WRITER_MODEL`.
    Refuses missing, explicit-empty, malformed, alias, or conflicting values before any reviewer runs."""
    environ = os.environ if env is None else env
    env_raw = environ.get(WRITER_MODEL_ENV)
    env_present = env_raw is not None and env_raw != ""
    if flag_value is not None:
        if not valid_writer_model(flag_value):
            raise Refused(
                f"--writer-model must be an exact non-moving model id (got {flag_value!r}; "
                f"no surrounding whitespace, bare aliases, or moving selectors)"
            )
        if env_present:
            if not valid_writer_model(env_raw):
                raise Refused(f"{WRITER_MODEL_ENV} must be an exact non-moving model id (got {env_raw!r})")
            if flag_value != env_raw:
                raise Refused(f"--writer-model {flag_value!r} conflicts with {WRITER_MODEL_ENV}={env_raw!r}")
        return flag_value
    if not env_present:
        raise Refused(
            f"--writer-model or {WRITER_MODEL_ENV} is required (name the exact writer model id, "
            f"for example claude-opus-4-6 or gemini-4-neon-medium)"
        )
    if not valid_writer_model(env_raw):
        raise Refused(
            f"{WRITER_MODEL_ENV} must be an exact non-moving model id (got {env_raw!r}; "
            f"no surrounding whitespace, bare aliases, or moving selectors)"
        )
    return env_raw
# The one-pass reviews, by --kind: the heading each is recorded under and the key read_findings lists them under.
PASSES = {"completion": ("## Completion review", COMPLETION_HEADING, "completions"),
          "plan": ("## Plan review", PLAN_HEADING, "plans"),
          "reconciliation": ("## Reconciliation review", RECONCILIATION_HEADING, "reconciliations")}
RESERVED = ("## Round", *(prefix for prefix, _, _ in PASSES.values()))
RESERVED_NAMES = ("headings starting `## Round`, `## Completion review`, `## Plan review` or "
                  "`## Reconciliation review` are reserved for --record")
LENS_NAME = re.compile(r"[a-z0-9][a-z0-9-]*")
CANDIDATE = re.compile(r"[0-9a-f]{40}")
SKIPPED = re.compile(r"^([a-z0-9][a-z0-9-]*) \((.*)\)$")
COUNT = re.compile(r"[0-9]{1,%d}" % len(str(MAX_OUTPUT_BYTES + 1)))
DIGEST = re.compile(r"[0-9a-f]{16}")
IMPLEMENTED_LINE = re.compile(r"^- Implemented:\s*(.+)$")
IMPLEMENTED_PREFIX = re.compile(r"^- Implemented:(?:\s|$)")
IMPLEMENTED_FORMAT_HINT = "`- Implemented: gap <N>, <what>, in <sha> at <file:line>; <check> -> <result>`"
COMMIT_TOKEN = re.compile(r"[0-9a-fA-F]{4,40}")
REVSPEC_SUFFIX = re.compile(r"(?:[~^](?:[0-9]+|[@!]|-[0-9]*)?)+$")
REPO_QUALIFIED_REF = re.compile(r"^(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+@(.+)$")
REF_LABEL_START = re.compile(r"^[ ]{0,3}\[")
FENCE_OPEN = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})(.*)$")
BLOCKQUOTE_ONE = re.compile(r"^[ ]{0,3}>")
LIST_ITEM_ONE = re.compile(r"^[ ]{0,3}(?:[-*+]|\d{1,9}[.)])")
LIST_ITEM_START = re.compile(r"^[ ]{0,3}(?:[-*+]|\d{1,9}[.)])(?:[ \t]|$)")
LIST_PARA_INTERRUPT = re.compile(r"^[ ]{0,3}(?:[-*+]|0{0,8}1[.)])(?:[ \t]+[^ \t].*)$")
THEMATIC_BREAK = re.compile(r"^[ ]{0,3}(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$")
SETEXT_UNDERLINE = re.compile(r"^[ ]{0,3}(?:=+|-+)[ \t]*$")
ATX_HEADING = re.compile(r"^[ ]{0,3}#{1,6}(?:[ \t]|$)")
ASCII_PUNCT = frozenset("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")
CM_ENTITY = re.compile(r"&(?:#[0-9]{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});")
CM_URI_AUTOLINK = re.compile(r"^<[A-Za-z][A-Za-z0-9+.-]{1,31}:[^\s<>]*>$")
HTML_TYPE1_OPEN = re.compile(r"^[ ]{0,3}<(?:pre|script|style|textarea)(?:[ \t>]|$)", re.IGNORECASE)
HTML_TYPE1_CLOSE = re.compile(r"</(?:pre|script|style|textarea)>", re.IGNORECASE)
HTML_TYPE2_OPEN = re.compile(r"^[ ]{0,3}<!--")
HTML_TYPE3_OPEN = re.compile(r"^[ ]{0,3}<\?")
HTML_TYPE4_OPEN = re.compile(r"^[ ]{0,3}<![A-Za-z]")
HTML_TYPE5_OPEN = re.compile(r"^[ ]{0,3}<!\[CDATA\[")
HTML_TYPE6_OPEN = re.compile(
    r"^[ ]{0,3}</?(?:address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|dd|details|"
    r"dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|form|frame|frameset|h1|h2|h3|h4|h5|h6|head|header|hr|"
    r"html|iframe|legend|li|link|main|menu|menuitem|nav|noframes|ol|optgroup|option|p|param|search|section|summary|"
    r"table|tbody|td|tfoot|th|thead|title|tr|track|ul)(?:[ \t]|$|/?>)",
    re.IGNORECASE,
)
HTML_TYPE7_OPEN = re.compile(
    r"^[ ]{0,3}(?!<(?:/)?(?:pre|script|style|textarea)(?:[ \t/>]|$))(?:<[A-Za-z][A-Za-z0-9-]*"
    r"(?:[ \t]+[A-Za-z_:][A-Za-z0-9_.:-]*(?:[ \t]*=[ \t]*(?:[^\s\"'=<>`]+|'[^']*'|\"[^\"]*\"))?)*[ \t]*/?>"
    r"|</[A-Za-z][A-Za-z0-9-]*[ \t]*>)[ \t]*$",
    re.IGNORECASE,
)
HTML_INLINE_TAG = re.compile(
    r"<(?:(?P<transparent>/?(?:a|abbr|b|bdi|bdo|cite|code|data|del|dfn|em|i|ins|kbd|mark|q|s|samp|small|span|strong|"
    r"sub|sup|time|u|var)(?:(?:[ \t]+[A-Za-z_:][A-Za-z0-9_.:-]*"
    r"(?:[ \t]*=[ \t]*(?:[^\s\"'=<>`]+|'[^']*'|\"[^\"]*\"))?)*[ \t]*/?)?"
    r"|!-->|!--->|!--[\s\S]*?--)"
    r"|[A-Za-z][A-Za-z0-9-]*(?:[ \t]+[A-Za-z_:][A-Za-z0-9_.:-]*"
    r"(?:[ \t]*=[ \t]*(?:[^\s\"'=<>`]+|'[^']*'|\"[^\"]*\"))?)*[ \t]*/?"
    r"|/[A-Za-z][A-Za-z0-9-]*[ \t]*"
    r"|\?[\s\S]*?\?"
    r"|![A-Za-z][^>]*"
    r"|!\[CDATA\[[\s\S]*?\]\])>",
    re.IGNORECASE,
)
_CM_WS = r"[ \t\n\r\f]"
_CM_HTML_ATTRS = (
    rf"(?:{_CM_WS}+[A-Za-z_:][A-Za-z0-9_.:-]*"
    rf"(?:{_CM_WS}*={_CM_WS}*(?:[^ \t\n\r\f\"'=<>`]+|'[^']*'|\"[^\"]*\"))?)*"
)
CM_HTML_TAG = re.compile(
    rf"<(?:"
    rf"[A-Za-z][A-Za-z0-9-]*{_CM_HTML_ATTRS}{_CM_WS}*/?"
    rf"|/[A-Za-z][A-Za-z0-9-]*{_CM_WS}*"
    rf"|\?[\s\S]*?\?"
    rf"|![A-Za-z][^>]*"
    rf"|!\[CDATA\[[\s\S]*?\]\])>"
)
HTML_SCRIPT_STYLE_TAG = re.compile(
    rf"<(script|style){_CM_HTML_ATTRS}{_CM_WS}*>",
    re.IGNORECASE,
)
HTML_SCRIPT_STYLE_BLOCK = re.compile(
    rf"<(script|style){_CM_HTML_ATTRS}{_CM_WS}*>[\s\S]*?(?:</\1{_CM_WS}*>|$)",
    re.IGNORECASE,
)
FILED_LINE = re.compile(r"^- Filed: D\d{2} T\d{2} §[1-9]\d*(?![\w§]|\.\d)")
FILED_PREFIX = re.compile(r"^- Filed:(?:\s|$)")
WRITER_NOTE = re.compile(r"^## Writer note:(.*)$")


def raw_lines(text):
    """Lines split on "\n" alone, the one boundary `record` and the reader share, every other byte kept. `str.splitlines`
    also splits on "\r", U+2028, U+0085 and others, which a review may contain."""
    return text.split("\n")


def canonical(line):
    """A line as compared and digested: a CRLF checkout's trailing "\r" dropped."""
    return line[:-1] if line.endswith("\r") else line


def digest(lines):
    return hashlib.sha256("\n".join(canonical(line) for line in lines).encode("utf-8")).hexdigest()[:16]


def _read_findings(text):
    """The rounds and completion reviews `record` and `record_completion` wrote in one findings file, as
    `{"rounds": [...], "completions": [...]}`, or None when anything they write is not as they write it.

    A round is a `## Round` heading, a blank line, and a metadata block to the next blank line in which every line is
    one of `record`'s fields (Writer and Run exactly once, Effort, Lines and Digest at most once, any number of Skipped;
    Digest only with Lines). With Lines, the next N lines are the review, skipped unread, and a blank line or the end of
    the file must follow them; with Digest, they must also hash to it, so a hand edit inside a review shows as
    unreadable even when it keeps the count. Without Lines (a round recorded before the count), the round runs to the
    next reserved heading. A round may carry the Candidate commit it reviewed. A completion review, a plan review
    (`## Plan review`) and a reconciliation review (`## Reconciliation review`) are read the same way, with
    Writer, Run, Candidate, Lines and Digest required; the lines after it up to the next `## ` line are its `notes`,
    the writer's own record of what was done with each gap. Lenses, when present, is the comma-separated list the
    schedule gave the pass. Anything else makes the file unreadable rather than losing a field."""
    found = {"rounds": [], "completions": [], "plans": [], "reconciliations": []}
    raw = raw_lines(text)
    lines = [canonical(line) for line in raw]
    i = 0
    while i < len(lines):
        kind = next((k for k, (prefix, _, _) in PASSES.items() if lines[i].startswith(prefix)), None)
        completion = kind is not None
        if not lines[i].startswith("## Round") and not completion:
            i += 1
            continue
        head = i
        heading = (PASSES[kind][1] if completion else ROUND_HEADING).match(lines[i])
        if not heading or i + 1 >= len(lines) or lines[i + 1] != "":
            return None, head
        if completion:
            entry = {"reviewer": heading.group(2), "model": heading.group(3), "cli": heading.group(4), "writer": None,
                     "writer_model": None, "run": None, "candidate": None, "effort": None, "lenses": None, "skipped": []}
        else:
            entry = {"number": int(heading.group(1)), "reviewer": heading.group(3), "model": heading.group(4),
                     "cli": heading.group(5), "writer": None, "writer_model": None, "run": None, "candidate": None,
                     "effort": None, "lenses": None, "skipped": []}
        entry["line"] = head + 1  # the heading's line, so a reader can put every kind of pass back in file order
        count = sealed = None
        i += 2
        while i < len(lines) and lines[i] != "":
            field = (COMPLETION_LINE if completion else ROUND_LINE).match(lines[i])
            if not field:
                return None, head
            key, value = field.group(1).lower().replace(" ", "_"), field.group(2)
            if key == "skipped":
                skipped = SKIPPED.match(value)
                if not skipped:
                    return None, head
                entry["skipped"].append({"reviewer": skipped.group(1), "reason": skipped.group(2)})
            elif key == "lines":
                # ASCII digits only: "²" passes str.isdigit and int() raises on it.
                if count is not None or not COUNT.fullmatch(value):
                    return None, head
                count = int(value)
            elif key == "digest":
                if sealed is not None or not DIGEST.fullmatch(value):
                    return None, head
                sealed = value
            elif key in FORMER_KEYS:
                if key in entry:
                    return None, head
                entry[key] = value
            elif entry[key] is not None or (key == "candidate" and not CANDIDATE.fullmatch(value)):
                return None, head
            elif key == "writer_model":
                if not valid_writer_model(value):
                    return None, head
                entry[key] = value
            elif key == "lenses":
                names = value.split(", ")
                # Any well-formed name: a pin may declare lenses of its own, and the reader has no pin. Whether
                # the names are the scheduled ones is the stamp's check.
                if not all(LENS_NAME.fullmatch(name) for name in names) or len(set(names)) != len(names):
                    return None, head
                entry[key] = names
            else:
                entry[key] = value
            i += 1
        if entry["writer"] is None or entry["run"] is None or (sealed is not None and count is None):
            return None, head
        if completion and (entry["candidate"] is None or sealed is None):
            return None, head
        if count is not None:
            start = i + 1  # the blank line after the metadata, then the review, unread
            i = start + count
            if i > len(lines) or (i < len(lines) and lines[i] != ""):
                return None, head
            if sealed is not None and digest(raw[start:i]) != sealed:
                return None, head
            entry["review"] = "\n".join(lines[start:i])
        else:
            end = next((j for j in range(i, len(lines)) if lines[j].startswith(RESERVED)), len(lines))
            entry["review"] = "\n".join(lines[i:end])
            i = end
        if completion:
            end = next((j for j in range(i, len(lines)) if lines[j].startswith("## ")), len(lines))
            entry["notes"] = [line for line in lines[i:end] if line.strip()]
            tail_end = next((j for j in range(i, len(lines)) if lines[j].startswith(RESERVED)), len(lines))
            entry["writer_raw"] = lines[i:tail_end]
            entry["writer_lines"] = [line for line in lines[i:tail_end] if line.strip()]
            i = tail_end
            found[PASSES[kind][2]].append(entry)
        else:
            tail_end = next((j for j in range(i, len(lines)) if lines[j].startswith(RESERVED)), len(lines))
            entry["writer_raw"] = lines[i:tail_end]
            entry["writer_lines"] = [line for line in lines[i:tail_end] if line.strip()]
            i = tail_end
            found["rounds"].append(entry)
    return found, None


def read_findings(text):
    """See `_read_findings`: the parsed rounds, completion and plan reviews, or None when the file cannot be read."""
    return _read_findings(text)[0]


def unreadable_heading(text):
    """The line where a findings file stops being readable, as `line N: <text>`, so a refusal can name it. A writer's
    own note under a heading that starts `## Round`, `## Completion review` or `## Plan review` is the usual cause:
    those prefixes are reserved for what `--record` writes."""
    found, head = _read_findings(text)
    if found is not None or head is None:
        return ""
    lines = raw_lines(text)
    return f"; the first unreadable record starts at line {head + 1}: {canonical(lines[head])!r}" if head < len(lines) else ""


def read_rounds(text):
    """The rounds `record` wrote in one findings file (completion reviews are not rounds), or None when the file is not
    as `record` and `record_completion` write it (see read_findings)."""
    found = read_findings(text)
    return None if found is None else found["rounds"]


def read_completions(text):
    """The completion reviews `record_completion` wrote in one findings file, or None when it cannot be read back."""
    found = read_findings(text)
    return None if found is None else found["completions"]


def read_plans(text):
    """The plan reviews `--kind plan` recorded in one findings file, or None when it cannot be read back."""
    found = read_findings(text)
    return None if found is None else found["plans"]


# The finding ledger (D00 T05 §2): which cause, by the reviewer's own `Class:` slug, each blocking finding of a
# section's chain belongs to, and where each class stands. It is derived from the findings file every time it is read
# and never stored, so it cannot go stale; the findings file stays the record.
CLASS_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
# A class is declared on a line of its own inside the item (`   Class: ignore-matcher`), never read from prose or
# quoted output that happens to hold the word.
CLASS_LINE = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?Class:[ \t]*`?([^\s`]*)`?[ \t]*$", re.IGNORECASE)
ITEM_START = re.compile(r"^([ ]{0,3})(\d{1,3}[.)][ \t]+)(.*)$")
GAP_LIST_HEADING = re.compile(r"^[ ]{0,3}##[ \t]+gap[ \t]+list(?:[ \t]+#+)?[ \t]*$", re.IGNORECASE)
LABEL_SEVERITY = re.compile(r"(?<![A-Za-z0-9])P([123])(?![A-Za-z0-9])")
LABEL_CLOSED = re.compile(r"\bclosed\b", re.IGNORECASE)


def unfenced(review):
    """A reply's lines outside fenced blocks: a fenced block quotes an example, never a finding or a heading."""
    lines, fence = [], None
    for line in (review or "").splitlines():
        opened = re.match(r"^[ ]{0,3}(`{3,}|~{3,})(.*)$", line)
        if fence is None and opened and not (opened.group(1)[0] == "`" and "`" in opened.group(2)):
            fence = opened.group(1)
        elif fence is not None and re.match(rf"^[ ]{{0,3}}{re.escape(fence[0])}{{{len(fence)},}}[ \t]*$", line):
            fence = None
        elif fence is None:
            lines.append(line)
    return lines


def finding_items(review, kind):
    """The numbered items of one reply, as dicts: `number`, `state` (`open` or `closed`), `severity` (`P1`, `P2`,
    `P3` or None) read from the item's bold label (`**open, P2.**`, `**closed.**`, `**P2.**`), and `classes`, every
    `Class:` value in the item. Reuses the module's CommonMark §2.2/§4/§5 container and leaf-block helpers
    (`_match_containers`, `_strip_containers`, `_fence_step`, `_html_block_start`) so nested lists, blockquotes,
    fenced code blocks, HTML blocks (Types 1 to 7), thematic breaks, and ATX/Setext headings follow one parser. In
    a completion review only the items under its top-level `## Gap list` heading count: once that section ends at
    a peer ATX or Setext heading, scanning stops so trailing notes never alter collected gaps."""
    in_scope = kind != "completion"
    gap_list_seen = False
    items, current = [], None
    containers, in_para = [], False
    fence, fence_containers = None, []
    html_end, html_containers = None, []
    lines = (review or "").splitlines()
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        if fence is not None:
            matched, inner, inner_col, _ = _match_containers(line, fence_containers, allow_thematic_exit=False)
            if matched < len(fence_containers):
                fence = None
                in_para = False
            else:
                fence, inside = _fence_step(inner, fence, inner_col)
                if inside:
                    for frame in containers[:matched]:
                        if frame[0] == "list":
                            frame[2] = False
                    in_para = False
                    i += 1
                    continue
        if html_end is not None:
            matched, inner, _, blank_at = _match_containers(line, html_containers, allow_thematic_exit=False)
            if matched < len(html_containers):
                html_end = None
                in_para = False
            elif html_end == "blank":
                if blank_at is not None or not inner.strip(" \t"):
                    html_end = None
                    in_para = False
                    i += 1
                    continue
                for frame in containers[:matched]:
                    if frame[0] == "list":
                        frame[2] = False
                in_para = False
                i += 1
                continue
            else:
                for frame in containers[:matched]:
                    if frame[0] == "list":
                        frame[2] = False
                in_para = False
                if html_end(inner):
                    html_end = None
                i += 1
                continue
        matched, base_text, base_col, blank_at = _match_containers(line, containers, allow_thematic_exit=False)
        if blank_at is not None:
            containers = containers[:matched]
            while containers and containers[-1][0] == "list" and containers[-1][2]:
                containers.pop()
            if current is not None and containers and not any(f[0] == "bq" for f in containers):
                current["lines"].append(line)
            in_para = False
            i += 1
            continue
        if matched < len(containers) and in_para:
            exp = _expand_leading_tabs(base_text, base_col)
            interrupts = bool(
                BLOCKQUOTE_ONE.match(exp) or ATX_HEADING.match(exp) or THEMATIC_BREAK.match(exp)
                or SETEXT_UNDERLINE.match(exp) or _fence_step(exp, None, base_col)[1]
                or _html_block_start(exp, True)[0] or LIST_PARA_INTERRUPT.match(exp)
                or (containers[matched][0] == "list" and LIST_ITEM_START.match(exp))
            )
            if not interrupts:
                if current is not None and not any(f[0] == "bq" for f in containers):
                    current["lines"].append(line)
                    current["classes"] += [m.group(1) for m in CLASS_LINE.finditer(line)]
                i += 1
                continue
        if matched < len(containers):
            in_para = False
        containers = containers[:matched]
        if not containers:
            current = None
        for frame in containers:
            if frame[0] == "list":
                frame[2] = False
        exp_base = _expand_leading_tabs(base_text, base_col)
        if not containers and in_scope and not THEMATIC_BREAK.match(exp_base):
            started = ITEM_START.match(base_text)
            if started:
                marker = started.group(2)
                num_str = re.match(r"\d+", marker).group(0)
                rest = started.group(3)
                bold_end = rest.find("**", 2) if rest.startswith("**") else -1
                bold_span = rest[2:bold_end].strip() if bold_end > 2 else None
                label = bold_span if bold_span is not None else re.split(r"[.:](?:\s|$)", rest, maxsplit=1)[0]
                severity = LABEL_SEVERITY.search(label)
                is_closed = bool(LABEL_CLOSED.search(label))
                current = {"number": int(num_str), "state": "closed" if is_closed else "open",
                           "severity": f"P{severity.group(1)}" if severity else None, "classes": [], "lines": []}
                items.append(current)
        content, content_col, opened = _strip_containers(base_text, base_col)
        if opened:
            containers.extend(opened)
            in_para = False
        in_bq = any(f[0] == "bq" for f in containers)
        if in_bq and current is not None and current["lines"] and current["lines"][-1] != "":
            current["lines"].append("")
        if not content.strip(" \t"):
            if current is not None and not in_bq:
                current["lines"].append(line)
            in_para = False
            i += 1
            continue
        new_fence, inside = _fence_step(content, None, content_col)
        if inside:
            if current is not None and current["lines"] and current["lines"][-1] != "":
                current["lines"].append("")
            fence, fence_containers = new_fence, [list(f) for f in containers]
            in_para = False
            i += 1
            continue
        html_started, next_html_end = _html_block_start(content, in_para)
        if html_started:
            if current is not None and current["lines"] and current["lines"][-1] != "":
                current["lines"].append("")
            html_end, html_containers = next_html_end, [list(f) for f in containers]
            in_para = False
            i += 1
            continue
        if ATX_HEADING.match(content):
            if not containers:
                if kind == "completion":
                    if GAP_LIST_HEADING.match(content):
                        if gap_list_seen:
                            break
                        in_scope = True
                        gap_list_seen = True
                        current = None
                        in_para = False
                        i += 1
                        continue
                    if re.match(r"^[ ]{0,3}#{1,2}(?:[ \t]|$)", content):
                        if in_scope:
                            break
                        current = None
                        in_para = False
                        i += 1
                        continue
                current = None
            elif current is not None and not in_bq:
                current["lines"].append(line)
            in_para = False
            i += 1
            continue
        if in_para and SETEXT_UNDERLINE.match(content):
            if not containers:
                if kind == "completion" and in_scope:
                    break
                current = None
            elif current is not None and current["lines"] and current["lines"][-1] != "":
                current["lines"].append("")
            in_para = False
            i += 1
            continue
        if THEMATIC_BREAK.match(content):
            if not containers:
                current = None
            elif current is not None and current["lines"] and current["lines"][-1] != "":
                current["lines"].append("")
            in_para = False
            i += 1
            continue
        if len(content) - len(content.lstrip(" ")) >= 4 and not in_para:
            if current is not None and current["lines"] and current["lines"][-1] != "":
                current["lines"].append("")
            i += 1
            continue
        if not in_para:
            ref_label, next_i = _consume_ref_def(lines, i, content, containers)
            if ref_label is not None:
                if current is not None and current["lines"] and current["lines"][-1] != "":
                    current["lines"].append("")
                in_para = False
                i = next_i
                continue
        in_para = True
        if current is not None:
            if in_bq:
                if current["lines"] and current["lines"][-1] != "":
                    current["lines"].append("")
            else:
                current["lines"].append(line)
                current["classes"] += [m.group(1) for m in CLASS_LINE.finditer(line)]
        i += 1
    return items


def item_class(item):
    """(the item's one class or None, the problem with it or None): an empty or malformed slug, or two different
    slugs, is a problem; the same slug twice is one class."""
    found = set(item["classes"])
    if not found:
        return None, None
    if len(found) > 1:
        return None, f"item {item['number']} names {len(found)} classes ({', '.join(sorted(found))})"
    (slug,) = found
    if not CLASS_SLUG.fullmatch(slug):
        return None, f"item {item['number']} has no valid class (`Class: {slug}`)"
    return slug, None


def empty_ledger():
    return {"passes": [], "classes": {}}


CODE_SPAN_RE = re.compile(r"(`+)(.+?)\1")
_SEV_WORD = r"(?:ERROR|WARN(?:ING)?|INFO|DEBUG|TRACE|NOTE|HINT|FATAL|FAIL|CRITICAL)"
_LOG_TS = r"(?:(?:\d{4}-\d{2}-\d{2}[ T])?\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?\s+)?"
CODE_SPAN_INCLUDE_PREFIX_RE = re.compile(r"^In file included from\s+")
CODE_SPAN_LOG_PREFIX_RE = re.compile(
    rf"^{_LOG_TS}(?:"
    rf"from\s+"
    rf"|(?:(?:-\s+)?[A-Za-z0-9_.-]+\s+-\s+)?{_SEV_WORD}\s+-\s+"
    rf"|(?:"
    rf"[\[(]\s*(?i:{_SEV_WORD})\s*[\])]\s+"
    rf"|{_SEV_WORD}:[A-Za-z0-9_.-]+:\s*"
    rf"|{_SEV_WORD}\s+[A-Za-z0-9_.-]+:\s+"
    rf"|{_SEV_WORD}\s+"
    rf"|(?i:{_SEV_WORD}):\s+"
    rf")(?:\[[^\]\r\n]+\]\s+)*"
    rf")"
)
CODE_SPAN_DIAG_TAIL_RE = re.compile(r":\d+(?::\d+)?:(?:\s+\S|$)")
CODE_SPAN_CITE_RE = re.compile(
    r"^(.+?):(\d+)(?::(\d+))?(?=$|[\s.:?!*\"'~>_])"
)
_EXT_PREFIX = r"(?:[A-Za-z]:[/\\]|\\\\[^\\/\r\n]+\\|(?<!:)//[^\\/\s\r\n]+/|\.\.[/\\]|[/\\](?![/\\]))"
LINE_EXTERNAL_DIAG_RE = re.compile(
    r"^\s*(?:[-*>]+\s*)?(?:(?:Path|Evidence|Location|File)\s*:\s*(?:(?:traced|at|in|from|see)\s+)?)?"
    r"(?P<q>[\"'`]?)(?P<path>" + _EXT_PREFIX + r"[^:\r\n]+?):(\d+)(?::(\d+))?(?P=q)(?=$|:\s+\S)",
    re.IGNORECASE,
)
EXTERNAL_TOKEN_RE = re.compile(
    r"(?:^|[\s`(\[,;*\"'~<_])"
    + _EXT_PREFIX + r"[^\s`()\[\],;<>:\r\n]+"
    r":(\d+)(?::(\d+))?(?=$|[\s`)\],;.:?!*\"'~>_])"
)
QUOTED_EXTERNAL_CITE_RE = re.compile(
    r'(?:"(?P<dpath>' + _EXT_PREFIX + r'[^"\r\n:]+?):(?P<dline>\d+)(?::\d+)?(?="|\:\s+\S)'
    r"|'(?P<spath>" + _EXT_PREFIX + r"[^'\r\n:]+?):(?P<sline>\d+)(?::\d+)?(?='|\:\s+\S)"
    r"|`(?P<bpath>" + _EXT_PREFIX + r"[^`\r\n:]+?):(?P<bline>\d+)(?::\d+)?(?=`|\:\s+\S))"
)
TOKEN_SPLIT_RE = re.compile(r"[\s`()\[\],;<>]+")
PATH_LINE_COL_RE = re.compile(r"^(.+):(\d+):(\d+)$")
PATH_LINE_RE = re.compile(r"^(.+):(\d+)$")
IMPL_LINE_RE = re.compile(r"^\s*-\s+Implemented:\s*(.+)$", re.IGNORECASE)
REPAIR_SHA_IN_RE = re.compile(r"\bin\s+`?([0-9a-f]{7,40})`?(?![A-Za-z0-9])", re.IGNORECASE)
REPAIR_SHA_PAREN_RE = re.compile(r"\(`?([0-9a-f]{7,40})`?\)", re.IGNORECASE)
GAP_LIST_RE = re.compile(r"(?:(?:^|[\s,;(\[])(?:gaps?|findings?)\s+(\d+(?:\s*(?:,|and|&)\s*\d+)*)\b"
                         r"|^\s*(\d+(?:\s*(?:,|and|&)\s*\d+)*)\b)", re.IGNORECASE)
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
ATX_HEADING_RE = re.compile(r"^[ ]{0,3}#{1,6}(?:[ \t]|$)")
REDESIGN_HEADING = re.compile(r"^[ ]{0,3}##[ \t]+Redesign:\s*(\S+)\s*$", re.IGNORECASE)
MECHANISM_LINE = re.compile(r"^\s*(?:-\s*)?(?:\*\*)?Mechanism(?:\*\*)?:\s*(.+?)\s*$", re.IGNORECASE)
REGRESSION_LINE = re.compile(r"^\s*(?:-\s*)?(?:\*\*)?Regression(?:\*\*)?:\s*(.+?)\s*$", re.IGNORECASE)


def _strip_citation_wrappers(tok):
    """Strip surrounding Markdown emphasis, quotes, and trailing sentence punctuation from a token."""
    prev = None
    while tok and tok != prev:
        prev = tok
        tok = tok.strip("*~\"'\u2018\u2019\u201c\u201d").rstrip(".:?!")
        if len(tok) >= 2 and tok.startswith("_") and tok.endswith("_"):
            tok = tok[1:-1]
    return tok


def _split_code_span_list(text):
    """Split a code span on `,` or `;` only after a `:digits` citation boundary (any digit count), in O(n) time
    without slicing the prefix on every separator, so `forge.py:12, forge.py:7` splits into two citations while
    `C:/backup/archive,forge.py:7` stays one path."""
    parts = []
    start = 0
    for i, ch in enumerate(text):
        if ch not in (",", ";"):
            continue
        j = i - 1
        while j >= start and text[j].isspace():
            j -= 1
        digit_end = j
        while j >= start and text[j].isdigit():
            j -= 1
        if j < digit_end and j >= start and text[j] == ":":
            # Do not split millisecond commas inside `HH:MM:SS,mmm` timestamps (with optional Z/+/- offset).
            if (ch == "," and digit_end - j == 2
                    and re.match(r"\d{3}(?:\s|$|[Z+-])", text[i + 1:i + 6])
                    and re.search(r"\d{2}:\d{2}$", text[max(start, j - 5):j])):
                continue
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return parts


def _split_code_span_list_with_sep(text):
    """Like `_split_code_span_list`, returning `(part, trailing_sep)` so GCC include-stack continuations ending in `,`
    (`from forge.py:7,`) keep their comma signal."""
    parts = _split_code_span_list(text)
    if len(parts) == 1:
        return [(parts[0], "")]
    out = []
    pos = 0
    for idx, part in enumerate(parts):
        pos += len(part)
        sep = text[pos] if idx < len(parts) - 1 and pos < len(text) else ""
        pos += len(sep)
        out.append((part, sep))
    return out


def _iter_citation_tokens(line):
    """Yield `(token, from_code_span)` pairs from a single line.
    Inside inline Markdown code spans, split lists only after `:digits`, strip `In file included from ` unconditionally
    and strip `from ` / severity+tag prefixes only when the span carries a `: <message>` / `:` / `,` diagnostic tail
    (never on standalone filenames like `[ERROR] forge.py:7` or `debug-forge.py:1`), and keep any leading
    `path:line[:col]` prefix atomic (including spaces and parentheses), then tokenize any trailing text."""
    pos = 0
    for m in CODE_SPAN_RE.finditer(line):
        if m.start() > pos:
            for tok in TOKEN_SPLIT_RE.split(line[pos:m.start()]):
                if tok:
                    yield tok, False
        for part, trailing_sep in _split_code_span_list_with_sep(m.group(2)):
            raw_chunk = part.strip()
            if not raw_chunk:
                continue
            chunk = CODE_SPAN_INCLUDE_PREFIX_RE.sub("", raw_chunk)
            if CODE_SPAN_DIAG_TAIL_RE.search(chunk):
                chunk = CODE_SPAN_LOG_PREFIX_RE.sub("", chunk)
            elif trailing_sep == "," and chunk.startswith("from "):
                chunk = chunk[5:].lstrip()
            if not chunk:
                continue
            dm = CODE_SPAN_CITE_RE.match(chunk)
            if dm and "://" not in dm.group(0):
                yield dm.group(0), True
                rest = chunk[dm.end():]
                for tok in TOKEN_SPLIT_RE.split(rest):
                    if tok:
                        yield tok, False
            else:
                for tok in TOKEN_SPLIT_RE.split(chunk):
                    if tok:
                        yield tok, False
        pos = m.end()
    if pos < len(line):
        for tok in TOKEN_SPLIT_RE.split(line[pos:]):
            if tok:
                yield tok, False


LEADING_ACTION_VERB_RE = re.compile(
    r"^(?:revisit|inspect|check|see|open|fix|run|edit|read|review|trace|verify|look|compare|test)\s+",
    re.IGNORECASE,
)
PROSE_COPULA_CLAUSE_RE = re.compile(
    r"^\s+(?:is|are|was|were|contains|holds|has|have)\s+[^/\\]+?(?:[,;.]\s+|\s+in\s+)",
    re.IGNORECASE,
)
PROSE_ROOT_CLAUSE_RE = re.compile(
    r"^(?:[A-Za-z]:[/\\]|[/\\](?![/\\]))[^\s/\\,;:]+(?:[/\\][^\s/\\,;:]+)*[/\\]?"
    r"(?:\s+(?:is|are|was|were|contains|holds|has|have)\s+[^/\\]+?(?:[,;.]\s+|\s+in\s+)"
    r"|[,;]\s+(?:inspect|check|see|open|fix|run|edit|read|review|trace|verify|look|compare|test)\s+)",
    re.IGNORECASE,
)
_REFUSAL_FEATURE_NOUN = (
    r"(?:flag|check|guard|rule|mode|setting|option|gate|handler|test|logic|"
    r"path|branch|filter|pattern|regex|detector|rejection)"
)
_NP_END = r"(?=$|[.,;]|\s+(?:for|until|in|on|to|here|now|yet|this|today)\b)"
_REFUSAL_CLAUSE_RE = re.compile(
    r"^\s*(?:(?:we|i|writer|author)\s+)?(?:(?:have|had|will|shall|going\s+to|plan(?:ned)?\s+to|"
    r"decided\s+to|chose\s+to|opted\s+to)\s+)?"
    r"(?:frozen(?![-])|code[- ]freeze\b(?!\s+" + _REFUSAL_FEATURE_NOUN + r"\b)"
    r"|declin(?:e|ed|ing)\b|defer(?:red|ring)?\b|postpon(?:e|ed|ing)\b|waiv(?:e|ed|ing)\b"
    r"|(?:skipped|unchanged|none|n/a)(?=$|[.,;]))"
    r"|\b(?:the\s+)?(?:code|mechanism|implementation|fix|redesign|branch|candidate)\s+(?:is|remains|was)\s+"
    r"(?:frozen(?![-])|declined|deferred|waived|skipped|unchanged|kept\s+as\s+is)\b"
    r"|\bfrozen\s+(?:at|for|on)\b"
    r"|\b(?:declin(?:e|ed|ing)|defer(?:red|ring)?|postpon(?:e|ed|ing)|waiv(?:e|ed|ing))\s+"
    r"(?:to\s+(?:redesign|change|fix|edit)\b|(?:the|this|any|further)\s+"
    r"(?:redesign|heuristic\s+edits?|edit|edits|change|changes|fix|fixes|mechanism|rewrite|refactor|work)" + _NP_END + r")"
    r"|\bskip(?:ped|ping)?(?:\s+(?:the|this|any|further))?\s+"
    r"(?:redesign|change|changes|fix|fixes|mechanism|rewrite|refactor|work)" + _NP_END
    + r"|\b(?:leave|leaving|keep|keeping|kept)\s+(?:(?:the|existing)\s+)?"
    r"(?:code|mechanism|implementation|parser|gate|it|[a-z_][a-z0-9_]*)\s+(?:unchanged|frozen|as\s+is)\b"
    r"|\b(?:did|do|does|will|would|could|should|have|has|had)\s+not\s+"
    r"(?:change|changed|modify|modified|redesign|redesigned|edit|edited|fix|fixed|update|updated|replace|replaced)\s+"
    r"(?:the\s+)?(?:code|mechanism|implementation|parser|gate|it)" + _NP_END
    + r"|(?:^\s*|\b(?:made|make|making|did|do|doing)\s+)no\s+(?:code\s+|mechanism\s+|further\s+)?"
    r"(?:change|changes|redesign|edit|edits|fix|fixes)"
    r"(?=$|[.,;]|\s+(?:was|were|are|is)\s+(?:made|applied|needed|required|done)\b"
    r"|\s+(?:this|in\s+this|for\s+now|here|yet|now|today)\b"
    r"|\s+to\s+(?:the\s+)?(?:code|mechanism|implementation|parser|gate)" + _NP_END + r")",
    re.IGNORECASE,
)
_QUOTED_EXAMPLE_CODE_SPAN_RE = re.compile(
    r"(\b(?:like|such\s+as|e\.g\.|example|examples|phrase|string|text|note|line)\s+)`[^`]*\s[^`]*`",
    re.IGNORECASE,
)


def _strip_mechanism_markup(text):
    """Strip multi-word backticked prose examples preceded by example markers (preserving single code identifiers like
    `` `parser` `` and code-only descriptions like `` `str.split() -> shlex.split()` ``) and inline emphasis."""
    without_examples = _QUOTED_EXAMPLE_CODE_SPAN_RE.sub(r"\1 ", text or "")
    return re.sub(r"[*_`]+", "", without_examples).strip()


def _is_declined_mechanism(text):
    """True when any clause of a `Mechanism:` value states a freeze, decline, deferral, or no-change decision for the
    mechanism/redesign (without false-positiving on parser behavior descriptions like `skip change records` or
    compatibility notes like `no changes to its public API`)."""
    cleaned = _strip_mechanism_markup(text)
    if not cleaned:
        return True
    clauses = [c.strip() for c in re.split(r"[.;\n]+", cleaned) if c.strip()]
    return any(_REFUSAL_CLAUSE_RE.search(clause) for clause in clauses)


def _norm_dir(path):
    """Lexical normalization of a checkout root path with zero live filesystem probes, preserving symlink spellings."""
    return os.path.normcase(os.path.abspath(str(path))).replace("\\", "/").rstrip("/")


def _valid_contained_rel_path(raw_path):
    """Return normalized posix relative path if `raw_path` is a safe contained repo-relative path, else None."""
    if not raw_path or raw_path.startswith(("/", "\\")) or ":" in raw_path:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_path):
        return None
    parts = raw_path.replace("\\", "/").split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    return "/".join(parts)


def _split_repo_root_tail(path, repo_root):
    """Classify a matched external-root path against `repo_root`: returns `("prose", None, None)` for a prose
    checkout mention, `("rel", literal_rel, stripped_rel)` for a comma/semicolon-separated repo-relative path
    (where `stripped_rel` is the optional leading-verb-stripped fallback when `literal_rel` starts with an action
    verb), or `("external", None, None)` otherwise."""
    if not repo_root:
        return "external", None, None
    norm_root = _norm_dir(repo_root)
    cand = os.path.normcase(path).replace("\\", "/")
    if not cand.startswith(norm_root):
        return "external", None, None
    raw_rest = path[len(norm_root):]
    if raw_rest[:1] in ("/", "\\") and (len(raw_rest) == 1 or raw_rest[1] in (" ", "\t", ",", ";")):
        raw_rest = raw_rest[1:]
    if not raw_rest:
        return "prose", None, None
    if raw_rest[0] in (" ", "\t"):
        pm = re.match(r"^\s*\([^)\r\n]+\)\s*(.*)$", raw_rest)
        if pm:
            raw_rest = pm.group(1)
            if not raw_rest:
                return "prose", None, None
        elif PROSE_COPULA_CLAUSE_RE.match(raw_rest):
            return "prose", None, None
        else:
            return "external", None, None
    if raw_rest[0] in (",", ";"):
        after = raw_rest[1:].lstrip().strip()
        stripped = LEADING_ACTION_VERB_RE.sub("", after, count=1).strip()
        return "rel", after, (stripped if stripped != after else None)
    if raw_rest[0] == "." and (len(raw_rest) == 1 or raw_rest[1].isspace()):
        return "prose", None, None
    return "external", None, None


def _starts_with_repo_root(path, repo_root):
    kind, literal, stripped = _split_repo_root_tail(path, repo_root)
    if kind == "prose":
        return True
    if kind == "rel":
        return _valid_contained_rel_path(literal) is not None or (
            stripped is not None and _valid_contained_rel_path(stripped) is not None
        )
    return False


def _path_has_prose_clause(path, repo_root=None):
    """True when a matched external-root span is a prose checkout mention or a repo-root + contained relative pair,
    never rescuing a directory path whose segments happen to contain `is` or `inspect`."""
    if _starts_with_repo_root(path, repo_root):
        return True
    return bool(PROSE_ROOT_CLAUSE_RE.match(path))


def _resolve_candidate_rel(literal_rel, stripped_rel, repo_root, candidate, path_cache=None):
    """Choose between `literal_rel` and `stripped_rel` when a repo-root tail starts with an action verb (e.g.
    `test data/forge.py` vs `revisit Dockerfile`). Gives `literal_rel` precedence at the committed `candidate` via
    `git ls-tree --name-only` (cached per `(candidate, norm_lit)`); returns `(None, True)` on any Git/OS read error
    so callers fall back conservatively."""
    norm_lit = _valid_contained_rel_path(literal_rel)
    norm_strip = _valid_contained_rel_path(stripped_rel) if stripped_rel is not None else None
    if norm_strip is None:
        return norm_lit, False
    if norm_lit is None:
        return norm_strip, False
    if repo_root and candidate:
        key = (candidate, norm_lit)
        if path_cache is not None and key in path_cache:
            exists, git_err = path_cache[key]
        else:
            done = _git_in(repo_root, "ls-tree", "--name-only", candidate, "--", norm_lit)
            if done is None or done.returncode != 0:
                exists, git_err = False, True
            else:
                exists, git_err = bool(done.stdout.strip()), False
            if path_cache is not None:
                path_cache[key] = (exists, git_err)
        if git_err:
            return None, True
        return (norm_lit if exists else norm_strip), False
    return norm_strip, False


def _quoted_match_parts(qm):
    """Return `(quote_char, raw_path, line_str)` for a `QUOTED_EXTERNAL_CITE_RE` match."""
    if qm.group("dpath") is not None:
        return '"', qm.group("dpath"), qm.group("dline")
    if qm.group("spath") is not None:
        return "'", qm.group("spath"), qm.group("sline")
    return "`", qm.group("bpath"), qm.group("bline")


def _interpret_quoted_external(qm, repo_root=None, candidate=None, path_cache=None):
    """Single authoritative classification for a `QUOTED_EXTERNAL_CITE_RE` match across `"..."`, `'...'`, and
    `` `...` ``: returns `("cite", (rel, line_no))` for a repo-root + contained relative path, `("prose", None)`
    for a prose checkout clause, or `("invalid", None)` for an external citation or Git error."""
    _q, raw_path, line_str = _quoted_match_parts(qm)
    if "://" in raw_path:
        return "prose", None
    kind, literal, stripped = _split_repo_root_tail(raw_path, repo_root)
    if kind == "rel":
        norm_rel, git_err = _resolve_candidate_rel(literal, stripped, repo_root, candidate, path_cache=path_cache)
        if git_err or norm_rel is None or len(line_str) > 9 or line_str.startswith("0") or int(line_str) <= 0:
            return "invalid", None
        return "cite", (norm_rel, int(line_str))
    if kind == "prose" or PROSE_ROOT_CLAUSE_RE.match(raw_path):
        return "prose", None
    return "invalid", None


def _parse_item_citations(item, repo_root=None, candidate=None, path_cache=None):
    """Return `(citations, has_invalid)` for one finding item's own unfenced lines.
    Uses unambiguous delimiters only: quoted external/checkout spans across `"..."`, `'...'`, and `` `...` `` get
    one authoritative interpretation first (emitting a single contained repo-relative path with literal-path
    precedence at `candidate`, or setting `has_invalid=True` while masking the span before token/external scans);
    remaining inline code spans preserve spaces, parentheses, and commas inside filenames; non-whitespace external
    tokens (including UNC paths) set `has_invalid=True`; unquoted plain text is whitespace-tokenized."""
    found = []
    seen = set()
    has_invalid = False
    if path_cache is None:
        path_cache = {}
    for line in item.get("lines", ()):
        masked = []
        for qm in QUOTED_EXTERNAL_CITE_RE.finditer(line):
            qchar, _raw_path, _line_str = _quoted_match_parts(qm)
            qkind, qval = _interpret_quoted_external(qm, repo_root=repo_root, candidate=candidate,
                                                     path_cache=path_cache)
            if qkind == "cite":
                if qval not in seen:
                    seen.add(qval)
                    found.append(qval)
                end = qm.end() + (1 if qm.end() < len(line) and line[qm.end()] == qchar else 0)
                masked.append((qm.start(), end))
            elif qkind == "invalid":
                has_invalid = True
                end = qm.end() + (1 if qm.end() < len(line) and line[qm.end()] == qchar else 0)
                masked.append((qm.start(), end))
        if masked:
            pieces = []
            pos = 0
            for start, end in masked:
                pieces.append(line[pos:start])
                pieces.append(" " * (end - start))
                pos = end
            pieces.append(line[pos:])
            scan_line = "".join(pieces)
        else:
            scan_line = line
        if EXTERNAL_TOKEN_RE.search(scan_line):
            has_invalid = True
        lm = LINE_EXTERNAL_DIAG_RE.match(scan_line)
        if lm and not _path_has_prose_clause(lm.group("path"), repo_root=repo_root):
            has_invalid = True
        for raw_tok, from_code_span in _iter_citation_tokens(scan_line):
            if not raw_tok or "://" in raw_tok:
                continue
            tok = _strip_citation_wrappers(raw_tok)
            if not tok or "://" in tok:
                continue
            m = PATH_LINE_COL_RE.fullmatch(tok) or PATH_LINE_RE.fullmatch(tok)
            if not m:
                continue
            raw_path, line_str = m.group(1), m.group(2)
            # Ignore pure-digit clocks like 12:30 or 12:30:45.
            if raw_path.isdigit():
                continue
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in raw_path):
                has_invalid = True
                continue
            # Check if this token looks like a path/file citation (contains `/`, `\`, `.`, is a valid identifier, or
            # is an atomic code-span path/filename such as `old (backup) Dockerfile:1`).
            is_path_like = (from_code_span
                            or "/" in raw_path or "\\" in raw_path or "." in raw_path
                            or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", raw_path) is not None)
            if not is_path_like:
                continue
            if (raw_path.startswith(("/", "\\")) or ":" in raw_path
                    or len(line_str) > 9 or line_str.startswith("0")):
                has_invalid = True
                continue
            parts = raw_path.replace("\\", "/").split("/")
            if any(p in ("", ".", "..") for p in parts):
                has_invalid = True
                continue
            rel = "/".join(parts)
            line_no = int(line_str)
            if line_no <= 0:
                has_invalid = True
                continue
            key = (rel, line_no)
            if key not in seen:
                seen.add(key)
                found.append(key)
    return found, has_invalid


def _item_citations(item):
    """Eligible repo-relative `(posix_path, line_no)` citations inside one finding item's own unfenced lines."""
    return _parse_item_citations(item)[0]


def _git_in(repo_root, *args, timeout=15, env=None):
    if any("\x00" in str(a) for a in args):
        return None
    try:
        return subprocess.run(
            ["git", *args], cwd=repo_root, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _writer_tails_between(found, last_returned, stop_before=None):
    """Per-pass writer-authored `(writer_lines, writer_raw)` tails belonging to `last_returned` and any trailing
    unreturned reconciliation attempts recorded after it, stopping before `stop_before` (a later returned pass)."""
    def pair(entry):
        nonblank = list(entry.get("writer_lines", []))
        raw = list(entry.get("writer_raw", nonblank))
        return (nonblank, raw)

    tails = [pair(last_returned)]
    recons = found.get("reconciliations", [])
    start = next((idx + 1 for idx, entry in enumerate(recons) if entry is last_returned), 0)
    for entry in recons[start:]:
        if stop_before is not None and entry is stop_before:
            break
        if returned_one_pass(entry, "reconciliation"):
            break
        tails.append(pair(entry))
    return tails


def _has_plain_value(text):
    cleaned = re.sub(r"[`*_~()\[\]{}<>,.;:!?\-\s]+", "", text or "")
    return bool(cleaned)


def _strip_html_comments(text):
    return HTML_COMMENT_RE.sub("", text or "")


def valid_redesign_notes(tails, *, reject_declined=True):
    """Set of valid class slugs that have a complete, unfenced, uncommented `## Redesign: <slug>` block with
    non-empty `Mechanism:` and `Regression:` lines inside the same writer-authored tail. When `reject_declined` is
    true (the default), explicit code-freeze, declined, deferred, or no-change `Mechanism:` lines receive no credit."""
    valid = set()
    for _nonblank, raw in tails:
        uncommented = _strip_html_comments("\n".join(unfenced("\n".join(raw))))
        lines = uncommented.splitlines()
        i = 0
        while i < len(lines):
            m = REDESIGN_HEADING.match(lines[i])
            if not m:
                i += 1
                continue
            slug = m.group(1)
            i += 1
            body = []
            while i < len(lines) and not ATX_HEADING_RE.match(lines[i]):
                body.append(lines[i])
                i += 1
            if not CLASS_SLUG.fullmatch(slug):
                continue
            has_mech = any(
                (mm := MECHANISM_LINE.match(b))
                and _has_plain_value(mm.group(1))
                and (not reject_declined or not _is_declined_mechanism(mm.group(1)))
                for b in body
            )
            has_reg = any(
                (rm := REGRESSION_LINE.match(b)) and _has_plain_value(rm.group(1))
                for b in body
            )
            if has_mech and has_reg:
                valid.add(slug)
    return valid


def _resolve_commit_sha(repo_root, sha, sha_cache):
    if sha in sha_cache:
        return sha_cache[sha]
    if repo_root is None:
        sha_cache[sha] = sha
        return sha
    done = _git_in(repo_root, "rev-parse", "--verify", f"{sha}^{{commit}}")
    resolved = done.stdout.strip().lower() if done and done.returncode == 0 and done.stdout.strip() else sha.lower()
    sha_cache[sha] = resolved
    return resolved


def _extract_gap_numbers(body):
    nums = set()
    for gm in GAP_LIST_RE.finditer(body):
        raw = gm.group(1) or gm.group(2)
        for token in re.findall(r"\d+", raw):
            nums.add(int(token))
    return nums


def _extract_repair_shas(body, repo_root):
    """Extract only repair-commit SHAs (`in <sha>` or `(<sha>)`), ignoring explanatory historical SHAs like `from <sha>`."""
    found = [m.group(1).lower() for m in REPAIR_SHA_IN_RE.finditer(body)]
    found += [m.group(1).lower() for m in REPAIR_SHA_PAREN_RE.finditer(body)]
    seen = []
    for s in found:
        if repo_root is None and s.isdigit():
            continue
        if s not in seen:
            seen.append(s)
    return seen


def _logical_implemented_bodies(raw):
    """Assemble `- Implemented:` entries including indented continuation lines, stripping fenced blocks."""
    lines = unfenced("\n".join(raw))
    bodies = []
    i = 0
    while i < len(lines):
        m = IMPL_LINE_RE.match(lines[i])
        if not m:
            i += 1
            continue
        parts = [m.group(1).strip()]
        i += 1
        while i < len(lines):
            nxt = lines[i]
            if not nxt.strip() or ATX_HEADING_RE.match(nxt) or re.match(r"^\s*[-*+]\s+", nxt):
                break
            if nxt.startswith((" ", "\t")):
                parts.append(nxt.strip())
                i += 1
            else:
                break
        bodies.append(" ".join(parts))
    return bodies


def _record_repair_commits(found, entry, next_entry, pass_items, repo_root, commit_classes, sha_cache):
    """Map `- Implemented:` repair commit SHAs in the writer tails after `entry` to the class(es) they repaired."""
    num_to_class = {}
    known_slugs = set()
    for item in pass_items:
        slug = item.get("effective_class")
        if slug:
            num_to_class[item["number"]] = slug
            known_slugs.add(slug)
    if not num_to_class:
        return
    for _nonblank, raw in _writer_tails_between(found, entry, stop_before=next_entry):
        for body in _logical_implemented_bodies(raw):
            shas = _extract_repair_shas(body, repo_root)
            if not shas:
                continue
            matched_classes = {num_to_class[n] for n in _extract_gap_numbers(body) if n in num_to_class}
            for slug in known_slugs:
                if re.search(rf"(?<![A-Za-z0-9-]){re.escape(slug)}(?![A-Za-z0-9-])", body):
                    matched_classes.add(slug)
            if not matched_classes:
                continue
            for raw_sha in shas:
                full = _resolve_commit_sha(repo_root, raw_sha, sha_cache)
                if repo_root is not None and len(full) != 40:
                    continue
                commit_classes.setdefault(full, set()).update(matched_classes)


def _kept_blame(repo_root, candidate, rel_path):
    """The file that keeps the blame of a path at a commit, in the repository's own git folder, or None. That answer never
    changes, and asking git for all of them again took five of the eight seconds of every plan query in the SDK's
    repository, and more than two minutes on a Windows build machine (2026-12-25). Only for a full commit id, and not in a
    shallow copy, whose blame ends where its history does."""
    if not re.fullmatch(r"[0-9a-f]{40}", candidate):
        return None
    try:
        folder = Path(repo_root) / ".git"
        if folder.is_file():  # a worktree: its folder names the one they all share
            folder = Path(repo_root) / folder.read_text(encoding="utf-8").removeprefix("gitdir:").strip()
            folder = folder / (folder / "commondir").read_text(encoding="utf-8").strip()
        if not (folder / "objects").is_dir() or (folder / "shallow").exists():
            return None
    except (OSError, ValueError):
        return None
    return folder / "conclave-blame" / candidate / (hashlib.sha256(str(rel_path).encode("utf-8")).hexdigest()[:24] + ".json")


def _blame_file_lines(repo_root, candidate, rel_path):
    kept = _kept_blame(repo_root, candidate, rel_path)
    if kept is not None:
        try:
            return {int(line): sha for line, sha in json.loads(kept.read_text(encoding="utf-8")).items()}
        except (OSError, ValueError, AttributeError):
            pass  # not kept yet, or not readable: ask git
    lines_map = _ask_blame(repo_root, candidate, rel_path)
    if kept is not None and lines_map:
        part = None
        try:
            kept.parent.mkdir(parents=True, exist_ok=True)
            handle, part = tempfile.mkstemp(dir=kept.parent)
            with open(handle, "w", encoding="utf-8") as out:
                json.dump(lines_map, out)
            os.replace(part, kept)
        except OSError:  # a reviewer's read-only sandbox, or another process with the file open
            if part is not None:
                with contextlib.suppress(OSError):
                    os.unlink(part)
    return lines_map


def _ask_blame(repo_root, candidate, rel_path):
    # One answer for a commit on every machine: no replaced commits, and none of a person's own blame settings.
    look = ("--no-replace-objects", "-c", "diff.algorithm=default", "blame",
            "--ignore-revs-file", "", "--no-textconv", "--porcelain", candidate, "--", rel_path)
    done = _git_in(repo_root, *look)
    if done and done.returncode:  # a person's blame.ignoreRevsFile that this repository lacks stops git altogether
        done = _git_in(repo_root, *look, env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull})
    lines_map = {}
    if done and done.returncode == 0 and done.stdout:
        expect_header = True
        for raw in done.stdout.split("\n"):
            if expect_header:
                parts = raw.split()
                if len(parts) >= 3 and len(parts[0]) == 40 and parts[0] != "0" * 40 and parts[2].isdigit():
                    lines_map[int(parts[2])] = parts[0].lower()
                expect_header = False
            elif raw.startswith("\t"):
                expect_header = True
    return lines_map


def _blame_commit_at(repo_root, candidate, rel_path, line_no, blame_cache):
    file_key = (candidate, rel_path)
    if file_key not in blame_cache:
        blame_cache[file_key] = _blame_file_lines(repo_root, candidate, rel_path)
    return blame_cache[file_key].get(line_no)


def _prefetch_blames(chain, levels, repo_root, blames):
    """Populate `blames` in parallel for every `(candidate, rel_path)` pair cited by blocking open items in passes
    after the completion review, so long chains do not serialize dozens of `git blame` subprocesses."""
    if not repo_root or len(chain) < 2:
        return
    if not any(IMPLEMENTED_LINE.search(entry.get("tail") or "") for _name, entry in chain[:-1]):
        return
    needed = []
    seen = set()
    for name, entry in chain[1:]:
        cand = entry.get("candidate")
        if not cand:
            continue
        for item in finding_items(entry.get("review"), "reconciliation"):
            if item["state"] != "open" or item["severity"] not in levels:
                continue
            citations, has_invalid = _parse_item_citations(item, repo_root=repo_root, candidate=cand)
            if has_invalid or not citations:
                continue
            for rel_path, _line_no in citations:
                key = (cand, rel_path)
                if key not in blames and key not in seen:
                    seen.add(key)
                    needed.append(key)
    if len(needed) <= 1:
        return
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=min(8, len(needed))) as pool:
        futures = {pool.submit(_blame_file_lines, repo_root, cand, rel): (cand, rel) for cand, rel in needed}
        for fut, key in futures.items():
            blames[key] = fut.result()


def _blame_item_class(item, candidate, commit_classes, repo_root, blame_cache):
    """Return the single unambiguous prior class whose repair commit added a line cited by `item`, else None.
    Shared repair commits (mapping to 2+ classes), conflicting citations across different classes, or any missing or
    unblamable eligible citation fall back conservatively to None (keeping the item's reported slug)."""
    if not repo_root or not candidate or not commit_classes:
        return None
    citations, has_invalid = _parse_item_citations(item, repo_root=repo_root, candidate=candidate)
    if has_invalid or not citations:
        return None
    matched = set()
    for rel_path, line_no in citations:
        adding = _blame_commit_at(repo_root, candidate, rel_path, line_no, blame_cache)
        if not adding:
            return None  # missing file or out-of-range citation: conservative fallback to reported slug
        classes = commit_classes.get(adding)
        if classes is None:
            prefixes = [c for sha, c in commit_classes.items() if adding.startswith(sha)]
            if len(prefixes) == 1:
                classes = prefixes[0]
            elif len(prefixes) > 1:
                return None
        if not classes:
            continue
        if len(classes) > 1:
            return None  # shared repair commit: ambiguous, do not guess
        matched.update(classes)
        if len(matched) > 1:
            return None  # conflicting citations from different repair classes
    return next(iter(matched)) if len(matched) == 1 else None


def build_ledger(text, levels, *, repo_root=None, sha_cache=None, blame_cache=None):
    """`ledger_from_findings` of a findings file's text."""
    return ledger_from_findings(read_findings(text or ""), levels, repo_root=repo_root,
                                sha_cache=sha_cache, blame_cache=blame_cache)


def ledger_from_findings(found, levels, *, repo_root=None, max_passes=None, sha_cache=None, blame_cache=None):
    """The section's ledger from its findings file: the returned completion review, then each returned
    reconciliation (an incomplete attempt or an outage counts for nothing), read item by item. A class is `open` in a
    pass when any of its items is open at one of `levels`, `below` when its open items are all below them, `closed`
    when its items are all closed; a class a pass does not name keeps its state. When `repo_root` is supplied, open
    blocking items whose eligible `file:line` citations blame unambiguously to a single-class prior repair commit are
    attributed to that prior class (retaining the reported slug under `aliases`). Each class records the passes it was
    open in, how often it reopened after being closed, and the pass and candidate that closed it."""
    ledger = empty_ledger()
    if not found:
        return ledger
    chain = [("completion", e) for e in found["completions"] if returned_one_pass(e, "completion")][:1]
    chain += [(f"reconciliation {n}", e) for n, e in
              enumerate((e for e in found["reconciliations"] if returned_one_pass(e, "reconciliation")), 1)]
    if max_passes is not None:
        chain = chain[:max_passes]
    commit_classes = {}
    shas = {} if sha_cache is None else sha_cache
    blames = {} if blame_cache is None else blame_cache
    _prefetch_blames(chain, levels, repo_root, blames)
    alias_to_effective = {}
    for idx, (name, entry) in enumerate(chain):
        kind = "completion" if name == "completion" else "reconciliation"
        by_class = {}
        pass_items = finding_items(entry.get("review"), kind)
        for item in pass_items:
            slug, _ = item_class(item)
            effective = slug
            if item["state"] == "open" and item["severity"] in levels and repo_root and commit_classes:
                blamed = _blame_item_class(item, entry.get("candidate"), commit_classes, repo_root, blames)
                if blamed and blamed in ledger["classes"]:
                    effective = blamed
            elif slug and slug in alias_to_effective and slug not in ledger["classes"]:
                effective = alias_to_effective[slug]
            item["effective_class"] = effective
            if effective:
                by_class.setdefault(effective, []).append((item, slug))
        ledger["passes"].append({"pass": name, "candidate": entry.get("candidate")})
        for effective, pairs in sorted(by_class.items()):
            items = [p[0] for p in pairs]
            if any(i["state"] == "open" and i["severity"] in levels for i in items):
                state = "open"
            elif any(i["state"] == "open" for i in items):
                state = "below"
            else:
                state = "closed"
            record = ledger["classes"].setdefault(effective, {"state": None, "open_in": [], "reopened": 0,
                                                              "closed_at": None})
            for _item, reported_slug in pairs:
                if reported_slug and reported_slug != effective:
                    aliases = record.setdefault("aliases", [])
                    if reported_slug not in aliases:
                        aliases.append(reported_slug)
                    alias_to_effective[reported_slug] = effective
            if state == "open" and record["state"] == "closed":
                record["reopened"] += 1
            if state == "open":
                record["open_in"].append(name)
                record["closed_at"] = None
            elif state == "closed" and record["state"] != "closed":
                record["closed_at"] = {"pass": name, "candidate": entry.get("candidate")}
            record["state"] = state
        next_entry = chain[idx + 1][1] if idx + 1 < len(chain) else None
        _record_repair_commits(found, entry, next_entry, pass_items, repo_root, commit_classes, shas)
    return ledger


def redesign_needed(found, schedule, *, prefix_len=None, repo_root=None, sha_cache=None, blame_cache=None,
                    reject_declined=True):
    """Single redesign gate shared by dispatch and `stamp`. For a pin with `finding_classes = true`, returns
    `(due, ledger, redesigned)` over the first `prefix_len` returned passes (completion + reconciliations): `due` is
    the sorted list of `(class_slug, open_in_passes)` for every currently-open blocking class with `>= 3` open passes
    (2nd reopen/re-report) that lacks a valid `## Redesign: <class_slug>` note in the writer tail between that pass
    and the next reconciliation. Returns `([], empty_ledger(), set())` when `finding_classes` is not enabled."""
    if not found or not review_pin.finding_classes(schedule):
        return [], empty_ledger(), set()
    chain = [e for e in found.get("completions", []) if returned_one_pass(e, "completion")][:1]
    chain += [e for e in found.get("reconciliations", []) if returned_one_pass(e, "reconciliation")]
    if not chain:
        return [], empty_ledger(), set()
    n = len(chain) if prefix_len is None else min(prefix_len, len(chain))
    levels = schedule.get("blocking", list(review_pin.SEVERITIES))
    if blame_cache is not None and repo_root and len(chain) > 1:
        named = [("completion", chain[0])] + [(f"reconciliation {i}", e) for i, e in enumerate(chain[1:], 1)]
        _prefetch_blames(named, levels, repo_root, blame_cache)
    ledger = ledger_from_findings(found, levels, repo_root=repo_root, max_passes=n,
                                  sha_cache=sha_cache, blame_cache=blame_cache)
    stop_before = chain[n] if n < len(chain) else None
    tails = _writer_tails_between(found, chain[n - 1], stop_before=stop_before)
    redesigned = valid_redesign_notes(tails, reject_declined=reject_declined)
    due = sorted(
        (slug, list(rec["open_in"]))
        for slug, rec in ledger["classes"].items()
        if rec["state"] == "open" and len(rec["open_in"]) >= 3 and slug not in redesigned
    )
    return due, ledger, redesigned


def terminal_recurrence(schedule, chain, ledger, due_redesign, redesigned):
    """Shared terminal recurrence check for dispatch and `stamp`: returns the stalling count when `recurrence_cap`
    terminally stops the chain, or None when the chain may continue or still owes a redesign pass first."""
    recurred = review_pin.recurrence_stalled(schedule, chain, ledger=ledger, redesigned_classes=redesigned)
    if not recurred:
        return None
    cap = review_pin.recurrence_cap(schedule)
    if not review_pin.finding_classes(schedule):
        return recurred
    if not due_redesign or (cap is not None and cap < 3) or any(
        r["state"] == "open" and len(r["open_in"]) > (cap or 0)
        for r in (ledger or {}).get("classes", {}).values()
    ):
        return recurred
    return None


def class_problems(review, kind, levels, ledger):
    """Why a completion or reconciliation reply cannot be followed by the ledger, as reasons (empty when it can): a
    completion with blocking findings and no `## Gap list` (a fenced one is an example), a blocking HIGHEST with no
    tracked open item at a blocking level, an open item at a blocking level with no single valid class, a
    reconciliation that leaves a class the ledger holds open unaccounted for, or a closed item naming a class the
    ledger does not hold. A classless closed item is a gap from before classes and is accepted."""
    problems, named = [], set()
    if kind == "completion" and not any(GAP_LIST_HEADING.match(line.strip()) for line in unfenced(review)) \
            and declared_highest(review) in levels:
        problems.append("no ## Gap list heading for its blocking findings")
    items = finding_items(review, kind)  # read once for every check below
    alias_map = {alias: effective for effective, r in ledger["classes"].items() for alias in r.get("aliases", ())}
    for item in items:
        slug, problem = item_class(item)
        if problem:
            problems.append(problem)
            continue
        if slug:
            named.add(slug)
            if slug in alias_map and slug not in ledger["classes"]:
                named.add(alias_map[slug])
        if item["state"] == "open" and item["severity"] in levels and not slug:
            problems.append(f"item {item['number']} ({item['severity']}) has no Class line")
        if kind == "reconciliation" and item["state"] == "closed" and slug \
                and slug not in ledger["classes"] and slug not in alias_map:
            problems.append(f"item {item['number']} closes class {slug}, which the ledger does not hold")
    # The tracked list and the HIGHEST line must agree whenever either names a blocking level: a blocking finding left
    # out of the list (in part 1, behind a lesser gap, unlabelled) escapes the ledger, and a blocking item under a
    # lesser HIGHEST (`HIGHEST: none`, `COMPLETION: complete`) would close the section with it open.
    declared = declared_highest(review)
    worst = min((i["severity"] for i in items if i["state"] == "open" and i["severity"]), default="none")
    any_blocking = any(i["state"] == "open" and i["severity"] in levels for i in items)
    # The verdict too: a tracked open item at a blocking level cannot sit under a complete verdict, whatever HIGHEST
    # says (under blocking = ["P1", "P3"] a worst P2 is not blocking while a listed P3 is).
    last = ([x.strip() for x in (review or "").splitlines() if x.strip()] or [""])[-1]
    if any_blocking and not problems and last in (f"{kind.upper()}: complete",):
        problems.append(f"a tracked open item at a blocking level under {last}")
    if (declared in levels or any_blocking) and not problems and worst != declared:  # either way round, any levels
        where = "gap list" if kind == "completion" else "tracked"
        problems.append(f"no {where} item at its HIGHEST {declared}" if worst == "none"
                        else f"the {where} items' worst is {worst}, not its HIGHEST {declared}")
    if kind == "reconciliation":
        unaccounted = sorted(s for s, r in ledger["classes"].items() if r["state"] == "open" and s not in named)
        if unaccounted:
            problems.append(f"the ledger's open class{'es' if len(unaccounted) > 1 else ''} "
                            f"{', '.join(unaccounted)} not reported closed or open")
    return problems


def ledger_lines(ledger):
    """The ledger as the lines a reconciliation prompt and `--ledger` print."""
    if not ledger["classes"]:
        return ["No class recorded yet."]
    out = []
    for slug, r in sorted(ledger["classes"].items()):
        where = f"open in {', '.join(r['open_in'])}" if r["open_in"] else "never open at a blocking level"
        if r["state"] == "closed" and r["closed_at"]:
            now = f"closed at {r['closed_at']['pass']} (`{(r['closed_at']['candidate'] or '')[:8]}`)"
        else:
            now = {"open": "open", "below": "below the blocking levels", "closed": "closed"}[r["state"]]
        reopened = f", reopened {r['reopened']} time{'s' if r['reopened'] != 1 else ''}" if r["reopened"] else ""
        aliases = (f" (also reported as {', '.join(f'`{a}`' for a in r['aliases'])})"
                   if r.get("aliases") else "")
        out.append(f"- `{slug}`{aliases}: {now}; {where}{reopened}")
    return out


def ledger_block(ledger):
    """The prompt section showing a reconciliation the ledger it must account for."""
    return "\n".join(["", "", "## Finding ledger (from scripts/review-dispatch.py)", "", *ledger_lines(ledger)]) + "\n"

class Unrecorded(Exception):
    """The findings file cannot be read back, so a round is not appended to it."""


def existing_findings(path, what):
    """A findings file's text as stored, or `Unrecorded` when it cannot be read."""
    try:
        # Bytes, not read_text: universal newlines would turn a stored lone "\r" into a line break and move the
        # line count of an earlier round.
        return path.read_bytes().decode("utf-8") if path.exists() else ""
    except (OSError, UnicodeDecodeError) as exc:
        raise Unrecorded(f"{path} cannot be read back ({exc}), so the {what} was not recorded") from None


def append_findings(path, existing, lines):
    # Always one blank line before the heading, even when the file already ends in one: a review whose last line is
    # empty also ends the file in "\n\n", and the reader needs a blank line after the review's own lines.
    separator = "" if not existing else ("\n" if existing.endswith("\n") else "\n\n")
    atomic_write(path, existing + separator + "\n".join(lines))


def record(path, result, when, candidate=None):
    """Append one round and return its number, with the `candidate` commit it reviewed when one was named. A findings file the reader cannot read back gets nothing appended:
    numbering it would have to guess (counting headings counts quoted ones), so `Unrecorded` is raised instead."""
    existing = existing_findings(path, "round")
    known = read_rounds(existing)
    if known is None:
        raise Unrecorded(f"{path} cannot be read back (a round heading or line is not in the format --record writes"
                         f"{unreadable_heading(existing)}; {RESERVED_NAMES}), so the round was not recorded")
    number = len(known) + 1
    who = f"{result['reviewer']} (`{result['model']}` via `{result['cli']}`)" if result["reviewer"] else "none"
    review = raw_lines(result["review"] or "No reviewer returned a review. This round is not an approval.")
    if not COUNT.fullmatch(str(len(review))) or not ROUND_HEADING.match(f"## Round {number}: none"):
        raise Unrecorded(f"the review or the round number is past what {path} can be read back with, "
                         f"so the round was not recorded")
    lines = [f"## Round {number}: {who}", "", f"- Writer: {result['writer']}"]
    if result.get("writer_model"):
        lines.append(f"- Writer model: {result['writer_model']}")
    lines.append(f"- Run: {when}")
    lines += [f"- Candidate: {candidate}"] if candidate else []
    lines += metadata(result)
    lines += [f"- Lines: {len(review)}", f"- Digest: {digest(review)}", "", *review, ""]
    append_findings(path, existing, lines)
    return number


def metadata(result):
    lines = [f"- Effort: {result['effort']}"] if result.get("effort") else []
    if result.get("lenses"):
        lines.append(f"- Lenses: {', '.join(result['lenses'])}")
    return lines + [f"- Skipped: {f['reviewer']} ({f['reason']})" for f in result["failover"]]


def record_completion(path, result, when, candidate, kind="completion"):
    """Append the completion review (or, by kind, the plan or a reconciliation review). The plan and completion
    reviews are one pass each: a findings file that already holds a returned one gets nothing appended (`Unrecorded`),
    and neither does one the reader cannot read. Reconciliations repeat; `check_three_pass_order` bounds them."""
    prefix, _, key = PASSES[kind]
    what = f"{kind} review"
    existing = existing_findings(path, what)
    found = read_findings(existing)
    if found is None:
        raise Unrecorded(f"{path} cannot be read back (a heading or line is not in the format --record writes"
                         f"{unreadable_heading(existing)}; {RESERVED_NAMES}), so the {what} was not recorded")
    if kind != "reconciliation" and any(returned_one_pass(entry, kind) for entry in found[key]):
        raise Unrecorded(f"{path} already holds a {what}; it is one pass, so this one was not recorded")
    who = f"{result['reviewer']} (`{result['model']}` via `{result['cli']}`)" if result["reviewer"] else "none"
    review = raw_lines(result["review"] or f"No reviewer returned a {what}. This pass is not an approval.")
    if not COUNT.fullmatch(str(len(review))):
        raise Unrecorded(f"the review is past what {path} can be read back with, so it was not recorded")
    lines = [f"{prefix}: {who}", "", f"- Writer: {result['writer']}"]
    if result.get("writer_model"):
        lines.append(f"- Writer model: {result['writer_model']}")
    lines += [f"- Run: {when}", f"- Candidate: {candidate}"]
    lines += metadata(result)
    lines += [f"- Lines: {len(review)}", f"- Digest: {digest(review)}", "", *review, ""]
    append_findings(path, existing, lines)


def git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, timeout=60)


def descends(older, newer):
    """True when commit `older` is `newer` or an ancestor of it."""
    return git("merge-base", "--is-ancestor", older, newer).returncode == 0


def receipts_folder():
    """The project's findings folder, repository-relative (todo/plan.json's layout.receipts, docs/reviews by
    default); a layout that cannot be read is refused."""
    try:
        return review_layout.receipts_folder(ROOT)
    except review_layout.LayoutError as exc:
        raise Refused(str(exc)) from None


def section_findings_pattern():
    """A section's findings file, `<receipts>/<NN-domain>/D<NN>-T<NN>-s<N>.md`. Windows opens `DOCS/Reviews/...` as
    the same file, so there the name is matched without regard to case: a section's rules cannot be stepped around by
    respelling its findings file."""
    return re.compile(re.escape(receipts_folder())
                      + r"/[0-9]{2}-[A-Za-z0-9_-]+/D[0-9]{2}-T[0-9]{2}-s[1-9][0-9]*\.md$",
                      re.IGNORECASE if os.name == "nt" else 0)


def section_record(record_path):
    """True for a findings file named for a TODO section, `<receipts>/<NN-domain>/D<NN>-T<NN>-s<N>.md`: the file
    whose passes have an order. Any other findings file is a standalone review. The folder is the repository's, so
    the path is matched whole from the repository root: `docs/reviews/...` is not a file in a folder named `reviews`."""
    if not record_path:
        return False
    try:
        relative = Path(os.path.realpath(record_path)).relative_to(ROOT).as_posix()
    except ValueError:  # outside the repository: never a section's findings file
        return False
    return bool(section_findings_pattern().fullmatch(relative))


def returned_plan(record_path):
    """The one returned plan review recorded in a findings file, or None."""
    if not record_path or not Path(record_path).exists():
        return None
    found = read_findings(existing_findings(Path(record_path), "review"))
    plans = [e for e in (found or {"plans": []})["plans"] if returned_one_pass(e, "plan")]
    return plans[0] if len(plans) == 1 else None


def is_three_pass(pin):
    return pin is not None and pin.get("schedule", {}).get("policy") == THREE_PASS


def committed_pin(sha):
    """The pin committed at `sha`, or None when that commit holds none (or holds an earlier pin that no longer loads
    and was never three-pass). A three-pass pin there that does not load is a refusal naming the commit."""
    shown = git("show", f"{sha}:.conclave/reviewers.toml")
    if shown.returncode != 0:
        return None
    try:
        return load_pin(data=shown.stdout)
    except Refused as exc:
        if THREE_PASS.encode() not in shown.stdout:
            return None
        raise Refused(f"the reviewer pin at {sha} does not load: {exc}") from None


def current_schedule(candidate):
    """The [schedule] of the pin committed at `candidate`, or None: what a section under review reads its cap against
    (`review_pin.section_cap`). A pin there that does not load never stops a section, which has its own."""
    try:
        held = committed_pin(candidate)
    except Refused:
        return None
    return held.get("schedule") if held else None


def with_fallback(held, pin_path):
    """A section's own pin, with the working tree's [fallback] when it has none itself: a stand-in for an outage changes
    no rule the section is held to, and a section in flight needs it as much as the next one."""
    if "fallback" in held:
        return held
    try:
        entry = load_pin(pin_path).get("fallback")
        if entry and "schedule" in held:  # the section's own schedule decides the efforts it must take
            review_pin.check_fallback_efforts(entry, held["schedule"])
    except Refused:
        return held
    return {**held, "fallback": entry} if entry else held


def section_pin(pin_path, record_path, kind, candidate):
    """The pin a pass runs under.

    A three-pass section keeps the pin its plan review read: the plan review runs under the three-pass pin committed
    at its own candidate, and every later pass under the one at its returned plan review's candidate, schedule and
    route both, so a pin change (or a broken working-tree pin) never moves a section already under review. That pin
    is never replaced by the working tree's: when the working tree's pin is three-pass but the plan review's
    candidate does not hold it, the plan review is refused until the pin is committed, so no section starts unfrozen.

    Everything else takes the pin at `pin_path`, as it always did: a findings file not named for a section, a section
    with no returned plan review, and a rotation section. One exception keeps a section on the rules it began under:
    when the working tree's pin has since become three-pass, a section whose plan candidate holds a rotation pin
    finishes under that committed pin. The todo kit's stamp replays the same rule."""
    if not section_record(record_path):
        return load_pin(pin_path)
    plan = returned_plan(record_path)
    sha = candidate if kind == "plan" else plan["candidate"] if plan else None
    held = committed_pin(sha) if sha else None
    if is_three_pass(held):
        return with_fallback(held, pin_path)
    working = load_pin(pin_path)
    if not is_three_pass(working) or sha is None:
        return working
    if kind == "plan":
        raise Refused(f"the pin is three-pass, but the plan review's candidate {sha} does not hold it: commit "
                      f".conclave/reviewers.toml first, so the section keeps the pin its plan review read")
    if held is None:
        raise Refused(f"this section's plan review ran at {sha}, which holds no reviewer pin, and the pin has since "
                      f"become three-pass: there is no pin for the section to finish under")
    return held


def changed_paths(base, candidate):
    """The files that differ between two commits, as repository-relative paths with forward slashes. Renames are
    listed as the file removed and the file added, so a file moved out of a watched folder still counts for it."""
    shown = git("-c", "core.quotepath=false", "diff", "--name-only", "--no-renames", "-z", base, candidate)
    if shown.returncode != 0:
        raise Refused(f"cannot list the files changed between {base} and {candidate}")
    return [name for name in shown.stdout.decode("utf-8", errors="replace").split("\0") if name]


SEVERITY_RANK = {"P1": 3, "P2": 2, "P3": 1, "none": 0, None: 3}
# How long past its owner's own timeout a section lock is believed: a run that was killed cannot hold it for ever.
LOCK_GRACE_SECONDS = 300
# How long a takeover of an expired lock may itself take before it is treated as abandoned.
TAKEOVER_SECONDS = 60


def section_lock_path(record_path):
    """Where the lock of one section's findings file lives: the system's temporary folder, never the repository, so
    a run that is killed leaves nothing in the working tree."""
    # realpath, not abspath: a folder reached by its 8.3 short name (GitHub's Windows runner hands out its user folder as RUNNER~1)
    # and by its own name is one section, so the dispatcher and the todo kit's replan take one lock (tests.yml run
    # 44492505122).
    name = os.path.normcase(os.path.realpath(record_path)).encode("utf-8")
    return Path(tempfile.gettempdir()) / f"review-dispatch-{hashlib.sha256(name).hexdigest()[:16]}.lock"


def _create_exclusive(path, text):
    """Create `path` holding `text` only if it does not exist: True when this process created it."""
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    try:
        os.write(fd, text.encode("ascii"))
    finally:
        os.close(fd)
    return True


def _lock_expiry(path):
    """When the lock at `path` stops being believed, from what its owner wrote in it (`<pid> <expiry> <token>`), or
    None when there is no lock. A lock that cannot be read (half written, or not ours) is believed for the grace
    period from its last change."""
    try:
        return float(path.read_text(encoding="ascii", errors="replace").split()[1])
    except FileNotFoundError:
        return None
    except (IndexError, ValueError, OSError):
        try:
            return path.stat().st_mtime + LOCK_GRACE_SECONDS
        except OSError:
            return None


def _start_time(pid):
    """The kernel's start time of process `pid` (field 22 of /proc/<pid>/stat), or "0" where /proc cannot say: with
    the process id it names one process, so a reused id is never mistaken for the reviewer."""
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as handle:
            return handle.read().rpartition(")")[2].split()[19]
    except (OSError, IndexError):
        return "0"


def _group_members(group):
    """(session id, start time) of every process in process group `group`, read from /proc; empty where /proc cannot
    say."""
    members = []
    try:
        names = os.listdir("/proc")
    except OSError:
        return members
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", encoding="ascii", errors="replace") as handle:
                fields = handle.read().rpartition(")")[2].split()
            if int(fields[2]) == group:
                members.append((int(fields[3]), int(fields[19])))
        except (OSError, IndexError, ValueError):
            continue  # it ended while being read, or is not ours to read
    return members


def _is_recorded_group(group, started):
    """Whether process group `group` is still the reviewer's group the lock recorded. With its leader alive, the
    leader's start time must be the one recorded. Once the leader has exited, Linux gives no new process its id while
    the group lives, so the group is the reviewer's when every member is in the reviewer's own session (its id is the
    group's) and started no earlier than the leader did."""
    if started == "0":
        return False
    leader = _start_time(group)
    if leader != "0":
        return leader == started
    members = _group_members(group)
    return bool(members) and all(session == group and start >= int(started) for session, start in members)


def _group_alive(group):
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # alive, another user's
    return True


def _end_overdue_group(group, started):
    """End a reviewer group whose dispatcher was killed and whose deadline has passed, as that dispatcher would have:
    only when the group is still the one the lock recorded (`_is_recorded_group`). True when the group is gone."""
    if not _is_recorded_group(group, started):
        return False
    try:
        os.killpg(group, signal.SIGKILL)
    except ProcessLookupError:
        return True
    deadline = time.monotonic() + CLEANUP_SECONDS
    while _group_alive(group) and time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
    return not _group_alive(group)


def _lock_free(path):
    """Whether the lock at `path` may be taken over now. A lock past the expiry its owner wrote is free, and so is one
    whose owner process is certainly gone (killed outright, so it never released). On Linux and WSL the lock also
    names the reviewer's process group, which outlives a killed dispatcher in its own session: while that group
    lives the lock is never free, and once its dispatcher is dead and its deadline past, the group is ended first. A
    lock that cannot be read is believed for the grace period from its last change."""
    expiry = _lock_expiry(path)
    if expiry is None:
        return True
    try:
        fields = path.read_text(encoding="ascii", errors="replace").split()
    except FileNotFoundError:
        return True
    except OSError:
        fields = []
    try:
        pid = int(fields[0])
        owner_gone = pid > 0 and pid != os.getpid() and _process_gone(pid)
    except (IndexError, ValueError):
        owner_gone = False
    group = started = None
    if len(fields) >= 4 and os.name != "nt":
        try:
            group_text, _, started = fields[3].partition(":")
            group = int(group_text)
        except ValueError:
            return False  # a group this check cannot read is believed
    past = time.time() > expiry
    if group is not None and _group_alive(group):
        return owner_gone and past and _end_overdue_group(group, started or "0")
    return past or owner_gone


def _process_gone(pid):
    """True only when no process has the id `pid`."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 87  # ERROR_INVALID_PARAMETER: no process has this id
        try:
            code = wintypes.DWORD()
            kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value != 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False  # alive, owned by another user
    return False


# The section lock this run holds, so the reviewer's process group can be added to it once the reviewer starts.
_HELD = {}


def note_reviewer_group(group):
    """Add the reviewer's process group to the lock this run holds (Linux and WSL), written through a temporary file
    and os.replace, and only while the lock still holds what this run wrote."""
    path, owned = _HELD.get("path"), _HELD.get("owned")
    if path is None or os.name == "nt":
        return
    # A failure here raises: the reviewer is not let through its gate unless the lock accounts for it.
    _rewrite_held(f"{owned} {group}:{_start_time(group)}")


def renew_section_lock(timeout):
    """The [fallback] begins after the routed reviewer ended: the lock this run holds gets a deadline for it too, and
    its place for a process group is free again."""
    if _HELD.get("path") is None:
        return
    pid, _, token = _HELD["owned"].split()[:3]
    _rewrite_held(f"{pid} {time.time() + timeout + LOCK_GRACE_SECONDS:.0f} {token}")


def _rewrite_held(noted):
    path, owned = _HELD["path"], _HELD["owned"]
    if path.read_text(encoding="ascii", errors="replace") != owned:
        raise OSError(f"the section lock {path} is no longer this run's")
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        temporary.write_text(noted, encoding="ascii")
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise
    _HELD["owned"] = noted


def _release_held():
    if _HELD.get("path") is not None:
        release_section(_HELD["path"], _HELD["owned"])


def release_section(path, owned):
    """Remove the lock at `path` only while it still holds what this process wrote: never another run's lock."""
    try:
        if path.read_text(encoding="ascii", errors="replace") == owned:
            path.unlink()
    except FileNotFoundError:
        return  # already gone: there is nothing of ours left to release
    except OSError as exc:
        # The lock then stands until the expiry written in it; say so rather than leave it unexplained.
        print(f"review-dispatch: left the lock {path} behind ({exc.strerror or type(exc).__name__})", file=sys.stderr)


def lock_section(record_path, timeout):
    """Take a three-pass section's lock for the rest of this run: the order check, the review and the record happen
    under it, so a second launch of the same pass sees the first one's record instead of spending another review.

    The owner writes its own expiry into the lock (its start, its own `--timeout` and a grace period), so a later
    launch with a shorter timeout cannot decide a live review is dead; a lock whose owner process is certainly gone
    (killed outright, so it never released) is taken over at once. Only such a lock, or one past the expiry its
    owner wrote, is taken over, by one process at a time (a second, exclusive takeover file), and a process
    releases only the lock it wrote, when it exits."""
    path = section_lock_path(record_path)
    owned = f"{os.getpid()} {time.time() + timeout + LOCK_GRACE_SECONDS:.0f} {os.urandom(8).hex()}"
    busy = Refused(f"another review of {record_path} is already running (lock {path}); a section takes one pass at "
                   f"a time")
    if not _create_exclusive(path, owned):
        if not _lock_free(path):
            raise busy
        takeover = path.with_name(path.name + ".takeover")
        if not _create_exclusive(takeover, owned):
            # Someone else is taking the expired lock over; an abandoned takeover is cleared for the next launch.
            try:
                if time.time() - takeover.stat().st_mtime > TAKEOVER_SECONDS:
                    takeover.unlink()
            except FileNotFoundError:
                raise busy from None  # the other launch finished its takeover just now
            raise busy
        try:
            # Looked at again under the takeover: the lock may have been replaced since it was first read.
            if not _lock_free(path):
                raise busy
            path.unlink(missing_ok=True)
            if not _create_exclusive(path, owned):
                raise busy
        finally:
            release_section(takeover, owned)
    _HELD.update(path=path, owned=owned)
    atexit.register(_release_held)


def section_ref(record_path):
    """`D<NN> T<NN> §<N>` for a section's findings file (`.../D07-T02-s1.md`), or None."""
    m = re.fullmatch(r"D(\d{2})-T(\d{2})-s([1-9]\d*)\.md", Path(record_path).name)
    return f"D{m[1]} T{m[2]} §{m[3]}" if m else None


def _todo_library():
    """The todo kit's library beside this script, or None. What it raises while it loads is the caller's to handle."""
    path = ROOT / "scripts" / "lib" / "todo_graph.py"
    if not path.is_file():
        return None
    spec = importlib.util.spec_from_file_location("_dispatch_todo_graph", path)
    module = importlib.util.module_from_spec(spec)
    # Registered before it runs: its dataclasses look their module up there while being defined.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def work_changed(before, after):
    """Whether the work changed after a pass that ended complete on `before`, by the todo kit's own rule, which `stamp`
    applies too. False when that library is missing, older than the rule, or cannot answer."""
    if not after or before == after:
        return False
    try:
        rule = getattr(_todo_library(), "work_changed", None)
        return rule is not None and rule(ROOT, before, after)
    except (ValueError, OSError, ImportError, SyntaxError):
        return False


def contract_changed(record_path, before, after):
    """Whether a reconciliation that ended complete on `after` leaves the chain unsettled, by the todo kit's own rule
    (`reconciliation_settles`, which `stamp` applies too): its candidate's section contract differs from the failed
    completion's on `before`. False when the todo kit's library is not beside this script or cannot answer: then
    nothing here knows the section."""
    ref = section_ref(record_path)
    if ref is None:
        return False
    try:
        module = _todo_library()
        settles = getattr(module, "reconciliation_settles", None)
        if settles is not None:
            return not settles(ROOT, ref, before, after)
        # A todo kit from before D01 T02 §11 (the kits update apart): its section_contract answers the same question.
        contract = getattr(module, "section_contract", None)
        return contract is not None and contract(ROOT, before, ref) != contract(ROOT, after, ref)
    except (ValueError, OSError, ImportError, SyntaxError):
        # The library's refusal (a section it cannot find, a commit without the file) or one that does not load: no
        # contract to compare, so the order stands as the findings file alone says.
        return False


def _read_committed_threat_model(candidate, ref, kind):
    """Read the single non-empty `**Threat model:**` line of `ref` at committed `candidate`, or raise Refused."""
    try:
        body = review_layout.read_section_at_commit(ROOT, candidate, ref)
    except review_layout.LayoutError as exc:
        raise Refused(f"{ref}: cannot read **Threat model:** at {candidate}: {exc}") from None
    vals = review_layout.section_field_values(body, "Threat model")
    if not vals:
        raise Refused(f"{ref} has no **Threat model:** line at {candidate}: name platforms and interpreter versions, "
                      f"concurrent writers, hostile or special filesystem objects, and input origin before --kind {kind}")
    if len(vals) > 1:
        raise Refused(f"{ref} has {len(vals)} **Threat model:** lines at {candidate}; keep exactly one")
    if not vals[0]:
        raise Refused(f"{ref} has a blank **Threat model:** line at {candidate}: name platforms and interpreter "
                      f"versions, concurrent writers, hostile or special filesystem objects, and input origin")
    if vals[0].upper().startswith("CHANGEME"):
        raise Refused(f"{ref} still has the untouched CHANGEME placeholder in **Threat model:** at {candidate}: "
                      f"replace it with the section's real threat model before --kind {kind}")
    return vals[0]


def check_section_threat_model(kind, record_path, candidate, schedule):
    """Enforce `**Threat model:**` under pins with `threat_model = true` for section reviews (`section_record`):
    - `plan`: require a single non-empty committed `**Threat model:**` at `candidate` before any reviewer runs.
    - `round` / `completion` / `reconciliation`: verify `candidate` still holds the accepted `**Threat model:**` from
      the returned `plan` review's candidate, refusing any unreviewed narrowing or edit (a changed threat model needs
      `todo-graph.py replan` and a new plan review), and return the accepted text so the dispatcher appends it
      authoritatively even on direct `--prompt` invocations."""
    if not review_pin.threat_model(schedule) or not section_record(record_path):
        return None
    ref = section_ref(record_path)
    if not ref or not candidate:
        return None
    current = _read_committed_threat_model(candidate, ref, kind)
    if kind == "plan":
        return current
    raw_text = existing_findings(Path(record_path), f"{kind} review")
    found = read_findings(raw_text) or {"plans": []}
    plans = [e for e in found.get("plans", []) if returned_one_pass(e, "plan") and e.get("candidate")]
    accepted_sha = plans[0]["candidate"] if plans else None
    if not accepted_sha:
        return current
    accepted = _read_committed_threat_model(accepted_sha, ref, kind)
    if " ".join(current.split()) != " ".join(accepted.split()):
        raise Refused(f"{ref}: **Threat model:** at {candidate} differs from the plan-reviewed threat model at "
                      f"{accepted_sha}; keep the accepted threat model unchanged or run todo-graph.py replan")
    return accepted


def check_three_pass_order(kind, record_path, candidate, schedule):
    """The order of a three-pass section's passes: the plan review, one round on a candidate descending from it, one
    completion review, then reconciliations only after a completion that returned gaps, each on a candidate
    descending from the pass before, until one returns complete. A reconciliation is also refused once the section
    has spent its `pass_cap` returned passes (`review_pin.section_cap`), after `no_progress_cap` reconciliations in a
    row whose worst finding is no less severe than the pass before, and after a pass whose worst finding is below the
    pin's `blocking` levels (those findings are filed, not reviewed again). Refused here so that a pass out of order
    never spends a review; the stamp holds the receipt to the same order. A findings file not named for a section has no order."""
    if not section_record(record_path):
        return
    raw_text = existing_findings(Path(record_path), f"{kind} review")
    found = read_findings(raw_text)
    if found is None:
        raise Unrecorded(f"{record_path} cannot be read back ({RESERVED_NAMES}), so no {kind} review was run")
    plans = [e for e in found["plans"] if returned_one_pass(e, "plan")]
    rounds = [e for e in found["rounds"] if returned_review(e)]
    completions = [e for e in found["completions"] if returned_one_pass(e, "completion")]
    reconciled = [e for e in found["reconciliations"] if returned_one_pass(e, "reconciliation")]
    if candidate and git("cat-file", "-e", f"{candidate}^{{commit}}").returncode != 0:
        raise Refused(f"--candidate {candidate} is not a commit in this repository")
    if kind == "plan":
        if plans or rounds or completions:
            raise Refused("the plan review runs once, before the build and every other pass")
        return
    if len(plans) != 1:
        raise Refused(f"the {kind} pass needs the section's returned plan review first")
    if kind == "round":
        if rounds or completions:
            raise Refused("the three-pass policy allows one round, before the completion review")
        if not candidate:
            raise Refused("a section's round needs --candidate, the commit under review")
        if not descends(plans[0]["candidate"], candidate):
            raise Refused(f"the round's candidate does not descend from the plan review's {plans[0]['candidate']}")
    elif kind == "completion":
        if len(rounds) != 1 or completions:
            raise Refused("the completion review runs once, after the section's returned round")
        if rounds[0]["candidate"] is None or not descends(rounds[0]["candidate"], candidate):
            raise Refused(f"the completion's candidate does not descend from the round's {rounds[0]['candidate']}")
    elif kind == "reconciliation":
        if len(rounds) != 1 or len(completions) != 1:
            raise Refused("a reconciliation follows one round and a completion review that returned gaps")
        chain = [completions[0], *reconciled]
        # A pass that ended complete before the work changed again (the repair of a red build) never read that change.
        repaired = not ended_gaps(chain[-1]) and work_changed(chain[-1]["candidate"], candidate)
        if len(chain) == 1 and not ended_gaps(chain[0]) and not repaired:
            raise Refused("a reconciliation follows one round and a completion review that returned gaps, or a complete "
                          "one after which the work changed: this candidate changes nothing outside todo/ and the findings")
        worst = [declared_highest(e["review"]) for e in chain]
        below = "blocking" in schedule and not review_pin.blocks(schedule, worst[-1])
        # A reconciliation that ended complete (or below the pin's blocking levels, which would otherwise end
        # with `filed`) on a candidate whose contract differs from the failed completion's cannot be stamped
        # (`stamp` compares the two), so it settles nothing: the section takes another reconciliation, on a
        # candidate that restores the contract. Without this a section would be stuck for good (D07 T02 §1,
        # 2026-11-17; D00 T04 §1, 2026-11-26).
        unsettled = repaired or (len(chain) > 1 and (not ended_gaps(chain[-1]) or below) and contract_changed(
            record_path, completions[0]["candidate"], chain[-1]["candidate"]))
        if not ended_gaps(chain[-1]) and not unsettled:
            raise Refused("the section's reconciliation already returned complete; it needs no further pass, unless a "
                          "commit after it changes the work (a file outside todo/ and the findings)")
        # Only a pin that names its blocking levels ends the loop this way; without the key every gap is repaired.
        if below and not unsettled:
            raise Refused(f"the last pass's worst finding is {worst[-1]}, below the pin's blocking levels "
                          f"({', '.join(schedule['blocking'])}): file its findings and stamp; it takes no further pass")
        cap, ships = review_pin.section_cap(schedule, current_schedule(candidate))
        if len(plans) + len(rounds) + len(chain) >= cap:
            if ships and repaired:
                raise Refused(f"the section has spent its {cap} review passes (pass_cap) and ships (at_cap): name the "
                              f"change made after the last pass on an '- Implemented:' line, rerun the gates, and stamp "
                              f"it capped")
            if ships and unsettled:
                raise Refused(f"the section has spent its {cap} review passes (pass_cap) and ships (at_cap): restore "
                              f"the section text the failed completion reviewed, rerun the gates, and stamp it capped")
            if ships:
                raise Refused(f"the section has spent its {cap} review passes (pass_cap) and ships (at_cap): fix the "
                              f"last pass's findings, rerun the gates, file what is left, and stamp it capped")
            raise Refused(f"the section has spent its {cap} review passes (pass_cap); it stays blocked")
        stall = review_pin.no_progress_cap(schedule)
        if stall is not None:
            run = 0
            for before, after in reversed(list(zip(worst, worst[1:]))):
                if SEVERITY_RANK[after] < SEVERITY_RANK[before]:
                    break
                run += 1
            if run >= stall and ships and unsettled:
                raise Refused(f"the section's last {run} reconciliations made no progress (no_progress_cap {stall}), "
                              f"so it ships (at_cap): restore the section text the failed completion reviewed, rerun "
                              f"the gates, and stamp it capped")
            if run >= stall and ships:
                raise Refused(f"the section's last {run} reconciliations made no progress (no_progress_cap {stall}), "
                              f"so it ships (at_cap): fix the last pass's findings, rerun the gates, file what is "
                              f"left, and stamp it capped")
            if run >= stall:
                raise Refused(f"the section's last {run} reconciliations made no progress (no_progress_cap {stall}); "
                              f"it stays blocked")
        due_redesign, ledger, redesigned = ([], None, set()) if unsettled else redesign_needed(
            found, schedule, repo_root=ROOT
        )
        recurred = None if unsettled else terminal_recurrence(
            schedule, chain, ledger, due_redesign, redesigned
        )
        if recurred and ships:
            raise Refused(f"a finding that holds the stamp has been reported open in {recurred} passes "
                          f"(recurrence_cap {schedule['recurrence_cap']}), so the section ships (at_cap): fix the last "
                          f"pass's findings, redesigning the recurring one, rerun the gates, file what is left, and "
                          f"stamp it capped")
        if recurred:
            raise Refused(f"a finding that holds the stamp has been reported open in {recurred} passes "
                          f"(recurrence_cap {schedule['recurrence_cap']}), so repairing it again is not converging; "
                          f"the section stays blocked for a redesign")
        if due_redesign:
            parts = "; ".join(f"`{slug}` (open in {', '.join(passes)})" for slug, passes in due_redesign)
            raise Refused(f"class{'es' if len(due_redesign) > 1 else ''} reopened twice without a redesign note: "
                          f"{parts}; add a `## Redesign: <class>` writer note with `Mechanism:` (the mechanism "
                          f"replaced) and `Regression:` (the regression test covering the class) after the last pass "
                          f"before dispatching another reconciliation")
        if not descends(chain[-1]["candidate"], candidate):
            raise Refused(f"the reconciliation's candidate does not descend from the last pass's "
                          f"{chain[-1]['candidate']}")
        if ended_gaps(chain[-1]):
            tails = _writer_tails_after(found, chain[-1])
            doc_ref_defs = _collect_ref_defs(raw_text.splitlines())
            bad_filed = _invalid_filed_lines(tails, doc_ref_defs=doc_ref_defs)
            if bad_filed:
                raise Refused(
                    f"the findings file has no resolution entry (invalid `- Filed:` line {bad_filed[0]!r}: "
                    "every `- Filed:` line must name a section ref and a non-empty `because <out-of-scope reason>`); "
                    f"append {IMPLEMENTED_FORMAT_HINT}, "
                    "`- Filed: <section ref> (<gap>) because <out-of-scope reason>`, or `## Writer note: "
                    "<plain-text reason>` (for a contested grade or rule-exempt finding) before dispatching "
                    "a reconciliation"
                )
            bad_impl = _invalid_implemented_items(tails, doc_ref_defs=doc_ref_defs)
            if bad_impl:
                snippet, why = bad_impl[0]
                raise Refused(
                    f"the findings file has an invalid `- Implemented:` entry ({snippet!r}: {why}); "
                    f"append {IMPLEMENTED_FORMAT_HINT}, "
                    "`- Filed: <section ref> (<gap>) because <out-of-scope reason>`, or `## Writer note: "
                    "<plain-text reason>` (for a contested grade or rule-exempt finding) before dispatching "
                    "a reconciliation"
                )
            if not _tails_have_resolution(tails, doc_ref_defs=doc_ref_defs, filed_checked=True, impl_checked=True):
                raise Refused("the findings file has no resolution entry after the last returned gaps pass; append "
                              f"{IMPLEMENTED_FORMAT_HINT}, "
                              "`- Filed: <section ref> (<gap>) because <out-of-scope reason>`, or `## Writer note: "
                              "<plain-text reason>` (for a contested grade or rule-exempt finding) before dispatching "
                              "a reconciliation")


def _writer_tails_after(found, last_returned):
    """Per-pass writer-authored line lists `(writer_lines, writer_raw)` belonging to `last_returned` and each trailing
    unreturned reconciliation attempt recorded after it, kept separate so an empty `## Writer note:` in one tail
    cannot borrow a body across a reserved heading from another."""
    def pair(entry):
        nonblank = list(entry.get("writer_lines", []))
        raw = list(entry.get("writer_raw", nonblank))
        return (nonblank, raw)

    tails = [pair(last_returned)]
    recons = found["reconciliations"]
    start = next((idx + 1 for idx, entry in enumerate(recons) if entry is last_returned), 0)
    for entry in recons[start:]:
        if returned_one_pass(entry, "reconciliation"):
            break
        tails.append(pair(entry))
    return tails


FILED_BECAUSE_RE = re.compile(r"\bbecause\b", re.IGNORECASE)


_AUTOLINK_RE = re.compile(
    r"<[A-Za-z][A-Za-z0-9+.-]{1,31}:[^\s<>]*>"
    r"|<[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*>"
)


def _strip_comments_compact(text):
    """Remove HTML comments (`<!--...-->` and unclosed `<!--...`) without inserting spaces so split placeholders
    like `T<!--hidden-->BD` normalize to `TBD`."""
    out = []
    i, n = 0, len(text)
    while i < n:
        if text.startswith("<!--", i):
            close = text.find("-->", i + 4)
            if close == -1:
                break
            i = close + 3
            continue
        out.append(text[i])
        i += 1
    return "".join(out)


def _mask_span(chars, start, end):
    """Replace `chars[start:end]` in place with spaces, preserving every source index."""
    for i in range(start, min(end, len(chars))):
        chars[i] = " "


def _parse_inline_link_tail(text, pos):
    """Parse `(dest [title])` starting at `pos` (`text[pos] == '('`) using CommonMark §6.3 `_parse_link_dest` and
    `_parse_link_title`. Returns index right after `)` or None when malformed."""
    n = len(text)
    if pos >= n or text[pos] != "(":
        return None
    j = pos + 1
    while j < n and text[j] in " \t":
        j += 1
    if j < n and text[j] == ")":
        return j + 1
    dest_end = _parse_link_dest(text, j)
    if dest_end is None:
        return None
    j = dest_end
    ws_start = j
    while j < n and text[j] in " \t":
        j += 1
    if j < n and text[j] == ")":
        return j + 1
    if j > ws_start and j < n and text[j] in "\"'(":
        title_end = _parse_link_title(text, j)
        if title_end is None:
            return None
        j = title_end
        while j < n and text[j] in " \t":
            j += 1
        if j < n and text[j] == ")":
            return j + 1
    return None


def _mask_filed_hidden_spans(rest, ref_defs=None, mask_parens=True):
    """Return a length-preserving copy of `rest` where every HTML comment, Markdown autolink (URI or email),
    inline/reference link or image (using CommonMark §6.3 `_parse_link_dest` and `_parse_link_title` in a single
    O(N) stack pass), and parenthetical span (plus stray `)` or unclosed `(`) is replaced with spaces at its exact
    source indices. Because `len(out) == len(rest)` and `out[i] in (rest[i], ' ')`, no two non-adjacent characters
    can ever join."""
    chars = list(rest)
    n = len(chars)
    # 1. Mask HTML comments (`<!--...-->` and unclosed `<!--...`).
    i = 0
    while i < n:
        if rest.startswith("<!--", i):
            close = rest.find("-->", i + 4)
            end = close + 3 if close != -1 else n
            _mask_span(chars, i, end)
            i = end
            continue
        i += 1
    # 2. Mask Markdown autolinks (URI and CommonMark §6.5 email autolinks, including single-label domains).
    masked_now = "".join(chars)
    for am in _AUTOLINK_RE.finditer(masked_now):
        _mask_span(chars, am.start(), am.end())
    # 3. Single-pass O(N) stack-based CommonMark link/image masking.
    refs = ref_defs or {}
    openers = []  # list of [open_pos, is_image, active]
    i = 0
    while i < n:
        ch = chars[i]
        if ch == "\\" and i + 1 < n and chars[i + 1] in ASCII_PUNCT:
            i += 2
            continue
        if ch == "!" and i + 1 < n and chars[i + 1] == "[":
            openers.append([i, True, True])
            i += 2
            continue
        if ch == "[":
            openers.append([i, False, True])
            i += 1
            continue
        if ch == "]" and openers:
            open_pos, is_image, active = openers.pop()
            if not active:
                i += 1
                continue
            label_start = open_pos + (2 if is_image else 1)
            label_text = rest[label_start:i]
            matched_end = None
            nxt = i + 1
            if nxt < n and chars[nxt] == "(":
                tail_end = _parse_inline_link_tail(rest, nxt)
                if tail_end is not None:
                    matched_end = tail_end
            elif nxt < n and chars[nxt] == "[":
                r = nxt + 1
                while r < n and chars[r] != "]" and chars[r] != "[":
                    if chars[r] == "\\" and r + 1 < n and chars[r + 1] in ASCII_PUNCT:
                        r += 2
                        continue
                    r += 1
                if r < n and chars[r] == "]":
                    ref_label = rest[nxt + 1:r] or label_text
                    if _norm_ref_label(ref_label) in refs:
                        matched_end = r + 1
            if matched_end is None and _norm_ref_label(label_text) in refs:
                matched_end = nxt
            if matched_end is not None:
                _mask_span(chars, open_pos, matched_end)
                if not is_image:
                    for op in openers:
                        if not op[1]:
                            op[2] = False
                i = matched_end
                continue
        i += 1
    # 4. Mask all parenthetical spans `(...)`, unclosed `(`, and stray `)` when requested,
    #    respecting backslash escapes and matched CommonMark inline backtick code spans at depth 0 in O(N) time.
    if mask_parens:
        depth = 0
        joined = "".join(chars)
        code_spans = _code_span_ends(joined)
        idx = 0
        while idx < n:
            if depth == 0:
                if chars[idx] == "\\" and idx + 1 < n and chars[idx + 1] in ("\\", "`"):
                    idx += 2
                    continue
                if idx in code_spans:
                    idx = code_spans[idx]
                    continue
                if chars[idx] == "`":
                    while idx < n and chars[idx] == "`":
                        idx += 1
                    continue
            ch = chars[idx]
            if ch == "(":
                depth += 1
                chars[idx] = " "
            elif ch == ")":
                if depth > 0:
                    depth -= 1
                chars[idx] = " "
            elif depth > 0:
                chars[idx] = " "
            idx += 1
    return "".join(chars)


def _filed_line_has_because(line, ref_defs=None):
    """Return True iff `line` matches `FILED_LINE` and carries a literal standalone `because` keyword at the same
    visible source span (outside all HTML comments, Markdown links/images/autolinks, and parentheses, without
    stripping emphasis before matching) followed by a non-empty, non-placeholder plain-text reason."""
    m = FILED_LINE.match(line)
    if not m:
        return False
    rest = line[m.end():]
    masked = _mask_filed_hidden_spans(rest, ref_defs=ref_defs)
    bm = FILED_BECAUSE_RE.search(masked)
    if not bm:
        return False
    # Verify the exact same source span in `rest` is the literal standalone word `because`.
    if rest[bm.start():bm.end()].lower() != "because":
        return False
    # Evaluate the reason after `because` with HTML comments removed compactly so `T<!--hidden-->BD` -> `TBD`.
    reason_compact = _strip_comments_compact(rest[bm.end():])
    reason_masked = _mask_filed_hidden_spans(reason_compact, ref_defs=ref_defs)
    reason_plain = _visible_markdown_text(reason_masked)
    reason_norm = reason_plain.strip(" \t.,;:!?-_()[]\"'`")
    if not reason_norm or not any(c.isalnum() for c in reason_norm):
        return False
    if DONE_WHEN_PLACEHOLDER_RE.fullmatch(reason_norm):
        return False
    return True


def _iter_unfenced_writer_lines(lines):
    """Yield every line in `lines` outside fenced code blocks and HTML comment blocks (including inline `<!--` openers)."""
    fence = None
    in_comment = False
    for line in lines:
        if in_comment:
            _, in_comment = _strip_comments_line(line, in_comment=True, allow_multiline=True)
            continue
        if fence is not None:
            stripped = _expand_leading_tabs(line, 0)
            m_close = re.match(r"^[ ]{0,3}(`{3,}|~{3,})[ \t]*$", stripped)
            if m_close and m_close.group(1)[0] == fence[0] and len(m_close.group(1)) >= fence[1]:
                fence = None
            continue
        expanded = _expand_leading_tabs(line, 0)
        if HTML_TYPE2_OPEN.match(expanded):
            _, in_comment = _strip_comments_line(expanded, in_comment=False, allow_multiline=True)
            continue
        fm = FENCE_OPEN.match(expanded)
        if fm and not (fm.group(1)[0] == "`" and "`" in fm.group(2)):
            fence = (fm.group(1)[0], len(fm.group(1)))
            continue
        yield line
        if "<!--" in line:
            _, in_comment = _strip_comments_line(line, in_comment=False, allow_multiline=True)


def _invalid_filed_lines(tails, doc_ref_defs=None):
    """Return every unfenced, uncommented `- Filed:` line across `tails` that is malformed or lacks a valid `because`
    reason."""
    bad = []
    for nonblank, raw in tails:
        lines = nonblank if raw is None else raw
        ref_defs = doc_ref_defs if doc_ref_defs is not None else _collect_ref_defs(lines)
        for line in _iter_unfenced_writer_lines(lines):
            if FILED_PREFIX.match(line) and not _filed_line_has_because(line, ref_defs=ref_defs):
                bad.append(line.strip())
    return bad


def _git_bytes_in(repo_root, *args):
    """Run git in `repo_root` returning raw bytes stdout, delegating to module `git(*args)` when targeting `ROOT` so
    test monkeypatches apply."""
    if repo_root is None or Path(repo_root).resolve() == ROOT.resolve():
        return git(*args)
    return subprocess.run(["git", "-C", str(repo_root), *args], capture_output=True)


def _resolve_exact_commit_sha(tok, seen, repo_root=None):
    """Resolve `tok` to a full 40-char commit SHA only when the cited object itself has git type `commit`
    (refusing annotated tag SHAs that peel to a commit, trees, blobs, and unknown hashes)."""
    root_key = str(ROOT if repo_root is None else Path(repo_root).resolve())
    key = ("exact_commit", root_key, tok.lower())
    if key not in seen:
        t_done = _git_bytes_in(repo_root, "cat-file", "-t", tok)
        if t_done.returncode != 0 or t_done.stdout.decode("ascii", "replace").strip() != "commit":
            seen[key] = None
        else:
            r_done = _git_bytes_in(repo_root, "rev-parse", "--verify", "--quiet", tok)
            sha = r_done.stdout.decode("ascii", "replace").strip() if r_done.returncode == 0 else ""
            seen[key] = sha if CANDIDATE.fullmatch(sha) else None
    return seen[key]


def _check_blob_line_at_commit(sha, rel_path, line_num, seen, repo_root=None):
    """Verify `rel_path` is a git `blob` at `sha` with `1 <= line_num <= line_count`.
    Returns `(status, detail)` where status is one of `ok`, `missing`, `not_blob`, `out_of_range`, `io_error`.
    Never caches `io_error` so retries after storage access returns succeed."""
    root_key = str(ROOT if repo_root is None else Path(repo_root).resolve())
    key = ("blob_lines", root_key, sha, rel_path)
    if key in seen:
        status, info = seen[key]
    else:
        ls = _git_bytes_in(repo_root, "ls-tree", sha, "--", rel_path)
        if ls.returncode != 0:
            return ("io_error", f"git could not read tree for {rel_path} at {sha[:8]}")
        out = ls.stdout.decode("utf-8", "replace").strip()
        if not out:
            status, info = ("missing", f"{rel_path} does not exist at {sha[:8]}")
        else:
            first = out.splitlines()[0]
            header = first.split("\t", 1)[0].split()
            if len(header) < 3:
                return ("io_error", f"unexpected git ls-tree output for {rel_path} at {sha[:8]}")
            obj_type, obj_sha = header[1], header[2]
            if obj_type != "blob":
                status, info = ("not_blob", f"{rel_path} is a {obj_type} (not a file blob) at {sha[:8]}")
            else:
                blob = _git_bytes_in(repo_root, "cat-file", "blob", obj_sha)
                if blob.returncode != 0:
                    return ("io_error", f"git could not read blob for {rel_path} at {sha[:8]}")
                status, info = ("ok", len(blob.stdout.splitlines()))
        seen[key] = (status, info)
    if status != "ok":
        return (status, info)
    if line_num > info:
        return ("out_of_range", f"{rel_path}:{line_num} is past EOF ({info} lines) at {sha[:8]}")
    return ("ok", info)


def _iter_implemented_items(lines):
    """Yield `(raw_first_line, assembled_body)` for every unfenced, uncommented `- Implemented:` item in `lines`
    (including bare `- Implemented:` markers and multiline continuations up to the next blank line or block)."""
    fence = None
    in_comment = False
    idx, total = 0, len(lines)
    while idx < total:
        line = lines[idx]
        if in_comment:
            _, in_comment = _strip_comments_line(line, in_comment=True, allow_multiline=True)
            idx += 1
            continue
        if fence is not None:
            stripped = _expand_leading_tabs(line, 0)
            m_close = re.match(r"^[ ]{0,3}(`{3,}|~{3,})[ \t]*$", stripped)
            if m_close and m_close.group(1)[0] == fence[0] and len(m_close.group(1)) >= fence[1]:
                fence = None
            idx += 1
            continue
        expanded = _expand_leading_tabs(line, 0)
        if HTML_TYPE2_OPEN.match(expanded):
            _, in_comment = _strip_comments_line(expanded, in_comment=False, allow_multiline=True)
            idx += 1
            continue
        fm = FENCE_OPEN.match(expanded)
        if fm and not (fm.group(1)[0] == "`" and "`" in fm.group(2)):
            fence = (fm.group(1)[0], len(fm.group(1)))
            idx += 1
            continue
        if IMPLEMENTED_PREFIX.match(line):
            first_body = line[len("- Implemented:"):].lstrip(" \t")
            item_lines = [first_body] if first_body else []
            j = idx + 1
            while j < total:
                nxt = lines[j]
                if not nxt.strip(" \t"):
                    break
                nxt_exp = _expand_leading_tabs(nxt, 0)
                if (FENCE_OPEN.match(nxt_exp) or ATX_HEADING.match(nxt_exp)
                        or BLOCKQUOTE_ONE.match(nxt_exp) or THEMATIC_BREAK.match(nxt_exp)
                        or LIST_ITEM_ONE.match(nxt_exp) or HTML_TYPE1_OPEN.match(nxt_exp)
                        or HTML_TYPE2_OPEN.match(nxt_exp) or HTML_TYPE3_OPEN.match(nxt_exp)
                        or HTML_TYPE4_OPEN.match(nxt_exp) or HTML_TYPE5_OPEN.match(nxt_exp)
                        or HTML_TYPE6_OPEN.match(nxt_exp) or HTML_TYPE7_OPEN.match(nxt_exp)):
                    break
                item_lines.append(nxt)
                j += 1
            yield (line.strip(), "\n".join(item_lines).strip())
            idx = j
            continue
        if "<!--" in line:
            _, in_comment = _strip_comments_line(line, in_comment=False, allow_multiline=True)
        idx += 1


_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")
_EXIT_CLAUSE_SPLIT_RE = re.compile(r"[,;]+")
_EXIT_TOKEN_RE = re.compile(
    r"[+-]?(?:0[xX][0-9a-fA-F]+|\d+(?:\.\d+)?[A-Za-z]*)|[A-Za-z]+"
)
_EXIT_NUM_INT_RE = re.compile(r"^[+-]?(?:0[xX][0-9a-fA-F]+|\d+)$")
_EXIT_CUE_WORDS = frozenset({
    "exit", "exited", "exiting", "return", "returned", "returning",
    "rc", "returncode", "exitcode", "exitstatus", "returnstatus",
    "errorlevel", "lastexitcode",
})
_EXIT_STATUS_WORDS = frozenset({"status", "code"})
_EXIT_CONNECTOR_WORDS = frozenset({
    "with", "code", "status", "was", "is", "of", "to", "as", "signal", "value", "number",
})
_ZERO_FAIL_COUNT_RE = re.compile(r"(?<!\d)0\s+(?:failed|failures?|errors?)\b", re.IGNORECASE)
_NEGATED_PASS_RE = re.compile(
    r"\b(?:not|no|never|without|didn'?t|did\s+not|failed\s+to)\s+(?:pass|passed|passing|passes|ok|okay|green|succeeded|success|clean)\b"
    r"|\b(?:unpassed|non-passing|not-ok)\b",
    re.IGNORECASE,
)
_FAIL_WORD_RE = re.compile(
    r"\b(?:fail|failed|failing|failure|failures|error|errors|errored|broken|red|refused|aborted|crashed|"
    r"timed\s+out|timeout|xfail)\b",
    re.IGNORECASE,
)
_PASS_WORD_RE = re.compile(
    r"\b(?:pass|passed|passing|passes|ok|okay|green|succeeded|success|clean)\b"
    r"|(?<!\d)0\s+(?:failed|failures?|errors?)\b",
    re.IGNORECASE,
)


def _extract_exit_statuses(result_clean):
    """Clause-and-token parser for every exit/return status code mentioned in `result_clean`.
    Splits on clause boundaries (`,`, `;`) and tokenizes identifier words (splitting hyphens/underscores so
    `exit-code: 1`, `return_status=2`, `process returned 1`, `ERRORLEVEL=1`, `exited with signal 9`, and
    `exit code 0xC0000005` all parse uniformly) plus signed decimal and `0x...` hex integer literals. Only binds
    across explicit status connector words, strictly advances `i` on every iteration, and treats any width of all-zero
    digits as numeric zero. Returns `(phrase, is_zero)` tuples."""
    out = []
    for clause in _EXIT_CLAUSE_SPLIT_RE.split(result_clean):
        tokens = _EXIT_TOKEN_RE.findall(clause)
        low_tokens = [t.lower() for t in tokens]
        is_http = any(t in ("http", "https") for t in low_tokens)
        i, n = 0, len(tokens)
        while i < n:
            w = low_tokens[i]
            is_cue = w in _EXIT_CUE_WORDS or (not is_http and w in _EXIT_STATUS_WORDS)
            if not is_cue:
                i += 1
                continue
            j = i + 1
            matched = False
            while j < n:
                lw = low_tokens[j]
                if lw in _EXIT_CUE_WORDS:
                    i = j
                    matched = True
                    break
                tok = tokens[j]
                if _EXIT_NUM_INT_RE.fullmatch(tok):
                    body = tok.lstrip("+-")
                    if body.lower().startswith("0x"):
                        hex_digits = body[2:]
                        is_zero = bool(hex_digits) and set(hex_digits) <= {"0"}
                    else:
                        is_zero = bool(body) and set(body) <= {"0"}
                    out.append((" ".join(tokens[i:j + 1]), is_zero))
                    i = j + 1
                    matched = True
                    break
                if lw not in _EXIT_CONNECTOR_WORDS:
                    break
                j += 1
            if not matched:
                i += 1
    return out
_GAP_PREFIX_RE = re.compile(r"\b(?:gaps?|findings?)\s+#?\d+\b|#\d+\b", re.IGNORECASE)
_STRUCTURAL_WORD_RE = re.compile(r"^(?:in|at|on|and|to|of|for)$", re.IGNORECASE)
_NON_PATH_LABELS = frozenset({"gap", "finding", "note", "line", "step", "pass", "round", "exit", "rc", "status", "code", "http", "https", "mailto", "urn"})
_HEX_ENGLISH_WORDS = frozenset({"acceded", "defaced", "ed25519", "effaced", "facaded"})  # ed25519: the signature
_FILE_LINE_TOKEN_RE = re.compile(r"(?:^|(?<=[\s,;`'\"(\[]))([^\s,;`'\"()\[\]]+):(-?\d+)(?=$|[\s,.;:`'\")\]])")
_MALFORMED_FILE_LINE_RE = re.compile(r"(?:^|(?<=[\s,;`'\"(\[]))([^\s,;`'\"()\[\]]+):(-?\d+[A-Za-z_][^\s,.;:`'\")\]]*)(?=$|[\s,.;:`'\")\]])")


def _extract_file_line_refs(masked_pre_semi):
    """Extract `(raw_path, line_num_or_none, raw_token)` tuples from the masked pre-check portion of an `- Implemented:`
    item, skipping URLs and non-path labels while capturing extensionless repo-root filenames, Windows/POSIX absolute
    paths, traversal attempts, oversized line numbers, and malformed line suffixes so the caller explicitly refuses them."""
    found = []
    seen_spans = set()
    for m in _MALFORMED_FILE_LINE_RE.finditer(masked_pre_semi):
        raw_path, bad_suffix = m.group(1), m.group(2)
        if "://" in raw_path or raw_path.lower().startswith("www.") or raw_path.lower() in _NON_PATH_LABELS:
            continue
        if raw_path.isdigit():
            continue
        seen_spans.add((m.start(1), m.end(2)))
        found.append((raw_path, None, f"{raw_path}:{bad_suffix}"))
    for m in _FILE_LINE_TOKEN_RE.finditer(masked_pre_semi):
        if (m.start(1), m.end(2)) in seen_spans:
            continue
        raw_path, num_s = m.group(1), m.group(2)
        if "://" in raw_path or raw_path.lower().startswith("www.") or raw_path.lower() in _NON_PATH_LABELS:
            continue
        if raw_path.isdigit():
            continue
        is_path_like = (
            "/" in raw_path or "\\" in raw_path or "." in raw_path
            or bool(_WIN_DRIVE_RE.match(raw_path))
            or bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", raw_path))
        )
        if not is_path_like:
            continue
        digits = num_s.lstrip("-")
        line_num = int(num_s) if len(digits) <= 10 else (10**10 if not num_s.startswith("-") else -1)
        seen_spans.add((m.start(1), m.end(2)))
        found.append((raw_path, line_num, f"{raw_path}:{num_s}"))
    return found


def _validate_check_result(check_raw, result_raw, ref_defs=None):
    """Verify `; <check> -> <result>` has a non-empty non-placeholder check and an explicit passing result
    (refusing hidden parenthetical-only fields, signed/nonzero exit codes including `exit -1` and `exit 01`, negated
    passing words such as `not passed`, and failure words overriding positive tokens)."""
    def clean_part(raw):
        compact = _strip_comments_compact(raw)
        masked = _mask_filed_hidden_spans(compact, ref_defs=ref_defs, mask_parens=True)
        plain = _visible_markdown_text(masked)
        return plain.strip(" \t.,;:!?-_()[]\"'`")

    check_clean = clean_part(check_raw)
    if not check_clean or not any(c.isalnum() for c in check_clean) or DONE_WHEN_PLACEHOLDER_RE.fullmatch(check_clean):
        return (False, "missing or placeholder check command before '->'")
    result_clean = clean_part(result_raw)
    if not result_clean or not any(c.isalnum() for c in result_clean) or DONE_WHEN_PLACEHOLDER_RE.fullmatch(result_clean):
        return (False, "missing or placeholder check result after '->'")
    statuses = _extract_exit_statuses(result_clean)
    for phrase, is_zero in statuses:
        if not is_zero:
            return (False, f"check result reports nonzero exit status ({phrase!r})")
    if _NEGATED_PASS_RE.search(result_clean):
        return (False, f"check result reports a negated non-passing status ({result_clean!r})")
    neg_scan = _ZERO_FAIL_COUNT_RE.sub("", result_clean)
    if _FAIL_WORD_RE.search(neg_scan):
        return (False, f"check result reports failure ({result_clean!r})")
    has_zero_exit = any(is_zero for _, is_zero in statuses)
    if not (has_zero_exit or _PASS_WORD_RE.search(result_clean)):
        return (False, f"check result does not state that the check passed ({result_clean!r})")
    return (True, "")


def _code_span_ends(text):
    """Return a dict mapping each opening backtick-run start index in `text` to the index just after its matching
    closing backtick run (respecting backslash escapes outside code spans, CommonMark exact-length matching, and
    consuming unmatched runs whole in O(N) time)."""
    n = len(text)
    runs_by_len = {}
    i = 0
    while i < n:
        if text[i] == "`":
            j = i
            while j < n and text[j] == "`":
                j += 1
            runs_by_len.setdefault(j - i, []).append(i)
            i = j
        else:
            i += 1
    if not runs_by_len:
        return {}
    cursors = {length: 0 for length in runs_by_len}
    spans = {}
    i = 0
    while i < n:
        if text[i] == "\\" and i + 1 < n and text[i + 1] in ("\\", "`"):
            i += 2
            continue
        if text[i] == "`":
            j = i
            while j < n and text[j] == "`":
                j += 1
            ticks = j - i
            positions = runs_by_len.get(ticks)
            if not positions:
                i = j
                continue
            c = cursors[ticks]
            while c < len(positions) and positions[c] < j:
                c += 1
            cursors[ticks] = c
            if c < len(positions):
                end = positions[c] + ticks
                spans[i] = end
                i = end
            else:
                i = j
            continue
        i += 1
    return spans


def _mask_outer_parens(text):
    """Mask parenthetical spans `(...)` in `text` while preserving Markdown inline link tails `](...)` and
    matched CommonMark inline backtick code spans in O(N) time."""
    chars = list(text)
    n = len(chars)
    code_spans = _code_span_ends(text)
    i = 0
    while i < n:
        if chars[i] == "\\" and i + 1 < n and chars[i + 1] in ("\\", "`"):
            i += 2
            continue
        if i in code_spans:
            i = code_spans[i]
            continue
        if chars[i] == "`":
            while i < n and chars[i] == "`":
                i += 1
            continue
        if chars[i] == "]" and i + 1 < n and chars[i + 1] == "(":
            end = _parse_inline_link_tail(text, i + 1)
            if end is not None:
                i = end
                continue
        if chars[i] == "(":
            depth = 1
            chars[i] = " "
            i += 1
            while i < n and depth > 0:
                if chars[i] == "(":
                    depth += 1
                elif chars[i] == ")":
                    depth -= 1
                chars[i] = " "
                i += 1
            continue
        i += 1
    return "".join(chars)


def _extract_implemented_shas(pre_raw, ref_defs=None, seen=None, repo_root=None):
    """Extract commit-typed git SHAs from the pre-check portion of an `- Implemented:` item, masking outer
    parentheses (while preserving Markdown inline link tails and inline code spans) and returning
    `(shas, commit_toks, bad_shas, visible_outer)`."""
    if seen is None:
        seen = {}
    pre_semi_raw = _mask_outer_parens(pre_raw)
    segments = _unwrap_markdown_segments(pre_semi_raw.strip(), ref_defs)
    visible_all, visible_outer = _strip_inline_emphasis_segments(segments, seen)
    parts = _expand_commit_sep_tokens(_split_revspec_tokens(visible_all), seen)
    shas = []
    commit_toks = set()
    bad_shas = []
    for raw in parts:
        if "/" in raw or _is_url_token(raw):
            continue
        tok = _strip_paired_md(raw)
        if COMMIT_TOKEN.fullmatch(tok):
            full = _resolve_exact_commit_sha(tok, seen, repo_root=repo_root)
            if full:
                commit_toks.add(tok.lower())
                if full not in shas:
                    shas.append(full)
            elif _is_likely_commit_sha_token(tok):
                bad_shas.append(tok)
    return shas, commit_toks, bad_shas, visible_outer


def _is_likely_commit_sha_token(tok):
    """True when `tok` looks like a 7..40-char hex commit SHA rather than a short hex-letter prose word."""
    low = tok.lower()
    return 7 <= len(low) <= 40 and bool(COMMIT_TOKEN.fullmatch(low)) and low not in _HEX_ENGLISH_WORDS


def validate_implemented_item(item_text, ref_defs=None, seen=None, repo_root=None):
    """Validate one assembled `- Implemented:` item. Returns `(ok, resolved_shas, reason)`.
    Requires: (1) a resolving git commit SHA of exact type `commit` (no tag peeling, no unresolved SHA tokens),
    (2) a visible `; <check> -> <result>` clause with a passing result, (3) at least one `file:line` location and
    every cited `file:line` verified as a git `blob` with `1 <= line <= line_count` at a cited commit SHA, and (4) a
    plain-text description outside Markdown links and parentheses after stripping gap labels, SHAs, locations, and
    format delimiters."""
    if seen is None:
        seen = {}
    if not item_text or not item_text.strip():
        return (False, [], "missing description, commit SHA, file:line location, and passing '; <check> -> <result>'")
    masked_strict = _mask_filed_hidden_spans(item_text, ref_defs=ref_defs, mask_parens=True)
    # 1. Locate visible `; <check> -> <result>` clause outside links, autolinks, comments, and parentheses.
    semi_pos = masked_strict.find(";")
    if semi_pos == -1:
        return (False, [], "missing '; <check> -> <result>' clause")
    after_semi_raw = item_text[semi_pos + 1:]
    after_semi_masked = _mask_filed_hidden_spans(after_semi_raw, ref_defs=ref_defs, mask_parens=True)
    arrow_rel = after_semi_masked.rfind("->")
    if arrow_rel == -1:
        return (False, [], "missing '-> <result>' in '; <check> -> <result>' clause")
    check_ok, check_why = _validate_check_result(after_semi_raw[:arrow_rel], after_semi_raw[arrow_rel + 2:],
                                                 ref_defs=ref_defs)
    if not check_ok:
        return (False, [], check_why)

    # 2. Extract commit-typed git SHAs from the pre-check portion via the shared extractor (masking outer
    #    parentheses so `(sha)` is excluded, preserving visible Markdown-linked SHA text and inline code spans,
    #    refusing any unresolved SHA token, and requiring exactly one distinct visible commit SHA).
    pre_semi_masked = masked_strict[:semi_pos]
    shas, commit_toks, bad_shas, visible_outer = _extract_implemented_shas(
        item_text[:semi_pos], ref_defs=ref_defs, seen=seen, repo_root=repo_root
    )
    if bad_shas:
        return (False, [], f"unknown or non-commit SHA {bad_shas[0]!r} (every cited commit SHA must resolve to a git commit object)")
    if not shas:
        return (False, [], "missing or non-commit SHA (must resolve to a git commit object, not a tag or unknown hash)")
    if len(shas) > 1:
        listed = ", ".join(s[:8] for s in shas)
        return (False, [], f"cites multiple distinct commit SHAs ({listed}); cite only the single commit SHA that implements the fix (put any background SHA in parentheses)")

    # 3. Extract and verify every `file:line` location in `pre_semi_masked` against the cited commit SHA(s).
    locs = _extract_file_line_refs(pre_semi_masked)
    if not locs:
        return (False, shas, "missing 'file:line' location")
    for raw_path, line_num, raw_tok in locs:
        if line_num is None:
            return (False, shas, f"malformed file:line location {raw_tok!r}")
        if _WIN_DRIVE_RE.match(raw_path) or raw_path.startswith("\\\\") or raw_path.startswith("/"):
            return (False, shas, f"invalid file:line path {raw_path!r} (must be repo-relative, not absolute)")
        norm_path = raw_path.replace("\\", "/")
        segs = norm_path.split("/")
        if any(s in ("", ".", "..") for s in segs):
            return (False, shas, f"invalid file:line path {raw_path!r} (traversal or empty segment)")
        if line_num <= 0:
            return (False, shas, f"invalid line number in {raw_tok!r} (must be >= 1)")
        matched_any = False
        last_detail = ""
        for sha in shas:
            status, detail = _check_blob_line_at_commit(sha, norm_path, line_num, seen, repo_root=repo_root)
            if status == "io_error":
                return (False, shas, f"could not verify file:line evidence for {raw_tok!r}: {detail}")
            if status == "ok":
                matched_any = True
                break
            last_detail = detail
        if not matched_any:
            return (False, shas, f"invalid file:line {raw_tok!r}: {last_detail}")

    # 4. Verify substantive plain-text description outside Markdown links and parentheses after removing gap labels,
    #    SHAs, file:line tokens, and format delimiters.
    loc_toks = {raw_tok.lower() for _, _, raw_tok in locs}
    outer_clean = _GAP_PREFIX_RE.sub(" ", visible_outer)
    outer_parts = _expand_commit_sep_tokens(_split_revspec_tokens(outer_clean), seen)
    desc_tokens = []
    for raw in outer_parts:
        if _is_url_token(raw):
            continue
        stripped = _strip_paired_md(raw).strip(" \t.,;:!?-_()[]\"'`")
        if not stripped:
            continue
        if stripped.lower() in commit_toks or stripped.lower() in loc_toks:
            continue
        if _STRUCTURAL_WORD_RE.fullmatch(stripped):
            continue
        if _is_commit_ref_token(raw, seen):
            continue
        if any(unicodedata.category(ch).startswith("L") for ch in stripped):
            desc_tokens.append(stripped)
    if not desc_tokens:
        return (False, shas, "missing plain-text description of what changed")
    return (True, shas, "")


def _invalid_implemented_items(tails, doc_ref_defs=None, seen=None, repo_root=None):
    """Return `[(snippet, reason), ...]` for every unfenced, uncommented `- Implemented:` item across `tails` that
    fails `validate_implemented_item`."""
    if seen is None:
        seen = {}
    bad = []
    for nonblank, raw in tails:
        lines = nonblank if raw is None else raw
        ref_defs = doc_ref_defs if doc_ref_defs is not None else _collect_ref_defs(lines)
        for first_line, body in _iter_implemented_items(lines):
            ok, _shas, why = validate_implemented_item(body, ref_defs=ref_defs, seen=seen, repo_root=repo_root)
            if not ok:
                bad.append((first_line, why))
    return bad


def check_rotation_implemented_evidence(record_path):
    """Under a rotation pin, validate every unfenced `- Implemented:` item across completion and round writer tails
    before dispatching a regular round."""
    if not record_path:
        return
    path = Path(record_path)
    if not path.is_file():
        return
    raw_text = existing_findings(path, "round")
    found = read_findings(raw_text)
    if not found:
        return
    doc_ref_defs = _collect_ref_defs(raw_text.splitlines())
    tails = []
    for entry in found.get("completions", []) + found.get("rounds", []):
        nonblank = list(entry.get("writer_lines", []))
        raw = list(entry.get("writer_raw", nonblank))
        tails.append((nonblank, raw))
    bad_impl = _invalid_implemented_items(tails, doc_ref_defs=doc_ref_defs)
    if bad_impl:
        snippet, why = bad_impl[0]
        raise Refused(
            f"the findings file has an invalid `- Implemented:` entry ({snippet!r}: {why}); "
            f"record fixes as {IMPLEMENTED_FORMAT_HINT} before dispatching a review round"
        )


def _tails_have_resolution(tails, doc_ref_defs=None, filed_checked=False, impl_checked=False):
    seen = {}
    if not filed_checked and _invalid_filed_lines(tails, doc_ref_defs=doc_ref_defs):
        return False
    if not impl_checked and _invalid_implemented_items(tails, doc_ref_defs=doc_ref_defs, seen=seen):
        return False
    return any(_has_resolution_entry(nonblank, seen, raw, ref_defs=doc_ref_defs, filed_checked=True, impl_checked=True)
               for nonblank, raw in tails)


def _norm_ref_label(label):
    return " ".join(label.split()).casefold()


def _parse_link_dest(text, pos):
    """Parse a CommonMark §6.3 link destination at `pos` (`<...>` or balanced-paren non-space/non-control) with
    CommonMark §2.4 ASCII-punctuation-only backslash escapes. Returns end index or None when malformed."""
    n = len(text)
    if pos >= n:
        return None
    if text[pos] == "<":
        j = pos + 1
        while j < n and text[j] not in "<>\n":
            j += 2 if text[j] == "\\" and j + 1 < n and text[j + 1] in ASCII_PUNCT else 1
        return j + 1 if j < n and text[j] == ">" else None
    j, depth = pos, 0
    while j < n and ord(text[j]) > 0x20 and ord(text[j]) != 0x7F:
        if text[j] == "\\" and j + 1 < n and text[j + 1] in ASCII_PUNCT:
            j += 2
            continue
        if text[j] == "(":
            depth += 1
        elif text[j] == ")":
            if depth == 0:
                break
            depth -= 1
        j += 1
    return j if j > pos and depth == 0 else None


def _parse_link_title(text, pos):
    """Parse an optional CommonMark link title delimited by `"..."`, `'...'`, or `(...)` at `pos` with CommonMark
    §2.4 ASCII-punctuation-only backslash escapes. Returns end index or None when malformed."""
    n = len(text)
    if pos >= n or text[pos] not in "\"'(":
        return None
    opener = text[pos]
    closer = ")" if opener == "(" else opener
    j = pos + 1
    while j < n and text[j] != closer:
        if opener == "(" and text[j] == "(":
            return None
        j += 2 if text[j] == "\\" and j + 1 < n and text[j + 1] in ASCII_PUNCT else 1
    return j + 1 if j < n and text[j] == closer else None


def _expand_leading_tabs(line, start_col=0):
    """Expand leading spaces and tabs of `line` using CommonMark §2.2 4-column tab stops starting at `start_col`."""
    col, idx = start_col, 0
    while idx < len(line) and line[idx] in " \t":
        col += 4 - (col % 4) if line[idx] == "\t" else 1
        idx += 1
    return (" " * (col - start_col)) + line[idx:]


def _strip_one_bq(rest, col):
    """Strip one leading CommonMark blockquote marker `>` from `rest` at global column `col`, expanding leading tabs
    before and after `>` per CommonMark §2.2 before consuming the optional single space. Returns `(matched, rest, col)`."""
    expanded = _expand_leading_tabs(rest, col)
    m = BLOCKQUOTE_ONE.match(expanded)
    if not m:
        return False, expanded, col
    gt_col = col + m.end()
    after = _expand_leading_tabs(expanded[m.end():], gt_col)
    if after.startswith(" "):
        return True, after[1:], gt_col + 1
    return True, after, gt_col


def _strip_containers(line, start_col=0):
    """Strip leading CommonMark blockquote (`>`) and list-item (`- `, `* `, `+ `, `1. `) container markers from
    `line` starting at global column `start_col`, expanding leading tabs before and after each marker per
    CommonMark §2.2 and following §4.1 (thematic breaks take precedence over list markers) and §5.2 (5+ spaces
    after a list marker consume only 1 space so the remaining 4+ spaces stay an indented code block). Returns
    `(rest, col, opened_containers)` where each container is `["bq", 0]` or `["list", rel_indent, empty_first]`."""
    rest, col = line, start_col
    opened = []
    while True:
        matched, next_rest, next_col = _strip_one_bq(rest, col)
        if matched:
            opened.append(["bq", 0])
            rest, col = next_rest, next_col
            continue
        expanded = next_rest
        if THEMATIC_BREAK.match(expanded):
            rest = expanded
            break
        lm = LIST_ITEM_ONE.match(expanded)
        if lm:
            marker_end = lm.end()
            marker_col = col + marker_end
            after = _expand_leading_tabs(expanded[marker_end:], marker_col)
            sp_len = len(after) - len(after.lstrip(" "))
            if sp_len > 0 or after == "":
                if after.lstrip(" ") == "":
                    opened.append(["list", marker_end + 1, True])
                    col += marker_end + 1
                    rest = ""
                    break
                if sp_len <= 4:
                    opened.append(["list", marker_end + sp_len, False])
                    col += marker_end + sp_len
                    rest = after[sp_len:]
                    continue
                # CommonMark §5.2: 5+ spaces after list marker means 1 space + indented code (4+ spaces).
                opened.append(["list", marker_end + 1, False])
                col += marker_end + 1
                rest = after[1:]
                break
        rest = expanded
        break
    return rest, col, opened


def _match_containers(line, containers, allow_thematic_exit=True):
    """Match a prefix of `containers` (each `["bq", 0]` or `["list", rel_indent, empty_first]`) against `line`
    in exact nesting order, expanding tabs per CommonMark §2.2 and using CommonMark §2.1 ASCII blank-line rules
    (`" \\t"` only, never U+00A0). A blank line continues through nested list items (stopping only if a blockquote
    marker is missing); thematic-break precedence (`allow_thematic_exit`) applies only outside leaf blocks.
    Returns `(matched_count, rest, col, blank_at)`."""
    rest, col, blank_at = line, 0, None
    for idx, frame in enumerate(containers):
        if frame[0] == "bq":
            matched, next_rest, next_col = _strip_one_bq(rest, col)
            if not matched:
                return idx, rest, col, blank_at
            rest, col = next_rest, next_col
            if not rest.strip(" \t"):
                if blank_at is None:
                    blank_at = idx + 1
                rest = ""
        else:
            if not rest.strip(" \t"):
                if blank_at is None:
                    blank_at = idx
                col += frame[1]
                rest = ""
                continue
            if allow_thematic_exit and THEMATIC_BREAK.match(_expand_leading_tabs(rest, col)):
                return idx, rest, col, None
            still_in, next_rest, next_col = _strip_indent(rest, frame[1], col)
            if not still_in:
                return idx, rest, col, None
            rest, col = next_rest, next_col
    if blank_at is None and not rest.strip(" \t"):
        blank_at = len(containers)
    return len(containers), rest, col, blank_at


def _fence_step(line, fence, start_col=0):
    """Track CommonMark §4.5 fenced code blocks (` ``` ` or `~~~`) using §2.2 4-column tab stops. Returns
    `(new_fence, inside_fence)`."""
    expanded = _expand_leading_tabs(line, start_col)
    lead = len(expanded) - len(expanded.lstrip(" "))
    if lead > 3:
        return (None, False) if fence is None else (fence, True)
    stripped = expanded[lead:]
    if fence is None:
        m = FENCE_OPEN.match(stripped)
        if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
            return (m.group(1)[0], len(m.group(1))), True
        return None, False
    char, length = fence
    if stripped.startswith(char * length) and stripped.lstrip(char).strip(" \t") == "":
        return None, True
    return fence, True


def _strip_indent(line, indent, start_col=0):
    """Return `(still_inside, content, new_col)` for a line inside a container indented by `indent` columns,
    expanding leading tabs at global column `start_col` per CommonMark §2.2."""
    if indent <= 0:
        return True, line, start_col
    if not line.strip(" \t"):
        return True, "", start_col + indent
    expanded = _expand_leading_tabs(line, start_col)
    lead = len(expanded) - len(expanded.lstrip(" "))
    if lead < indent:
        return False, line, start_col
    return True, expanded[indent:], start_col + indent


def _read_ref_continuation(line, containers):
    """Read a continuation line for a CommonMark §4.7 link reference definition inside `containers`.
    Returns the expanded continuation text, or None if the line exits an enclosing blockquote, is blank, or starts
    a block-level interrupt (blockquote, fence, HTML block, ATX heading, Setext underline, thematic break, or list)."""
    matched, rest, col, blank_at = _match_containers(line, containers, allow_thematic_exit=True)
    if blank_at is not None:
        return None
    exp = _expand_leading_tabs(rest, col)
    if not exp.strip(" \t") or BLOCKQUOTE_ONE.match(exp) or _fence_step(exp, None, col)[1] \
            or _html_block_start(exp, True)[0] or ATX_HEADING.match(exp) or THEMATIC_BREAK.match(exp) \
            or SETEXT_UNDERLINE.match(exp) or LIST_PARA_INTERRUPT.match(exp) \
            or (matched < len(containers) and containers[matched][0] == "list" and LIST_ITEM_START.match(exp)):
        return None
    return exp


def _scan_multiline_title(raw_lines, start_line, start_text, start_pos, containers):
    """Scan a CommonMark link title starting at `(start_line, start_pos)` across consecutive continuation lines
    inside `containers`. Returns closing line index when valid, else None."""
    opener = start_text[start_pos]
    closer = ")" if opener == "(" else opener
    line_idx = start_line
    text = start_text
    pos = start_pos + 1
    n = len(raw_lines)
    while True:
        while pos < len(text) and text[pos] != closer:
            if opener == "(" and text[pos] == "(":
                return None
            pos += 2 if text[pos] == "\\" and pos + 1 < len(text) and text[pos + 1] in ASCII_PUNCT else 1
        if pos < len(text) and text[pos] == closer:
            return line_idx if text[pos + 1 :].strip(" \t") == "" else None
        line_idx += 1
        if line_idx >= n:
            return None
        next_exp = _read_ref_continuation(raw_lines[line_idx], containers)
        if next_exp is None:
            return None
        text, pos = next_exp, 0


def _html_block_start(content, in_para):
    """Detect CommonMark §4.6 HTML block types 1 through 7. Returns `(started, active_end)` where `active_end` is
    None if the block closed on the same line, `"blank"` for types 6-7 (ended by a blank line), or a callable
    `closed(line) -> bool` for types 1-5."""
    if HTML_TYPE1_OPEN.match(content):
        return True, (None if HTML_TYPE1_CLOSE.search(content) else lambda ln: bool(HTML_TYPE1_CLOSE.search(ln)))
    if HTML_TYPE2_OPEN.match(content):
        return True, (None if "-->" in content else lambda ln: "-->" in ln)
    if HTML_TYPE3_OPEN.match(content):
        return True, (None if "?>" in content[content.find("<?") + 2 :] else lambda ln: "?>" in ln)
    if HTML_TYPE4_OPEN.match(content):
        return True, (None if ">" in content[content.find("<!") + 2 :] else lambda ln: ">" in ln)
    if HTML_TYPE5_OPEN.match(content):
        return True, (None if "]]>" in content[content.find("<![CDATA[") + 9 :] else lambda ln: "]]>" in ln)
    if HTML_TYPE6_OPEN.match(content):
        return True, "blank"
    if not in_para and HTML_TYPE7_OPEN.match(content):
        return True, "blank"
    return False, None


def _scan_ref_label(raw_lines, start_line, content, containers):
    """Scan a CommonMark §4.7 link reference label `[label]:` starting at `(start_line, content)` across one or more
    continuation lines inside `containers` (up to 999 label characters, allowing `\\`-escaped brackets and rejecting
    unescaped `[` or blank/block interrupts). Returns `(label, end_line, rest)` or None."""
    m = REF_LABEL_START.match(content)
    if not m:
        return None
    line_idx = start_line
    text = content
    pos = m.end()
    parts = []
    total = 0
    n = len(raw_lines)
    while True:
        seg_start = pos
        while pos < len(text):
            ch = text[pos]
            if ch == "\\" and pos + 1 < len(text):
                pos += 2
                continue
            if ch == "[":
                return None
            if ch == "]":
                parts.append(text[seg_start:pos])
                label = "".join(parts)
                if len(label) > 999 or not label.strip(" \t\n") or text[pos + 1 : pos + 2] != ":":
                    return None
                return label, line_idx, text[pos + 2 :].lstrip(" \t")
            pos += 1
        chunk = text[seg_start:]
        total += len(chunk) + 1
        if total > 999:
            return None
        parts.append(chunk)
        parts.append("\n")
        line_idx += 1
        if line_idx >= n:
            return None
        next_exp = _read_ref_continuation(raw_lines[line_idx], containers)
        if next_exp is None:
            return None
        text, pos = next_exp, 0


def _consume_ref_def(raw_lines, i, content, containers):
    """If a CommonMark §4.7 link reference definition starts at `(i, content)` inside `containers`, return
    `(normalized_label, next_line_index)`; otherwise return `(None, i)`."""
    n = len(raw_lines)
    scanned = _scan_ref_label(raw_lines, i, content, containers)
    if scanned is None:
        return None, i
    label, label_end, rest = scanned
    start = label_end
    if not rest:
        if label_end + 1 >= n:
            return None, i
        next_exp = _read_ref_continuation(raw_lines[label_end + 1], containers)
        if next_exp is None:
            return None, i
        start = label_end + 1
        rest = next_exp.lstrip(" \t")
    dest_end = _parse_link_dest(rest, 0)
    if dest_end is None:
        return None, i
    if rest[dest_end:].strip(" \t") == "":
        if start + 1 < n:
            title_exp = _read_ref_continuation(raw_lines[start + 1], containers)
            if title_exp is not None:
                title_rest = title_exp.lstrip(" \t")
                if title_rest and title_rest[0] in "\"'(":
                    end_line = _scan_multiline_title(raw_lines, start + 1, title_rest, 0, containers)
                    if end_line is not None:
                        return _norm_ref_label(label), end_line + 1
        return _norm_ref_label(label), start + 1
    j = dest_end
    while j < len(rest) and rest[j] in " \t":
        j += 1
    if j == dest_end or rest[j] not in "\"'(":
        return None, i
    end_line = _scan_multiline_title(raw_lines, start, rest, j, containers)
    if end_line is not None:
        return _norm_ref_label(label), end_line + 1
    return None, i


def _collect_ref_defs(raw_lines):
    """Collect valid CommonMark link reference definitions from `raw_lines` in linear time, skipping fenced code
    blocks, all seven CommonMark §4.6 HTML block types, and open paragraphs per CommonMark §4.7 (tracking the exact
    container nesting stack of blockquotes and list items with §2.1 ASCII blank lines and §2.2 tab stops), and
    supporting next-line destinations and multiline link titles."""
    defs = set()
    containers = []
    in_para = False
    fence, fence_containers = None, []
    html_end, html_containers = None, []
    i, n = 0, len(raw_lines)
    while i < n:
        line = raw_lines[i]
        if fence is not None:
            matched, inner, inner_col, _ = _match_containers(line, fence_containers, allow_thematic_exit=False)
            if matched < len(fence_containers):
                fence = None
            else:
                fence, inside = _fence_step(inner, fence, inner_col)
                if inside:
                    for frame in containers[:matched]:
                        if frame[0] == "list":
                            frame[2] = False
                    in_para = False
                    i += 1
                    continue
        if html_end is not None:
            matched, inner, _, blank_at = _match_containers(line, html_containers, allow_thematic_exit=False)
            if matched < len(html_containers):
                html_end = None
            elif html_end == "blank":
                if blank_at is not None or not inner.strip(" \t"):
                    html_end = None
                    in_para = False
                    i += 1
                    continue
                for frame in containers[:matched]:
                    if frame[0] == "list":
                        frame[2] = False
                in_para = False
                i += 1
                continue
            else:
                for frame in containers[:matched]:
                    if frame[0] == "list":
                        frame[2] = False
                in_para = False
                if html_end(inner):
                    html_end = None
                i += 1
                continue
        matched, base_text, base_col, blank_at = _match_containers(line, containers)
        if blank_at is not None:
            # Close any container after the matched prefix, and any empty list item at/after the blank line.
            containers = containers[:matched]
            while containers and containers[-1][0] == "list" and containers[-1][2]:
                containers.pop()
            in_para = False
            i += 1
            continue
        containers = containers[:matched]
        for frame in containers:
            if frame[0] == "list":
                frame[2] = False
        content, content_col, opened = _strip_containers(base_text, base_col)
        if opened:
            containers.extend(opened)
            in_para = False
        if not content.strip(" \t"):
            in_para = False
            i += 1
            continue
        new_fence, inside = _fence_step(content, None, content_col)
        if inside:
            fence, fence_containers = new_fence, [list(f) for f in containers]
            in_para = False
            i += 1
            continue
        html_started, next_html_end = _html_block_start(content, in_para)
        if html_started:
            html_end, html_containers = next_html_end, [list(f) for f in containers]
            in_para = False
            i += 1
            continue
        if ATX_HEADING.match(content) or THEMATIC_BREAK.match(content) \
                or (in_para and SETEXT_UNDERLINE.match(content)):
            in_para = False
            i += 1
            continue
        if len(content) - len(content.lstrip(" ")) >= 4:
            i += 1
            continue
        if in_para:
            i += 1
            continue
        ref_label, next_i = _consume_ref_def(raw_lines, i, content, containers)
        if ref_label is not None:
            defs.add(ref_label)
            in_para = False
            i = next_i
            continue
        in_para = True
        i += 1
    return defs


def _find_close_bracket(text, start, allow_code_spans=True):
    """Find the matching unescaped `]` starting at `start` (after `[`), skipping `\\`-escaped characters and
    (when `allow_code_spans`) matched backtick code spans; return -1 if an unescaped `[` or end-of-string is hit."""
    i, n = start, len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if allow_code_spans and ch == "`":
            j = i
            while j < n and text[j] == "`":
                j += 1
            close = _find_closing_ticks(text, j, j - i)
            if close != -1:
                i = close + (j - i)
                continue
            i = j
            continue
        if ch == "[":
            return -1
        if ch == "]":
            return i
        i += 1
    return -1


def _unwrap_markdown_segments(text, ref_defs=()):
    """Single-pass CommonMark §6.3/§6.4 bracket-stack unwrapper returning `[(chunk, is_link_label), ...]` so
    matched link labels resolve their own inline HTML and emphasis scope without letting unmatched `*`/`_`/`~`
    cross link boundaries, while outer emphasis around links (`**[sha](diff)**`) still pairs cleanly."""
    out = []  # each (chunk_str, is_link_label)
    openers = []  # each [is_image, out_index, active, text_index]
    active_links = []  # subset of openers where not is_image and active (O(N) deactivation)
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n and text[i + 1] in ASCII_PUNCT:
            out.append((text[i : i + 2], False))
            i += 2
            continue
        if ch == "`":
            j = i
            while j < n and text[j] == "`":
                j += 1
            close = _find_closing_ticks(text, j, j - i)
            if close != -1:
                end = close + (j - i)
                out.append((text[i:end], False))
                i = end
                continue
            out.append((text[i:j], False))
            i = j
            continue
        if ch == "<":
            hm = HTML_INLINE_TAG.match(text, i) or CM_HTML_TAG.match(text, i)
            if hm:
                out.append((text[i : hm.end()], False))
                i = hm.end()
                continue
        if ch == "!" and i + 1 < n and text[i + 1] == "[":
            openers.append([True, len(out), True, i + 1])
            out.append(("![", False))
            i += 2
            continue
        if ch == "[":
            op = [False, len(out), True, i]
            openers.append(op)
            active_links.append(op)
            out.append(("[", False))
            i += 1
            continue
        if ch == "]" and openers:
            op = openers.pop()
            is_image, start_idx, active, br_pos = op
            if not is_image and active:
                active_links.pop()
            if not active:
                out.append(("]", False))
                i += 1
                continue
            nxt = i + 1
            end_pos = None
            cached_label = None

            def get_label():
                nonlocal cached_label
                if cached_label is None:
                    cached_label = "".join(piece for piece, _ in out[start_idx + 1 :])
                return cached_label

            if nxt < n and text[nxt] == "(":
                j = nxt + 1
                while j < n and text[j].isspace():
                    j += 1
                if j < n and text[j] == ")":
                    end_pos = j + 1
                else:
                    dest_end = _parse_link_dest(text, j)
                    if dest_end is not None:
                        j = dest_end
                        ws = j
                        while j < n and text[j].isspace():
                            j += 1
                        title_ok = True
                        if j < n and text[j] != ")":
                            title_end = None if j == ws else _parse_link_title(text, j)
                            if title_end is None:
                                title_ok = False
                            else:
                                j = title_end
                                while j < n and text[j].isspace():
                                    j += 1
                        if title_ok and j < n and text[j] == ")":
                            end_pos = j + 1
            elif ref_defs and nxt < n and text[nxt] == "[":
                close_ref = _find_close_bracket(text, nxt + 1, allow_code_spans=False)
                if close_ref != -1:
                    ref_id = text[nxt + 1 : close_ref]
                    if ref_id:
                        lookup = _norm_ref_label(ref_id)
                        if lookup in ref_defs:
                            end_pos = close_ref + 1
                    elif i - br_pos <= 1000:
                        lookup = _norm_ref_label(get_label())
                        if lookup and lookup in ref_defs:
                            end_pos = close_ref + 1
                elif i - br_pos <= 1000:
                    lbl = get_label()
                    if lbl.strip(" \t") and _norm_ref_label(lbl) in ref_defs:
                        end_pos = nxt
            elif ref_defs and i - br_pos <= 1000:
                lbl = get_label()
                if lbl.strip(" \t") and _norm_ref_label(lbl) in ref_defs:
                    end_pos = nxt
            if end_pos is not None:
                if is_image:
                    out[start_idx:] = [(" ", False)]
                else:
                    out[start_idx:] = [(get_label(), True)]
                    for prev_op in active_links:
                        prev_op[2] = False
                    active_links.clear()
                i = end_pos
                continue
        out.append((ch, False))
        i += 1
    merged, buf = [], []
    for chunk, is_lbl in out:
        if is_lbl:
            if buf:
                merged.append(("".join(buf), False))
                buf = []
            merged.append((chunk, True))
        else:
            buf.append(chunk)
    if buf:
        merged.append(("".join(buf), False))
    return merged


def _unwrap_markdown_links(text, ref_defs=()):
    """Replace CommonMark inline/reference links with visible label text and images with a space."""
    return "".join(chunk for chunk, _ in _unwrap_markdown_segments(text, ref_defs))


def _is_outer_unicode_punct(ch):
    return ord(ch) > 127 and unicodedata.category(ch).startswith("P")


def _strip_outer_url_punct(raw):
    i, j = 0, len(raw)
    while i < j and (raw[i] in ".,:;()<>\"'!?" or _is_outer_unicode_punct(raw[i])):
        i += 1
    while j > i and (raw[j - 1] in ".,:;()<>\"'!?" or _is_outer_unicode_punct(raw[j - 1])):
        j -= 1
    return raw[i:j]


def _has_domain_host(rest):
    """True when `rest` starts with a valid dotted domain host (ASCII or IDN) before any `/`, `?`, `#`, or `:`."""
    end = len(rest)
    for sep in ("/", "?", "#", ":"):
        pos = rest.find(sep)
        if pos != -1 and pos < end:
            end = pos
    host = rest[:end]
    labels = host.split(".")
    if len(labels) < 2 or any(not lbl for lbl in labels):
        return False
    for idx, lbl in enumerate(labels):
        allow_underscore = idx < len(labels) - 2
        has_alnum = False
        for ch in lbl:
            if ch == "-":
                continue
            if ch == "_":
                if not allow_underscore:
                    return False
                continue
            if ch.isalnum():
                has_alnum = True
            elif unicodedata.category(ch) in ("Mn", "Mc"):
                continue
            else:
                return False
        if not has_alnum:
            return False
    return True


def _is_www_url(trimmed):
    """True when `trimmed` is a GFM §6.9 / IDN extended `www.` autolink (`www.<domain>[:/?#...]`)."""
    return len(trimmed) >= 5 and trimmed[:4].lower() == "www." and _has_domain_host(trimmed[4:])


def _is_proto_rel_url(trimmed):
    """True when `trimmed` is a protocol-relative URL (`//<host>[:/?#...]`), including single-label hosts such as
    `//localhost/commit/...` when followed by `/`, `?`, `#`, or `:`."""
    if len(trimmed) < 5 or not trimmed.startswith("//"):
        return False
    rest = trimmed[2:]
    if _has_domain_host(rest):
        return True
    end = len(rest)
    for sep in ("/", "?", "#", ":"):
        pos = rest.find(sep)
        if pos != -1 and pos < end:
            end = pos
    if end == 0 or end == len(rest):
        return False
    host = rest[:end]
    return all(ch == "-" or ch.isalnum() or unicodedata.category(ch) in ("Mn", "Mc") for ch in host) and any(
        ch.isalnum() for ch in host
    )


def _strip_outer_angle_punct(raw):
    i, j = 0, len(raw)
    while i < j and (raw[i] in ".,:;()\"'!?" or _is_outer_unicode_punct(raw[i])):
        i += 1
    while j > i and (raw[j - 1] in ".,:;()\"'!?" or _is_outer_unicode_punct(raw[j - 1])):
        j -= 1
    return raw[i:j]


def _is_email_token(trimmed):
    """True when `trimmed` is a CommonMark §6.5 / GFM §6.9 email autolink (`user@domain.tld`)."""
    if "@" not in trimmed or "/" in trimmed:
        return False
    local, _, domain = trimmed.partition("@")
    if not local or not domain or "@" in domain:
        return False
    if not all(ch.isalnum() or ch in ".!#$%&'*+/=?^_`{|}~-" for ch in local):
        return False
    return _has_domain_host(domain)


def _is_url_token(raw):
    """True when `raw` is a scheme URL (`://`), protocol-relative URL (`//<host>...`), GFM `www.<host>...` link,
    CommonMark §6.5 angle-bracket URI autolink (`<scheme:...>`), or email/mailto autolink."""
    if "://" in raw:
        return True
    angle = _strip_outer_angle_punct(raw)
    if angle and CM_URI_AUTOLINK.fullmatch(angle):
        return True
    trimmed = _strip_outer_url_punct(raw)
    if not trimmed:
        return False
    if trimmed.lower().startswith("mailto:") and "@" in trimmed:
        return True
    return _is_www_url(trimmed) or _is_proto_rel_url(trimmed) or _is_email_token(trimmed)


def _strip_paired_md(raw):
    """Strip outer ASCII and Unicode sentence punctuation (never leading `.` or `:`, ASCII brackets, or git revspec
    operators `~`/`^`/`^!`) and matched inline-code backticks (` `` `, `` ` ``). Span-level emphasis (`*`, `_`, `~~`)
    is already resolved by `_strip_inline_emphasis_segments` respecting link boundaries."""
    i, j = 0, len(raw)
    while i < j and (raw[i] in ",;()<>\"'" or _is_outer_unicode_punct(raw[i])):
        i += 1
    while j > i and (raw[j - 1] in ".,:;()<>\"'?" or _is_outer_unicode_punct(raw[j - 1])
                     or (raw[j - 1] == "!" and not raw[:j].endswith("^!"))):
        j -= 1
    tok = raw[i:j]
    changed = True
    while changed and tok:
        changed = False
        for mark in ("``", "`"):
            if len(tok) > 2 * len(mark) and tok.startswith(mark) and tok.endswith(mark):
                tok = tok[len(mark) : -len(mark)]
                changed = True
                break
    return tok


def _is_commit_in_git(tok, seen):
    return _resolve_exact_commit_sha(tok, seen) is not None


def _is_revspec_in_git(expr, seen):
    if not expr or expr.startswith("-"):
        return False
    key = ("rev", expr)
    if key not in seen:
        if expr.startswith(":/"):
            done = git("rev-parse", "--verify", "--quiet", expr)
            sha = done.stdout.decode("ascii", "replace").strip() if done.returncode == 0 else ""
            seen[key] = bool(sha) and _is_commit_in_git(sha, seen)
        else:
            seen[key] = git("rev-parse", "--verify", "--quiet", f"{expr}^{{commit}}").returncode == 0
    return seen[key]


def _repo_refs(seen):
    if "__refs__" not in seen:
        done = git("for-each-ref", "--format=%(refname:short)%0a%(refname)")
        text = done.stdout.decode("utf-8", "replace") if done.returncode == 0 else ""
        names = {line.strip() for line in text.splitlines() if line.strip()}
        names.add("HEAD")
        seen["__refs__"] = names
    return seen["__refs__"]


def _is_commit_ref_token(raw, seen):
    """True when `raw` is purely a URL (`://` or `www.`) or git commit reference / branch / tag / reflog selector /
    range / repo-qualified ref / list (including pairs joined by arrows, punctuation, slashes, colons, or hyphens
    with zero prose words). Iterative (no recursion on nested qualifiers)."""
    if _is_url_token(raw):
        return True
    stripped = _strip_paired_md(raw)
    if not stripped:
        return False
    rm = REPO_QUALIFIED_REF.fullmatch(stripped)
    if rm:
        stripped = rm.group(1)
        if not stripped:
            return False
    refs = _repo_refs(seen)
    if stripped in refs:
        return True
    if stripped.startswith(":/"):
        return _is_revspec_in_git(stripped, seen)

    def piece_is_ref(piece):
        pm = REPO_QUALIFIED_REF.fullmatch(piece)
        if pm:
            piece = pm.group(1)
        base = REVSPEC_SUFFIX.sub("", piece.lstrip("^"))
        if base and base in refs:
            return True
        if base and COMMIT_TOKEN.fullmatch(base) and (len(base) >= 7 or _is_commit_in_git(base, seen)):
            return True
        if base and base.count("{") == base.count("}") and _is_revspec_in_git(base, seen):
            return True
        if piece.count("{") == piece.count("}") and _is_revspec_in_git(piece.lstrip("^"), seen):
            return True
        return False

    if piece_is_ref(stripped):
        return True
    pieces = [p for p in re.split(r"(?:->|=>|\.{2,3}|[,;]|[^\w\s~^@{}:/.-]+)", stripped) if p]
    if not pieces:
        return False
    for piece in pieces:
        if piece_is_ref(piece):
            continue
        if any(ch in piece for ch in "/:-") and "{" not in piece:
            sub = [s for s in re.split(r"[/:-]", piece) if s]
            if sub and all(piece_is_ref(s) for s in sub):
                continue
        return False
    return True


def _split_plain_revspecs(text):
    """Split a backtick-free segment on whitespace and outer Unicode punctuation while keeping closed Git brace
    selectors (`@{...}`, `^{...}`), `:/...` commit-message search tokens, and URLs (`://` or `www.`) intact."""
    tokens, buf = [], []
    in_url = False
    lead_delims = 0
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in "@^" and i + 1 < n and text[i + 1] == "{":
            close = text.find("}", i + 2)
            if close != -1:
                buf.append(text[i : close + 1])
                i = close + 1
                continue
        is_search = len(buf) >= 2 and buf[0] == ":" and buf[1] == "/"
        if ch.isspace() or (_is_outer_unicode_punct(ch) and not is_search and not in_url):
            if buf:
                tokens.append("".join(buf))
                buf = []
            in_url = False
            lead_delims = 0
        else:
            if len(buf) == lead_delims and ch in "(\"'<":
                lead_delims += 1
            buf.append(ch)
            if not in_url:
                if (ch == "/" and len(buf) >= 4 and buf[-3:] == [":", "/", "/"]
                        and buf[-4].isascii() and (buf[-4].isalnum() or buf[-4] in "+-.")):
                    in_url = True
                elif ch == "/" and len(buf) == lead_delims + 2 and buf[-2:] == ["/", "/"]:
                    in_url = True
                elif ch == "." and len(buf) == lead_delims + 4 and "".join(buf[-4:-1]).lower() == "www":
                    in_url = True
        i += 1
    if buf:
        tokens.append("".join(buf))
    return tokens


def _find_closing_ticks(text, start, count):
    """Find the next exact run of `count` backticks at or after `start` (CommonMark §6.1), or -1."""
    i, n = start, len(text)
    while i < n:
        if text[i] == "`":
            j = i
            while j < n and text[j] == "`":
                j += 1
            if j - i == count:
                return i
            i = j
        else:
            i += 1
    return -1


def _decode_cm_entity(match):
    """Decode one CommonMark §2.5 entity or numeric character reference without discarding control codes."""
    tok = match.group(0)
    if tok.startswith("&#"):
        code = int(tok[3:-1], 16) if tok[2] in "xX" else int(tok[2:-1], 10)
        if code == 0 or code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
            return "\ufffd"
        return chr(code)
    return html.unescape(tok)


def _split_revspec_tokens(text):
    """Split `text` on whitespace while isolating matched CommonMark inline code spans (`` `...` ``) so Git brace
    selectors never cross code-span boundaries, inner commands like `` `git show <sha>` `` expose bare SHA tokens,
    inline-code selectors like `` `HEAD@{1 minute ago}` `` stay intact, and non-whitespace characters directly
    adjacent to a code span (such as ``[`<sha>`][ref]`` or `` `<sha>`~ ``) stay attached to the adjacent token."""
    tokens = []
    glued = False

    def push_segment(seg, is_code):
        nonlocal glued
        if not seg:
            if not is_code:
                glued = False
            return
        if is_code and len(seg) >= 2 and seg[0] == " " and seg[-1] == " " and seg.strip(" "):
            seg = seg[1:-1]
        elif not is_code and "&" in seg:
            seg = CM_ENTITY.sub(_decode_cm_entity, seg)
        parts = _split_plain_revspecs(seg)
        if not parts:
            glued = False
            return
        lead_ws = seg[0].isspace() or _is_outer_unicode_punct(seg[0])
        trail_ws = seg[-1].isspace() or _is_outer_unicode_punct(seg[-1])
        if glued and not lead_ws and tokens:
            tokens[-1] += parts[0]
            tokens.extend(parts[1:])
        else:
            tokens.extend(parts)
        glued = not trail_ws

    plain_start, i, n = 0, 0, len(text)
    while i < n:
        if text[i] == "`":
            j = i
            while j < n and text[j] == "`":
                j += 1
            close = _find_closing_ticks(text, j, j - i)
            if close != -1:
                if i > plain_start:
                    push_segment(text[plain_start:i], False)
                push_segment(text[j:close], True)
                i = close + (j - i)
                plain_start = i
                continue
            i = j
            continue
        i += 1
    if plain_start < n:
        push_segment(text[plain_start:], False)
    return tokens


def _all_commit_refs(tokens, seen):
    """Iterative bottom-up check: True when every token in `tokens` is covered by git commit references, URLs,
    ranges, reflog selectors, and/or multiword `:/...` commit-message search selectors (zero prose, no recursion)."""
    n = len(tokens)
    dp = [False] * (n + 1)
    dp[n] = True
    for k in range(n - 1, -1, -1):
        tok = tokens[k]
        if not any(ch.isalnum() for ch in tok):
            dp[k] = dp[k + 1]
            continue
        stripped = _strip_paired_md(tok)
        if stripped.startswith(":/"):
            limit = next((m for m in range(k + 1, n) if _strip_paired_md(tokens[m]).startswith(":/")), n)
            for end in range(limit, k, -1):
                if dp[end] and _is_revspec_in_git(_strip_paired_md(" ".join(tokens[k:end])), seen):
                    dp[k] = True
                    break
        elif dp[k + 1] and _is_commit_ref_token(tok, seen):
            dp[k] = True
    return dp[0]


def _expand_commit_sep_tokens(tokens, seen):
    """Expand comma/semicolon-separated commit lists (such as ``[`sha1`](/a),[`sha2`](/b)``) and slash-separated
    pure-commit lists (such as `` `sha1`/`sha2` ``) while leaving URLs, file paths (`src/<sha>`), brace selectors,
    and `:/` search selectors untouched."""
    out = []
    for raw in tokens:
        if _is_url_token(raw) or "{" in raw or "}" in raw or raw.startswith(":/"):
            out.append(raw)
            continue
        if "," in raw or ";" in raw:
            sub = [p for p in re.split(r"[,;]", raw) if p]
            if len(sub) > 1 and any(
                "/" not in p and COMMIT_TOKEN.fullmatch(_strip_paired_md(p))
                and _is_commit_in_git(_strip_paired_md(p), seen)
                for p in sub
            ):
                out.extend(sub)
                continue
        if "/" in raw:
            sub = raw.split("/")
            if len(sub) > 1 and all(sub) and all(
                COMMIT_TOKEN.fullmatch(_strip_paired_md(p)) and _is_commit_in_git(_strip_paired_md(p), seen)
                for p in sub
            ):
                out.extend(sub)
                continue
        out.append(raw)
    return out


def _strip_inline_html(text):
    """Strip CommonMark §6.6 inline HTML tags and comments in leftmost-first order alongside CommonMark §6.1 backtick
    code spans (so backticks inside HTML comments stay hidden while tags inside code spans stay literal). Transparent
    inline phrasing tags (`<a>`, `<code>`, `<em>`, etc.) and HTML comments (`<!-- ... -->`) become empty string;
    replaced and block HTML elements (`<img>`, `<br>`, etc.) become a space."""
    out = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "`":
            j = i
            while j < n and text[j] == "`":
                j += 1
            close = _find_closing_ticks(text, j, j - i)
            if close != -1:
                end = close + (j - i)
                out.append(text[i:end])
                i = end
                continue
            out.append(text[i:j])
            i = j
            continue
        if ch == "<":
            m = HTML_INLINE_TAG.match(text, i)
            if m:
                out.append("" if m.group("transparent") else " ")
                i = m.end()
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _strip_inline_emphasis(text):
    """Strip matched span-level CommonMark/GFM emphasis wrappers (`***`, `**`, `*`, `___`, `__`, `_`, `~~`) outside
    matched backtick code spans and backslash escapes, respecting flanking rules (and word-boundary rules for `_`)
    so multi-word emphasized links like `[**fixed in <sha>**](diff)` expose bare SHA tokens while unpaired `**`/`~`
    and intraword underscores (`fetch_head`) stay untouched."""
    out = []
    stack = []  # each [char, count, out_index]
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n and text[i + 1] in ASCII_PUNCT:
            out.append(text[i : i + 2])
            i += 2
            continue
        if ch == "`":
            j = i
            while j < n and text[j] == "`":
                j += 1
            close = _find_closing_ticks(text, j, j - i)
            if close != -1:
                end = close + (j - i)
                out.append(text[i:end])
                i = end
                continue
            out.append(text[i:j])
            i = j
            continue
        if ch in "*_~":
            j = i
            while j < n and text[j] == ch:
                j += 1
            run = j - i
            if ch == "~" and run != 2:
                out.append(text[i:j])
                i = j
                continue
            before = text[i - 1] if i > 0 else " "
            after = text[j] if j < n else " "
            can_open = not after.isspace() and (ch != "_" or not before.isalnum())
            can_close = not before.isspace() and (ch != "_" or not after.isalnum())
            rem = run
            if can_close and stack:
                # Match innermost compatible opener runs of the same delimiter character.
                while rem > 0:
                    match_idx = None
                    for k in range(len(stack) - 1, -1, -1):
                        if stack[k][0] == ch and (ch != "~" or stack[k][1] == rem):
                            match_idx = k
                            break
                    if match_idx is None:
                        break
                    op_ch, op_cnt, op_out = stack[match_idx]
                    take = min(rem, op_cnt)
                    out[op_out] = op_ch * (op_cnt - take)
                    if op_cnt == take:
                        del stack[match_idx:]
                    else:
                        stack[match_idx][1] -= take
                        del stack[match_idx + 1 :]
                    rem -= take
            if rem > 0:
                if can_open and (ch != "~" or rem == 2):
                    stack.append([ch, rem, len(out)])
                out.append(ch * rem)
            i = j
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _should_separate_link_boundary(pieces, left_ch, right_ch, seen):
    """True when a space should separate an adjacent outer segment and link-label segment so standalone linked SHAs
    next to prose or sentence punctuation stay tokenizable while paths, revspecs, ranges, `<rev>:<path>` expressions,
    and malformed emphasis stay glued."""
    if left_ch.isspace() or right_ch.isspace():
        return False
    if left_ch in "/@~^*-_" or right_ch in "/@.~^*-_:":
        return False
    if left_ch == ".":
        # Separate after a single sentence-ending period (e.g. `Corrected parser.[sha](diff)`), never after `..`
        # ranges or leading dotfiles (`.sha`).
        tail = (pieces[-2] if len(pieces) >= 2 else "") + pieces[-1]
        if len(tail) < 2:
            return False
        before_dot = tail[-2]
        return before_dot != "." and (
            before_dot.isalnum() or unicodedata.category(before_dot).startswith("M") or before_dot in ")]\"'"
        )
    if left_ch == ":":
        # Separate after a prose colon (`fixed:[sha](diff)`), never after a Git `<rev>:` or index `:0:` prefix.
        # Walk backwards only to the preceding whitespace so repeated `:` links stay O(N).
        chars_rev = []
        for piece in reversed(pieces):
            stop = False
            for ch in reversed(piece):
                if ch.isspace():
                    stop = True
                    break
                chars_rev.append(ch)
            if stop:
                break
        prefix = "".join(reversed(chars_rev))[:-1]
        if not prefix or prefix.startswith(":") or prefix.isdigit() or prefix.endswith(":"):
            return False
        if seen is not None:
            if prefix in _repo_refs(seen):
                return False
            if COMMIT_TOKEN.fullmatch(prefix) and _is_commit_in_git(prefix, seen):
                return False
            if _is_revspec_in_git(prefix, seen):
                return False
        return True
    return True


def _strip_inline_emphasis_segments(segments, seen=None):
    """Strip matched span-level CommonMark/GFM emphasis wrappers (`***`, `**`, `*`, `___`, `__`, `_`, `~~`) across
    outer `(chunk, False)` segments while treating link-label `(chunk, True)` segments as their own already-resolved
    scope so unmatched `*`/`_`/`~` never pair across link boundaries. Returns `(visible_all, visible_outer)` where
    `visible_outer` omits link-label text so repair descriptions must include plain text outside Markdown links."""
    resolved = [(chunk if not is_lbl else _strip_inline_emphasis(_strip_inline_html(chunk)), is_lbl)
                for chunk, is_lbl in segments]
    # Flatten with per-character segment ownership (sid > 0 for link labels, 0 for outer text) so outer flanking
    # checks see exact neighbor characters while link-label boundaries remain observable when reassembling.
    chars = []
    seg_ids = []
    next_lbl = 1
    for chunk, is_lbl in resolved:
        text = chunk if is_lbl else _strip_inline_html(chunk)
        sid = next_lbl if is_lbl else 0
        if is_lbl:
            next_lbl += 1
        for ch in text:
            chars.append(ch)
            seg_ids.append(sid)
    flat = "".join(chars)
    out = []  # each [text, sid]
    stack = []  # each [char, count, out_index]
    i, n = 0, len(flat)
    while i < n:
        if seg_ids[i]:
            out.append([flat[i], seg_ids[i]])
            i += 1
            continue
        ch = flat[i]
        if ch == "\\" and i + 1 < n and not seg_ids[i + 1] and flat[i + 1] in ASCII_PUNCT:
            out.append([flat[i : i + 2], 0])
            i += 2
            continue
        if ch == "`":
            j = i
            while j < n and not seg_ids[j] and flat[j] == "`":
                j += 1
            close = _find_closing_ticks(flat, j, j - i)
            if close != -1 and not any(seg_ids[j : close + (j - i)]):
                end = close + (j - i)
                out.append([flat[i:end], 0])
                i = end
                continue
            out.append([flat[i:j], 0])
            i = j
            continue
        if ch in "*_~":
            j = i
            while j < n and not seg_ids[j] and flat[j] == ch:
                j += 1
            run = j - i
            if ch == "~" and run != 2:
                out.append([flat[i:j], 0])
                i = j
                continue
            before = flat[i - 1] if i > 0 else " "
            after = flat[j] if j < n else " "
            can_open = not after.isspace() and (ch != "_" or not before.isalnum())
            can_close = not before.isspace() and (ch != "_" or not after.isalnum())
            rem = run
            if can_close and stack:
                while rem > 0:
                    match_idx = None
                    for k in range(len(stack) - 1, -1, -1):
                        if stack[k][0] == ch and (ch != "~" or stack[k][1] == rem):
                            match_idx = k
                            break
                    if match_idx is None:
                        break
                    op_ch, op_cnt, op_out = stack[match_idx]
                    take = min(rem, op_cnt)
                    out[op_out][0] = op_ch * (op_cnt - take)
                    if op_cnt == take:
                        del stack[match_idx:]
                    else:
                        stack[match_idx][1] -= take
                        del stack[match_idx + 1 :]
                    rem -= take
            if rem > 0:
                if can_open and (ch != "~" or rem == 2):
                    stack.append([ch, rem, len(out)])
                out.append([ch * rem, 0])
            i = j
            continue
        out.append([ch, 0])
        i += 1
    pieces, outer_pieces, prev_text, prev_sid, saw_link = [], [], "", None, False
    for text, sid in out:
        if not text:
            continue
        if prev_sid is not None and sid != prev_sid and (prev_sid or sid):
            if _should_separate_link_boundary(pieces, prev_text[-1], text[0], seen):
                pieces.append(" ")
        pieces.append(text)
        if sid == 0:
            if saw_link and outer_pieces and not outer_pieces[-1][-1].isspace() and not text[0].isspace():
                outer_pieces.append(" ")
            outer_pieces.append(text)
            saw_link = False
        else:
            saw_link = True
        prev_text, prev_sid = text, sid
    return "".join(pieces), "".join(outer_pieces)


def _strip_comments_line(line, in_comment=False, allow_multiline=True):
    """Strip HTML comments (`<!-- ... -->`) from `line`, preserving backtick code spans and visible HTML elements
    (such as `<img>`). When `allow_multiline` is True, an unclosed `<!--` carries `in_comment=True` across lines;
    when False (single-line ATX heading titles), an unclosed `<!--` stays literal per CommonMark §6.6."""
    out = []
    i, n = 0, len(line)
    while i < n:
        if in_comment:
            close = line.find("-->", i)
            if close == -1:
                return "".join(out), True
            in_comment = False
            i = close + 3
            continue
        if line[i] == "`":
            j = i
            while j < n and line[j] == "`":
                j += 1
            close = _find_closing_ticks(line, j, j - i)
            if close != -1:
                end = close + (j - i)
                out.append(line[i:end])
                i = end
                continue
            out.append(line[i:j])
            i = j
            continue
        if line.startswith("<!--", i):
            if line.startswith("<!-->", i):
                i += 5
                continue
            if line.startswith("<!--->", i):
                i += 6
                continue
            close = line.find("-->", i + 4)
            if close == -1:
                if allow_multiline:
                    return "".join(out), True
                out.append(line[i : i + 4])
                i += 4
                continue
            i = close + 3
            continue
        out.append(line[i])
        i += 1
    return "".join(out), False


def _has_visible_note_content(text, allow_multiline_comment=True):
    """True when `text` (a `## Writer note:` title or collected body) carries plain-text Markdown prose or code
    (at least one non-whitespace decoded text character or matched backtick code span) after stripping HTML comments,
    `<script>`/`<style>` blocks, and complete CommonMark §6.6 HTML tags (raw HTML elements and widgets without prose
    do not satisfy the guard, and no HTML5 layout or CSS evaluation is performed)."""
    if not text.strip():
        return False
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch.isspace():
            i += 1
            continue
        if ch == "`":
            j = i
            while j < n and text[j] == "`":
                j += 1
            close = _find_closing_ticks(text, j, j - i)
            if close != -1:
                return True
            return True
        if text.startswith("<!--", i):
            if text.startswith("<!-->", i):
                i += 5
                continue
            if text.startswith("<!--->", i):
                i += 6
                continue
            close = text.find("-->", i + 4)
            if close == -1:
                if allow_multiline_comment:
                    return False
                return True
            i = close + 3
            continue
        if ch == "<":
            m_ss = HTML_SCRIPT_STYLE_BLOCK.match(text, i)
            if m_ss:
                i = m_ss.end()
                continue
            m_tag = CM_HTML_TAG.match(text, i)
            if m_tag:
                i = m_tag.end()
                continue
            return True
        if ch == "&":
            m_ent = CM_ENTITY.match(text, i)
            if m_ent:
                if _decode_cm_entity(m_ent).strip():
                    return True
                i = m_ent.end()
                continue
            return True
        return True
    return False


def _advance_html_tag_state(line, state):
    """Advance multiline HTML comment, open-tag/attribute, `<script>`/`<style>`, processing-instruction (`<?...?>`),
    CDATA (`<![CDATA[...]]>`), and declaration (`<!NAME ...>`) state across `line` (outside code spans) so `## `
    inside any open CommonMark §6.6 raw-HTML construct does not split a `## Writer note:` body early."""
    in_comment, in_open_tag, tag_quote, tag_buf, in_script_style, in_pi, in_cdata, in_decl = state
    i, n = 0, len(line)
    while i < n:
        if in_script_style is not None:
            m_close = re.search(rf"</{in_script_style}[ \t\n\r\f]*>", line[i:], re.IGNORECASE)
            if not m_close:
                break
            in_script_style = None
            i += m_close.end()
            continue
        if in_comment:
            close = line.find("-->", i)
            if close == -1:
                break
            in_comment = False
            i = close + 3
            continue
        if in_pi:
            close = line.find("?>", i)
            if close == -1:
                break
            in_pi = False
            i = close + 2
            continue
        if in_cdata:
            close = line.find("]]>", i)
            if close == -1:
                break
            in_cdata = False
            i = close + 3
            continue
        if in_decl:
            close = line.find(">", i)
            if close == -1:
                break
            in_decl = False
            i = close + 1
            continue
        if in_open_tag:
            ch = line[i]
            tag_buf += ch
            if tag_quote:
                if ch == tag_quote:
                    tag_quote = None
            elif ch in ('"', "'"):
                tag_quote = ch
            elif ch == ">":
                in_open_tag = False
                m_ss = HTML_SCRIPT_STYLE_TAG.fullmatch(tag_buf)
                if m_ss:
                    in_script_style = m_ss.group(1).lower()
                tag_buf = ""
            i += 1
            continue
        if line[i] == "`":
            j = i
            while j < n and line[j] == "`":
                j += 1
            close = _find_closing_ticks(line, j, j - i)
            if close != -1:
                i = close + (j - i)
                continue
            i = j
            continue
        if line.startswith("<!--", i):
            if line.startswith("<!-->", i):
                i += 5
                continue
            if line.startswith("<!--->", i):
                i += 6
                continue
            close = line.find("-->", i + 4)
            if close == -1:
                in_comment = True
                break
            i = close + 3
            continue
        if line.startswith("<![CDATA[", i):
            close = line.find("]]>", i + 9)
            if close == -1:
                in_cdata = True
                break
            i = close + 3
            continue
        if line.startswith("<?", i):
            close = line.find("?>", i + 2)
            if close == -1:
                in_pi = True
                break
            i = close + 2
            continue
        if line.startswith("<!", i) and i + 2 < n and line[i + 2].isascii() and line[i + 2].isalpha():
            close = line.find(">", i + 3)
            if close == -1:
                in_decl = True
                break
            i = close + 1
            continue
        if line[i] == "<" and i + 1 < n and ((line[i + 1].isascii() and line[i + 1].isalpha()) or line[i + 1] == "/"):
            in_open_tag = True
            tag_quote = None
            tag_buf = line[i : i + 2]
            i += 2
            continue
        i += 1
    if in_open_tag:
        tag_buf += "\n"
    return (in_comment, in_open_tag, tag_quote, tag_buf, in_script_style, in_pi, in_cdata, in_decl)


def _has_resolution_entry(writer_lines, seen=None, raw_lines=None, ref_defs=None, filed_checked=False,
                          impl_checked=False):
    """True when one pass's writer-authored lines hold at least one valid resolution outside fenced code blocks and
    HTML comment blocks: a valid `- Implemented:` item (including bare markers and continuation lines) passing
    `validate_implemented_item`, a `- Filed: DNN TNN §N` line matching `todo_graph.FILED` with a non-empty `because`
    reason, or a non-empty `## Writer note:` section (title text or visible body before the next `## `), and zero
    malformed or invalid `- Filed:` or `- Implemented:` items."""
    if seen is None:
        seen = {}
    lines = writer_lines if raw_lines is None else raw_lines
    if ref_defs is None:
        ref_defs = _collect_ref_defs(lines)
    if not filed_checked and any(
        FILED_PREFIX.match(ln) and not _filed_line_has_because(ln, ref_defs=ref_defs)
        for ln in _iter_unfenced_writer_lines(lines)
    ):
        return False
    impl_items = list(_iter_implemented_items(lines))
    if not impl_checked and any(
        not validate_implemented_item(body, ref_defs=ref_defs, seen=seen)[0]
        for _first, body in impl_items
    ):
        return False
    if impl_items:
        return True
    fence = None  # (char, length)
    in_comment = False
    idx, total = 0, len(lines)
    while idx < total:
        line = lines[idx]
        if in_comment:
            _, in_comment = _strip_comments_line(line, in_comment=True, allow_multiline=True)
            idx += 1
            continue
        if fence is not None:
            stripped = _expand_leading_tabs(line, 0)
            m_close = re.match(r"^[ ]{0,3}(`{3,}|~{3,})[ \t]*$", stripped)
            if m_close and m_close.group(1)[0] == fence[0] and len(m_close.group(1)) >= fence[1]:
                fence = None
            idx += 1
            continue
        expanded = _expand_leading_tabs(line, 0)
        if HTML_TYPE2_OPEN.match(expanded):
            _, in_comment = _strip_comments_line(expanded, in_comment=False, allow_multiline=True)
            idx += 1
            continue
        fm = FENCE_OPEN.match(expanded)
        if fm and not (fm.group(1)[0] == "`" and "`" in fm.group(2)):
            fence = (fm.group(1)[0], len(fm.group(1)))
            idx += 1
            continue
        if FILED_PREFIX.match(line):
            if filed_checked or _filed_line_has_because(line, ref_defs=ref_defs):
                return True
            idx += 1
            continue
        wn = WRITER_NOTE.match(line)
        if wn:
            # Strip optional CommonMark §4.2 ATX closing `#` sequence (must follow whitespace in the full heading).
            title = re.sub(r"[ \t]+#+[ \t]*$", "", wn.group(1))
            if _has_visible_note_content(title, allow_multiline_comment=False):
                return True
            k = idx + 1
            body_fence = None
            html_state = (False, False, None, "", None, False, False, False)
            at_block_start = True
            body_chunks = []
            while k < total:
                body_line = lines[k]
                if body_fence is not None:
                    stripped = _expand_leading_tabs(body_line, 0)
                    m_close = re.match(r"^[ ]{0,3}(`{3,}|~{3,})[ \t]*$", stripped)
                    if m_close and m_close.group(1)[0] == body_fence[0] and len(m_close.group(1)) >= body_fence[1]:
                        body_fence = None
                        at_block_start = True
                    elif body_line.strip():
                        body_chunks.append(" code ")
                    k += 1
                    continue
                in_raw_html = (html_state[0] or html_state[1] or html_state[4] is not None
                               or html_state[5] or html_state[6] or html_state[7])
                if not in_raw_html:
                    if not body_line.strip():
                        body_chunks.append("")
                        at_block_start = True
                        k += 1
                        continue
                    if body_line.startswith("## "):
                        break
                    body_exp = _expand_leading_tabs(body_line, 0)
                    if at_block_start and body_exp.startswith("    "):
                        body_chunks.append(" code ")
                        k += 1
                        continue
                    fm_body = FENCE_OPEN.match(body_exp)
                    if fm_body and not (fm_body.group(1)[0] == "`" and "`" in fm_body.group(2)):
                        body_fence = (fm_body.group(1)[0], len(fm_body.group(1)))
                        k += 1
                        continue
                body_chunks.append(body_line)
                html_state = _advance_html_tag_state(body_line, html_state)
                at_block_start = False
                k += 1
            if _has_visible_note_content("\n".join(body_chunks), allow_multiline_comment=True):
                return True
            idx = k
            in_comment = html_state[0]
            fence = body_fence
            continue
        idx += 1
    return False


def list_rounds(records_dir):
    """Every findings file under records_dir that holds rounds, with each round as `record` wrote it. A file
    whose round headings or lines are not `record`'s is named in `unreadable`, never dropped."""
    records_dir = Path(records_dir)
    records, unreadable = [], []

    def shown(path):
        # Never resolve: a path being reported as unreadable may be a symlink loop, which resolve() raises on.
        path = Path(os.path.abspath(path))
        return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else path.as_posix()

    try:
        paths = sorted(records_dir.rglob("*.md")) if records_dir.is_dir() else []
    except OSError:  # a folder that cannot be walked is reported, like a file that cannot be read
        return {"records": [], "unreadable": [shown(records_dir)]}
    for path in paths:
        # One file that cannot be read, or is not UTF-8, is named in `unreadable`; the others are still listed.
        try:
            found = read_findings(path.read_bytes().decode("utf-8"))
        # RuntimeError: a symlink loop on older Pythons. ValueError: anything read_findings meets that int() or the
        # digest cannot take, so one bad file never aborts the listing.
        except (OSError, UnicodeDecodeError, RuntimeError, ValueError):
            found = None
        if found is None:
            unreadable.append(shown(path))
        elif found["rounds"] or found["completions"] or found["plans"] or found["reconciliations"]:
            records.append({"path": shown(path), "rounds": found["rounds"],
                            **({"completions": found["completions"]} if found["completions"] else {}),
                            **({"plans": found["plans"]} if found["plans"] else {}),
                            **({"reconciliations": found["reconciliations"]} if found["reconciliations"] else {})})
    return {"records": records, **({"unreadable": unreadable} if unreadable else {})}


def print_ledger(record, pin_path, as_json):
    """`--ledger`: the ledger of one findings file under the blocking levels of the pin its chain runs under (the one
    committed at its plan review's candidate, else the working pin). It writes nothing."""
    try:
        text = Path(record).read_bytes().decode("utf-8")
        found = read_findings(text)
        # The chain's own plan review, a kept chain's included, so a replan never moves its history.
        plan = next((e for e in (found or {}).get("plans", []) if returned_one_pass(e, "plan")), None)
        held = committed_pin(plan["candidate"]) if plan else None
        if plan and held is None:  # never today's pin for a chain planned under another (a shallow checkout)
            raise Refused(f"the pin this chain was planned under, at {plan['candidate']}, cannot be read here")
        schedule = (held or load_pin(pin_path)).get("schedule", {})
        classified = review_pin.finding_classes(schedule)
    except (OSError, UnicodeDecodeError, Refused) as exc:
        print(f"review-dispatch refused: {record}: {exc}", file=sys.stderr)
        return 2
    if found is None:
        print(f"review-dispatch refused: {record} cannot be read back{unreadable_heading(text)}", file=sys.stderr)
        return 2
    if not classified:  # the chain runs under a pin without finding classes: it has no ledger to show
        print(json.dumps({"classified": False}, indent=2) if as_json
              else "unclassified: this chain's pin does not set finding_classes")
        return 0
    ledger = ledger_from_findings(found, schedule.get("blocking", list(review_pin.SEVERITIES)), repo_root=ROOT)
    print(json.dumps({"classified": True, **ledger}, indent=2) if as_json else "\n".join(ledger_lines(ledger)))
    return 0


PLAN_SELF_CHECK_COUNT = 13
PLAN_SELF_CHECK_HEADING_RE = re.compile(r"^[ ]{0,3}##[ \t]+Plan self-check:[ \t]*$", re.IGNORECASE)
PLAN_SELF_CHECK_STOP_RE = re.compile(r"^[ ]{0,3}#{1,2}[ \t]+\S")
PLAN_SELF_CHECK_ITEM_RE = re.compile(r"^[ ]{0,3}(\d+)\.[ \t]*(.*)$")
PLAN_SELF_CHECK_PLACEHOLDER_RE = re.compile(
    r"^(?:todo|tbd|n/?a|changeme|none|placeholder|ok|yes|no|done|checked|pass|passed|x|\.+|-+|_+|\?+)$",
    re.IGNORECASE,
)


_COMMONMARK_ASCII_PUNCT = frozenset("!\"#$%&'()*+,-./:;<=>?@[\\]^_`{|}~")


def _strip_html_comments_linear(text):
    """Strip HTML comments (`<!-- ... -->`) in a single linear pass."""
    out = []
    pos = 0
    n = len(text)
    while pos < n:
        start = text.find("<!--", pos)
        if start < 0:
            out.append(text[pos:])
            break
        out.append(text[pos:start])
        end = text.find("-->", start + 4)
        if end < 0:
            break
        out.append(" ")
        pos = end + 3
    return "".join(out)


def _precompute_inline_delimiters(text):
    """Precompute O(N) balanced `(` -> `)` matches (respecting backslash escapes and `<...>` angle destinations),
    simple `[` -> `]` reference-label matches, and exact-length backtick-run positions."""
    n = len(text)
    match_paren = {}
    paren_stack = []
    match_sq = {}
    open_sq = None
    bt_runs_by_len = {}
    no_quote = set()
    i = 0
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n and text[i + 1] in _COMMONMARK_ASCII_PUNCT:
            i += 2
            continue
        if ch == "`":
            j = i
            while j < n and text[j] == "`":
                j += 1
            bt_runs_by_len.setdefault(j - i, []).append(i)
            i = j
            continue
        if paren_stack and ch in ('"', "'") and i > 0 and text[i - 1].isspace() and ch not in no_quote:
            j = i + 1
            while j < n and text[j] != ch:
                if text[j] == "\\" and j + 1 < n and text[j + 1] in _COMMONMARK_ASCII_PUNCT:
                    j += 2
                else:
                    j += 1
            if j < n and text[j] == ch:
                i = j + 1
                continue
            no_quote.add(ch)
        if ch == "<" and paren_stack:
            j = i + 1
            while j < n and text[j] not in ("<", ">", "\n", "\r"):
                if text[j] == "\\" and j + 1 < n and text[j + 1] in _COMMONMARK_ASCII_PUNCT:
                    j += 2
                else:
                    j += 1
            if j < n and text[j] == ">":
                i = j + 1
                continue
        if ch == "(":
            paren_stack.append(i)
        elif ch == ")" and paren_stack:
            match_paren[paren_stack.pop()] = i
        elif ch == "[":
            open_sq = i
        elif ch == "]" and open_sq is not None:
            match_sq[open_sq] = i
            open_sq = None
        i += 1
    return match_paren, match_sq, bt_runs_by_len


def _flatten_parts(frames):
    """Iteratively flatten nested frame lists into one string in O(N) time without recursion."""
    out = []
    stack = []
    for opener, parts in reversed(frames):
        stack.append(parts)
        if opener:
            stack.append(opener)
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            out.append(item)
        else:
            for child in reversed(item):
                stack.append(child)
    return "".join(out)


def _visible_markdown_text(text):
    """Extract visible plain text from inline Markdown in a single linear-time O(N) pass: strips HTML comments
    and inline HTML tags, resolves CommonMark ASCII-punctuation backslash escapes (`N\\/A` -> `N/A`), unwraps
    code spans and inline/reference links and images (including balanced-parenthesis destinations such as
    `[TODO](docs/API_(v2).md)`), and removes unescaped emphasis/strikethrough delimiters (`*`, `~`, boundary `_`)."""
    s = _strip_html_comments_linear(text)
    n = len(s)
    match_paren, match_sq, bt_runs_by_len = _precompute_inline_delimiters(s)
    bt_cursor = {k: 0 for k in bt_runs_by_len}
    last_gt = s.rfind(">")
    frames = [("", [])]
    i = 0
    while i < n:
        ch = s[i]
        buf = frames[-1][1]
        if ch == "\\" and i + 1 < n and s[i + 1] in _COMMONMARK_ASCII_PUNCT:
            buf.append(s[i + 1])
            i += 2
            continue
        if ch == "`":
            j = i
            while j < n and s[j] == "`":
                j += 1
            k = j - i
            runs = bt_runs_by_len.get(k, ())
            cur = bt_cursor.get(k, 0)
            while cur < len(runs) and runs[cur] <= i:
                cur += 1
            bt_cursor[k] = cur
            if cur < len(runs):
                close_start = runs[cur]
                bt_cursor[k] = cur + 1
                inner = s[j:close_start]
                if len(inner) >= 2 and inner[0] == " " and inner[-1] == " " and inner.strip(" "):
                    inner = inner[1:-1]
                buf.append(inner)
                i = close_start + k
                continue
            buf.append(s[i:j])
            i = j
            continue
        if ch == "&":
            semi = s.find(";", i + 2, min(n, i + 42))
            if semi > 0 and "&" not in s[i + 1 : semi] and not any(c.isspace() for c in s[i + 1 : semi]):
                decoded = html.unescape(s[i : semi + 1])
                if decoded != s[i : semi + 1]:
                    buf.append(decoded)
                    i = semi + 1
                    continue
        if ch == "<" and i < last_gt and i + 1 < n:
            is_close = s[i + 1] == "/"
            p = i + 2 if is_close else i + 1
            if p < n and s[p].isascii() and s[p].isalpha():
                p += 1
                while p < n and (s[p].isascii() and (s[p].isalnum() or s[p] == "-")):
                    p += 1
                if is_close:
                    while p < n and s[p] in (" ", "\t"):
                        p += 1
                    if p < n and s[p] == ">":
                        i = p + 1
                        continue
                elif p < n and s[p] == ">":
                    i = p + 1
                    continue
                elif p + 1 < n and s[p] == "/" and s[p + 1] == ">":
                    i = p + 2
                    continue
                elif p < n and s[p].isspace():
                    q = p
                    while q < n and s[q] not in ("<", ">"):
                        q += 1
                    if q < n and s[q] == ">":
                        i = q + 1
                        continue
        if ch == "!" and i + 1 < n and s[i + 1] == "[":
            frames.append(("![", []))
            i += 2
            continue
        if ch == "[":
            frames.append(("[", []))
            i += 1
            continue
        if ch == "]" and len(frames) > 1:
            opener, label_parts = frames.pop()
            parent = frames[-1][1]
            if i + 1 < n and s[i + 1] == "(" and (i + 1) in match_paren:
                parent.append(label_parts)
                i = match_paren[i + 1] + 1
                continue
            if i + 1 < n and s[i + 1] == "[" and (i + 1) in match_sq:
                parent.append(label_parts)
                i = match_sq[i + 1] + 1
                continue
            parent.append(opener)
            parent.append(label_parts)
            parent.append("]")
            i += 1
            continue
        if ch in ("*", "~"):
            i += 1
            continue
        if ch == "_":
            j = i
            while j < n and s[j] == "_":
                j += 1
            left_alnum = i > 0 and s[i - 1].isalnum()
            right_alnum = j < n and s[j].isalnum()
            if not (left_alnum and right_alnum):
                i = j
                continue
            buf.append(s[i:j])
            i = j
            continue
        buf.append(ch)
        i += 1
    return re.sub(r"\s+", " ", _flatten_parts(frames)).strip()


def _strip_line_comments(line, in_comment):
    """Return `(visible_text, new_in_comment)` after removing every HTML comment span on `line`, including multiple
    open/close markers on one line such as `<!-- one --> <!--`."""
    out = []
    pos = 0
    n = len(line)
    while pos < n:
        if in_comment:
            end = line.find("-->", pos)
            if end < 0:
                return "".join(out), True
            in_comment = False
            pos = end + 3
        else:
            start = line.find("<!--", pos)
            if start < 0:
                out.append(line[pos:])
                return "".join(out), False
            out.append(line[pos:start])
            in_comment = True
            pos = start + 4
    return "".join(out), in_comment


def check_plan_self_check(text, expected_count=PLAN_SELF_CHECK_COUNT):
    """Validate that `text` contains exactly one top-level `## Plan self-check:` writer block (outside fenced code
    blocks and HTML comments), bounded by the next top-level `# `/`## ` heading, with numbered items `1.` through
    `expected_count.` each holding a non-empty, non-placeholder plain-text answer. Returns an error string naming the
    exact missing or invalid item(s), or None when valid."""
    lines = (text or "").splitlines()
    fence = None
    in_comment = False
    headings = []
    block_lines = []
    collecting = False
    for idx, line in enumerate(lines):
        if fence is not None:
            if re.match(rf"^[ ]{{0,3}}{re.escape(fence[0])}{{{len(fence)},}}[ \t]*$", line):
                fence = None
            continue
        if in_comment:
            line_visible, in_comment = _strip_line_comments(line, True)
            if not line_visible.strip():
                continue
        else:
            opened = re.match(r"^[ ]{0,3}(`{3,}|~{3,})", line)
            if opened:
                fence = opened.group(1)
                continue
            line_visible, in_comment = _strip_line_comments(line, False)
        if PLAN_SELF_CHECK_HEADING_RE.match(line_visible):
            headings.append(idx + 1)
            collecting = len(headings) == 1
            continue
        if collecting and PLAN_SELF_CHECK_STOP_RE.match(line_visible):
            collecting = False
            continue
        if collecting:
            block_lines.append(line_visible)
    if not headings:
        return "missing `## Plan self-check:` writer block (record answers 1 through " \
               f"{expected_count} in the findings file before running --kind plan)"
    if len(headings) > 1:
        return f"duplicate `## Plan self-check:` headings (lines {', '.join(str(n) for n in headings)})"
    items, duplicates, out_of_range = {}, [], []
    current_num = None
    for line in block_lines:
        m = PLAN_SELF_CHECK_ITEM_RE.match(line)
        if m:
            raw_num = m.group(1).lstrip("0") or "0"
            if len(raw_num) > 6:
                out_of_range.append(raw_num[:12] + "...")
                current_num = None
                continue
            num = int(raw_num)
            if not 1 <= num <= expected_count:
                out_of_range.append(str(num))
                current_num = None
                continue
            if num in items:
                duplicates.append(num)
                current_num = None
                continue
            items[num] = [m.group(2)]
            current_num = num
        elif current_num is not None:
            items[current_num].append(line)
    if duplicates:
        return f"`## Plan self-check:` has duplicate item number(s): {', '.join(str(n) for n in sorted(set(duplicates)))}"
    if out_of_range:
        return f"`## Plan self-check:` has out-of-range item number(s): {', '.join(sorted(set(out_of_range)))}"
    missing = [n for n in range(1, expected_count + 1) if n not in items]
    if missing:
        return f"`## Plan self-check:` is missing item(s): {', '.join(str(n) for n in missing)}"
    invalid = []
    for n in range(1, expected_count + 1):
        plain = _visible_markdown_text(" ".join(items[n]))
        normalized = plain.strip(" \t.,;:!?-_()[]\"'`")
        has_word = any(ch.isalnum() for ch in plain)
        if not plain or not has_word or not normalized or PLAN_SELF_CHECK_PLACEHOLDER_RE.fullmatch(normalized):
            invalid.append(n)
    if invalid:
        return f"`## Plan self-check:` has empty or placeholder answer(s) for item(s): {', '.join(str(n) for n in invalid)}"
    return None


def _path_has_link_ancestor(path):
    """True if `path` or any existing ancestor component is a symlink or Windows junction."""
    cur = Path(os.path.abspath(str(path)))
    while True:
        if review_layout.is_link(cur):
            return True
        if cur.parent == cur:
            return False
        cur = cur.parent


def check_section_plan_self_check(kind, record_path, schedule):
    """Enforce `## Plan self-check:` before `--kind plan` when `[schedule] plan_self_check = true`."""
    if kind != "plan" or not review_pin.plan_self_check(schedule):
        return
    if not record_path:
        raise Refused("--kind plan under plan_self_check = true requires --record pointing to a findings file "
                      "holding a `## Plan self-check:` writer block")
    path = Path(record_path)
    if _path_has_link_ancestor(path):
        raise Refused(f"{record_path} is reached through a symbolic link or junction; refusing to read plan self-check")
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise Refused(f"{record_path} does not exist: write a `## Plan self-check:` block answering items 1 through "
                      f"{PLAN_SELF_CHECK_COUNT} before running --kind plan") from None
    except OSError as exc:
        raise Refused(f"cannot read {record_path} for plan self-check: {exc}") from None
    import stat as _stat
    if not _stat.S_ISREG(st.st_mode):
        raise Refused(f"{record_path} is not a regular file; refusing to read plan self-check")
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise Refused(f"cannot read {record_path} as UTF-8 for plan self-check: {exc}") from None
    problem = check_plan_self_check(text)
    if problem:
        raise Refused(f"{record_path}: {problem}")


DONE_WHEN_HEADING_RE = re.compile(r"^[ ]{0,3}##[ \t]+Done-when check:[ \t]*$")
DONE_WHEN_CANDIDATE_PREFIX_RE = re.compile(r"^[ ]{0,3}-[ \t]+Candidate:[ \t]*(.*)$", re.IGNORECASE)
DONE_WHEN_ITEM_RE = re.compile(r"^[ ]{0,3}(\d+)\.[ \t]+(.*)$")
DONE_WHEN_STATUS_RE = re.compile(r"^\[([A-Za-z]+)\][ \t]+(.*)$")
DONE_WHEN_CHECKLIST_RE = re.compile(r"^[ ]{0,3}-[ \t]+\[[ xX]\][ \t]+(.+)$")
DONE_WHEN_MAYBE_CHECKLIST_RE = re.compile(r"^[ ]{0,3}[-*+][ \t]+\[")
DONE_WHEN_LINK_BULLET_RE = re.compile(r"^[ ]{0,3}[-*+][ \t]+\[[^\]\r\n]+\](?:\(|\[)")
DONE_WHEN_COMMIT_ITEM_RE = re.compile(r"^(?:[*_`]*Commit:[*_`]*)(?:\s|$)", re.IGNORECASE)
DONE_WHEN_PLACEHOLDER_RE = re.compile(
    r"^(?:todo|tbd|n/?a|changeme|none|placeholder|pending|wip|later|skip|skipped|untested|not\s+run|\.+|-+|_+|\?+)$",
    re.IGNORECASE,
)
DONE_WHEN_FAIL_WORD_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:fail|failed|failing|failure|failures|error|errors|errored|broken|skip|skipped|untested|"
    r"not\s+run|todo|tbd|n/a)(?![A-Za-z0-9_])",
    re.IGNORECASE,
)
DONE_WHEN_NONZERO_EXIT_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:exit(?:ed)?(?:[ \t]+with)?(?:[ \t]+(?:code|status))?[ \t]*[:=]?[ \t]*[+-]?0*[1-9]\d*"
    r"|(?:return[ _]?code|rc|status)[ \t]*[:=][ \t]*[+-]?0*[1-9]\d*"
    r"|non-?zero[ \t]+exit)(?![A-Za-z0-9_])",
    re.IGNORECASE,
)
DONE_WHEN_ZERO_FAIL_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:(?:0|no|zero|without)[ \t]+(?:fail(?:ed|ure|ures|s)?|error(?:ed|s)?|skipped?)"
    r"|(?:fail(?:ed|ure|ures|s)?|error(?:ed|s)?|skipped?)[ \t]*[:=][ \t]*0)(?![A-Za-z0-9_])",
    re.IGNORECASE,
)
_DONE_WHEN_STOPWORDS = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "when", "done", "each", "all", "into",
    "pass", "passes", "passed", "check", "checks", "test", "tests", "file", "files", "line", "lines",
    "item", "items", "run", "runs", "add", "use", "uses", "not", "are", "was", "has", "have", "must",
    "every", "only", "before", "after", "under", "both", "one", "two", "cheaper", "substitute",
})


def _extract_section_checklist(section_body):
    """Return the ordered list of non-Commit checklist item bodies from a committed TODO section, ignoring
    fenced code blocks and HTML comments."""
    lines = (section_body or "").splitlines()
    fence = None
    in_comment = False
    items = []
    for line_no, line in enumerate(lines, start=1):
        if fence is not None:
            if re.match(rf"^[ ]{{0,3}}{re.escape(fence[0])}{{{len(fence)},}}[ \t]*$", line):
                fence = None
            continue
        if in_comment:
            line_visible, in_comment = _strip_line_comments(line, True)
            if not line_visible.strip():
                continue
        else:
            opened = re.match(r"^[ ]{0,3}(`{3,}|~{3,})", line)
            if opened:
                fence = opened.group(1)
                continue
            line_visible, in_comment = _strip_line_comments(line, False)
        m = DONE_WHEN_CHECKLIST_RE.match(line_visible)
        if not m:
            if DONE_WHEN_MAYBE_CHECKLIST_RE.match(line_visible) and not DONE_WHEN_LINK_BULLET_RE.match(line_visible):
                raise Refused(
                    f"malformed checklist item in committed TODO section at line {line_no}: "
                    f"{line_visible.strip()[:80]!r}"
                )
            continue
        body = m.group(1).strip()
        if DONE_WHEN_COMMIT_ITEM_RE.match(body):
            continue
        items.append(body)
    return items


def _ordered_words(text):
    """Ordered list of lowercase alphanumeric words from visible plain text, stripping edge punctuation while
    preserving word order and directional prepositions (e.g. 'to', 'from', 'not')."""
    plain = _visible_markdown_text(text).lower()
    words = [w.strip("._/-") for w in re.findall(r"[a-z0-9_./-]+", plain)]
    return [w for w in words if w and any(c.isalnum() for c in w)]


def _ordered_clauses(text):
    """Split visible plain text into clause-level ordered word lists (never spanning `Done when:`, `Cheaper
    substitute:`, or sentence boundaries) so a reference cannot splice words from the action and acceptance criteria."""
    plain = _visible_markdown_text(text).lower()
    raw_clauses = re.split(r"(?:\bdone\s+when:|\bcheaper\s+substitute:|[.!?](?=\s|$)|[;:\r\n]+)", plain)
    clauses = []
    for clause in raw_clauses:
        words = [w.strip("._/-") for w in re.findall(r"[a-z0-9_./-]+", clause)]
        words = [w for w in words if w and any(c.isalnum() for c in w)]
        if words:
            clauses.append(words)
    return clauses


def _is_ordered_subseq(needle, haystack):
    """Return True iff non-empty `needle` appears in `haystack` in the exact same relative word order."""
    if not needle:
        return False
    it = iter(haystack)
    return all(word in it for word in needle)


def _matches_item_clauses(ref_words, clauses):
    """Return True iff `ref_words` is an ordered subsequence of a single clause in `clauses`."""
    return any(_is_ordered_subseq(ref_words, clause) for clause in clauses)


def _read_committed_section_checklist(candidate, ref):
    """Read the committed TODO section at `candidate` and return its non-Commit checklist items."""
    num_m = re.search(r"§(\d+)$", ref)
    if not num_m:
        raise Refused(f"cannot parse section number from {ref!r}")
    section_num = int(num_m.group(1))
    try:
        rel_path = review_layout.find_todo_at_commit(ROOT, candidate, ref)
    except review_layout.LayoutError as exc:
        raise Refused(f"{ref}: cannot locate TODO file at {candidate}: {exc}") from None
    if not rel_path:
        raise Refused(f"{ref}: no TODO file found at {candidate} for Done-when check")
    shown = git("show", f"{candidate}:{rel_path}")
    if shown.returncode != 0:
        err = shown.stderr.decode("utf-8", errors="replace") if isinstance(shown.stderr, bytes) else (shown.stderr or "")
        raise Refused(f"{ref}: cannot read {rel_path} at {candidate}: {err.strip()}")
    try:
        todo_text = shown.stdout.decode("utf-8") if isinstance(shown.stdout, bytes) else shown.stdout
    except UnicodeDecodeError as exc:
        raise Refused(f"{ref}: {rel_path} at {candidate} is not valid UTF-8: {exc}") from None
    body = review_layout.extract_section_body(todo_text, section_num)
    if body is None:
        raise Refused(f"{ref}: section §{section_num} not found in {rel_path} at {candidate}")
    items = _extract_section_checklist(body)
    if not items:
        raise Refused(f"{ref}: committed section at {candidate} has no non-Commit checklist items to verify")
    return items


def _find_done_when_blocks(text):
    """Return list of `(heading_line_1based, start_idx_0based, end_idx_0based, visible_lines)` for every top-level
    unfenced, uncommented `## Done-when check:` block in `text`, bounded by the next top-level `# `/`## ` heading."""
    lines = (text or "").splitlines()
    fence = None
    in_comment = False
    blocks = []
    cur = None
    for idx, line in enumerate(lines):
        if fence is not None:
            if re.match(rf"^[ ]{{0,3}}{re.escape(fence[0])}{{{len(fence)},}}[ \t]*$", line):
                fence = None
            continue
        if in_comment:
            line_visible, in_comment = _strip_line_comments(line, True)
            if not line_visible.strip():
                continue
        else:
            opened = re.match(r"^[ ]{0,3}(`{3,}|~{3,})", line)
            if opened:
                fence = opened.group(1)
                continue
            line_visible, in_comment = _strip_line_comments(line, False)
        if DONE_WHEN_HEADING_RE.match(line_visible):
            if cur is not None:
                cur[2] = idx
                blocks.append(tuple(cur))
            cur = [idx + 1, idx, len(lines), []]
            continue
        if cur is not None and PLAN_SELF_CHECK_STOP_RE.match(line_visible):
            cur[2] = idx
            blocks.append(tuple(cur))
            cur = None
            continue
        if cur is not None:
            cur[3].append(line_visible)
    if cur is not None:
        blocks.append(tuple(cur))
    return blocks


def check_done_when_check(text, checklist_items, candidate):
    """Validate that `text` contains exactly one top-level `## Done-when check:` writer block (outside fenced code
    blocks and HTML comments), bounded by the next `# `/`## ` heading, bound to `- Candidate: <candidate>`, and
    holding one `[PASS] <item ref> -> <command or observation> -> <observed result>` line per non-Commit checklist
    item with distinguishing item-anchor match and no failure/placeholder results. Returns `(error, verbatim_block)`."""
    if not checklist_items:
        return "committed section has no non-Commit checklist items to verify", None
    blocks = _find_done_when_blocks(text)
    if not blocks:
        return (f"missing `## Done-when check:` writer block (record `- Candidate: {candidate}` and passing items 1 "
                f"through {len(checklist_items)} before running --kind completion)"), None
    if len(blocks) > 1:
        lines_str = ", ".join(str(b[0]) for b in blocks)
        return f"duplicate `## Done-when check:` headings (lines {lines_str})", None
    _h_line, start_idx, end_idx, visible_lines = blocks[0]
    raw_lines = (text or "").splitlines(keepends=True)[start_idx:end_idx]
    while raw_lines and not raw_lines[-1].strip():
        raw_lines.pop()
    verbatim_block = "".join(raw_lines)

    expected_count = len(checklist_items)
    cand_lines = []
    items, duplicates, out_of_range, malformed_lines = {}, [], [], []
    for raw_line in visible_lines:
        stripped = raw_line.strip()
        if not stripped:
            continue
        cm = DONE_WHEN_CANDIDATE_PREFIX_RE.match(raw_line)
        if cm:
            cand_lines.append(cm.group(1).strip())
            continue
        im = DONE_WHEN_ITEM_RE.match(raw_line)
        if im:
            raw_num = im.group(1).lstrip("0") or "0"
            if len(raw_num) > 6:
                out_of_range.append(raw_num[:12] + "...")
                continue
            num = int(raw_num)
            if not 1 <= num <= expected_count:
                out_of_range.append(str(num))
                continue
            if num in items:
                duplicates.append(num)
                continue
            items[num] = im.group(2).strip()
            continue
        malformed_lines.append(stripped[:60])

    if not cand_lines:
        return f"`## Done-when check:` is missing `- Candidate: {candidate}` line", None
    if len(cand_lines) > 1:
        return "`## Done-when check:` has duplicate `- Candidate:` lines", None
    recorded_sha = cand_lines[0].strip("` ").lower()
    if not CANDIDATE.fullmatch(recorded_sha):
        return f"`## Done-when check:` `- Candidate:` must be a full 40-character commit SHA, got {cand_lines[0]!r}", None
    if recorded_sha != candidate.lower():
        return (f"`## Done-when check:` is bound to candidate {recorded_sha}, not {candidate}; "
                "re-run every Done when check on the current candidate and update the block"), None
    if malformed_lines:
        return f"`## Done-when check:` has malformed non-item line(s): {malformed_lines[0]!r}", None
    if duplicates:
        return f"`## Done-when check:` has duplicate item number(s): {', '.join(str(n) for n in sorted(set(duplicates)))}", None
    if out_of_range:
        return f"`## Done-when check:` has out-of-range item number(s): {', '.join(str(n) for n in sorted(set(out_of_range)))}", None
    missing = [n for n in range(1, expected_count + 1) if n not in items]
    if missing:
        return f"`## Done-when check:` is missing item(s): {', '.join(str(n) for n in missing)}", None

    item_clauses = [_ordered_clauses(item) for item in checklist_items]
    action_words = [
        _ordered_words(re.split(r"\b(?:Done when|Cheaper substitute):", item, maxsplit=1, flags=re.IGNORECASE)[0])
        or (item_clauses[idx][0] if item_clauses[idx] else [])
        for idx, item in enumerate(checklist_items)
    ]

    problems = []
    seen_refs = {}
    for n in range(1, expected_count + 1):
        entry = items[n]
        sm = DONE_WHEN_STATUS_RE.match(entry)
        if not sm:
            problems.append(f"item {n} missing leading `[PASS]` status marker")
            continue
        status = sm.group(1).upper()
        if status != "PASS":
            problems.append(f"item {n} recorded non-passing status `[{sm.group(1)}]`")
            continue
        rest = sm.group(2)
        parts = [p.strip() for p in rest.split("->")]
        if len(parts) < 3:
            problems.append(f"item {n} must follow `[PASS] <item reference> -> <command or observation> -> <observed result>`")
            continue
        ref_part = parts[0]
        cmd_part = parts[1]
        res_part = " -> ".join(parts[2:])

        ref_plain = _visible_markdown_text(ref_part)
        cmd_plain = _visible_markdown_text(cmd_part)
        res_plain = _visible_markdown_text(res_part)
        ref_norm = ref_plain.strip(" \t.,;:!?-_()[]\"'`")
        cmd_norm = cmd_plain.strip(" \t.,;:!?-_()[]\"'`")
        res_norm = res_plain.strip(" \t.,;:!?-_()[]\"'`")

        if not ref_plain or not any(c.isalnum() for c in ref_plain) or DONE_WHEN_PLACEHOLDER_RE.fullmatch(ref_norm):
            problems.append(f"item {n} has empty or placeholder item reference")
            continue
        if not cmd_plain or not any(c.isalnum() for c in cmd_plain) or DONE_WHEN_PLACEHOLDER_RE.fullmatch(cmd_norm):
            problems.append(f"item {n} has empty or placeholder command/observation")
            continue
        if not res_plain or not any(c.isalnum() for c in res_plain) or DONE_WHEN_PLACEHOLDER_RE.fullmatch(res_norm):
            problems.append(f"item {n} has empty or placeholder observed result")
            continue
        res_checked = DONE_WHEN_ZERO_FAIL_RE.sub("", res_plain)
        if DONE_WHEN_FAIL_WORD_RE.search(res_checked) or DONE_WHEN_NONZERO_EXIT_RE.search(res_checked):
            problems.append(f"item {n} observed result records a failure or incomplete check")
            continue

        ref_key = re.sub(r"\s+", " ", ref_norm).lower()
        if ref_key in seen_refs:
            problems.append(f"item {n} duplicates item {seen_refs[ref_key]} reference")
            continue
        seen_refs[ref_key] = n

        ref_words = _ordered_words(ref_part)
        expected_clauses = item_clauses[n - 1]
        expected_action = action_words[n - 1]
        if not ref_words or not any(w not in _DONE_WHEN_STOPWORDS for w in ref_words):
            problems.append(f"item {n} reference only shares generic tokens; include a distinguishing phrase from checklist item {n}")
            continue
        if not _matches_item_clauses(ref_words, expected_clauses):
            problems.append(f"item {n} reference does not match checklist item {n} in word order")
            continue
        other_hits = [
            j + 1 for j in range(expected_count)
            if j != n - 1 and _matches_item_clauses(ref_words, item_clauses[j])
        ]
        if other_hits:
            strictly_contained = (
                bool(expected_action)
                and _is_ordered_subseq(expected_action, ref_words)
                and all(
                    _matches_item_clauses(expected_action, item_clauses[j - 1])
                    and expected_action != action_words[j - 1]
                    for j in other_hits
                )
            )
            if not strictly_contained:
                others_str = ", ".join(str(k) for k in other_hits)
                problems.append(
                    f"item {n} reference is ambiguous across checklist item(s) {others_str}; "
                    f"include a distinguishing ordered phrase from checklist item {n}"
                )
                continue

    if problems:
        return "`## Done-when check:` validation failed: " + "; ".join(problems), None
    return None, verbatim_block


def check_section_done_when_check(kind, record_path, candidate, schedule):
    """Under `[schedule] done_when_check = true`, validate `## Done-when check:` in `record_path` under the section
    lock against the committed section's non-Commit checklist items at `candidate`, returning the verbatim block."""
    if kind != "completion" or not review_pin.done_when_check(schedule):
        return None
    path = Path(record_path)
    if _path_has_link_ancestor(path):
        raise Refused(f"{record_path} is reached through a symbolic link or junction; refusing to read Done-when check")
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise Refused(f"{record_path} does not exist: write a `## Done-when check:` block before running --kind completion") from None
    except OSError as exc:
        raise Refused(f"cannot read {record_path} for Done-when check: {exc}") from None
    import stat as _stat
    if not _stat.S_ISREG(st.st_mode):
        raise Refused(f"{record_path} is not a regular file; refusing to read Done-when check")
    try:
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise Refused(f"cannot read {record_path} as UTF-8 for Done-when check: {exc}") from None
    ref = section_ref(record_path)
    if not ref:
        raise Refused(f"{record_path} is not a section findings file; cannot resolve checklist for Done-when check")
    checklist_items = _read_committed_section_checklist(candidate, ref)
    problem, verbatim = check_done_when_check(text, checklist_items, candidate)
    if problem:
        raise Refused(f"{record_path}: {problem}")
    return verbatim


def write_done_when_block(record_path, block_path, timeout):
    """Atomically append or replace the top-level `## Done-when check:` block in `record_path` under the section lock,
    preserving all prior receipt bytes verbatim."""
    if not record_path:
        raise Refused("--write-done-when requires --record pointing to a section findings file")
    if not section_record(record_path):
        raise Refused(f"--write-done-when requires a section findings file (D<NN>-T<NN>-s<N>.md), got {record_path}")
    if KEPT_CHAIN.search(Path(record_path).name):
        raise Refused(f"{record_path} is a kept earlier review chain: write to the section's own findings file")

    dst = Path(record_path)
    lock_section(record_path, timeout)

    src = Path(block_path)
    if _path_has_link_ancestor(src):
        raise Refused(f"{block_path} is reached through a symbolic link or junction; refusing to read block")
    try:
        st_src = os.lstat(src)
    except OSError as exc:
        raise Refused(f"cannot read {block_path}: {exc}") from None
    import stat as _stat
    if not _stat.S_ISREG(st_src.st_mode):
        raise Refused(f"{block_path} is not a regular file")
    try:
        raw_block = src.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise Refused(f"cannot read {block_path} as UTF-8: {exc}") from None
    block_lines = raw_block.splitlines(keepends=True)
    while block_lines and not block_lines[0].strip():
        block_lines.pop(0)
    while block_lines and not block_lines[-1].strip():
        block_lines.pop()
    block_text = "".join(block_lines)
    src_blocks = _find_done_when_blocks(block_text)
    if len(src_blocks) != 1 or src_blocks[0][1] != 0 or src_blocks[0][2] != len(block_text.splitlines()):
        raise Refused(f"{block_path} must contain exactly one top-level `## Done-when check:` block and nothing else")

    if _path_has_link_ancestor(dst):
        raise Refused(f"{record_path} is reached through a symbolic link or junction; refusing to update")
    existing = ""
    if dst.exists():
        st_dst = os.lstat(dst)
        if not _stat.S_ISREG(st_dst.st_mode):
            raise Refused(f"{record_path} is not a regular file; refusing to update")
        try:
            existing = dst.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise Refused(f"cannot read {record_path} as UTF-8: {exc}") from None
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)

    eol = "\r\n" if "\r\n" in existing else ("\r\n" if "\r\n" in block_text else "\n")
    block_out = block_text if block_text.endswith(("\n", "\r")) else block_text + eol

    existing_blocks = _find_done_when_blocks(existing)
    if len(existing_blocks) > 1:
        raise Refused(f"{record_path} already has multiple `## Done-when check:` headings; repair it first")
    if existing_blocks:
        _h_line, start_idx, end_idx, _vis = existing_blocks[0]
        lines = existing.splitlines(keepends=True)
        before = "".join(lines[:start_idx])
        after = "".join(lines[end_idx:])
        if after:
            sep_after = "" if after.startswith(("\r\n", "\n")) else eol
            new_text = before + block_out + sep_after + after
        else:
            new_text = before + block_out
        action = "replaced"
    else:
        if existing:
            if existing.endswith(("\r\n\r\n", "\n\n")):
                sep = ""
            elif existing.endswith(("\r\n", "\n")):
                sep = eol
            else:
                sep = eol + eol
            new_text = existing + sep + block_out
        else:
            new_text = block_out
        action = "appended"

    fd, temp = tempfile.mkstemp(dir=dst.parent, prefix=f".{dst.name}.", suffix=".tmp")
    try:
        try:
            handle = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)
            raise
        with handle:
            handle.write(new_text.encode("utf-8"))
        os.replace(temp, dst)
    except BaseException:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass
        raise
    return {"ok": True, "record": str(dst), "action": action}


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--writer", choices=WRITERS, help="The agent whose work is under review")
    parser.add_argument("--writer-model", default=None,
                        help=f"Exact writer model id (defaults from {WRITER_MODEL_ENV} when absent; required for "
                             f"every dispatched review)")
    parser.add_argument("--prompt", help="File holding the review prompt")
    parser.add_argument("--record", help="Findings file to append this round (or completion review) to")
    parser.add_argument("--kind", choices=("round", "completion", "plan", "reconciliation"), default="round",
                        help="round (default): one review round; completion: the one-pass completion and excellence "
                             "review, recorded as a ## Completion review section and not counted as a round; plan: "
                             "the one-pass plan review before the build, recorded as a ## Plan review section; "
                             "reconciliation (three-pass pins): the pass after a completion that returned gaps")
    parser.add_argument("--candidate", help="The full 40-character commit under review: required with --kind "
                                            "completion, plan or reconciliation (for a plan review, the commit "
                                            "holding the section as reviewed) and for a three-pass section's round; "
                                            "optional for any other round, recorded as its Candidate line")
    parser.add_argument("--paths", nargs="*", default=[], metavar="FILE",
                        help="Three-pass pins with [[schedule.conditional]]: the files the section changes, for a "
                             "plan review or a review outside a section. A section's later passes take their changed "
                             "files from the candidate instead")
    parser.add_argument("--surface", action="store_true",
                        help="The section has Surface: yes, so the design lens applies: a rotation schedule includes "
                             "it in its rotation, and a three-pass round keeps it")
    parser.add_argument("--timeout", type=int, default=1800,
                        help="Seconds before the reviewer is stopped and the round records no review")
    parser.add_argument("--pin", default=str(PIN), help=argparse.SUPPRESS)
    parser.add_argument("--check-pin", action="store_true",
                        help="Report whether the pin loads, and each CLI's presence, instead of running a review; "
                             "no reviewer runs (exit 0 loads, 2 refused)")
    parser.add_argument("--list-rounds", action="store_true",
                        help="List the recorded review rounds instead of running one; no reviewer runs")
    parser.add_argument("--json", action="store_true", help="With --list-rounds, print the listing as JSON")
    parser.add_argument("--ledger", metavar="FINDINGS",
                        help="Print the finding ledger of one findings file, derived from it, read-only (with --json "
                             "as JSON)")
    parser.add_argument("--write-done-when", metavar="FILE",
                        help="Atomically write or replace the `## Done-when check:` writer block in --record under "
                             "the section lock, preserving all prior receipt bytes")
    parser.add_argument("--records",
                        help="With --list-rounds, the folder of findings files (default todo/plan.json's "
                             "layout.receipts, docs/reviews without it)")
    args = parser.parse_args(argv)
    if args.check_pin:
        # load_pin stays the only place the rules live: this reports its verdict and runs nothing.
        try:
            pin = load_pin(args.pin)
        except Refused as exc:
            print(json.dumps({"ok": False, "error": str(exc)}) if args.json else f"refused: {exc}")
            return 2
        clis = {cli: find_cli(cli) is not None for cli in CLIS}
        report = {"ok": True, "schema_version": pin["schema_version"], "reviewers": pin["reviewers"],
                  "routes": pin["routes"], **({"same_family": pin["same_family"]} if "same_family" in pin else {}),
                  **({"schedule": pin["schedule"]} if "schedule" in pin else {}), "clis": clis}
        print(json.dumps(report) if args.json else "ok")
        return 0
    if args.list_rounds:
        try:
            records = args.records or str(ROOT / receipts_folder())
        except Refused as exc:
            print(json.dumps({"ok": False, "error": str(exc)}) if args.json else f"refused: {exc}")
            return 2
        listing = list_rounds(records)
        if args.json:
            print(json.dumps(listing, indent=2))
        else:
            for entry in listing["records"]:
                for p in entry.get("plans", []):
                    who = f"{p['reviewer']} ({p['model']} via {p['cli']})" if p["reviewer"] else "no review"
                    print(f"{entry['path']}  Plan review: {who}, candidate {p['candidate']}, {p['run']}")
                for c in entry.get("completions", []):
                    who = f"{c['reviewer']} ({c['model']} via {c['cli']})" if c["reviewer"] else "no review"
                    print(f"{entry['path']}  Completion review: {who}, candidate {c['candidate']}, {c['run']}")
                for c in entry.get("reconciliations", []):
                    who = f"{c['reviewer']} ({c['model']} via {c['cli']})" if c["reviewer"] else "no review"
                    print(f"{entry['path']}  Reconciliation review: {who}, candidate {c['candidate']}, {c['run']}")
                for r in entry["rounds"]:
                    who = f"{r['reviewer']} ({r['model']} via {r['cli']})" if r["reviewer"] else "no review"
                    print(f"{entry['path']}  Round {r['number']}: {who}, writer {r['writer']}, {r['run']}")
            for path in listing.get("unreadable", []):
                print(f"{path}  unreadable: a round heading or line is not in the record format")
        return 0
    if args.ledger:
        return print_ledger(args.ledger, args.pin, args.json)
    if args.write_done_when:
        try:
            out = write_done_when_block(args.record, args.write_done_when, args.timeout)
        except (Refused, OSError) as exc:
            print("review-dispatch refused: " + str(exc), file=sys.stderr)
            return 2
        print(json.dumps(out))
        return 0
    if not args.writer or not args.prompt:
        parser.error("--writer and --prompt are required unless --check-pin, --list-rounds or --ledger is given")
    one_pass = args.kind in PASSES
    if one_pass and not (args.candidate and CANDIDATE.fullmatch(args.candidate)):
        parser.error(f"--kind {args.kind} needs --candidate, the full 40-character commit under review")
    if args.kind == "round" and args.candidate and not CANDIDATE.fullmatch(args.candidate):
        parser.error("--candidate must be the full 40-character commit under review")
    try:
        writer_model = resolve_writer_model(args.writer_model)
        # A section's earlier chain, kept by the todo kit's `replan` (D00 T01 §9), is closed: nothing is appended to
        # it, and no reviewer runs for a pass that could not be recorded.
        if args.record and KEPT_CHAIN.search(Path(args.record).name):
            raise Refused(f"{args.record} is a kept earlier review chain (todo-graph.py replan): record the pass in "
                          "the section's own findings file")
        # A section keeps the pin its plan review read, schedule and route both.
        pin = section_pin(args.pin, args.record, args.kind, args.candidate)
        schedule = pin.get("schedule", {})
        three_pass = schedule.get("policy") == THREE_PASS
        paths = [p.replace("\\", "/") for p in args.paths]
        if three_pass and args.kind == "completion" and review_pin.done_when_check(schedule):
            if not args.record:
                raise Refused("--kind completion under done_when_check = true requires --record pointing to a "
                              "section findings file holding a `## Done-when check:` writer block")
            if not section_record(args.record):
                raise Refused(f"--kind completion under done_when_check = true requires a section findings file "
                              f"(D<NN>-T<NN>-s<N>.md), got {args.record}")
        # A section's findings file takes one pass at a time under any pin: the todo kit's replan takes this same
        # lock before it moves the file, so a pass in flight never lands in the chain that replaces it (D00 T01 §9).
        if section_record(args.record):
            lock_section(args.record, args.timeout)
        done_when_text = None
        if three_pass:
            check_section_plan_self_check(args.kind, args.record, schedule)
            done_when_text = check_section_done_when_check(args.kind, args.record, args.candidate, schedule)
            check_three_pass_order(args.kind, args.record, args.candidate, schedule)
            if args.kind != "plan" and section_record(args.record):
                if paths:
                    raise Refused("--paths goes with a plan review or a review outside a section; this pass takes "
                                  "its changed files from its candidate")
                paths = changed_paths(returned_plan(args.record)["candidate"], args.candidate)
        elif args.kind == "reconciliation":
            raise Refused("this section's pin has no reconciliation pass; only policy = \"three-pass\" takes one")
        elif paths:
            raise Refused("--paths goes with a three-pass pin; this pin's schedule has no conditional lenses")
        if not three_pass and args.kind == "round" and args.record:
            check_rotation_implemented_evidence(args.record)
        plan = None
        if "schedule" in pin:
            rounds = []
            if args.record and args.kind == "round":
                # The position in the schedule comes from the rounds already recorded; a file that cannot be read
                # back is refused here, before a review is spent that could not be recorded.
                existing = existing_findings(Path(args.record), "round")
                rounds = read_rounds(existing)
                if rounds is None:
                    raise Unrecorded(f"{args.record} cannot be read back (a round heading or line is not in the "
                                     f"format --record writes{unreadable_heading(existing)}; {RESERVED_NAMES}), so "
                                     f"no round was run")
            plan = scheduled(schedule, args.kind, rounds, args.surface, paths)
        ledger = None
        if three_pass and review_pin.finding_classes(schedule) and args.kind == "reconciliation" and args.record:
            ledger = build_ledger(existing_findings(Path(args.record), "reconciliation"),
                                  schedule.get("blocking", list(review_pin.SEVERITIES)), repo_root=ROOT)
        returned = 0
        if three_pass and args.kind == "reconciliation" and args.record:
            chain = read_findings(existing_findings(Path(args.record), "reconciliation"))
            returned = sum(returned_one_pass(e, "reconciliation") for e in (chain or {}).get("reconciliations", []))
        threat_model_text = check_section_threat_model(args.kind, args.record, args.candidate, schedule) if three_pass else None
        result = review(pin, args.writer, args.prompt, args.timeout, plan, args.kind, ledger,
                        threat_model_text=threat_model_text, done_when_text=done_when_text, returned=returned)
        result["writer_model"] = writer_model
    except (Refused, Unrecorded, OSError) as exc:
        print("review-dispatch refused: " + str(exc), file=sys.stderr)
        return 2
    when = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if one_pass or args.candidate:
        result.update(kind=args.kind, candidate=args.candidate)
    if three_pass and result["reviewer"]:
        # What the review's worst finding means under the pin: only a blocking level holds the stamp or earns
        # another pass.
        worst = declared_highest(result["review"])
        result.update(highest=worst, blocking=review_pin.blocks(schedule, worst))
    if plan and plan["position"] and three_pass:
        result.update(position=plan["position"], escalated=False, severity_stop=False)
    elif plan and plan["position"]:
        result.update(position=plan["position"], escalated=plan["escalated"])
        stop_after = pin["schedule"]["severity_stop_after"]
        # The severity stop: a returned round past `severity_stop_after` whose worst finding is P3 ends the loop (0:
        # from round 1; todo_graph.SEVERITY_CUTOFF_ROUND is the same number, and `stamp`
        # re-checks it).
        result["severity_stop"] = bool(result["reviewer"]) and plan["position"] > stop_after \
            and highest(result["review"]) == "P3"
    if args.record:
        try:
            if one_pass:
                record_completion(Path(args.record), result, when, args.candidate, args.kind)
                result["recorded"] = True
            else:
                result["round"] = record(Path(args.record), result, when, args.candidate)
        except (Unrecorded, OSError) as exc:
            # The review still reaches stdout; only the findings file is left as it was. A write that fails (a full
            # disk, a folder that may not be written) is the same: the writes are atomic, so the file is whole, and a
            # review that was paid for is never lost with it.
            unrecorded = {"recorded": False} if one_pass else {"round": None}
            print(json.dumps({**result, **unrecorded, "run": when}, indent=2))
            why = str(exc) if isinstance(exc, Unrecorded) else \
                f"{args.record} could not be written ({exc.strerror or exc}), so the review was not recorded"
            print("review-dispatch refused: " + why, file=sys.stderr)
            return 2
    print(json.dumps({**result, "run": when}, indent=2))
    return 0 if result["reviewer"] else 1


if __name__ == "__main__":
    sys.exit(main())
