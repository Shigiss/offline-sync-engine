import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from inbox import Collision, open_inbox
from reconcile import Decision, Finish


HOLD = datetime(2026, 1, 15, 10, 5, tzinfo=timezone.utc)
UPLOAD = HOLD.replace(hour=14, minute=0)
EARLY = Finish(HOLD - timedelta(minutes=3), 60)
LATE = Finish(HOLD + timedelta(minutes=3), 60)


class WindowTests(unittest.TestCase):
    def test_strict_order_uses_both_ends(self):
        for offset, expected in [
            (-61, Decision.ACCEPT),
            (-60, Decision.OVERLAP),
            (0, Decision.OVERLAP),
            (60, Decision.OVERLAP),
            (61, Decision.CONFLICT),
        ]:
            with self.subTest(offset=offset):
                f = Finish(HOLD + timedelta(seconds=offset), 60)
                self.assertEqual(f.compare(HOLD, UPLOAD), expected)

    def test_exact_tie_is_not_proof_of_order(self):
        self.assertEqual(Finish(HOLD, 0).compare(HOLD, UPLOAD), Decision.OVERLAP)

    def test_late_upload_does_not_override_a_pre_hold_finish(self):
        self.assertEqual(EARLY.compare(HOLD, UPLOAD), Decision.ACCEPT)

    def test_uncertainty_can_only_weaken_a_strict_decision(self):
        for skew in range(-120, 121, 5):
            stamp = HOLD + timedelta(seconds=skew)
            outcomes = [Finish(stamp, e).compare(HOLD, UPLOAD) for e in range(0, 130, 10)]
            first_review = outcomes.index(Decision.OVERLAP)
            self.assertTrue(all(v == Decision.OVERLAP for v in outcomes[first_review:]))

    def test_timestamps_require_offsets_and_error_is_nonnegative(self):
        with self.assertRaises(ValueError):
            Finish(HOLD.replace(tzinfo=None), 5)
        for error in (-1, 1.5, True, 10**20):
            with self.subTest(error=error), self.assertRaises(ValueError):
                Finish(HOLD, error)


class SyncTests(unittest.TestCase):
    def setUp(self):
        context = open_inbox()
        self.inbox = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)

    def test_late_hold_reconciles_without_resending_report(self):
        self.inbox.report("A", "job", EARLY, UPLOAD)
        self.assertEqual(self.inbox.decide("job"), Decision.WAIT_HOLD)
        self.inbox.hold("job", HOLD)
        self.assertEqual(self.inbox.decide("job"), Decision.ACCEPT)

    def test_hold_first_and_out_of_order_delivery(self):
        self.inbox.hold("job", HOLD)
        self.assertEqual(self.inbox.decide("job"), Decision.WAIT_REPORT)
        self.inbox.report("A", "job", LATE, UPLOAD)
        self.assertEqual(self.inbox.decide("job"), Decision.CONFLICT)

    def test_equivalent_offsets_and_retry_receipt(self):
        local = timezone(timedelta(hours=2))
        self.assertTrue(self.inbox.hold("job", HOLD))
        self.assertFalse(self.inbox.hold("job", HOLD.astimezone(local)))
        self.assertTrue(self.inbox.report("A", "job", LATE, HOLD))
        same = Finish(LATE.recorded_at.astimezone(local), 60)
        self.assertFalse(self.inbox.report("A", "job", same, UPLOAD))
        self.assertEqual(self.inbox.decide("job"), Decision.INVALID_CLOCK)

    def test_collisions_preserve_original_evidence(self):
        self.inbox.hold("job", HOLD)
        self.inbox.report("A", "job", EARLY, UPLOAD)
        with self.assertRaises(Collision):
            self.inbox.hold("job", UPLOAD)
        for job, replacement in [("job", LATE), ("other", EARLY)]:
            with self.assertRaises(Collision):
                self.inbox.report("A", job, replacement, UPLOAD)
        self.assertEqual(self.inbox.decide("job"), Decision.ACCEPT)
        self.assertEqual(self.inbox.decide("other"), Decision.WAIT_REPORT)

    def test_distinct_devices_with_identical_evidence_agree(self):
        self.inbox.hold("job", HOLD)
        for key in ["A", "B"]:
            self.inbox.report(key, "job", EARLY, UPLOAD)
        self.assertEqual(self.inbox.decide("job"), Decision.ACCEPT)

    def test_disagreement_is_independent_of_arrival_order(self):
        for job, reports in [("one", [EARLY, LATE]), ("two", [LATE, EARLY])]:
            self.inbox.hold(job, HOLD)
            for index, report in enumerate(reports):
                self.inbox.report(f"{job}/{index}", job, report, UPLOAD)
            self.assertEqual(self.inbox.decide(job), Decision.DISAGREEMENT)

    def test_conflicting_reports_take_priority_even_before_the_hold_arrives(self):
        self.inbox.report("A", "job", EARLY, UPLOAD)
        self.inbox.report("B", "job", LATE, UPLOAD)
        self.assertEqual(self.inbox.decide("job"), Decision.DISAGREEMENT)
        self.inbox.hold("job", HOLD)
        self.assertEqual(self.inbox.decide("job"), Decision.DISAGREEMENT)

    def test_repeated_wall_time_with_distinct_offsets_is_not_a_retry(self):
        # A local 03:30 occurs twice when a clock falls back by one hour.
        first = Finish(datetime.fromisoformat("2026-10-25T03:30:00+03:00"), 0)
        second = Finish(datetime.fromisoformat("2026-10-25T03:30:00+02:00"), 0)
        hold = datetime.fromisoformat("2026-10-25T01:00:00+00:00")
        upload = hold + timedelta(hours=2)
        self.inbox.hold("job", hold)
        self.inbox.report("A", "job", first, upload)
        with self.assertRaises(Collision):
            self.inbox.report("A", "job", second, upload)
        self.assertEqual(self.inbox.decide("job"), Decision.ACCEPT)
        self.inbox.report("B", "job", second, upload)
        self.assertEqual(self.inbox.decide("job"), Decision.DISAGREEMENT)

    def test_reconnect_cannot_erase_a_second_devices_evidence(self):
        self.inbox.hold("job", HOLD)
        self.inbox.report("A", "job", EARLY, UPLOAD)
        self.assertEqual(self.inbox.decide("job"), Decision.ACCEPT)
        self.inbox.report("B", "job", LATE, UPLOAD + timedelta(minutes=5))
        self.assertFalse(self.inbox.report("A", "job", EARLY, UPLOAD + timedelta(hours=1)))
        self.assertEqual(self.inbox.decide("job"), Decision.DISAGREEMENT)

    def test_concurrent_retries_and_restart(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "inbox.db"
            with open_inbox(path) as inbox:
                inbox.hold("job", HOLD)

            def deliver(_):
                with open_inbox(path) as connection:
                    return connection.report("A", "job", EARLY, UPLOAD)

            with ThreadPoolExecutor(max_workers=4) as pool:
                self.assertEqual(sum(pool.map(deliver, range(16))), 1)
            with open_inbox(path) as reopened:
                self.assertFalse(reopened.report("A", "job", EARLY, UPLOAD))
                self.assertEqual(reopened.decide("job"), Decision.ACCEPT)

    def test_blank_keys_are_rejected(self):
        with self.assertRaises(ValueError):
            self.inbox.report(" ", "job", EARLY, UPLOAD)
