from __future__ import annotations

import os
import unittest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from unittest.mock import patch

from scraper import crawl, windows
from scraper.sync_counts import main as sync_main, staleness_warning


SEOUL = {"COLLECTION_TIMEZONE": "Asia/Seoul"}


def _at(hour: int, minute: int, day: int = 15) -> datetime:
    """A UTC instant; Asia/Seoul is +9, so callers pass Seoul-relative values
    through _seoul() instead when the local clock matters."""
    return datetime(2026, 9, day, hour, minute, tzinfo=timezone.utc)


def _seoul(hour: int, minute: int, day: int = 15) -> datetime:
    return _at(hour - 9, minute, day)


class WindowArithmeticTests(unittest.TestCase):
    def test_single_day_and_range_windows(self) -> None:
        spec = "2026-08-07,2026-09-08..2026-10-20"
        self.assertTrue(windows.in_windows(spec, "2026-08-07"))
        self.assertTrue(windows.in_windows(spec, "2026-09-08"))
        self.assertTrue(windows.in_windows(spec, "2026-10-20"))
        self.assertFalse(windows.in_windows(spec, "2026-08-08"))
        self.assertFalse(windows.in_windows(spec, "2026-10-21"))
        self.assertFalse(windows.in_windows("", "2026-09-08"))

    def test_hour_slot_opens_only_at_the_top_of_the_hour(self) -> None:
        with patch.dict(os.environ, SEOUL, clear=False):
            self.assertTrue(windows.hour_slot_open(_seoul(14, 3)))
            self.assertTrue(windows.hour_slot_open(_seoul(14, 9)))
            self.assertFalse(windows.hour_slot_open(_seoul(14, 13)))
            self.assertFalse(windows.hour_slot_open(_seoul(14, 53)))

    def test_today_uses_the_collection_timezone(self) -> None:
        instant = datetime(2026, 9, 14, 15, 30, tzinfo=timezone.utc)  # 09-15 KST
        with patch.dict(os.environ, SEOUL, clear=False):
            self.assertEqual(windows.today_iso(instant), "2026-09-15")


class SlowWindowSamplingTests(unittest.TestCase):
    ENV = dict(SEOUL, CART_WINDOWS="2026-08-04",
               ENROLL_WINDOWS="2026-09-01..2026-09-09",
               ENROLL_SLOW_WINDOWS="2026-09-08..2026-10-20")

    def test_slow_window_samples_once_an_hour(self) -> None:
        # an explicitly narrowed slot thins the cadence; the default (60)
        # keeps the gate open all hour — see SlowSlotDefaultTests
        env = dict(self.ENV, ENROLL_SLOW_SLOT_MINUTES="10")
        with patch.dict(os.environ, env, clear=False), \
             patch.object(crawl.windows, "today_iso", return_value="2026-09-15"):
            gate = crawl.windows.sample_windows
            self.assertTrue(gate(_seoul(14, 3))["collect_enrolled"])
            self.assertFalse(gate(_seoul(14, 33))["collect_enrolled"])

    def test_slow_window_feeds_the_enrollment_switch(self) -> None:
        with patch.dict(os.environ, self.ENV, clear=False), \
             patch.object(crawl.windows, "today_iso", return_value="2026-09-15"), \
             patch.object(crawl.windows, "hour_slot_open", return_value=True):
            self.assertTrue(crawl.windows.sample_windows()["collect_enrolled"])
        with patch.dict(os.environ, self.ENV, clear=False), \
             patch.object(crawl.windows, "today_iso", return_value="2026-09-15"), \
             patch.object(crawl.windows, "hour_slot_open", return_value=False):
            self.assertFalse(crawl.windows.sample_windows()["collect_enrolled"])

    def test_fast_window_day_ignores_the_hourly_slot(self) -> None:
        with patch.dict(os.environ, self.ENV, clear=False), \
             patch.object(crawl.windows, "today_iso", return_value="2026-09-08"), \
             patch.object(crawl.windows, "hour_slot_open", return_value=False):
            self.assertTrue(crawl.windows.sample_windows()["collect_enrolled"])

    def test_outside_every_window_nothing_is_collected(self) -> None:
        with patch.dict(os.environ, self.ENV, clear=False), \
             patch.object(crawl.windows, "today_iso", return_value="2026-10-21"):
            options = crawl.windows.sample_windows()
        self.assertFalse(options["collect_enrolled"])
        self.assertFalse(options["collect_cart"])


