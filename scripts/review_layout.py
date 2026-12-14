#!/usr/bin/env python3
"""Where a project keeps its findings files: `layout.receipts` in `todo/plan.json`, `docs/reviews` when the file or
the key is absent. The todo kit's graph (`scripts/lib/todo_graph.py`, `plan_config`) reads the same key under the same
rules; the SDK's tests hold the two readers to one table of cases. Only `layout` is read here: the rest of the file
is the todo kit's to check.

    python3 scripts/review_layout.py            the folder, repository-relative (exit 2 and the refusal if unreadable)
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

PLAN_CONFIG = "todo/plan.json"
RECEIPTS = "docs/reviews"
LAYOUT = ("receipts", "plan", "root_index")  # the todo kit checks plan and root_index; this reads receipts
# A folder name: letters, digits, `_`, `.` and `-`, a leading dot too (`.claude`), but never `.` or `..`, and so no drive,
# backslash or space.
LAYOUT_PART = re.compile(r"(?!\.\.?$)[A-Za-z0-9_.-]+")


class LayoutError(ValueError):
    """todo/plan.json's layout cannot be read."""


def is_link(path):
    """Whether path is a symlink or a Windows junction, on every supported Python: `Path.is_junction` arrived in 3.12,
    so 3.11 reads the reparse tag itself."""
    path = Path(path)
    if path.is_symlink():
        return True
    if hasattr(path, "is_junction"):
        return path.is_junction()
    try:
        tag = getattr(os.lstat(path), "st_reparse_tag", 0)
    except OSError:
        return False
    return tag == getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)


def linked(root, relative):
    """Whether a folder on the way to root/relative, or the path itself, is a symlink or a junction: a findings file
    is never read through a link, so its folder is never reached through one."""
    cur = Path(root)
    for part in relative.split("/"):
        cur = cur / part
        if is_link(cur):
            return True
    return False


def plan_config_present(path, error):
    """Whether todo/plan.json is there to read: False only when nothing is at its path (or its folder is not there);
    a dangling link, a folder in its place, or a path that cannot be inspected (no permission) raises `error`, so a
    layout gone wrong is never read as no layout. The todo kit's graph keeps the same rule (`todo_graph.py`)."""
    try:
        mode = os.stat(path).st_mode
    except (FileNotFoundError, NotADirectoryError):
        # Absent only when nothing stands in the way: a link at the file (dangling), or anything at its folder's
        # place that is not a folder (a file, a FIFO, a dangling symlink or junction), is a layout gone wrong. A live
        # link to a folder is a folder.
        if is_link(path) or (os.path.lexists(path.parent) and not path.parent.is_dir()):
            raise error(f"{PLAN_CONFIG} is not a readable file") from None
        return False
    except OSError as exc:
        raise error(f"{PLAN_CONFIG} cannot be inspected: {exc.strerror or exc}") from None
    if not stat.S_ISREG(mode):
        raise error(f"{PLAN_CONFIG} is not a readable file")
    return True


def receipts_folder(root):
    """The findings folder under root, repository-relative, from todo/plan.json's `layout.receipts`."""
    path = Path(root) / PLAN_CONFIG
    if not plan_config_present(path, LayoutError):
        return RECEIPTS
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LayoutError(f"unreadable {PLAN_CONFIG}: {exc}") from None
    if not isinstance(data, dict):  # `[]` or a bare value names no layout: refused, never read as the default folder
        raise LayoutError(f"{PLAN_CONFIG} must be a JSON object")
    layout = data.get("layout", {})
    if not isinstance(layout, dict):
        raise LayoutError(f"{PLAN_CONFIG}: layout must be an object naming {', '.join(LAYOUT)}")
    for name in layout:
        if name not in LAYOUT:
            raise LayoutError(f"{PLAN_CONFIG}: layout names {name!r}, which is not one of {', '.join(LAYOUT)}")
    receipts = layout.get("receipts", RECEIPTS)
    if not (isinstance(receipts, str) and all(LAYOUT_PART.fullmatch(p) for p in receipts.split("/"))
            and not linked(root, receipts) and (Path(root) / receipts).resolve().is_relative_to(Path(root).resolve())):
        raise LayoutError(f"{PLAN_CONFIG}: layout receipts must be a folder inside the repository reached through no "
                          f"link, its names (letters, digits, _ . -) separated by /")
    return receipts


FENCE_OPEN = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})(.*)$")


def _strip_fenced_lines(text: str) -> list[str]:
    """Return lines with lines inside CommonMark fenced code blocks replaced by empty strings, preserving indices.
    Opening and closing fences allow at most 3 leading spaces (4+ spaces is indented content, not a fence)."""
    out = []
    fence_char = None
    fence_len = 0
    for line in text.splitlines():
        if fence_char is None:
            m = FENCE_OPEN.match(line)
            if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
                fence_char = m.group(1)[0]
                fence_len = len(m.group(1))
                out.append("")
                continue
            out.append(line)
        else:
            if re.match(rf"^[ ]{{0,3}}{re.escape(fence_char)}{{{fence_len},}}[ \t]*$", line):
                fence_char = None
                fence_len = 0
            out.append("")
    return out


