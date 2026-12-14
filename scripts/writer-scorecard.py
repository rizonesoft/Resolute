#!/usr/bin/env python3
"""Read-only writer scorecard over receipts, findings chains, standalone audits, and TODO Started timestamps.

Compares writers (Claude and Gemini, normalizing `agy` to `gemini`) and exact writer models under one reviewer model
across one or more repositories without ever writing inside a scanned repository.

    python3 scripts/writer-scorecard.py
    python3 scripts/writer-scorecard.py --repo <path> [--repo <path> ...] --reviewer-model gpt-6.3-astra
    python3 scripts/writer-scorecard.py --since 2026-11-01 --until 2026-12-01T21:25:00Z --matched --json

Exit 0 when every repository and record was read cleanly, 2 when any repository, layout, receipt, or findings file
was refused (path-specific diagnostics on stderr; surviving readable rows still reported on stdout).
"""
from __future__ import annotations

import sys

# Must be set before any local module import so importing review-census / review-dispatch writes zero bytecode.
sys.dont_write_bytecode = True

import argparse
from datetime import datetime, timezone
import importlib.util
import json
import os
from pathlib import Path
import re
import statistics


def _load_beside(name):
    """Load `scripts/<name>.py` from this script's own directory by path."""
    path = Path(__file__).resolve().with_name(f"{name}.py")
    spec = importlib.util.spec_from_file_location(name.replace("-", "_") + "_for_scorecard", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ROOT = Path(__file__).resolve().parents[1]
# Load review-census once and reuse its dispatcher and layout modules.
census = _load_beside("review-census")
dispatch = census.dispatch
review_layout = census.review_layout

LIVE_RECEIPT_RE = re.compile(r"^d(\d{2})-t(\d{2})-s([1-9]\d*)\.json$", re.IGNORECASE)
AUDIT_NAME_RE = re.compile(r"^audit-d(\d{2})-t(\d{2})-s([1-9]\d*)(?:-[^./\\]+)?\.md$", re.IGNORECASE)
STARTED_RE = re.compile(r"^>\s*\*\*Started:\*\*\s*(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?Z)\s*$", re.MULTILINE)
SECTION_HEADING_RE = re.compile(r"^##\s+([1-9]\d*)\.\s+", re.MULTILINE)
TODO_DOMAIN_RE = re.compile(r"^(\d{2})-")
TODO_FILE_RE = re.compile(r"^TODO-(\d{2})-", re.IGNORECASE)

IMPL_LINE_RE = re.compile(r"^\s*-\s+Implemented:\s*(.+)$", re.IGNORECASE)
FILED_LINE_RE = re.compile(r"^\s*-\s+Filed:\s*(.+)$", re.IGNORECASE)
DEST_REF_RE = re.compile(r"\bD(\d{2})\s+T(\d{2})\s+§([1-9]\d*)\b")

# Fix-note evidence patterns: commit SHA, file:line location, and check/test with an explicit outcome/result.
EVIDENCE_COMMIT_RE = re.compile(r"(?<![A-Za-z0-9])[0-9a-f]{7,40}(?![A-Za-z0-9])")
EVIDENCE_LOC_RE = re.compile(r"(?:[A-Za-z0-9_./\\-]+\.[A-Za-z0-9]+|Dockerfile|Makefile):\d+\b")
EVIDENCE_CHECK_TOOL_RE = re.compile(
    r"\b(?:unittest|pytest|check-all|test_[A-Za-z0-9_]+|tests?\b|validate|plan\s+--check|self-sync|"
    r"review_pin|tests\.yml|CI\b|kit-[a-z]+|markdown_table|skill-copies)\b",
    re.IGNORECASE,
)
EVIDENCE_CHECK_RESULT_RE = re.compile(
    r"(?:\b(?:pass(?:ed|es|ing)?|ok|green|clean|succeeded|0\s+failed|all\s+passed)\b|"
    r"\bexit\s*0\b|\b\d+/\d+\s*(?:green|pass(?:ed)?|ok)\b|->\s*(?:ok|pass(?:ed)?|green)\b)",
    re.IGNORECASE,
)

DATE_ONLY_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
ISO_UTC_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?Z$")
UNTRACKED_MEASURES = ["tool_incidents", "commit_slips"]


def normalize_writer(raw):
    """Normalize writer family names (`agy` and `gemini` -> `gemini`, others lowercased; None when empty)."""
    if not raw or not isinstance(raw, str):
        return None
    val = raw.strip().lower()
    if not val:
        return None
    if val in ("agy", "gemini"):
        return "gemini"
    return val


def parse_cutoff(raw, *, is_until=False):
    """Parse `--since` or `--until` (`YYYY-MM-DD` or ISO-8601 UTC `YYYY-MM-DDTHH:MM(:SS)?Z`).
    Returns `(dt_utc, exclusive)`: date-only `--until` is inclusive through 23:59:59Z (`exclusive=False`);
    timestamp `--until` is strict `<` (`exclusive=True`) so same-day pre/post-update splits never overlap."""
    if raw is None:
        return None, False
    s = raw.strip()
    m_date = DATE_ONLY_RE.fullmatch(s)
    if m_date:
        y, mo, d = (int(m_date.group(i)) for i in (1, 2, 3))
        if is_until:
            return datetime(y, mo, d, 23, 59, 59, tzinfo=timezone.utc), False
        return datetime(y, mo, d, 0, 0, 0, tzinfo=timezone.utc), False
    m_iso = ISO_UTC_RE.fullmatch(s)
    if m_iso:
        y, mo, d, hh, mm = (int(m_iso.group(i)) for i in (1, 2, 3, 4, 5))
        ss = int(m_iso.group(6) or 0)
        return datetime(y, mo, d, hh, mm, ss, tzinfo=timezone.utc), is_until
    raise ValueError(f"invalid date/timestamp {raw!r}: expected YYYY-MM-DD or YYYY-MM-DDTHH:MM[:SS]Z")


def parse_utc(raw):
    """Parse an ISO-8601 UTC timestamp string (`YYYY-MM-DDTHH:MM(:SS)?Z`) to aware datetime, else None."""
    if not raw or not isinstance(raw, str):
        return None
    m = ISO_UTC_RE.fullmatch(raw.strip())
    if not m:
        return None
    try:
        y, mo, d, hh, mm = (int(m.group(i)) for i in (1, 2, 3, 4, 5))
        ss = int(m.group(6) or 0)
        return datetime(y, mo, d, hh, mm, ss, tzinfo=timezone.utc)
    except ValueError:
        return None


def in_window(dt, since_dt, until_dt, until_excl):
    """Whether timestamp `dt` falls inside `[since_dt, until_dt]` (or `< until_dt` when `until_excl`)."""
    if since_dt is None and until_dt is None:
        return True
    if dt is None:
        return False
    if since_dt is not None and dt < since_dt:
        return False
    if until_dt is not None:
        if until_excl and dt >= until_dt:
            return False
        if not until_excl and dt > until_dt:
            return False
    return True


def _has_linked_component(path):
    """True when `path` or any existing ancestor component is a symlink or Windows junction (checked before resolve)."""
    p = Path(path)
    parts = p.parts
    if not parts:
        return False
    cur = Path(parts[0])
    if review_layout.is_link(cur):
        return True
    for part in parts[1:]:
        cur = cur / part
        if review_layout.is_link(cur):
            return True
    return False


def _canonical_repo_key(repo):
    return os.path.normcase(os.path.abspath(str(repo))).replace("\\", "/").rstrip("/")


def _ref_from_groups(d, t, s):
    return f"D{int(d):02d} T{int(t):02d} §{int(s)}"


def _scan_started_timestamps(repo_path, problems):
    """Read `> **Started:**` UTC timestamps per `ref` from `<repo>/todo/**`, refusing linked TODO paths."""
    out = {}
    todo_dir = repo_path / "todo"
    if review_layout.is_link(todo_dir):
        problems.append(f"linked TODO directory skipped: {todo_dir}")
        return out
    if not todo_dir.exists() or not todo_dir.is_dir():
        return out
    try:
        domains = sorted(todo_dir.iterdir(), key=lambda p: p.name)
    except OSError as exc:
        problems.append(f"unreadable todo directory {todo_dir}: {exc}")
        return out
    for dom in domains:
        if review_layout.is_link(dom):
            problems.append(f"linked TODO domain skipped: {dom}")
            continue
        if not dom.is_dir():
            continue
        dm = TODO_DOMAIN_RE.match(dom.name)
        if not dm:
            continue
        dom_num = int(dm.group(1))
        try:
            files = sorted(dom.iterdir(), key=lambda p: p.name)
        except OSError as exc:
            problems.append(f"unreadable todo domain {dom}: {exc}")
            continue
        for tf in files:
            if review_layout.is_link(tf):
                problems.append(f"linked TODO file skipped: {tf}")
                continue
            if not tf.is_file():
                continue
            tm = TODO_FILE_RE.match(tf.name)
            if not tm or tf.suffix.lower() != ".md":
                continue
            todo_num = int(tm.group(1))
            try:
                text = tf.read_bytes().decode("utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                problems.append(f"unreadable TODO file {tf}: {exc}")
                continue
            headings = list(SECTION_HEADING_RE.finditer(text))
            for idx, hm in enumerate(headings):
                sec_num = int(hm.group(1))
                start_pos = hm.end()
                end_pos = headings[idx + 1].start() if idx + 1 < len(headings) else len(text)
                body = text[start_pos:end_pos]
                sm = STARTED_RE.search(body)
                if sm:
                    dt = parse_utc(sm.group(1))
                    if dt is not None:
                        out[_ref_from_groups(dom_num, todo_num, sec_num)] = dt
    return out


def _pass_counts(entry, kind, blocking_levels):
    """Return `(open_total, open_p1, open_blocking)` for one returned pass using `review-dispatch` / `review-census`."""
    review = entry.get("review") or ""
    # Pass the full review text to dispatch.finding_items so its CommonMark completion Gap-list scope and peer-heading
    # termination work as designed without discarding the heading.
    items = dispatch.finding_items(review, kind if kind in ("completion", "reconciliation") else "round")
    if items:
        open_items = [it for it in items if it["state"] == "open"]
        open_total = len(open_items)
        open_p1 = sum(1 for it in open_items if it["severity"] == "P1")
        open_blocking = sum(1 for it in open_items if it["severity"] in blocking_levels)
        return open_total, open_p1, open_blocking
    # Fallback to census line-level severity parser for older non-numbered formats.
    scan_text = review
    if kind == "completion":
        lines = review.splitlines()
        gap_idx = None
        for i, line in enumerate(lines):
            if census.GAP_LIST.match(line):
                gap_idx = i
        if gap_idx is not None:
            # Stop at the next peer heading so trailing notes quoting severities are not counted.
            tail_lines = []
            for line in lines[gap_idx + 1:]:
                if re.match(r"^[ ]{0,3}#{1,2}[ \t]+", line):
                    break
                tail_lines.append(line)
            scan_text = "\n".join(tail_lines)
    open_total = open_p1 = open_blocking = 0
    in_fence = None
    for line in scan_text.splitlines():
        fm = census.FENCE.match(line)
        if fm:
            marker = fm.group(1)
            if in_fence is None:
                in_fence = marker
            elif marker[0] == in_fence[0] and len(marker) >= len(in_fence):
                in_fence = None
            continue
        if in_fence is not None:
            continue
        sev = census.finding_severity(line)
        if sev:
            open_total += 1
            if sev == "P1":
                open_p1 += 1
            if sev in blocking_levels:
                open_blocking += 1
    return open_total, open_p1, open_blocking


def _extract_writer_notes(entry):
    """Return `(implemented_lines, filed_lines)` from one pass's writer tail."""
    lines = entry.get("writer_lines") or []
    impls, filed = [], []
    for line in lines:
        im = IMPL_LINE_RE.match(line)
        if im:
            impls.append(im.group(1).strip())
            continue
        fm = FILED_LINE_RE.match(line)
        if fm:
            filed.append(fm.group(1).strip())
    return impls, filed


def _classify_evidence(text):
    """Return `(has_any, has_all_three)` for one `- Implemented:` note body."""
    has_commit = bool(EVIDENCE_COMMIT_RE.search(text))
    has_loc = bool(EVIDENCE_LOC_RE.search(text))
    has_check = bool(EVIDENCE_CHECK_TOOL_RE.search(text) and EVIDENCE_CHECK_RESULT_RE.search(text))
    return (has_commit or has_loc or has_check), (has_commit and has_loc and has_check)


def _gap_back_twice_status(comp_entries, recon_entries, blocking_levels):
    """Determine whether a section had the same gap/class return twice (open in >= 3 passes).
    Returns `True`, `False`, or `None` (unknown when >= 2 reconciliations lack class/gap links)."""
    if not recon_entries:
        # Completed zero-reconciliation section definitely did not have a gap back twice.
        return False if comp_entries else None
    tail = ([comp_entries[-1]] if comp_entries else []) + list(recon_entries)
    class_counts = {}
    gap_num_counts = {}
    has_linked_evidence = False
    for idx, entry in enumerate(tail):
        kind = "completion" if (idx == 0 and comp_entries) else "reconciliation"
        items = dispatch.finding_items(entry.get("review") or "", kind)
        seen_classes = set()
        seen_gaps = set()
        for it in items:
            if it["state"] != "open" or it["severity"] not in blocking_levels:
                continue
            classes = it.get("classes") or []
            if classes:
                has_linked_evidence = True
                for slug in classes:
                    seen_classes.add(slug)
            elif kind == "reconciliation":
                first_line = (it.get("lines") or [""])[0]
                gm = re.search(r"\b(?:repeated|original|reopened)?\s*gap\s+(\d+)\b", first_line, re.IGNORECASE)
                if gm:
                    has_linked_evidence = True
                    seen_gaps.add(int(gm.group(1)))
        for slug in seen_classes:
            class_counts[slug] = class_counts.get(slug, 0) + 1
        for gnum in seen_gaps:
            gap_num_counts[gnum] = gap_num_counts.get(gnum, 0) + 1
    if has_linked_evidence:
        if any(c >= 3 for c in class_counts.values()):
            return True
        if any(c >= 2 for c in gap_num_counts.values()):
            return True
        return False
    # Only 1 reconciliation cannot have a gap back twice (completion + 1 recon = 2 passes max).
    if len(recon_entries) < 2:
        return False
    return None


def _read_receipts_dir(repo_path, problems):
    """Resolve and validate the configured receipts folder for `repo_path` without following links."""
    plan_cfg = repo_path / "todo" / "plan.json"
    if review_layout.is_link(repo_path / "todo") or review_layout.is_link(plan_cfg):
        raise ValueError(f"linked layout configuration in {repo_path}")
    receipts_rel = review_layout.receipts_folder(repo_path)
    receipts_dir = repo_path / receipts_rel
    # Verify containment and no symlinked path components inside repo_path.
    try:
        rel_parts = Path(receipts_rel).parts
    except Exception as exc:
        raise ValueError(f"invalid receipts layout {receipts_rel!r}: {exc}") from None
    if Path(receipts_rel).is_absolute() or any(p == ".." for p in rel_parts):
        raise ValueError(f"receipts layout {receipts_rel!r} escapes repository")
    cur = repo_path
    for part in rel_parts:
        cur = cur / part
        if review_layout.is_link(cur):
            raise ValueError(f"linked receipts directory {cur}")
    if not receipts_dir.exists():
        return receipts_rel, None
    if not receipts_dir.is_dir():
        raise ValueError(f"receipts path {receipts_dir} is not a directory")
    return receipts_rel, receipts_dir


def _iter_safe_files(base_dir, problems):
    """Yield `(rel_posix, Path)` for every regular non-linked file under `base_dir`, recording linked/unreadable paths."""
    stack = [base_dir]
    while stack:
        cur = stack.pop()
        try:
            entries = sorted(cur.iterdir(), key=lambda p: p.name)
        except OSError as exc:
            problems.append(f"unreadable directory {cur}: {exc}")
            continue
        for entry in entries:
            if review_layout.is_link(entry):
                problems.append(f"linked path skipped: {entry}")
                continue
            if entry.is_dir():
                stack.append(entry)
            elif entry.is_file():
                yield entry.relative_to(base_dir).as_posix(), entry


def _pass_writer_model(entry, receipt, pass_writer=None):
    """Return exact writer model string for a pass when recorded, else None. Only falls back to the receipt's
    `writer_model` when the receipt belongs to the same writer family (or names no writer)."""
    wm = entry.get("writer_model")
    if isinstance(wm, str) and wm.strip():
        return wm.strip()
    if receipt:
        rec_writer = normalize_writer(receipt.get("writer"))
        if rec_writer is None or pass_writer is None or rec_writer == pass_writer:
            rwm = receipt.get("writer_model")
            if isinstance(rwm, str) and rwm.strip():
                return rwm.strip()
    return None


def _empty_bucket():
    return {
        "sections": 0,
        "stamped_sections": 0,
        "passes": 0,
        "writer_model_known_passes": 0,
        "plan_passes": 0,
        "plan_findings": 0,
        "plan_p1_passes": 0,
        "first_try_plan_sections": 0,
        "first_try_plan_p1_sections": 0,
        "round1_passes": 0,
        "round1_findings": 0,
        "round1_p1_passes": 0,
        "completion_passes": 0,
        "completion_p1_passes": 0,
        "first_time_completion_sections": 0,
        "first_time_completion_passed": 0,
        "reconciliations": 0,
        "gap_back_twice_known": 0,
        "gap_back_twice_true": 0,
        "gap_back_twice_unknown": 0,
        "total_open_findings": 0,
        "filed_findings": 0,
        "implemented_lines": 0,
        "evidence_any_lines": 0,
        "evidence_all_three_lines": 0,
        "audit_passes": 0,
        "audit_p1_passes": 0,
        "audit_sections": 0,
        "audit_p1_sections": 0,
        "durations_hours": [],
    }


def _merge_bucket(dst, src):
    for key, val in src.items():
        if key == "durations_hours":
            dst[key].extend(val)
        else:
            dst[key] += val


def _ratio(num, den):
    return None if den == 0 else round(num / den, 4)


def _summarize_bucket(b):
    durs = b["durations_hours"]
    return {
        "sections": b["sections"],
        "stamped_sections": b["stamped_sections"],
        "passes": b["passes"],
        "writer_model_known_share": _ratio(b["writer_model_known_passes"], b["passes"]),
        "plan_passes": b["plan_passes"],
        "plan_findings_per_pass": _ratio(b["plan_findings"], b["plan_passes"]),
        "plan_p1_share": _ratio(b["plan_p1_passes"], b["plan_passes"]),
        "first_try_plan_p1_share": _ratio(b["first_try_plan_p1_sections"], b["first_try_plan_sections"]),
        "round1_passes": b["round1_passes"],
        "round1_findings_per_pass": _ratio(b["round1_findings"], b["round1_passes"]),
        "round1_p1_share": _ratio(b["round1_p1_passes"], b["round1_passes"]),
        "completion_passes": b["completion_passes"],
        "completion_p1_gap_share": _ratio(b["completion_p1_passes"], b["completion_passes"]),
        "completion_first_time_pass_share": _ratio(
            b["first_time_completion_passed"], b["first_time_completion_sections"]
        ),
        "reconciliations": b["reconciliations"],
        "fix_cycles_per_section": _ratio(b["reconciliations"], b["sections"]),
        "gap_back_twice_known": b["gap_back_twice_known"],
        "gap_back_twice_unknown": b["gap_back_twice_unknown"],
        "gap_back_twice_share": _ratio(b["gap_back_twice_true"], b["gap_back_twice_known"]),
        "total_open_findings": b["total_open_findings"],
        "filed_findings": b["filed_findings"],
        "filed_findings_share": _ratio(b["filed_findings"], b["total_open_findings"]),
        "implemented_lines": b["implemented_lines"],
        "evidence_any_share": _ratio(b["evidence_any_lines"], b["implemented_lines"]),
        "evidence_all_three_share": _ratio(b["evidence_all_three_lines"], b["implemented_lines"]),
        "audit_passes": b["audit_passes"],
        "audit_p1_share": _ratio(b["audit_p1_passes"], b["audit_passes"]),
        "audit_sections": b["audit_sections"],
        "audit_p1_sections": b["audit_p1_sections"],
        "audit_p1_section_share": _ratio(b["audit_p1_sections"], b["audit_sections"]),
        "duration_sample_size": len(durs),
        "median_hours": None if not durs else round(statistics.median(durs), 4),
    }


def scan_repo(repo, *, reviewer_model=None, since_dt=None, until_dt=None, until_excl=False):
    """Scan one repository read-only and return `(repo_result, problems)`."""
    repo_path = Path(repo)
    problems = []
    conclave_dir = repo_path / ".conclave"
    pin_path = conclave_dir / "reviewers.toml"
    if review_layout.is_link(conclave_dir) or review_layout.is_link(pin_path):
        raise ValueError(f"linked reviewer pin in {repo_path}")
    blocking_levels = census.blocking_levels(repo_path)
    receipts_rel, receipts_dir = _read_receipts_dir(repo_path, problems)
    started_map = _scan_started_timestamps(repo_path, problems)

    receipts = {}  # ref -> parsed live receipt dict
    chain_files = {}  # ref -> list of (rel_posix, Path)
    audit_files = {}  # ref -> list of (rel_posix, Path)

    if receipts_dir is not None:
        for rel_posix, path in _iter_safe_files(receipts_dir, problems):
            name = path.name
            if name.lower() == "legacy-receipts.json":
                continue
            rm = LIVE_RECEIPT_RE.fullmatch(name)
            if rm and "/" not in rel_posix:
                ref = _ref_from_groups(rm.group(1), rm.group(2), rm.group(3))
                try:
                    data = json.loads(path.read_bytes().decode("utf-8"))
                    if not isinstance(data, dict):
                        raise ValueError("receipt root is not a JSON object")
                except (OSError, UnicodeDecodeError, ValueError) as exc:
                    problems.append(f"unreadable receipt {path}: {exc}")
                    continue
                receipts[ref] = data
                continue
            am = AUDIT_NAME_RE.fullmatch(name)
            if am:
                ref = _ref_from_groups(am.group(1), am.group(2), am.group(3))
                audit_files.setdefault(ref, []).append((rel_posix, path))
                continue
            fm = census.FINDINGS_NAME.fullmatch(name)
            if fm:
                ref = _ref_from_groups(fm.group(1), fm.group(2), fm.group(3))
                chain_files.setdefault(ref, []).append((rel_posix, path))

    all_refs = sorted(set(receipts) | set(chain_files) | set(audit_files), key=census.ref_order)
    writer_buckets = {}  # writer_family -> bucket
    model_buckets = {}  # (writer_family, writer_model) -> bucket

    def get_buckets(w_fam, w_mod):
        wb = writer_buckets.setdefault(w_fam, _empty_bucket())
        mb = model_buckets.setdefault((w_fam, w_mod), _empty_bucket()) if w_mod else None
        return wb, mb

    for ref in all_refs:
        receipt = receipts.get(ref)
        receipt_writer = normalize_writer(receipt.get("writer")) if receipt else None
        # Collect all returned passes across all chains for this section (full history first!).
        plans, rounds, comps, recons = [], [], [], []
        for _rel, fpath in sorted(chain_files.get(ref, []), key=lambda t: t[0]):
            try:
                text = fpath.read_bytes().decode("utf-8")
                found = dispatch.read_findings(text)
            except (OSError, UnicodeDecodeError, dispatch.Refused) as exc:
                problems.append(f"unreadable findings file {fpath}: {exc}")
                continue
            if not found:
                problems.append(f"unreadable findings file {fpath}: malformed or truncated review record")
                continue
            is_kept = bool(dispatch.KEPT_CHAIN.search(fpath.name))
            for e in found.get("plans", []):
                if dispatch.returned_one_pass(e, "plan"):
                    e["_from_kept_chain"] = is_kept
                    plans.append(e)
            for e in found.get("rounds", []):
                if dispatch.returned_review(e):
                    e["_from_kept_chain"] = is_kept
                    rounds.append(e)
            for e in found.get("completions", []):
                if dispatch.returned_one_pass(e, "completion"):
                    e["_from_kept_chain"] = is_kept
                    comps.append(e)
            for e in found.get("reconciliations", []):
                if dispatch.returned_one_pass(e, "reconciliation"):
                    e["_from_kept_chain"] = is_kept
                    recons.append(e)

        # Sort chronologically by Run timestamp (preserving file order on ties).
        def sort_key(entry):
            dt = parse_utc(entry.get("run"))
            return (0, dt) if dt is not None else (1, datetime.max.replace(tzinfo=timezone.utc))

        plans.sort(key=sort_key)
        rounds.sort(key=sort_key)
        comps.sort(key=sort_key)
        recons.sort(key=sort_key)

        all_passes = [("plan", e) for e in plans] + [("round", e) for e in rounds] + \
                     [("completion", e) for e in comps] + [("reconciliation", e) for e in recons]
        all_passes.sort(key=lambda pair: sort_key(pair[1]))

        # Identify true first attempts and true final endpoint from FULL unfiltered history!
        first_plan = plans[0] if plans else None
        first_round = rounds[0] if rounds else None
        first_comp = comps[0] if comps else None
        final_pass = all_passes[-1][1] if all_passes else None
        final_run_dt = parse_utc(final_pass.get("run")) if final_pass else None

        def pass_matches(entry):
            if reviewer_model is not None and entry.get("model") != reviewer_model:
                return False
            dt = parse_utc(entry.get("run"))
            if since_dt is not None or until_dt is not None:
                return in_window(dt, since_dt, until_dt, until_excl)
            return True

        # Per-pass attribution (respecting writer handoffs!).
        counted_any_for_ref = False
        filed_lines_by_key = {}  # (writer_family, writer_model) -> list of filed note texts
        matched_passes = []
        matched_comps = []
        matched_recons = []

        for kind, entry in all_passes:
            if not pass_matches(entry):
                continue
            w_fam = normalize_writer(entry.get("writer")) or receipt_writer
            if not w_fam:
                continue
            w_mod = _pass_writer_model(entry, None if entry.get("_from_kept_chain") else receipt, w_fam)
            wb, mb = get_buckets(w_fam, w_mod)
            targets = [b for b in (wb, mb) if b is not None]
            counted_any_for_ref = True
            matched_passes.append(entry)
            if kind == "completion":
                matched_comps.append(entry)
            elif kind == "reconciliation":
                matched_recons.append(entry)

            open_total, open_p1, open_blocking = _pass_counts(entry, kind, blocking_levels)
            impls, filed = _extract_writer_notes(entry)
            filed_lines_by_key.setdefault((w_fam, w_mod), []).extend(filed)

            for b in targets:
                b["passes"] += 1
                if w_mod:
                    b["writer_model_known_passes"] += 1
                b["total_open_findings"] += open_total
                for impl_text in impls:
                    has_any, has_all = _classify_evidence(impl_text)
                    b["implemented_lines"] += 1
                    if has_any:
                        b["evidence_any_lines"] += 1
                    if has_all:
                        b["evidence_all_three_lines"] += 1

            if kind == "plan":
                for b in targets:
                    b["plan_passes"] += 1
                    b["plan_findings"] += open_total
                    if open_p1 > 0:
                        b["plan_p1_passes"] += 1
                if entry is first_plan:
                    for b in targets:
                        b["first_try_plan_sections"] += 1
                        if open_p1 > 0:
                            b["first_try_plan_p1_sections"] += 1
            elif kind == "round":
                if entry is first_round:
                    for b in targets:
                        b["round1_passes"] += 1
                        b["round1_findings"] += open_total
                        if open_p1 > 0:
                            b["round1_p1_passes"] += 1
            elif kind == "completion":
                non_empty = [x.strip() for x in (entry.get("review") or "").splitlines() if x.strip()]
                ended_complete = bool(non_empty) and non_empty[-1] == "COMPLETION: complete"
                for b in targets:
                    b["completion_passes"] += 1
                    if open_p1 > 0:
                        b["completion_p1_passes"] += 1
                if entry is first_comp:
                    for b in targets:
                        b["first_time_completion_sections"] += 1
                        if ended_complete and open_blocking == 0:
                            b["first_time_completion_passed"] += 1
            elif kind == "reconciliation":
                for b in targets:
                    b["reconciliations"] += 1

        # Section-level metrics (owned by the final matched completion/reconciliation/pass writer).
        owner_entry = matched_recons[-1] if matched_recons else (
            matched_comps[-1] if matched_comps else (matched_passes[-1] if matched_passes else None)
        )
        owner_fam = (normalize_writer(owner_entry.get("writer")) if owner_entry else None) or receipt_writer
        owner_mod = _pass_writer_model(
            owner_entry, None if owner_entry.get("_from_kept_chain") else receipt, owner_fam
        ) if owner_entry else (
            receipt.get("writer_model") if receipt and isinstance(receipt.get("writer_model"), str) else None
        )
        if counted_any_for_ref and owner_fam:
            wb, mb = get_buckets(owner_fam, owner_mod)
            targets = [b for b in (wb, mb) if b is not None]
            for b in targets:
                b["sections"] += 1
                if receipt is not None:
                    b["stamped_sections"] += 1

            # Gap back twice (computed from full section history; only when owner's section is counted).
            gbt = _gap_back_twice_status(comps, recons, blocking_levels)
            for b in targets:
                if gbt is None:
                    b["gap_back_twice_unknown"] += 1
                else:
                    b["gap_back_twice_known"] += 1
                    if gbt:
                        b["gap_back_twice_true"] += 1

            # Duration: only when exact Started: and exact final_run_dt exist, interval >= 0, and final pass is inside
            # the filter window (so --until cutting off an unfinished section never reports a partial duration).
            started_dt = started_map.get(ref)
            if started_dt is not None and final_run_dt is not None and pass_matches(final_pass):
                delta_hours = (final_run_dt - started_dt).total_seconds() / 3600.0
                if delta_hours >= 0.0:
                    for b in targets:
                        b["durations_hours"].append(delta_hours)

            # Filed findings: count `- Filed:` lines per (writer, model); only use receipt `completion.filed`
            # destinations that are NOT already named by any `- Filed:` line in this section (avoiding double-count!).
            all_filed_dests = set()
            for (w_f, w_m), flines in filed_lines_by_key.items():
                if not flines:
                    continue
                f_wb, f_mb = get_buckets(w_f, w_m)
                f_wb["filed_findings"] += len(flines)
                if f_mb is not None:
                    f_mb["filed_findings"] += len(flines)
                for line in flines:
                    for dm in DEST_REF_RE.finditer(line):
                        all_filed_dests.add(_ref_from_groups(dm.group(1), dm.group(2), dm.group(3)))
            if receipt:
                rec_filed = list((receipt.get("completion") or {}).get("filed") or [])
                for r in receipt.get("reviews") or []:
                    rec_filed.extend(r.get("filed") or [])
                extra = [d for d in rec_filed if isinstance(d, str) and d not in all_filed_dests]
                if extra:
                    wb["filed_findings"] += len(extra)
                    if mb is not None:
                        mb["filed_findings"] += len(extra)

        # Standalone post-approval audits (separate from ordinary rounds!). Track both per-pass counts and distinct
        # audited sections (`audit_sections` / `audit_p1_sections`) so multi-round audits on one section count as 1.
        audited_buckets = {}  # id(bucket) -> (bucket, had_p1)
        for _rel, apath in sorted(audit_files.get(ref, []), key=lambda t: t[0]):
            try:
                text = apath.read_bytes().decode("utf-8")
                found = dispatch.read_findings(text)
            except (OSError, UnicodeDecodeError, dispatch.Refused) as exc:
                problems.append(f"unreadable audit file {apath}: {exc}")
                continue
            if not found:
                problems.append(f"unreadable audit file {apath}: malformed or truncated review record")
                continue
            audit_entries = [("round", e) for e in found.get("rounds", []) if dispatch.returned_review(e)]
            audit_entries += [("completion", e) for e in found.get("completions", []) if dispatch.returned_one_pass(e, "completion")]
            audit_entries += [("reconciliation", e) for e in found.get("reconciliations", []) if dispatch.returned_one_pass(e, "reconciliation")]
            for akind, entry in audit_entries:
                if not pass_matches(entry):
                    continue
                w_fam = normalize_writer(entry.get("writer")) or receipt_writer
                if not w_fam:
                    continue
                w_mod = _pass_writer_model(entry, None if entry.get("_from_kept_chain") else receipt, w_fam)
                wb, mb = get_buckets(w_fam, w_mod)
                _tot, open_p1, _blk = _pass_counts(entry, akind, blocking_levels)
                for b in (x for x in (wb, mb) if x is not None):
                    b["audit_passes"] += 1
                    if open_p1 > 0:
                        b["audit_p1_passes"] += 1
                    prev = audited_buckets.get(id(b))
                    audited_buckets[id(b)] = (b, (prev[1] if prev else False) or (open_p1 > 0))
        for b, had_p1 in audited_buckets.values():
            b["audit_sections"] += 1
            if had_p1:
                b["audit_p1_sections"] += 1

    return {
        "repo": str(repo_path),
        "receipts": receipts_rel,
        "writers_raw": writer_buckets,
        "writer_models_raw": model_buckets,
        "writers": {w: _summarize_bucket(b) for w, b in sorted(writer_buckets.items())},
        "writer_models": {
            f"{w}:{m}": _summarize_bucket(b) for (w, m), b in sorted(model_buckets.items())
        },
    }, problems


def _fmt_rate(val):
    return "--" if val is None else f"{val * 100:.1f}%"


def _fmt_num(val):
    return "--" if val is None else f"{val:.2f}"


def _format_table_block(label_header, label_width, buckets):
    cols = (
        f"{label_header:<{label_width}} {'Sec':>4} {'Pass':>5} {'PlanF':>6} {'PlanP1':>7} {'1stPlP1':>7} "
        f"{'R1F':>6} {'R1P1':>7} {'CompP1':>7} {'1stPass':>8} {'Cycles':>6} {'Back2x':>7} "
        f"{'Filed':>7} {'EvAny':>7} {'EvAll3':>7} {'ModKnwn':>7} {'Aud':>4} {'AudP1':>7} {'MedHr':>6}"
    )
    out = [cols, "-" * len(cols)]
    for name, s in sorted(buckets.items()):
        out.append(
            f"{name:<{label_width}} {s['sections']:>4} {s['passes']:>5} "
            f"{_fmt_num(s['plan_findings_per_pass']):>6} {_fmt_rate(s['plan_p1_share']):>7} "
            f"{_fmt_rate(s['first_try_plan_p1_share']):>7} "
            f"{_fmt_num(s['round1_findings_per_pass']):>6} {_fmt_rate(s['round1_p1_share']):>7} "
            f"{_fmt_rate(s['completion_p1_gap_share']):>7} {_fmt_rate(s['completion_first_time_pass_share']):>8} "
            f"{_fmt_num(s['fix_cycles_per_section']):>6} {_fmt_rate(s['gap_back_twice_share']):>7} "
            f"{_fmt_rate(s['filed_findings_share']):>7} {_fmt_rate(s['evidence_any_share']):>7} "
            f"{_fmt_rate(s['evidence_all_three_share']):>7} {_fmt_rate(s['writer_model_known_share']):>7} "
            f"{s['audit_sections']:>4} {_fmt_rate(s['audit_p1_section_share']):>7} {_fmt_num(s['median_hours']):>6}"
        )
    return out


def format_table(report):
    """Render the aggregate scorecard table (matching JSON values)."""
    lines = []
    filt = []
    if report["filters"]["reviewer_model"]:
        filt.append(f"reviewer={report['filters']['reviewer_model']}")
    if report["filters"]["since"]:
        filt.append(f"since={report['filters']['since']}")
    if report["filters"]["until"]:
        filt.append(f"until={report['filters']['until']}")
    if report["filters"]["matched"]:
        filt.append("matched=claude+gemini")
    header = "Writer Scorecard" + (f" ({', '.join(filt)})" if filt else "")
    lines.append(header)
    lines.append(
        f"Repos included: {len(report['repos'])}, excluded by --matched: {len(report['excluded_by_matched'])}"
    )
    lines.extend(_format_table_block("Writer", 10, report["writers"]))
    if not report["writers"]:
        lines.append("(no matching passes)")
    if report.get("writer_models"):
        model_w = max([len("Model")] + [len(k) for k in report["writer_models"]])
        lines.append("")
        lines.append("By writer model:")
        lines.extend(_format_table_block("Model", model_w, report["writer_models"]))
    return "\n".join(lines)


def build_report(repos, *, reviewer_model=None, since=None, until=None, matched=False):
    """Scan `repos` and build the full scorecard report dict plus refusal list."""
    since_dt, _ = parse_cutoff(since, is_until=False)
    until_dt, until_excl = parse_cutoff(until, is_until=True)

    seen_keys = set()
    included_repos = []
    excluded_by_matched = []
    refused = []
    agg_writers = {}
    agg_models = {}

    for raw_repo in repos:
        if _has_linked_component(raw_repo):
            refused.append({"repo": str(raw_repo), "refused": "repository path contains a symbolic link or junction"})
            continue
        p = Path(raw_repo)
        if not p.is_dir():
            refused.append({"repo": str(raw_repo), "refused": "not a directory"})
            continue
        key = _canonical_repo_key(p)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        try:
            res, probs = scan_repo(
                p, reviewer_model=reviewer_model, since_dt=since_dt, until_dt=until_dt, until_excl=until_excl
            )
        except (review_layout.LayoutError, ValueError, OSError) as exc:
            refused.append({"repo": str(raw_repo), "refused": str(exc)})
            continue
        for prob in probs:
            refused.append({"repo": str(raw_repo), "refused": prob})

        if matched:
            w_raw = res["writers_raw"]
            has_both = (
                w_raw.get("claude", {}).get("passes", 0) > 0
                and w_raw.get("gemini", {}).get("passes", 0) > 0
            )
            if not has_both:
                excluded_by_matched.append(res["repo"])
                continue

        for w, b in res["writers_raw"].items():
            _merge_bucket(agg_writers.setdefault(w, _empty_bucket()), b)
        for wm, b in res["writer_models_raw"].items():
            _merge_bucket(agg_models.setdefault(wm, _empty_bucket()), b)
        included_repos.append({
            "repo": res["repo"],
            "receipts": res["receipts"],
            "writers": res["writers"],
            "writer_models": res["writer_models"],
        })

    return {
        "filters": {
            "reviewer_model": reviewer_model,
            "since": since,
            "until": until,
            "matched": matched,
        },
        "untracked_measures": list(UNTRACKED_MEASURES),
        "repos": included_repos,
        "excluded_by_matched": excluded_by_matched,
        "writers": {w: _summarize_bucket(b) for w, b in sorted(agg_writers.items())},
        "writer_models": {
            f"{w}:{m}": _summarize_bucket(b) for (w, m), b in sorted(agg_models.items())
        },
        "refused": refused,
    }


PLAN_P1_TAXONOMY = (
    ("unfalsifiable-or-weak-checkpoint", re.compile(
        r"\b(?:checkpoint|unfalsifiable|hollow|hard-?coded|pass(?:es)?\s+(?:even|when|while|without)|"
        r"fixture|regression|assertion|assert|test\s+(?:does\s+not|cannot|never|misses|skips|only))\b", re.IGNORECASE
    )),
    ("missing-lock-or-concurrency-guard", re.compile(
        r"\b(?:lock|concurrent|race|atomic|contention|stale-?lock|queued|interleav[a-z]*|sharing\s+violation|parallel)\b",
        re.IGNORECASE,
    )),
    ("missing-refusal-or-error-recovery", re.compile(
        r"\b(?:refus(?:e|al)|rollback|recover(?:y|able)|corrupt|unreadable|disk\s+full|full\s+disk|"
        r"permission|fail-?closed|cleanup|scratch|timeout|interrupted|partial\s+write|exit\s+2)\b", re.IGNORECASE
    )),
    ("missing-threat-model-or-link-safety", re.compile(
        r"\b(?:threat\s+model|symlink|junction|reparse|traversal|out-?of-?repo|outside\s+the\s+repo|"
        r"untrusted|hostile|sandbox|read-?only|probe|fifo|named\s+pipe|hard-?link)\b", re.IGNORECASE
    )),
    ("contract-or-path-drift", re.compile(
        r"\b(?:drift|stale|conflict|contradict|mismatch|wrong\s+line|does\s+not\s+exist|unreachable|"
        r"bypass|already\s+(?:exists|present|shipped)|out\s+of\s+date)\b", re.IGNORECASE
    )),
    ("missing-backward-compat-or-migration", re.compile(
        r"\b(?:legacy|pre-?upgrade|backward|compatib[a-z]*|migrat[a-z]*|freeze|existing\s+(?:install|project|receipt|pin|test)|"
        r"historical|shallow\s+checkout|older)\b", re.IGNORECASE
    )),
    ("missing-validation-or-edge-case", re.compile(
        r"\b(?:validat[a-z]*|invalid|malformed|duplicate|missing\s+id|empty|null|truncat[a-z]*|utf-?8|non-?ascii|"
        r"quoting|escap[a-z]*|fenced|comment|placeholder)\b", re.IGNORECASE
    )),
    ("cross-platform-or-os-edge", re.compile(
        r"\b(?:windows|linux|wsl|posix|crlf|backslash|unicode|drive\s+root|powershell|cmd\.exe|"
        r"process\s+tree|child\s+process|orphan)\b", re.IGNORECASE
    )),
    ("unverified-external-or-cli-contract", re.compile(
        r"\b(?:cli|flag|option|exit\s+code|stdout|stderr|json|schema|prompt|rubric|parser|format|"
        r"heading|boundary|record|stamp|dispatch)\b", re.IGNORECASE
    )),
    ("incomplete-or-ambiguous-spec", re.compile(
        r"\b(?:ambiguous|undefined|unspecified|silent(?:ly)?|omit|incomplete|scope|owner|prerequisite|"
        r"dependency|order(?:ing)?|missing)\b", re.IGNORECASE
    )),
)
PLAN_CLASS_DECL_RE = re.compile(
    r"^[ \t]*(?:[-*+][ \t]+)?(?:\*\*|__)?Class(?:\*\*|__)?[ \t]*:[ \t]*`?([a-z0-9][a-z0-9-]*)`?[ \t]*$",
    re.IGNORECASE,
)


def classify_plan_p1(block_text):
    """Classify one plan-review P1 finding block: explicit valid `Class: <slug>` takes precedence, then ordered
    `PLAN_P1_TAXONOMY`, falling back to `other-plan-p1`."""
    for line in (block_text or "").splitlines():
        m = PLAN_CLASS_DECL_RE.match(line)
        if m:
            slug = m.group(1).lower()
            if dispatch.CLASS_SLUG.fullmatch(slug):
                return slug
    for slug, pattern in PLAN_P1_TAXONOMY:
        if pattern.search(block_text or ""):
            return slug
    return "other-plan-p1"


def _extract_plan_p1_blocks(review_text):
    """Extract open P1 finding blocks from one returned plan review using `review-census.py`'s label parser."""
    lines = census.counted_lines(review_text, "plan")
    starts = []
    for idx, line in enumerate(lines):
        sev, _, label_kind = census.read_label(line)
        if label_kind is not None:
            starts.append((idx, sev, label_kind))
    blocks = []
    for pos, (start_idx, sev, _label_kind) in enumerate(starts):
        if sev != "P1":
            continue
        end_idx = starts[pos + 1][0] if pos + 1 < len(starts) else len(lines)
        chunk = []
        for ln in lines[start_idx:end_idx]:
            if census.NOT_FINDING.match(ln.strip()):
                break
            chunk.append(ln)
        text = "\n".join(chunk).strip()
        if text:
            blocks.append(text)
    return blocks


def build_plan_classes_report(repos, *, reviewer_model=None, since=None, until=None, top=10):
    """Aggregate and rank the top plan-review P1 classes across `repos` (strictly read-only, per-file error recovery)."""
    since_dt, _ = parse_cutoff(since, is_until=False)
    until_dt, until_excl = parse_cutoff(until, is_until=True)
    seen_repos = set()
    counts, examples = {}, {}
    total_plan_p1, plan_passes = 0, 0
    refused = []
    for raw_repo in repos:
        if _has_linked_component(raw_repo):
            refused.append({"repo": str(raw_repo), "refused": "repository path contains a symbolic link or junction"})
            continue
        repo_path = Path(raw_repo)
        if not repo_path.is_dir():
            refused.append({"repo": str(raw_repo), "refused": "not a folder"})
            continue
        resolved = repo_path.resolve()
        if str(resolved) in seen_repos:
            continue
        seen_repos.add(str(resolved))
        try:
            receipts_rel = review_layout.receipts_folder(resolved)
        except (review_layout.LayoutError, ValueError, OSError) as exc:
            refused.append({"repo": str(raw_repo), "refused": str(exc)})
            continue
        if review_layout.linked(resolved, receipts_rel):
            refused.append({"repo": str(raw_repo), "refused": f"linked receipts folder {receipts_rel}"})
            continue
        folder = resolved / receipts_rel
        if folder.exists() and not folder.is_dir():
            refused.append({"repo": str(raw_repo), "refused": f"receipts path {receipts_rel} is not a folder"})
            continue
        if not folder.is_dir():
            continue
        files, walk_problems = census.findings_files(folder)
        for prob in walk_problems:
            refused.append({"repo": str(resolved), "refused": prob})
        for fpath in files:
            m = census.FINDINGS_NAME.match(fpath.name)
            if not m:
                continue
            ref = f"D{m.group(1)} T{m.group(2)} \u00a7{int(m.group(3))}"
            rel_posix = fpath.relative_to(folder).as_posix()
            try:
                text = fpath.read_bytes().decode("utf-8")
                found = dispatch.read_findings(text)
            except (OSError, UnicodeDecodeError, dispatch.Refused) as exc:
                refused.append({"repo": str(resolved), "refused": f"unreadable findings file {rel_posix}: {exc}"})
                continue
            if not found:
                refused.append({"repo": str(resolved),
                                "refused": f"unreadable findings file {rel_posix}: malformed or truncated review record"})
                continue
            for entry in found.get("plans", []):
                if not dispatch.returned_one_pass(entry, "plan"):
                    continue
                if reviewer_model is not None and entry.get("model") != reviewer_model:
                    continue
                if since_dt is not None or until_dt is not None:
                    dt = parse_utc(entry.get("run"))
                    if not in_window(dt, since_dt, until_dt, until_excl):
                        continue
                plan_passes += 1
                for block in _extract_plan_p1_blocks(entry.get("review")):
                    slug = classify_plan_p1(block)
                    counts[slug] = counts.get(slug, 0) + 1
                    total_plan_p1 += 1
                    ex = examples.setdefault(slug, [])
                    label = f"{ref} ({rel_posix})"
                    if label not in ex and len(ex) < 3:
                        ex.append(label)
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:top]
    return {
        "filters": {"reviewer_model": reviewer_model, "since": since, "until": until, "top": top},
        "plan_passes": plan_passes,
        "total_plan_p1": total_plan_p1,
        "plan_classes": [{"class": slug, "count": cnt, "examples": examples[slug]} for slug, cnt in ranked],
        "refused": refused,
    }


def format_plan_classes_table(report):
    """Format `--plan-classes` output as a compact plain-text table."""
    lines = [
        f"Plan-review P1 classes (passes={report['plan_passes']}, total_plan_p1={report['total_plan_p1']}):",
        f"{'Rank':<5} {'Class':<40} {'Count':>6}  Examples",
    ]
    for rank, row in enumerate(report["plan_classes"], 1):
        lines.append(f"{rank:<5} {row['class']:<40} {row['count']:>6}  {', '.join(row['examples'])}")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Compare writers over receipts and findings under one reviewer model.")
    parser.add_argument("--repo", action="append", help="repository to scan (repeatable; current repo by default)")
    parser.add_argument("--reviewer-model", help="only count passes reviewed by this exact reviewer model")
    parser.add_argument("--since", help="inclusive start date (YYYY-MM-DD or YYYY-MM-DDTHH:MM[:SS]Z)")
    parser.add_argument("--until", help="end cutoff (YYYY-MM-DD inclusive, or YYYY-MM-DDTHH:MM[:SS]Z strict <)")
    parser.add_argument("--matched", action="store_true",
                        help="restrict to repositories where both claude and gemini have counted sections")
    parser.add_argument("--plan-classes", action="store_true",
                        help="rank the ten most frequent plan-review P1 finding classes across scanned repositories")
    parser.add_argument("--json", action="store_true", help="print JSON instead of a table")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        if args.plan_classes:
            report = build_plan_classes_report(
                args.repo or [str(Path.cwd())],
                reviewer_model=args.reviewer_model,
                since=args.since,
                until=args.until,
            )
            if args.json:
                print(json.dumps(report, indent=2))
            else:
                print(format_plan_classes_table(report))
            for item in report["refused"]:
                print(f"refused: {item['repo']}: {item['refused']}", file=sys.stderr)
            return 2 if report["refused"] else 0
        report = build_report(
            args.repo or [str(Path.cwd())],
            reviewer_model=args.reviewer_model,
            since=args.since,
            until=args.until,
            matched=args.matched,
        )
    except ValueError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(format_table(report))
    for item in report["refused"]:
        print(f"refused: {item['repo']}: {item['refused']}", file=sys.stderr)
    return 2 if report["refused"] else 0


if __name__ == "__main__":
    sys.exit(main())
