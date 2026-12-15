"""Meeting times for a term whose Excel and search results do not show them yet.

Before a term's timetable is published, sugang leaves the Excel 수업교시 column
and the search-result schedule empty, yet the 수업교시 search filter
(`srchOpenSbjtTm`) already matches classes. One filtered Excel per (day, cell)
therefore recovers which cells each class occupies.

Cell semantics, checked against 2026 1·2학기 published times (2026-12-16):

* cells start on the hour or the half hour, 07:00-22:30, Monday-Saturday;
* a meeting [start, end) matches cell c when c starts on the meeting's own
  grid (start, start+60, ...) and c + 50 min <= end. 09:30-12:20 matches 09:30,
  10:30, 11:30; 10:00-11:15 matches only 10:00. The server only accepts these
  cell codes: off-grid minutes (11:25) match nothing;
* so the start is exact, the end is known only to within one cell: 11:00-11:50
  and 11:00-12:15 both match the single cell 11:00.

The end comes from the Excel's weekly hours (강의 + 실습, the record's `hours`),
see `meeting_lengths`.
On 2026 1·2학기 this reproduced the published lengths of about 97.7% of classes;
the rest are mixed weeks such as 75/50/75 min where the 50-min day is unknown.
Rooms are not recoverable this way and stay empty.
"""
from __future__ import annotations

try:
    from . import excel, slots
except ImportError:  # pragma: no cover - direct script execution
    import excel  # type: ignore[no-redef]
    import slots  # type: ignore[no-redef]

# 수업교시 day codes (Monday..Saturday), as built by sugang's fnSbjtAdd().
DAY_CODES = ("C012000002", "C012000003", "C012000004",
             "C012000005", "C012000006", "C012000007")
DAY_LABELS = ("월요일", "화요일", "수요일", "목요일", "금요일", "토요일")
CELLS = tuple(h * 60 + m for h in range(7, 23) for m in (0, 30))
CELL_MINUTES = 50


def _hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def cell_filter(day_index: int, minutes: int) -> dict:
    """HD102 fields selecting one (day, cell)."""
    hhmm = _hhmm(minutes)
    return {"srchOpenSbjtTm": f"{DAY_CODES[day_index]}{hhmm.replace(':', '')}",
            "srchOpenSbjtNm": f"{hhmm}~,{DAY_LABELS[day_index]}"}


def sweep(client, year: str, term: str, *, fetch=excel.fetch_excel,
          parse=excel.parse_excel) -> dict[tuple[str, str], set[tuple[int, int]]]:
    """(sbjt_cd, lt_no) -> {(day_index, cell minutes)} over every day x cell."""
    found: dict[tuple[str, str], set[tuple[int, int]]] = {}
    for day in range(len(DAY_CODES)):
        for cell in CELLS:
            content = fetch(client, year, term, extra=cell_filter(day, cell))
            for rec in (parse(content, year, term) if content else []):
                found.setdefault((rec["sbjt_cd"], rec["lt_no"]), set()).add((day, cell))
    return found


def meetings(cells: set[tuple[int, int]]) -> list[tuple[int, int, int]]:
    """Group a class's cells into meetings: [(day_index, start, n_cells)].
    Cells one hour apart on the same day belong to one meeting."""
    out: list[list[int]] = []
    for day, cell in sorted(cells):
        last = out[-1] if out else None
        if last and last[0] == day and cell == last[1] + 60 * last[2]:
            last[2] += 1
        else:
            out.append([day, cell, 1])
    return [tuple(m) for m in out]


def meeting_lengths(cell_counts: list[int], weekly_hours: float) -> list[int]:
    """Minutes per meeting from its cell count and the class's weekly hours.

    n cells span n*60-10 min (50-min periods, 10-min breaks). When the weekly
    hours exceed the cell count, the remainder is half periods: 1-cell meetings
    of 75 min (earliest first), or one 2-cell meeting of 165 min. Anything else
    keeps n*60-10."""
    base = [n * 60 - 10 for n in cell_counts]
    extra = weekly_hours - sum(cell_counts)
    if extra <= 0:
        return base
    if len(cell_counts) == 1 and cell_counts[0] in (1, 2) and extra == 0.5 * cell_counts[0]:
        return [base[0] + 25 * cell_counts[0] + 5 * (cell_counts[0] - 1)]
    halves = extra / 0.5
    ones = [i for i, n in enumerate(cell_counts) if n == 1]
    if halves.is_integer() and 0 < halves <= len(ones):
        out = list(base)
        for i in ones[:int(halves)]:
            out[i] = 75
        return out
    return base


def slots_for(cells: set[tuple[int, int]], weekly_hours: float) -> list[dict]:
    """Excel-shaped slot dicts (no room) for one class."""
    ms = meetings(cells)
    lengths = meeting_lengths([n for _, _, n in ms], weekly_hours)
    return [{"day_index": day, "period": slots.period(_hhmm(start)),
             "start_time": _hhmm(start), "end_time": _hhmm(start + length), "room": ""}
            for (day, start, _), length in zip(ms, lengths)]


def fill_missing(recs: list[dict], found: dict) -> int:
    """Give each Excel record without slots the swept ones (its `hours` field
    sets the end). Excel times always win. Returns how many were filled."""
    filled = 0
    for rec in recs:
        key = (rec["sbjt_cd"], rec["lt_no"])
        if rec.get("slots") or key not in found:
            continue
        rec["slots"] = slots_for(found[key], rec.get("hours", 0.0))
        filled += 1
    return filled