class StalenessWarningTests(unittest.TestCase):
    ENV = dict(SEOUL, CART_WINDOWS="", ENROLL_WINDOWS="2026-09-15",
               ENROLL_SLOW_WINDOWS="")

    def test_silent_outside_every_window(self) -> None:
        env = dict(self.ENV, ENROLL_WINDOWS="2026-09-01")
        with patch.dict(os.environ, env, clear=False):
            self.assertIsNone(staleness_warning("2026-09-01T09:00:00",
                                                _seoul(14, 0)))

    def test_silent_while_samples_are_fresh(self) -> None:
        with patch.dict(os.environ, self.ENV, clear=False):
            self.assertIsNone(staleness_warning("2026-09-15T13:40:00",
                                                _seoul(14, 0)))

    def test_warns_when_a_fast_window_goes_quiet(self) -> None:
        with patch.dict(os.environ, self.ENV, clear=False):
            warning = staleness_warning("2026-09-15T11:00:00", _seoul(14, 0))
        self.assertIsNotNone(warning)
        self.assertIn("180 minutes old", warning)

    def test_slow_window_tolerates_an_hourly_cadence(self) -> None:
        env = dict(self.ENV, ENROLL_WINDOWS="",
                   ENROLL_SLOW_WINDOWS="2026-09-08..2026-10-20")
        with patch.dict(os.environ, env, clear=False):
            self.assertIsNone(staleness_warning("2026-09-15T12:40:00",
                                                _seoul(14, 0)))
            self.assertIsNotNone(staleness_warning("2026-09-15T09:00:00",
                                                   _seoul(14, 0)))

    def test_warns_when_a_window_has_no_samples_at_all(self) -> None:
        with patch.dict(os.environ, self.ENV, clear=False):
            self.assertIn("no samples exist yet",
                          staleness_warning(None, _seoul(14, 0)))


class StaleExitCodeTests(unittest.TestCase):
    def test_fail_if_stale_reports_a_distinct_exit_code(self) -> None:
        # "today" in the collection timezone: a host in UTC is a day behind
        # Seoul between 00:00 and 09:00 KST (this failed on CI at 02:00 KST)
        with patch.dict(os.environ, SEOUL, clear=False):
            today = windows.today_iso()
        env = dict(SEOUL, CART_WINDOWS="", ENROLL_SLOW_WINDOWS="", ENROLL_WINDOWS=today)
        with patch.dict(os.environ, env, clear=False), \
             patch("scraper.sync_counts.db.connect") as connect, \
             patch("scraper.sync_counts.db.apply_latest_samples",
                   return_value={"ts": "2020-01-01T00:00:00", "updated": 0}):
            connect.return_value.close.return_value = None
            stale = sync_main(["--year", "2026", "--semester", "fall",
                               "--fail-if-stale"])
            warn_only = sync_main(["--year", "2026", "--semester", "fall"])

        self.assertEqual(stale, 3)
        self.assertEqual(warn_only, 0)


if __name__ == "__main__":
    unittest.main()


class RunnerGateParityTests(unittest.TestCase):
    """windows.enrollment_pass_due (the pre-install runner gate) must agree
    with the crawler's own decision, or the runner would skip real passes."""

    CASES = [
        # (env overrides, local day, hour, minute)
        ({}, "2026-09-05", 14, 3),                       # fast window
        ({}, "2026-09-15", 14, 33),                      # slow window, slot 60
        ({"ENROLL_SLOW_SLOT_MINUTES": "10"}, "2026-09-15", 14, 3),
        ({"ENROLL_SLOW_SLOT_MINUTES": "10"}, "2026-09-15", 14, 33),
        ({}, "2026-10-21", 9, 0),                        # after every window
        ({}, "2026-08-04", 9, 0),                        # cart-only day
        ({"ENROLL_WINDOWS": ""}, "2026-09-15", 14, 33),  # unset list: always
    ]

    def test_gate_matches_crawler(self) -> None:
        base = dict(SEOUL, CART_WINDOWS="2026-08-04",
                    ENROLL_WINDOWS="2026-09-01..2026-09-09",
                    ENROLL_SLOW_WINDOWS="2026-09-08..2026-10-20")
        for overrides, day, hour, minute in self.CASES:
            env = dict(base, **overrides)
            y, m, d = map(int, day.split("-"))
            instant = datetime(y, m, d, hour, minute,
                               tzinfo=ZoneInfo("Asia/Seoul"))
            with self.subTest(overrides=overrides, day=day, minute=minute), \
                 patch.dict(os.environ, env, clear=False), \
                 patch.object(crawl.windows, "today_iso", return_value=day), \
                 patch.object(crawl.windows, "now_local",
                              side_effect=lambda now=None, _i=instant: _i):
                crawler = crawl._window_active(collect_cart=False,
                                               collect_enrollment=True)
                gate = windows.enrollment_pass_due(instant)
                self.assertEqual(gate, crawler)

    def test_gate_cli_writes_github_output(self) -> None:
        import tempfile

        with tempfile.NamedTemporaryFile("r+", suffix=".out") as fh, \
             patch.dict(os.environ, dict(SEOUL, ENROLL_WINDOWS="2000-01-01..2099-12-31",
                                         GITHUB_OUTPUT=fh.name), clear=False):
            self.assertEqual(windows.main(["gate"]), 0)
            fh.seek(0)
            self.assertEqual(fh.read(), "active=true\n")
