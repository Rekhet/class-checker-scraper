"""Shared systemd timer, environment, and CLI helpers for bounded collection windows."""
from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


PROJECT_ROOT = Path(__file__).resolve().parents[1]
VALID_SEMESTERS = frozenset(("spring", "fall", "summer", "winter"))
UNIT_NOT_FOUND = 5


@dataclass(frozen=True)
class WindowSpec:
    kind: str
    collector_prefix: str
    cleanup_prefix: str
    env_prefix: str
    id_pattern: re.Pattern[str]


WINDOW_SPECS: dict[str, WindowSpec] = {
    "cart": WindowSpec(
        kind="cart",
        collector_prefix="class-checker.cart@",
        cleanup_prefix="class-checker.cart-cleanup@",
        env_prefix="class-checker.cart-window-",
        id_pattern=re.compile(r"^[0-9]{8}$"),
    ),
    "enrollment": WindowSpec(
        kind="enrollment",
        collector_prefix="class-checker.enrollment@",
        cleanup_prefix="class-checker.enrollment-cleanup@",
        env_prefix="class-checker.enrollment-window-",
        id_pattern=re.compile(r"^[0-9]{8}(?:-[0-9]{8})+$"),
    ),
}


def get_window_spec(kind: str) -> WindowSpec:
    spec = WINDOW_SPECS.get(kind)
    if spec is None:
        raise ValueError(f"unsupported bounded window kind: {kind!r}")
    return spec


def parse_start_date(value: str) -> dt.date:
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError(f"start date must be YYYY-MM-DD: {value!r}")
    try:
        return dt.date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"start date must be YYYY-MM-DD: {value!r}") from exc


def validate_year(value: str) -> str:
    if not re.fullmatch(r"[0-9]{4}", value):
        raise ValueError(f"year must be a four-digit value: {value!r}")
    return value


def validate_semester(value: str) -> str:
    if value not in VALID_SEMESTERS:
        choices = ", ".join(sorted(VALID_SEMESTERS))
        raise ValueError(f"semester must be one of {choices}: {value!r}")
    return value


def validate_timezone(value: str) -> str:
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"unknown timezone: {value!r}") from exc
    return value


def _calendar_timestamp(value: dt.datetime, timezone: str) -> str:
    return f"{value:%Y-%m-%d %H:%M:%S} {timezone}"


def render_timer_unit(
    kind: str, identifier: str, schedule: tuple[dt.datetime, ...], timezone: str
) -> str:
    spec = get_window_spec(kind)
    lines = [
        "[Unit]",
        f"Description=SNU Class Checker bounded {spec.kind} collection",
        "",
        "[Timer]",
        f"Unit={spec.collector_prefix}{identifier}.service",
        "AccuracySec=1s",
        "Persistent=false",
    ]
    lines.extend(
        f"OnCalendar={_calendar_timestamp(value, timezone)}" for value in schedule
    )
    lines.extend(("", "[Install]", "WantedBy=timers.target", ""))
    return "\n".join(lines)


def render_cleanup_timer_unit(
    kind: str, identifier: str, cleanup: dt.datetime, timezone: str
) -> str:
    spec = get_window_spec(kind)
    return "\n".join(
        (
            "[Unit]",
            f"Description=SNU Class Checker bounded {spec.kind} cleanup",
            "",
            "[Timer]",
            f"Unit={spec.cleanup_prefix}{identifier}.service",
            f"OnCalendar={_calendar_timestamp(cleanup, timezone)}",
            "AccuracySec=1s",
            "Persistent=true",
            "",
            "[Install]",
            "WantedBy=timers.target",
            "",
        )
    )


def render_window_environment(
    kind: str,
    window_range: str,
    year: str,
    semester: str,
    timezone: str,
) -> str:
    spec = get_window_spec(kind)
    cart_windows = window_range if spec.kind == "cart" else ""
    enroll_windows = window_range if spec.kind == "enrollment" else ""
    return "\n".join(
        (
            f"COUNT_YEAR={year}",
            f"COUNT_SEM={semester}",
            f"COUNT_MODE={spec.kind}",
            f"COLLECTION_TIMEZONE={timezone}",
            f"CART_WINDOWS={cart_windows}",
            f"ENROLL_WINDOWS={enroll_windows}",
            "CRAWL_LOCK_TIMEOUT=900",
            "",
        )
    )


def default_unit_dir() -> Path:
    config_home = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return config_home / "systemd" / "user"


def _atomic_write(path: Path, content: str, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}."
    ) as temporary:
        temporary.write(content)
        temporary.flush()
        os.fsync(temporary.fileno())
        os.chmod(temporary.name, mode)
        os.replace(temporary.name, path)


def _systemctl(
    executable: str, arguments: list[str], *, tolerate_unit_missing: bool = False
) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [executable, "--user", *arguments],
        check=False,
        capture_output=True,
        text=True,
    )
    accepted = {0}
    if tolerate_unit_missing:
        accepted.add(UNIT_NOT_FOUND)
    if result.returncode not in accepted:
        detail = (result.stderr or result.stdout).strip()
        raise RuntimeError(
            f"systemctl {' '.join(arguments)} failed ({result.returncode})"
            + (f": {detail}" if detail else "")
        )
    return result


