#!/usr/bin/env python3
"""Start a date-bounded, two-day cart collection window."""
from __future__ import annotations

import argparse
import datetime as dt
from pathlib import Path

try:
    from . import _window_common as _common
except ImportError:  # pragma: no cover - direct script execution
    import _window_common as _common  # type: ignore[no-redef]

PROJECT_ROOT = _common.PROJECT_ROOT
VALID_SEMESTERS = _common.VALID_SEMESTERS
_atomic_write = _common._atomic_write
_broad_timer_conflict = _common._broad_timer_conflict
_calendar_timestamp = _common._calendar_timestamp
_systemctl = _common._systemctl
default_unit_dir = _common.default_unit_dir
parse_start_date = _common.parse_start_date
validate_semester = _common.validate_semester
validate_timezone = _common.validate_timezone
validate_year = _common.validate_year

_SPEC = _common.WINDOW_SPECS["cart"]
WINDOW_ID_PATTERN = _SPEC.id_pattern
COLLECTOR_TIMER_PREFIX = _SPEC.collector_prefix
CLEANUP_TIMER_PREFIX = _SPEC.cleanup_prefix


def window_id(start: dt.date) -> str:
    return start.strftime("%Y%m%d")


def build_collection_schedule(start: dt.date) -> tuple[dt.datetime, ...]:
    """Return every collection timestamp from D 09:00 through D+1 16:00."""
    first_day = [
        dt.datetime.combine(start, dt.time(9, 0)) + dt.timedelta(minutes=10 * i)
        for i in range(90)
    ]
    next_day = start + dt.timedelta(days=1)
    second_day = [
        dt.datetime.combine(next_day, dt.time(0, 0)) + dt.timedelta(minutes=10 * i)
        for i in range(96)
    ]
    final = dt.datetime.combine(next_day, dt.time(16, 0))
    return tuple(first_day + second_day + [final])


def cleanup_time(start: dt.date) -> dt.datetime:
    return dt.datetime.combine(start + dt.timedelta(days=1), dt.time(16, 10))


def render_timer_unit(
    identifier: str, schedule: tuple[dt.datetime, ...], timezone: str
) -> str:
    return _common.render_timer_unit("cart", identifier, schedule, timezone)


def render_cleanup_timer_unit(
    identifier: str, cleanup: dt.datetime, timezone: str
) -> str:
    return _common.render_cleanup_timer_unit("cart", identifier, cleanup, timezone)


def render_window_environment(
    start: dt.date, year: str, semester: str, timezone: str
) -> str:
    end = start + dt.timedelta(days=1)
    return _common.render_window_environment(
        "cart", f"{start.isoformat()}..{end.isoformat()}", year, semester, timezone
    )


def _existing_window_ids(unit_dir: Path) -> set[str]:
    return _common._existing_window_ids(unit_dir, "cart")


def install_window(
    start: dt.date,
    year: str,
    semester: str,
    timezone: str,
    *,
    project_root: Path = PROJECT_ROOT,
    unit_dir: Path | None = None,
    systemctl: str = "systemctl",
    no_start: bool = False,
    disable_broad_timer: bool = False,
) -> tuple[str, str]:
    """Render one window and optionally activate its user timers."""
    return _common.install_window(
        "cart",
        window_id(start),
        build_collection_schedule(start),
        cleanup_time(start),
        render_window_environment(start, year, semester, timezone),
        timezone,
        project_root=project_root,
        unit_dir=unit_dir,
        systemctl=systemctl,
        no_start=no_start,
        disable_broad_timer=disable_broad_timer,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start-date", required=True)
    return _common.add_common_window_args(parser)


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        start = parse_start_date(args.start_date)
        validate_year(args.year)
        validate_semester(args.semester)
        validate_timezone(args.timezone)
    except ValueError as exc:
        parser.error(str(exc))
    return _common.run_window_cli(
        args,
        window_id(start),
        build_collection_schedule(start),
        cleanup_time(start),
        lambda: install_window(
            start,
            args.year,
            args.semester,
            args.timezone,
            unit_dir=args.unit_dir,
            systemctl=args.systemctl,
            no_start=args.no_start,
            disable_broad_timer=args.disable_broad_timer,
        ),
    )


if __name__ == "__main__":
    raise SystemExit(main())
