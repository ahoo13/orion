from datetime import date, datetime
from decimal import Decimal
import json
import subprocess
import sys
import unittest

from nca_macro_replay import SAMPLE, Vintage, replay_as_of


class MacroReplayTest(unittest.TestCase):
    def test_real_archive_boundaries(self):
        for stamp, expected in (
            ("2026-12-02T20:00:00Z", None),
            ("2026-12-03T05:00:00Z", "5.06"),
            ("2026-12-04T12:00:00Z", "5.07"),
            ("2026-12-05T04:59:59Z", "5.07"),
            ("2026-12-05T05:00:00Z", "5.08"),
            ("2026-12-06T12:00:00Z", "5.08"),
            ("2026-12-07T23:59:00Z", "5.08"),
            ("2026-12-08T05:00:00Z", "5.01"),
        ):
            with self.subTest(stamp=stamp):
                row = replay_as_of(datetime.fromisoformat(stamp), SAMPLE)
                self.assertEqual(row.percent if row else None, Decimal(expected) if expected else None)

    def test_revision_does_not_replace_future_or_newer_observation(self):
        revision = Vintage(date(2026, 12, 3), date(2026, 12, 8), Decimal("5.09"))
        at = datetime.fromisoformat("2026-12-08T12:00:00Z")
        self.assertEqual(replay_as_of(at, (*SAMPLE[:3], revision)), SAMPLE[2])
        later = datetime.fromisoformat("2026-12-09T12:00:00Z")
        self.assertEqual(replay_as_of(later, (*SAMPLE[:3], revision)), revision)
        self.assertEqual(replay_as_of(later, (*SAMPLE, revision)), SAMPLE[3])

    def test_rejects_ambiguous_time_and_conflict(self):
        with self.assertRaises(ValueError):
            replay_as_of(datetime(2026, 12, 8), SAMPLE)
        conflicting = Vintage(date(2026, 12, 4), date(2026, 12, 7), Decimal("9"))
        with self.assertRaises(ValueError):
            replay_as_of(datetime.fromisoformat("2026-12-08T12:00:00Z"), (*SAMPLE, conflicting))

    def test_cli_reports_provenance_without_claiming_intraday_or_signal(self):
        output = subprocess.check_output(
            [sys.executable, "nca_macro_replay.py", "2026-12-06T12:00:00Z"], text=True
        )
        payload = json.loads(output)
        self.assertEqual(payload["percent"], "5.08")
        self.assertEqual(payload["observation_date"], "2026-12-03")
        self.assertEqual(payload["vintage_date"], "2026-12-04")
        self.assertEqual(payload["vintage_precision"], "day")
        self.assertIsNone(payload["exact_release_time"])
        self.assertIsNone(payload["first_receipt_utc"])
        self.assertFalse(payload["signal_allowed"])