def section_field_values(body: str, name: str) -> list[str]:
    """Every raw value of a `**Name:** value` line outside fenced code blocks in a section body."""
    unfenced = "\n".join(_strip_fenced_lines(body))
    return [m.strip() for m in re.findall(r"^(?:> )?\*\*" + re.escape(name) + r":\*\*(?:[ \t]*(.*))?$", unfenced, re.M)]


def section_field(body: str, name: str) -> str | None:
    """The one non-empty value of a `**Name:** value` line of a section (empty or duplicate occurrences return None)."""
    matches = section_field_values(body, name)
    if len(matches) != 1:
        return None
    return matches[0] or None


def extract_section_body(text: str, number: int) -> str | None:
    """Body of `## <number>. ...` up to the next unfenced `##` heading (ignoring fenced Markdown examples)."""
    raw_lines = text.splitlines()
    unfenced = _strip_fenced_lines(text)
    head_pat = re.compile(rf"^## {number}\. [^\n]*$")
    next_pat = re.compile(r"^##(?:\s|$)")
    start = None
    for idx, line in enumerate(unfenced):
        if head_pat.match(line):
            start = idx + 1
            break
    if start is None:
        return None
    end = len(raw_lines)
    for idx in range(start, len(unfenced)):
        if next_pat.match(unfenced[idx]):
            end = idx
            break
    return "\n".join(raw_lines[start:end])


def _ref_path_pattern(ref: str) -> re.Pattern[str] | None:
    m = re.fullmatch(r"D(\d{2}) T(\d{2}) §([1-9]\d*)", ref)
    if not m:
        return None
    return re.compile(rf"^todo/{m[1]}-[^/]+/TODO-{m[2]}-[^/]+\.md$")


def find_todo_at_commit(root: Path, candidate: str, ref: str) -> str | None:
    """Locate `ref`'s TODO file inside `candidate` via `git ls-tree`."""
    pat = _ref_path_pattern(ref)
    if pat is None:
        return None
    try:
        listed = subprocess.run(
            ["git", "-C", str(root), "ls-tree", "-r", "--name-only", candidate, "--", "todo/"],
            capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise LayoutError(f"listing todo/ at candidate {candidate} failed ({error})") from None
    if listed.returncode != 0:
        return None
    matches = sorted(line.strip() for line in listed.stdout.splitlines() if pat.fullmatch(line.strip()))
    return matches[0] if len(matches) == 1 else None


def read_section_at_commit(root: Path, candidate: str, ref: str, rel_paths=()) -> str:
    """Read `ref`'s section body from committed revision `candidate` in `root` (raising LayoutError on failure).
    Any explicit path in `rel_paths` must match `ref`'s `D<NN> T<NN>` TODO identity."""
    num_match = re.search(r"§([1-9]\d*)$", ref)
    if not num_match:
        raise LayoutError(f"cannot parse section number from {ref!r}")
    ref_pat = _ref_path_pattern(ref)
    candidates_to_try = []
    for p in rel_paths:
        if isinstance(p, str) and p:
            norm = p.replace("\\", "/")
            if ref_pat is not None and not ref_pat.fullmatch(norm):
                raise LayoutError(f"{p} does not match section {ref}")
            if norm not in candidates_to_try:
                candidates_to_try.append(norm)
    shown = None
    used_path = None
    for p in candidates_to_try:
        try:
            res = subprocess.run(
                ["git", "-C", str(root), "show", f"{candidate}:{p}"],
                capture_output=True, timeout=60,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise LayoutError(f"reading {p} at {candidate} failed ({error})") from None
        if res.returncode == 0:
            shown = res
            used_path = p
            break
    if shown is None:
        historical = find_todo_at_commit(root, candidate, ref)
        if historical:
            try:
                res = subprocess.run(
                    ["git", "-C", str(root), "show", f"{candidate}:{historical}"],
                    capture_output=True, timeout=60,
                )
            except (OSError, subprocess.SubprocessError) as error:
                raise LayoutError(f"reading {historical} at {candidate} failed ({error})") from None
            if res.returncode == 0:
                shown = res
                used_path = historical
    if shown is None:
        named = candidates_to_try[0] if candidates_to_try else ref
        raise LayoutError(f"{named} is not in candidate {candidate}")
    body = extract_section_body(shown.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n"),
                                int(num_match.group(1)))
    if body is None:
        raise LayoutError(f"{ref} is not in {used_path} at candidate {candidate}")
    return body


if __name__ == "__main__":
    try:
        print(receipts_folder(Path(__file__).resolve().parents[1]))
    except LayoutError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        sys.exit(2)
