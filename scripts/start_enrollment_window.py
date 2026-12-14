#!/usr/bin/env python3
"""Install a bounded, multi-date enrollment-count collection window."""
from __future__ import annotations

import argparse
import datetime as dt
import re
from pathlib import Path

try:
    from . import _window_common as _common
except ImportError:  # pragma: no cover - direct script execution
    import _window_common as _common  # type: ignore[no-redef]

PROJECT_ROOT = _common.PROJECT_ROOT
_atomic_write = _common._atomic_write
_broad_timer_conflict = _common._broad_timer_conflict
_calendar_timestamp = _common._calendar_timestamp
_systemctl = _common._systemctl
default_unit_dir = _common.default_unit_dir
parse_start_date = _common.parse_start_date
validate_semester = _common.validate_semester
validate_timezone = _common.validate_timezone
validate_year = _common.validate_year

_SPEC = _common.WINDOW_SPECS["enrollment"]
WINDOW_ID_PATTERN = _SPEC.id_pattern
COLLECTOR_TIMER_PREFIX = _SPEC.collector_prefix
CLEANUP_TIMER_PREFIX = _SPEC.cleanup_prefix
DEFAULT_BURST_MINUTES = 30
DEFAULT_BURST_INTERVAL_MINUTES = 5
DEFAULT_INTERVAL_MINUTES = 10


def parse_dates(value: str) -> tuple[dt.date, ...]:
    """Parse an ascending, comma-separated list of distinct ISO dates."""
    parts = [part.strip() for part in value.split(",") if part.strip()]
    if not parts:
        raise ValueError("at least one collection date is required")
    dates = tuple(parse_start_date(part) for part in parts)
    if len(set(dates)) != len(dates):
        raise ValueError("collection dates must not repeat")
    if dates != tuple(sorted(dates)):
        raise ValueError("collection dates must be in ascending order")
    return dates


def parse_time(value: str) -> dt.time:
    """Parse a five-minute-aligned local time in HH:MM form."""
    if not re.fullmatch(r"[0-9]{2}:[0-9]{2}", value):
        raise ValueError(f"time must be HH:MM: {value!r}")
    try:
        parsed = dt.time.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"time must be HH:MM: {value!r}") from exc
    if parsed.minute % 5:
        raise ValueError(f"time must fall on a five-minute boundary: {value!r}")
    return parsed


def _burst_regular_offsets(
    span_minutes: int,
    *,
    burst_minutes: int,
    burst_interval_minutes: int,
    interval_minutes: int,
) -> tuple[int, ...]:
    if burst_minutes < 0:
        raise ValueError("initial burst duration must not be negative")
    if burst_interval_minutes <= 0:
        raise ValueError("initial burst interval must be positive")
    if interval_minutes <= 0:
        raise ValueError("collection interval must be positive")
    if burst_minutes % burst_interval_minutes:
        raise ValueError(
            "initial burst duration must be divisible by its interval"
        )
    burst_end = min(burst_minutes, span_minutes)
    if burst_end % burst_interval_minutes:
        raise ValueError(
            "collection window must end on an initial burst interval"
        )
    if (span_minutes - burst_end) % interval_minutes:
        raise ValueError(
            "collection window must end on a regular collection interval"
        )
    offsets = list(range(0, burst_end + 1, burst_interval_minutes))
    if burst_end < span_minutes:
        offsets.extend(
            range(burst_end + interval_minutes, span_minutes + 1, interval_minutes)
        )
    return tuple(offsets)


