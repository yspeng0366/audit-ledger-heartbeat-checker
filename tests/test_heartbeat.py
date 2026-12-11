import sys
import unittest
from pathlib import Path

# Ensure the repository root is on sys.path regardless of where tests are run.
repo_root = Path(__file__).resolve().parents[1]
if str(repo_root) not in sys.path:
    sys.path.insert(0, str(repo_root))

from src.heartbeat import (
    grade_entry,
    grade_ledger,
    summarize,
    config_from_dict,
)

class TestHeartbeat(unittest.TestCase):
    def setUp(self):
        self.now = 1_000_000.0  # deterministic reference point

    # ------------------------------------------------------------------- #
    # Configuration validation
    # ------------------------------------------------------------------- #
    def test_config_defaults(self):
        cfg = config_from_dict({})
        self.assertEqual(cfg["yellow_seconds"], 300)
        self.assertEqual(cfg["red_seconds"], 900)

    def test_config_custom(self):
        cfg = config_from_dict({"yellow_seconds": 100, "red_seconds": 200})
        self.assertEqual(cfg["yellow_seconds"], 100)
        self.assertEqual(cfg["red_seconds"], 200)

    def test_config_invalid_types(self):
        with self.assertRaises(ValueError):
            config_from_dict({"yellow_seconds": "a"})
        with self.assertRaises(ValueError):
            config_from_dict({"red_seconds": -5})
        # bool is a subclass of int in Python; it must not pass as a number
        with self.assertRaises(ValueError):
            config_from_dict({"yellow_seconds": True})
        with self.assertRaises(ValueError):
            config_from_dict({"red_seconds": False})

    def test_bool_timestamp_rejected(self):
        with self.assertRaises(ValueError):
            grade_entry(self._base_entry(claimed_ts=True), self.now)
        with self.assertRaises(ValueError):
            grade_entry(self._base_entry(last_heartbeat_ts=False), self.now)

    def test_invalid_now_ts(self):
        import math
        with self.assertRaises(ValueError):
            grade_entry(self._base_entry(), math.nan)
        with self.assertRaises(ValueError):
            grade_entry(self._base_entry(), -1)

    def test_config_order(self):
        with self.assertRaises(ValueError):
            config_from_dict({"yellow_seconds": 500, "red_seconds": 400})

    # ------------------------------------------------------------------- #
    # grade_entry basic thresholds
    # ------------------------------------------------------------------- #
    def _base_entry(self, **overrides):
        entry = {
            "task_id": "t1",
            "claimed_ts": self.now - 600,
            "last_heartbeat_ts": self.now - 600,
            "ever_progressed": True,
        }
        entry.update(overrides)
        return entry

    def test_ok_grade(self):
        e = self._base_entry(last_heartbeat_ts=self.now - 100)
        res = grade_entry(e, self.now)
        self.assertEqual(res["grade"], "ok")
        self.assertEqual(res["kind"], "stalled_after_progress")

    def test_yellow_boundary(self):
        e = self._base_entry(last_heartbeat_ts=self.now - 300)  # exactly yellow_seconds
        res = grade_entry(e, self.now)
        self.assertEqual(res["grade"], "yellow")
        self.assertIn("yellow", res["reason"])

    def test_red_boundary(self):
        e = self._base_entry(last_heartbeat_ts=self.now - 900)  # exactly red_seconds
        res = grade_entry(e, self.now)
        self.assertEqual(res["grade"], "red")
        self.assertIn("red", res["reason"])

    def test_black_deadline_overrides(self):
        e = self._base_entry(
            last_heartbeat_ts=self.now - 1000,
            deadline_ts=self.now - 1,
        )
        res = grade_entry(e, self.now)
        self.assertEqual(res["grade"], "black")
        self.assertEqual(res["reason"], "deadline passed")

    # ------------------------------------------------------------------- #
    # kind classification
    # ------------------------------------------------------------------- #
    def test_kind_never_progressed(self):
        e = self._base_entry(ever_progressed=False, last_heartbeat_ts=self.now - 400)
        res = grade_entry(e, self.now)
        self.assertEqual(res["kind"], "never_progressed")
        self.assertEqual(res["grade"], "yellow")

    # ------------------------------------------------------------------- #
    # Missing last_heartbeat falls back to claimed_ts
    # ------------------------------------------------------------------- #
    def test_fallback_to_claimed_ts(self):
        e = self._base_entry(last_heartbeat_ts=None, claimed_ts=self.now - 350)
        res = grade_entry(e, self.now)
        self.assertEqual(res["grade"], "yellow")

    # ------------------------------------------------------------------- #
    # Ledger grading and verdict logic
    # ------------------------------------------------------------------- #
    def test_ledger_all_ok(self):
        entries = [
            self._base_entry(task_id="a", last_heartbeat_ts=self.now - 50),
            self._base_entry(task_id="b", last_heartbeat_ts=self.now - 100),
        ]
        result = grade_ledger(entries, self.now)
        self.assertEqual(result["verdict"], "ok")
        self.assertEqual(result["counts"]["ok"], 2)
        self.assertEqual(result["total"], 2)

    def test_ledger_mixed_verdicts(self):
        entries = [
            self._base_entry(task_id="a", last_heartbeat_ts=self.now - 50),   # ok
            self._base_entry(task_id="b", last_heartbeat_ts=self.now - 400),  # yellow
            self._base_entry(task_id="c", last_heartbeat_ts=self.now - 1000), # red
        ]
        result = grade_ledger(entries, self.now)
        self.assertEqual(result["verdict"], "red")
        self.assertEqual(result["counts"]["ok"], 1)
        self.assertEqual(result["counts"]["yellow"], 1)
        self.assertEqual(result["counts"]["red"], 1)

    def test_ledger_black_overrides(self):
        entries = [
            self._base_entry(task_id="a", last_heartbeat_ts=self.now - 50),
            self._base_entry(task_id="b", deadline_ts=self.now - 10),  # black
            self._base_entry(task_id="c", last_heartbeat_ts=self.now - 1000),
        ]
        result = grade_ledger(entries, self.now)
        self.assertEqual(result["verdict"], "black")
        self.assertEqual(result["counts"]["black"], 1)

    def test_ledger_empty(self):
        result = grade_ledger([], self.now)
        self.assertEqual(result["verdict"], "empty")
        self.assertEqual(result["total"], 0)
        self.assertIn("note", result)

    # ------------------------------------------------------------------- #
    # Duplicate task_id detection
    # ------------------------------------------------------------------- #
    def test_duplicate_task_id(self):
        entries = [
            self._base_entry(task_id="dup"),
            self._base_entry(task_id="dup"),
        ]
        with self.assertRaises(ValueError) as ctx:
            grade_ledger(entries, self.now)
        self.assertIn("duplicate task_id", str(ctx.exception))

    # ------------------------------------------------------------------- #
    # Validation errors for grade_entry
    # ------------------------------------------------------------------- #
    def test_missing_task_id(self):
        entry = self._base_entry()
        del entry["task_id"]
        with self.assertRaises(ValueError):
            grade_entry(entry, self.now)

    def test_empty_task_id(self):
        entry = self._base_entry(task_id="")
        with self.assertRaises(ValueError):
            grade_entry(entry, self.now)

    def test_invalid_claimed_ts(self):
        entry = self._base_entry(claimed_ts="bad")
        with self.assertRaises(ValueError):
            grade_entry(entry, self.now)

    def test_future_claimed_ts(self):
        entry = self._base_entry(claimed_ts=self.now + 10)
        with self.assertRaises(ValueError):
            grade_entry(entry, self.now)

    def test_invalid_last_heartbeat(self):
        entry = self._base_entry(last_heartbeat_ts="bad")
        with self.assertRaises(ValueError):
            grade_entry(entry, self.now)

    def test_future_last_heartbeat(self):
        entry = self._base_entry(last_heartbeat_ts=self.now + 5)
        with self.assertRaises(ValueError):
            grade_entry(entry, self.now)

    def test_invalid_ever_progressed(self):
        entry = self._base_entry(ever_progressed=0)  # int, not bool
        with self.assertRaises(ValueError):
            grade_entry(entry, self.now)

    def test_invalid_deadline(self):
        entry = self._base_entry(deadline_ts="bad")
        with self.assertRaises(ValueError):
            grade_entry(entry, self.now)

    def test_deadline_before_claimed(self):
        entry = self._base_entry(claimed_ts=self.now - 100, deadline_ts=self.now - 200)
        with self.assertRaises(ValueError):
            grade_entry(entry, self.now)

    def test_negative_timestamps(self):
        entry = self._base_entry(claimed_ts=-5)
        with self.assertRaises(ValueError):
            grade_entry(entry, self.now)

    def test_nan_timestamp(self):
        entry = self._base_entry(claimed_ts=float('nan'))
        with self.assertRaises(ValueError):
            grade_entry(entry, self.now)

    def test_inf_timestamp(self):
        entry = self._base_entry(claimed_ts=float('inf'))
        with self.assertRaises(ValueError):
            grade_entry(entry, self.now)

    # ------------------------------------------------------------------- #
    # summarize output
    # ------------------------------------------------------------------- #
    def test_summarize_nonempty(self):
        entries = [
            self._base_entry(task_id="a", last_heartbeat_ts=self.now - 50),
            self._base_entry(task_id="b", last_heartbeat_ts=self.now - 400),
        ]
        result = grade_ledger(entries, self.now)
        s = summarize(result)
        self.assertIn("1 ok", s)
        self.assertIn("1 yellow", s)
        self.assertIn("(verdict: yellow)", s)

    def test_summarize_empty(self):
        result = grade_ledger([], self.now)
        s = summarize(result)
        self.assertEqual(s, "empty ledger: 0 tasks, no verdict")

if __name__ == "__main__":
    unittest.main()
