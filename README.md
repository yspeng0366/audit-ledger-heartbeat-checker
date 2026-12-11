# audit-ledger-heartbeat-checker

A **pure-function**, offline utility for grading a snapshot of a delegation/audit
ledger based on heartbeat staleness.  It does **not** poll, send reminders,
or run any network activity - simply call the provided functions with a list
of entries and the current epoch timestamp.

## What it is **not**

* Not a live watchdog that continuously monitors heartbeats.
* Not a reminder system that sends emails, Slack messages, or other alerts.
* Not a background daemon - you invoke the functions manually with the data
  you already have.

## Ledger entry fields

| Field            | Type                           | Required? | Description |
|------------------|--------------------------------|-----------|-------------|
| `task_id`        | `str` (non-empty)              | Yes       | Unique identifier of the task. |
| `claimed_ts`     | `int`/`float` (epoch seconds) | Yes       | When the task was claimed. |
| `last_heartbeat_ts` | `int`/`float` or `None`    | Yes       | Timestamp of the last heartbeat, or `None` if never received. |
| `ever_progressed`| `bool`                         | Yes       | `True` if the task ever made progress, otherwise `False`. |
| `deadline_ts`    | `int`/`float` or `None`        | No (optional) | Absolute deadline; if the current time passes this, the task is graded **black** regardless of heartbeat. |

All timestamps are **epoch seconds** (as used by `time.time()`).  The caller must
supply `now_ts` - the function never calls the clock internally.

## Grading table (default thresholds)

| Grade   | Condition                                                                                              |
|---------|--------------------------------------------------------------------------------------------------------|
| **black** | `deadline_ts` is present **and** `now_ts` > `deadline_ts`.                                            |
| **red**   | Staleness (seconds) `>=` `red_seconds` (default **900** s).                                            |
| **yellow**| Staleness `>=` `yellow_seconds` **and** `<` `red_seconds` (default **300** s <= stale < 900 s).          |
| **ok**    | Staleness `<` `yellow_seconds`.                                                                        |

*Staleness* is calculated as `now_ts - last_heartbeat_ts`; when a task has
never sent a heartbeat (`last_heartbeat_ts` is `None`), staleness is
`now_ts - claimed_ts`. A task that never progressed is reported with kind
`never_progressed`, so "claimed but silent" is distinguishable from
`stalled_after_progress`.

Ordering convention: `last_heartbeat_ts` may be earlier than `claimed_ts`
(for example the task was re-claimed after its last heartbeat); no ordering
is enforced between the two timestamps.

An empty ledger is not success: `grade_ledger([])` returns verdict `empty`
with the note `empty ledger is not success`.

## Usage

```python
from src.heartbeat import grade_ledger, summarize

now = 1700000000
entries = [
    {"task_id": "a", "claimed_ts": now - 60,
     "last_heartbeat_ts": now - 30, "ever_progressed": True,
     "deadline_ts": now + 3600},
    {"task_id": "b", "claimed_ts": now - 600,
     "last_heartbeat_ts": None, "ever_progressed": False,
     "deadline_ts": now + 3600},
    {"task_id": "c", "claimed_ts": now - 3600,
     "last_heartbeat_ts": now - 3600, "ever_progressed": True,
     "deadline_ts": now - 10},
]

result = grade_ledger(entries, now)
print(summarize(result))
# 1 ok, 1 yellow, 0 red, 1 black of 3 tasks (verdict: black)
```

Custom thresholds via `config_from_dict({"yellow_seconds": 120,
"red_seconds": 600})`; `yellow_seconds` must be smaller than
`red_seconds`, otherwise `ValueError`.

## Tests

```sh
python3 -m unittest discover -s tests
# 49 tests, all passing
```
