"""heartbeat.py

Pure offline functions for grading a delegation/audit ledger snapshot.

The module provides:
- `grade_entry`: grade a single ledger entry.
- `grade_ledger`: grade an entire list of entries, produce summary counts
  and an overall verdict.
- `summarize`: one-line human readable summary of `grade_ledger` output.
- `config_from_dict`: validate and normalize a configuration mapping.

Grading precedence:
    black (deadline missed) > red (stale >= red_seconds) > yellow (stale >= yellow_seconds) > ok.

Empty ledger rule:
    An empty ledger yields verdict `'empty'` and a note `'empty ledger is not success'`.

Ordering convention:
    `last_heartbeat_ts` may be earlier than `claimed_ts` (for example the
    task was re-claimed after its last heartbeat); no ordering is enforced
    between the two timestamps. Staleness uses the last heartbeat when one
    exists, otherwise the claim time (never the maximum of the two).

All functions are pure: they never perform I/O, network, subprocesses,
`eval`/`exec`, or use the current time.  The caller must provide `now_ts`
and optional configuration.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, TypedDict

# --------------------------------------------------------------------------- #
# Types
# --------------------------------------------------------------------------- #

class Entry(TypedDict, total=False):
    task_id: str
    claimed_ts: float
    last_heartbeat_ts: Optional[float]
    ever_progressed: bool
    deadline_ts: Optional[float]

class GradedEntry(TypedDict):
    task_id: str
    grade: str
    kind: str
    staleness_seconds: int
    reason: str

class LedgerResult(TypedDict, total=False):
    verdict: str
    counts: Dict[str, int]
    entries: List[GradedEntry]
    total: int
    note: str  # only present for empty ledger

# --------------------------------------------------------------------------- #
# Configuration handling
# --------------------------------------------------------------------------- #

_DEFAULT_CONFIG: Dict[str, int] = {
    "yellow_seconds": 300,
    "red_seconds": 900,
}

def config_from_dict(d: Mapping[str, Any]) -> Dict[str, int]:
    """
    Validate a configuration mapping and return a new dict with defaults filled.

    Required keys:
        - yellow_seconds: positive int
        - red_seconds: positive int, greater than yellow_seconds

    Missing keys are filled with defaults.  Extra keys are ignored.
    """
    cfg = dict(_DEFAULT_CONFIG)  # start with defaults

    if "yellow_seconds" in d:
        val = d["yellow_seconds"]
        if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
            raise ValueError("yellow_seconds must be a positive integer")
        cfg["yellow_seconds"] = val

    if "red_seconds" in d:
        val = d["red_seconds"]
        if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
            raise ValueError("red_seconds must be a positive integer")
        cfg["red_seconds"] = val

    if cfg["yellow_seconds"] >= cfg["red_seconds"]:
        raise ValueError("yellow_seconds must be less than red_seconds")

    return cfg

# --------------------------------------------------------------------------- #
# Helper validation utilities
# --------------------------------------------------------------------------- #

def _require_number(name: str, value: Any, allow_none: bool = False) -> None:
    if allow_none and value is None:
        return
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        # Huge ints (e.g. 10**1000) cannot be converted to float.
        raise ValueError(f"{name} is out of the supported range")
    if not finite:
        raise ValueError(f"{name} must be a finite number")
    if value < 0:
        raise ValueError(f"{name} must be non-negative")

def _validate_entry(entry: Mapping[str, Any], now_ts: float) -> None:
    # task_id
    if "task_id" not in entry:
        raise ValueError("entry missing required field: task_id")
    task_id = entry["task_id"]
    if not isinstance(task_id, str) or not task_id:
        raise ValueError("task_id must be a non-empty string")

    # claimed_ts
    if "claimed_ts" not in entry:
        raise ValueError("entry missing required field: claimed_ts")
    claimed_ts = entry["claimed_ts"]
    _require_number("claimed_ts", claimed_ts)
    if claimed_ts > now_ts:
        raise ValueError("claimed_ts cannot be in the future")

    # last_heartbeat_ts
    if "last_heartbeat_ts" not in entry:
        raise ValueError("entry missing required field: last_heartbeat_ts")
    last_hb = entry["last_heartbeat_ts"]
    _require_number("last_heartbeat_ts", last_hb, allow_none=True)
    if last_hb is not None and last_hb > now_ts:
        raise ValueError("last_heartbeat_ts cannot be in the future")

    # ever_progressed
    if "ever_progressed" not in entry:
        raise ValueError("entry missing required field: ever_progressed")
    ep = entry["ever_progressed"]
    if not isinstance(ep, bool):
        raise ValueError("ever_progressed must be a bool")

    # deadline_ts (optional)
    if "deadline_ts" in entry:
        deadline = entry["deadline_ts"]
        _require_number("deadline_ts", deadline, allow_none=True)
        if deadline is not None:
            if deadline < claimed_ts:
                raise ValueError("deadline_ts cannot be earlier than claimed_ts")
            # deadline can be in the past (that triggers black grade) - no further check

# --------------------------------------------------------------------------- #
# Core grading logic
# --------------------------------------------------------------------------- #

def grade_entry(
    entry: Mapping[str, Any],
    now_ts: float,
    config: Optional[Mapping[str, int]] = None,
) -> GradedEntry:
    """
    Grade a single ledger entry.

    Returns a dict with keys:
        - task_id
        - grade: one of 'ok', 'yellow', 'red', 'black'
        - kind: 'never_progressed' or 'stalled_after_progress'
        - staleness_seconds: int (difference in seconds)
        - reason: short textual explanation
    """
    cfg = config_from_dict(config or {})
    _require_number("now_ts", now_ts)
    _validate_entry(entry, now_ts)

    task_id: str = entry["task_id"]  # type: ignore[assignment]
    claimed_ts: float = entry["claimed_ts"]  # type: ignore[assignment]
    last_hb: Optional[float] = entry["last_heartbeat_ts"]  # type: ignore[assignment]
    ever_progressed: bool = entry["ever_progressed"]  # type: ignore[assignment]
    deadline_ts: Optional[float] = entry.get("deadline_ts", None)  # type: ignore[assignment]

    # Kind classification
    kind = "never_progressed" if not ever_progressed else "stalled_after_progress"

    # Deadline overrides everything
    if deadline_ts is not None and now_ts > deadline_ts:
        grade = "black"
        reason = "deadline passed"
        staleness_seconds = int(now_ts - (last_hb if last_hb is not None else claimed_ts))
        return {
            "task_id": task_id,
            "grade": grade,
            "kind": kind,
            "staleness_seconds": staleness_seconds,
            "reason": reason,
        }

    # Compute staleness
    reference_ts = last_hb if last_hb is not None else claimed_ts
    staleness = now_ts - reference_ts
    staleness_seconds = int(staleness)

    yellow = cfg["yellow_seconds"]
    red = cfg["red_seconds"]

    if staleness < yellow:
        grade = "ok"
        reason = "within ok threshold"
    elif yellow <= staleness < red:
        grade = "yellow"
        reason = "stale beyond yellow threshold"
    else:
        grade = "red"
        reason = "stale beyond red threshold"

    return {
        "task_id": task_id,
        "grade": grade,
        "kind": kind,
        "staleness_seconds": staleness_seconds,
        "reason": reason,
    }

def grade_ledger(
    entries: List[Mapping[str, Any]],
    now_ts: float,
    config: Optional[Mapping[str, int]] = None,
) -> LedgerResult:
    """
    Grade a full ledger.

    Returns a dict with:
        - verdict: 'ok', 'yellow', 'red', 'black', or 'empty'
        - counts: mapping of grade -> count (includes 'ok')
        - entries: list of per-entry grading results
        - total: total number of entries
        - note: present only when ledger is empty
    """
    # Validate shared inputs first so empty and non-empty ledgers follow
    # the same interface contract (an empty ledger with a bad now_ts or
    # config must fail, not silently report 'empty').
    _require_number("now_ts", now_ts)
    config_from_dict(config or {})

    if not entries:
        return {
            "verdict": "empty",
            "counts": {"ok": 0, "yellow": 0, "red": 0, "black": 0},
            "entries": [],
            "total": 0,
            "note": "empty ledger is not success",
        }

    # Duplicate detection (grade_entry validates each entry, including
    # task_id presence, so a missing task_id reports as a missing field,
    # not as a duplicate of None).
    seen = set()
    graded: List[GradedEntry] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            raise ValueError("each ledger entry must be a mapping")
        task_id = entry.get("task_id")
        # Check hashability/type before any set operation: an unhashable
        # task_id (list/dict) must raise ValueError, not TypeError.
        if not isinstance(task_id, str) or not task_id:
            raise ValueError("task_id must be a non-empty string")
        if task_id in seen:
            raise ValueError(f"duplicate task_id found: {task_id}")
        seen.add(task_id)
        graded.append(grade_entry(entry, now_ts, config))

    # Count grades
    counts = {"ok": 0, "yellow": 0, "red": 0, "black": 0}
    for g in graded:
        counts[g["grade"]] += 1

    # Determine verdict
    if counts["black"] > 0:
        verdict = "black"
    elif counts["red"] > 0:
        verdict = "red"
    elif counts["yellow"] > 0:
        verdict = "yellow"
    else:
        verdict = "ok"

    return {
        "verdict": verdict,
        "counts": counts,
        "entries": graded,
        "total": len(graded),
    }

def summarize(result: LedgerResult) -> str:
    """
    Produce a one-line human readable summary of a ledger result.

    Example:
        '3 ok, 2 yellow, 1 red, 0 black of 6 tasks (verdict: red)'

    For an empty ledger:
        'empty ledger: 0 tasks, no verdict'
    """
    if result.get("verdict") == "empty":
        return "empty ledger: 0 tasks, no verdict"

    counts = result["counts"]
    total = result["total"]
    verdict = result["verdict"]
    parts = [
        f"{counts['ok']} ok",
        f"{counts['yellow']} yellow",
        f"{counts['red']} red",
        f"{counts['black']} black",
    ]
    summary = ", ".join(parts) + f" of {total} tasks (verdict: {verdict})"
    return summary
