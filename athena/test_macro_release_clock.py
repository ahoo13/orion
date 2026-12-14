from dataclasses import replace
from datetime import datetime, timedelta, timezone
import unittest
from zoneinfo import ZoneInfo
from macro_release_clock import DEC10_RELEASES, as_utc, close_available, cluster_releases


class MacroReleaseClockTests(unittest.TestCase):
    event = datetime(2026, 12, 10, 13, 30, tzinfo=timezone.utc)

    def test_real_reports_share_minute_but_not_identity(self):
        out = cluster_releases(DEC10_RELEASES)
        self.assertEqual(list(out), [self.event])
        self.assertEqual(len({r.release_id for r in out[self.event]}), 3)
        self.assertTrue(all(not r.actual_available(self.event + timedelta(days=1)) for r in out[self.event]))

    def test_synthetic_late_receipt(self):
        later = self.event + timedelta(minutes=2)
        release = replace(DEC10_RELEASES[0], first_verified_read=later)
        self.assertFalse(release.actual_available(later - timedelta(microseconds=1)))
        self.assertTrue(release.actual_available(later))

    def test_synthetic_early_response_still_waits_for_embargo(self):
        early = self.event - timedelta(seconds=5)
        release = replace(DEC10_RELEASES[0], first_verified_read=early)
        self.assertFalse(release.actual_available(early))
        self.assertTrue(release.actual_available(self.event))

    def test_pre_event_bar_is_closed_at_event_but_current_bar_is_not(self):
        prev = self.event - timedelta(minutes=5)
        self.assertTrue(close_available(prev, self.event))
        self.assertFalse(close_available(self.event, self.event + timedelta(minutes=5, microseconds=-1)))
        self.assertTrue(close_available(self.event, self.event + timedelta(minutes=5)))

    def test_summer_offset_and_bad_timestamps(self):
        summer = datetime(2026, 7, 1, 8, 30, tzinfo=ZoneInfo("America/New_York"))
        self.assertEqual(as_utc(summer).hour, 12)
        with self.assertRaises(ValueError):
            as_utc(datetime(2026, 7, 1, 8, 30))
        with self.assertRaises(ValueError):
            close_available(self.event + timedelta(seconds=1), self.event)
        with self.assertRaises(ValueError):
            cluster_releases((DEC10_RELEASES[0], DEC10_RELEASES[0]))
