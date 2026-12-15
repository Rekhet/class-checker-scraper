"""Collection-window arithmetic for the 인원 추이 history.

Split out of `crawl` so that anything needing to ask "should counts be moving
right now?" — the publisher's freshness check, for instance — can do so without
importing the crawler and, through it, Playwright.

Windows are configured in `collect.env` as comma-separated lists of
``YYYY-MM-DD`` days or ``YYYY-MM-DD..YYYY-MM-DD`` inclusive ranges, evaluated in
``COLLECTION_TIMEZONE``. The crawler owns the environment-variable names; this
module only does the date and clock arithmetic.
"""
from __future__ import annotations

import os
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


COLLECTION_TZ_ENV = "COLLECTION_TIMEZONE"


def collection_timezone(default: str = "") -> str:
    return (os.environ.get(COLLECTION_TZ_ENV) or "").strip() or default


def now_local(now: datetime | None = None) -> datetime:
    """`now` (default: this instant) in COLLECTION_TIMEZONE, or unchanged when
    no timezone is configured. Naive input is read as UTC."""
    if now is None:
        now = datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    timezone_name = collection_timezone()
    if not timezone_name:
        return now
    try:
        return now.astimezone(ZoneInfo(timezone_name))
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown COLLECTION_TIMEZONE: {timezone_name}") from exc


def today_iso(now: datetime | None = None) -> str:
    """Today's date in the configured collection timezone.

    The crawler runs on a host whose process timezone may not match the SNU
    collection schedule. An explicit ``COLLECTION_TIMEZONE`` keeps the boundary
    at midnight in the schedule's timezone. With no setting, preserve the
    historical host-local behavior.
    """
    supplied_now = now is not None
    if not collection_timezone():
        if supplied_now:
            if now.tzinfo is None:
                now = now.replace(tzinfo=timezone.utc)
            return now.date().isoformat()
        return date.today().isoformat()
    return now_local(now).date().isoformat()


def in_windows(spec: str | None, today: str) -> bool:
    """True if `today` falls in ANY window of the list. Lets one metric be
    sampled across several disjoint periods — 예비/본 수강신청, 개강전·개강후
    변경, 수강취소 — without collecting through the dead gaps between them."""
    for w in (spec or "").split(","):
        w = w.strip()
        if not w:
            continue
        s, _, e = w.partition("..")
        s = s.strip()
        e = e.strip() or s
        if (not s or today >= s) and (not e or today <= e):
            return True
    return False


def hour_slot_open(now: datetime | None = None, minutes: int = 10) -> bool:
    """True during the first `minutes` of an hour.

    Thins a slow window's cadence: only the run that lands in the opening
    minutes of an hour samples. The width absorbs GitHub's late cron dispatch,
    which routinely slips several minutes.

    collect.env sets ENROLL_SLOW_SLOT_MINUTES to 60, so in practice the gate is
    open all hour and 수강취소 is sampled at the full 10-minute cadence; see
    sample_windows() for why thinning is not worth its cost under delta
    storage. The mechanism is kept for a period that does need it.
    """
    return now_local(now).minute < minutes


# Window lists: which metric is collected on which days (collect.env).
CART_ENV = "CART_WINDOWS"
ENROLL_ENV = "ENROLL_WINDOWS"
ENROLL_SLOW_ENV = "ENROLL_SLOW_WINDOWS"


def slow_slot_minutes() -> int:
    """ENROLL_SLOW_SLOT_MINUTES clamped to 1..60; unset or invalid means 60,
    the gate open all hour (see sample_windows)."""
    raw = (os.environ.get("ENROLL_SLOW_SLOT_MINUTES") or "").strip()
    try:
        value = int(raw) if raw else 60
    except ValueError:
        value = 60
    return max(1, min(60, value))


def sample_windows(now: datetime | None = None) -> dict:
    """Which metrics a pass records now: {"collect_cart", "collect_enrolled"}.

    CART_WINDOWS / ENROLL_WINDOWS gate each metric; an unset list means
    'always', so a run without collect.env still records what it fetched.
    Inside an ENROLL_SLOW_WINDOWS period (수강취소, weeks long) 수강 인원 is also
    recorded, on the ENROLL_SLOW_SLOT_MINUTES slot of each hour.

    That slot defaults to 60 (the whole hour). The old default of 10 was
    arithmetic from the days when every pass stored every class. Under delta
    storage a row costs one CHANGE, not one pass: six passes an hour write
    ~1.2x the rows of one, and ~90% of a day's volume is the daily keyframe.
    Measured over 2026-09-08~09, thinning saved ~4% of the writes for 6x
    coarser timing. Narrow the slot only for a period that genuinely needs it.
    """
    today = today_iso(now)

    def gate(env: str) -> bool:
        spec = (os.environ.get(env) or "").strip()
        return in_windows(spec, today) if spec else True

    slow = (os.environ.get(ENROLL_SLOW_ENV) or "").strip()
    slow_open = bool(slow) and in_windows(slow, today) and hour_slot_open(
        now, slow_slot_minutes())
    return {"collect_cart": gate(CART_ENV),
            "collect_enrolled": gate(ENROLL_ENV) or slow_open}


def enrollment_pass_due(now: datetime | None = None) -> bool:
    """Would a windowed enrollment-only pass collect right now? The GitHub
    runner asks this BEFORE installing dependencies and a browser, so the
    off-season runs that make up most of the year cost a checkout only."""
    return sample_windows(now)["collect_enrolled"]


def collection_active(today: str | None = None) -> dict:
    """What collect.env expects to be collected today.

    Returns {"cart": bool, "enroll": bool, "slow": bool}; "slow" marks the
    periods declared slow-moving (수강취소), which are ordinary active days —
    with ENROLL_SLOW_SLOT_MINUTES at its default they are sampled at the same
    10-minute cadence as the rest.
    """
    today = today or today_iso()
    return {
        "cart": in_windows(os.environ.get(CART_ENV), today),
        "enroll": in_windows(os.environ.get(ENROLL_ENV), today),
        "slow": in_windows(os.environ.get(ENROLL_SLOW_ENV), today),
    }


def main(argv: list[str] | None = None) -> int:
    """``python3 scraper/windows.py gate``: print (and, on a GitHub runner,
    export as a step output) whether an enrollment pass is due right now."""
    import sys

    args = sys.argv[1:] if argv is None else argv
    if args != ["gate"]:
        print("usage: windows.py gate", file=sys.stderr)
        return 2
    active = enrollment_pass_due()
    line = f"active={'true' if active else 'false'}"
    print(line)
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