def build_collection_schedule(
    dates: tuple[dt.date, ...],
    start_time: dt.time,
    end_time: dt.time,
    *,
    burst_minutes: int = DEFAULT_BURST_MINUTES,
    burst_interval_minutes: int = DEFAULT_BURST_INTERVAL_MINUTES,
    interval_minutes: int = DEFAULT_INTERVAL_MINUTES,
    until_midnight: bool = False,
) -> tuple[dt.datetime, ...]:
    """Return the inclusive burst-then-regular collection schedule for each date.

    With ``until_midnight`` the dates form one continuous window: a single burst
    on the first date's start time, then regular collections through the nights
    (``end_time`` is unused) ending exactly at midnight after the last date.
    """
    if not dates:
        raise ValueError("at least one collection date is required")
    if until_midnight:
        return _build_until_midnight_schedule(
            dates,
            start_time,
            burst_minutes=burst_minutes,
            burst_interval_minutes=burst_interval_minutes,
            interval_minutes=interval_minutes,
        )
    if start_time > end_time:
        raise ValueError("collection start time must not be after its end time")
    span_seconds = (
        dt.datetime.combine(dt.date.min, end_time)
        - dt.datetime.combine(dt.date.min, start_time)
    ).total_seconds()
    if span_seconds % 60:
        raise ValueError("collection times must be aligned to whole minutes")
    offsets = _burst_regular_offsets(
        int(span_seconds // 60),
        burst_minutes=burst_minutes,
        burst_interval_minutes=burst_interval_minutes,
        interval_minutes=interval_minutes,
    )
    return tuple(
        dt.datetime.combine(day, start_time) + dt.timedelta(minutes=offset)
        for day in dates
        for offset in offsets
    )


def _build_until_midnight_schedule(
    dates: tuple[dt.date, ...],
    start_time: dt.time,
    *,
    burst_minutes: int,
    burst_interval_minutes: int,
    interval_minutes: int,
) -> tuple[dt.datetime, ...]:
    for prev, cur in zip(dates, dates[1:]):
        if (cur - prev).days != 1:
            raise ValueError("until-midnight collection requires consecutive dates")
    start = dt.datetime.combine(dates[0], start_time)
    end = dt.datetime.combine(dates[-1] + dt.timedelta(days=1), dt.time.min)
    offsets = _burst_regular_offsets(
        int((end - start).total_seconds() // 60),
        burst_minutes=burst_minutes,
        burst_interval_minutes=burst_interval_minutes,
        interval_minutes=interval_minutes,
    )
    return tuple(start + dt.timedelta(minutes=offset) for offset in offsets)


def cleanup_time(
    last_date: dt.date, end_time: dt.time, *, until_midnight: bool = False
) -> dt.datetime:
    """Run cleanup ten minutes after the final collection on the last date."""
    if until_midnight:
        final = dt.datetime.combine(last_date + dt.timedelta(days=1), dt.time.min)
        return final + dt.timedelta(minutes=10)
    return dt.datetime.combine(last_date, end_time) + dt.timedelta(minutes=10)


def window_id(dates: tuple[dt.date, ...]) -> str:
    return "-".join(day.strftime("%Y%m%d") for day in dates)


def render_timer_unit(
    identifier: str, schedule: tuple[dt.datetime, ...], timezone: str
) -> str:
    return _common.render_timer_unit("enrollment", identifier, schedule, timezone)


def render_cleanup_timer_unit(
    identifier: str, cleanup: dt.datetime, timezone: str
) -> str:
    return _common.render_cleanup_timer_unit(
        "enrollment", identifier, cleanup, timezone
    )


def render_window_environment(
    dates: tuple[dt.date, ...],
    year: str,
    semester: str,
    timezone: str,
    *,
    until_midnight: bool = False,
) -> str:
    if until_midnight:
        # the midnight run fires on the day after the last date; the crawl gate
        # compares today against ENROLL_WINDOWS, so the range must cover it
        after = dates[-1] + dt.timedelta(days=1)
        enrollment_windows = f"{dates[0].isoformat()}..{after.isoformat()}"
    else:
        enrollment_windows = ",".join(day.isoformat() for day in dates)
    return _common.render_window_environment(
        "enrollment", enrollment_windows, year, semester, timezone
    )


def _existing_window_ids(unit_dir: Path) -> set[str]:
    return _common._existing_window_ids(unit_dir, "enrollment")


def install_window(
    dates: tuple[dt.date, ...],
    start_time: dt.time,
    end_time: dt.time,
    year: str,
    semester: str,
    timezone: str,
    *,
    project_root: Path = PROJECT_ROOT,
    unit_dir: Path | None = None,
    systemctl: str = "systemctl",
    no_start: bool = False,
    disable_broad_timer: bool = False,
    burst_minutes: int = DEFAULT_BURST_MINUTES,
    burst_interval_minutes: int = DEFAULT_BURST_INTERVAL_MINUTES,
    interval_minutes: int = DEFAULT_INTERVAL_MINUTES,
    until_midnight: bool = False,
) -> tuple[str, str]:
    """Render one enrollment window and optionally activate its user timers."""
    schedule = build_collection_schedule(
        dates,
        start_time,
        end_time,
        burst_minutes=burst_minutes,
        burst_interval_minutes=burst_interval_minutes,
        interval_minutes=interval_minutes,
        until_midnight=until_midnight,
    )
    return _common.install_window(
        "enrollment",
        window_id(dates),
        schedule,
        cleanup_time(dates[-1], end_time, until_midnight=until_midnight),
        render_window_environment(
            dates, year, semester, timezone, until_midnight=until_midnight
        ),
        timezone,
        project_root=project_root,
        unit_dir=unit_dir,
        systemctl=systemctl,
        no_start=no_start,
        disable_broad_timer=disable_broad_timer,
    )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dates",
        required=True,
        help="ascending comma-separated YYYY-MM-DD dates",
    )
    parser.add_argument("--start-time", default="08:30")
    parser.add_argument("--end-time", default="16:30")
    parser.add_argument(
        "--burst-minutes",
        type=int,
        default=DEFAULT_BURST_MINUTES,
        help="duration of the initial high-frequency collection burst (default: 30)",
    )
    parser.add_argument(
        "--burst-interval",
        type=int,
        default=DEFAULT_BURST_INTERVAL_MINUTES,
        help="minutes between initial burst collections (default: 5)",
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=DEFAULT_INTERVAL_MINUTES,
        help="minutes between collections after the initial burst (default: 10)",
    )
    parser.add_argument(
        "--until-midnight",
        action="store_true",
        help="collect continuously through the nights (ignoring --end-time) "
        "until midnight after the last date; dates must be consecutive",
    )
    return _common.add_common_window_args(parser)


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        dates = parse_dates(args.dates)
        start_time = parse_time(args.start_time)
        end_time = parse_time(args.end_time)
        validate_year(args.year)
        validate_semester(args.semester)
        validate_timezone(args.timezone)
        schedule = build_collection_schedule(
            dates,
            start_time,
            end_time,
            burst_minutes=args.burst_minutes,
            burst_interval_minutes=args.burst_interval,
            interval_minutes=args.interval,
            until_midnight=args.until_midnight,
        )
    except ValueError as exc:
        parser.error(str(exc))

    return _common.run_window_cli(
        args,
        window_id(dates),
        schedule,
        cleanup_time(dates[-1], end_time, until_midnight=args.until_midnight),
        lambda: install_window(
            dates,
            start_time,
            end_time,
            args.year,
            args.semester,
            args.timezone,
            unit_dir=args.unit_dir,
            systemctl=args.systemctl,
            no_start=args.no_start,
            disable_broad_timer=args.disable_broad_timer,
            burst_minutes=args.burst_minutes,
            burst_interval_minutes=args.burst_interval,
            interval_minutes=args.interval,
            until_midnight=args.until_midnight,
        ),
    )


if __name__ == "__main__":
    raise SystemExit(main())