def _broad_timer_conflict(executable: str) -> bool:
    try:
        active = subprocess.run(
            [executable, "--user", "is-active", "class-checker.update-counts.timer"],
            check=False,
            capture_output=True,
            text=True,
        )
        enabled = subprocess.run(
            [executable, "--user", "is-enabled", "class-checker.update-counts.timer"],
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(f"systemctl is unavailable: {executable}") from exc
    return active.stdout.strip() == "active" or enabled.stdout.strip() == "enabled"


def _existing_window_ids(unit_dir: Path, kind: str) -> set[str]:
    spec = get_window_spec(kind)
    identifiers: set[str] = set()
    for prefix in (spec.collector_prefix, spec.cleanup_prefix):
        for path in unit_dir.glob(f"{prefix}*.timer"):
            identifier = path.name[len(prefix) : -len(".timer")]
            if spec.id_pattern.fullmatch(identifier):
                identifiers.add(identifier)
    return identifiers


def install_window(
    kind: str,
    identifier: str,
    schedule: tuple[dt.datetime, ...],
    cleanup: dt.datetime,
    environment_content: str,
    timezone: str,
    *,
    project_root: Path = PROJECT_ROOT,
    unit_dir: Path | None = None,
    systemctl: str = "systemctl",
    no_start: bool = False,
    disable_broad_timer: bool = False,
) -> tuple[str, str]:
    """Render one bounded window and optionally activate its user timers."""
    spec = get_window_spec(kind)
    unit_dir = unit_dir or default_unit_dir()
    existing = _existing_window_ids(unit_dir, spec.kind)
    conflicting = existing - {identifier}
    if conflicting:
        values = ", ".join(sorted(conflicting))
        raise RuntimeError(
            f"another bounded {spec.kind} window is installed: {values}"
        )
    if not no_start and not disable_broad_timer and _broad_timer_conflict(systemctl):
        raise RuntimeError(
            "class-checker.update-counts.timer is active or enabled; disable it "
            "or pass --disable-broad-timer before starting a bounded window"
        )

    templates = (
        f"{spec.collector_prefix}.service",
        f"{spec.cleanup_prefix}.service",
    )
    for name in templates:
        source = project_root / "systemd" / name
        if not source.is_file():
            raise RuntimeError(f"missing reusable unit template: {source}")
        _atomic_write(unit_dir / name, source.read_text(encoding="utf-8"), 0o644)

    collector_timer = f"{spec.collector_prefix}{identifier}.timer"
    cleanup_timer = f"{spec.cleanup_prefix}{identifier}.timer"
    _atomic_write(
        unit_dir / collector_timer,
        render_timer_unit(spec.kind, identifier, schedule, timezone),
        0o644,
    )
    _atomic_write(
        unit_dir / cleanup_timer,
        render_cleanup_timer_unit(spec.kind, identifier, cleanup, timezone),
        0o644,
    )
    _atomic_write(
        unit_dir / f"{spec.env_prefix}{identifier}.env",
        environment_content,
        0o600,
    )

    if not no_start:
        _systemctl(systemctl, ["daemon-reload"])
        if disable_broad_timer:
            _systemctl(
                systemctl,
                ["disable", "--now", "class-checker.update-counts.timer"],
                tolerate_unit_missing=True,
            )
        _systemctl(systemctl, ["enable", "--now", collector_timer])
        _systemctl(systemctl, ["enable", "--now", cleanup_timer])
    return collector_timer, cleanup_timer


def add_common_window_args(parser: argparse.ArgumentParser) -> argparse.ArgumentParser:
    parser.add_argument("--year", required=True)
    parser.add_argument("--semester", required=True)
    parser.add_argument(
        "--timezone",
        default=os.environ.get("COLLECTION_TIMEZONE", "Asia/Seoul"),
    )
    parser.add_argument("--unit-dir", type=Path, default=default_unit_dir())
    parser.add_argument("--systemctl", default=os.environ.get("SYSTEMCTL", "systemctl"))
    parser.add_argument(
        "--no-start",
        action="store_true",
        help="render/install units without enabling or starting timers",
    )
    parser.add_argument(
        "--disable-broad-timer",
        action="store_true",
        help="disable the old broad count timer before starting this window",
    )
    parser.add_argument("--dry-run", action="store_true")
    return parser


def run_window_cli(
    args: argparse.Namespace,
    identifier: str,
    schedule: tuple[dt.datetime, ...],
    cleanup: dt.datetime,
    install_fn: Callable[[], tuple[str, str]],
) -> int:
    if args.dry_run:
        print(f"window={identifier} collector_runs={len(schedule)}")
        print("collector_schedule:")
        for value in schedule:
            print(f"  {_calendar_timestamp(value, args.timezone)}")
        print(f"cleanup_at={_calendar_timestamp(cleanup, args.timezone)}")
        return 0
    try:
        collector, cleanup_timer = install_fn()
    except (OSError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"installed {collector} and {cleanup_timer} in {args.unit_dir}")
    if args.no_start:
        print("timers not started (--no-start)")
    else:
        print("timers enabled and started")
    return 0
