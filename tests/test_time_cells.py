from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scraper"))

import time_cells as tc  # noqa: E402


def cells_of(day: int, start: str, end: str) -> set[tuple[int, int]]:
    """The cells sugang's 수업교시 filter matches for one meeting."""
    a = int(start[:2]) * 60 + int(start[3:])
    b = int(end[:2]) * 60 + int(end[3:])
    return {(day, c) for c in range(a, b, 60) if c + tc.CELL_MINUTES <= b}


def times(slots: list[dict]) -> list[tuple[int, str, str]]:
    return [(s["day_index"], s["start_time"], s["end_time"]) for s in slots]


class CellFilterTests(unittest.TestCase):
    def test_codes_match_sugang_form(self) -> None:
        self.assertEqual(tc.cell_filter(0, 11 * 60)["srchOpenSbjtTm"], "C0120000021100")
        self.assertEqual(tc.cell_filter(5, 9 * 60 + 30)["srchOpenSbjtTm"], "C0120000070930")


class SlotsForTests(unittest.TestCase):
    def check(self, meetings, hours):
        cells = set().union(*(cells_of(*m) for m in meetings))
        self.assertEqual(times(tc.slots_for(cells, hours)), sorted(meetings))

    def test_two_period_meetings(self) -> None:
        # F37.202(001) 2026 2학기: 화·목 16:00-17:50, 강의+실습 4
        self.check([(1, "16:00", "17:50"), (3, "16:00", "17:50")], 4.0)

    def test_75_minute_meetings_from_weekly_hours(self) -> None:
        self.check([(0, "11:00", "12:15"), (2, "11:00", "12:15")], 3.0)

    def test_50_minute_meetings(self) -> None:
        self.check([(0, "09:00", "09:50"), (2, "09:00", "09:50"), (4, "09:00", "09:50")], 3.0)

    def test_half_hour_grid(self) -> None:
        self.check([(1, "09:30", "12:20")], 3.0)

    def test_single_165_minute_meeting(self) -> None:
        self.check([(3, "14:00", "16:45")], 3.0)

    def test_rooms_stay_empty(self) -> None:
        slots = tc.slots_for(cells_of(0, "11:00", "12:15"), 1.5)
        self.assertEqual([s["room"] for s in slots], [""])


class FillMissingTests(unittest.TestCase):
    def test_excel_times_win_and_unknown_classes_stay_empty(self) -> None:
        excel_slot = {"day_index": 0, "period": 1, "start_time": "09:00",
                      "end_time": "10:15", "room": "1-101"}
        recs = [{"sbjt_cd": "A", "lt_no": "001", "slots": [excel_slot]},
                {"sbjt_cd": "B", "lt_no": "001", "slots": []},
                {"sbjt_cd": "C", "lt_no": "001", "slots": []}]
        found = {("A", "001"): cells_of(4, "13:00", "14:50"),
                 ("B", "001"): cells_of(1, "14:00", "15:50")}
        filled = tc.fill_missing(recs, found, {("B", "001"): 2.0})
        self.assertEqual(filled, 1)
        self.assertEqual(recs[0]["slots"], [excel_slot])
        self.assertEqual(times(recs[1]["slots"]), [(1, "14:00", "15:50")])
        self.assertEqual(recs[2]["slots"], [])

    def test_sweep_collects_every_cell_a_class_matches(self) -> None:
        def fetch(_client, _year, _term, extra):
            return extra["srchOpenSbjtTm"].encode()

        def parse(content, _year, _term):
            hits = {"C0120000031600", "C0120000031700"}
            return [{"sbjt_cd": "F37.202", "lt_no": "001"}] if content.decode() in hits else []

        found = tc.sweep(None, "2027", "U000200001U000300001", fetch=fetch, parse=parse)
        self.assertEqual(found, {("F37.202", "001"): {(1, 960), (1, 1020)}})


if __name__ == "__main__":
    unittest.main()
