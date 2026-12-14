#!/usr/bin/env python3
"""Stop and remove one bounded cart window after its final collection."""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scraper"))
import process_lock  # noqa: E402

try:
    from . import _window_common as _common
except ImportError:  # pragma: no cover - direct script execution
    import _window_common as _common  # type: ignore[no-redef]


WINDOW_ID_PATTERNS = {k: spec.id_pattern for k, spec in _common.WINDOW_SPECS.items()}
UNIT_NOT_FOUND = _common.UNIT_NOT_FOUND
default_unit_dir = _common.default_unit_dir
_systemctl = _common._systemctl


def _window_prefixes(kind: str) -> tuple[str, str, str]:
    spec = _common.get_window_spec(kind)
    return (spec.collector_prefix, spec.cleanup_prefix, spec.env_prefix)


def _service_property(
    executable: str, service: str, property_name: str
) -> str | None:
    result = _systemctl(
        executable,
        ["show", service, "-p", property_name, "--value"],
        tolerate_unit_missing=True,
    )
    if result.returncode == UNIT_NOT_FOUND:
        return None
    return result.stdout.strip()


def _service_state(executable: str, service: str) -> str:
    return _service_property(executable, service, "ActiveState") or ""


def wait_for_service_inactive(
    executable: str,
    service: str,
    timeout: float,
    poll_interval: float,
) -> None:
    deadline = time.monotonic() + max(0.0, timeout)
    active_states = {"activating", "active", "deactivating", "reloading"}
    while True:
        if _service_state(executable, service) not in active_states:
            return
        if time.monotonic() >= deadline:
            raise TimeoutError(f"collector service remained active: {service}")
        time.sleep(min(max(0.01, poll_interval), max(0.01, deadline - time.monotonic())))


def verify_service_succeeded(executable: str, service: str) -> None:
    result = _service_property(executable, service, "Result")
    if result is None:
        raise RuntimeError(f"collector service not found: {service}")
    if result != "success":
        raise RuntimeError(
            f"collector service result was {result or 'unknown'}: {service}"
        )
    # An inactive unit can have the default success result without ever running.
    # Require an execution timestamp before treating the window as collected.
    started = _service_property(executable, service, "ExecMainStartTimestamp")
    if started is None:
        raise RuntimeError(f"collector service not found: {service}")
    if not started or started.lower() == "n/a":
        raise RuntimeError(f"collector service did not run: {service}")


def wait_for_lock(
    lock_path: Path | None, timeout: float, poll_interval: float
) -> None:
    deadline = time.monotonic() + max(0.0, timeout)
    while True:
        try:
            with process_lock.ProcessLock(lock_path, timeout=0):
                return
        except process_lock.LockTimeout:
            if time.monotonic() >= deadline:
                lock_name = lock_path or process_lock.DEFAULT_LOCK_PATH
                raise TimeoutError(f"shared process lock remained busy: {lock_name}")
            time.sleep(min(max(0.01, poll_interval), max(0.01, deadline - time.monotonic())))


def _window_paths(
    unit_dir: Path, identifier: str, kind: str = "cart"
) -> tuple[Path, Path, Path]:
    pattern = WINDOW_ID_PATTERNS.get(kind)
    if pattern is None or not pattern.fullmatch(identifier):
        raise ValueError(f"unsafe window id: {identifier!r}")
    collector_prefix, cleanup_prefix, environment_prefix = _window_prefixes(kind)
    return (
        unit_dir / f"{collector_prefix}{identifier}.timer",
        unit_dir / f"{cleanup_prefix}{identifier}.timer",
        unit_dir / f"{environment_prefix}{identifier}.env",
    )


def cleanup_window(
    identifier: str,
    *,
    kind: str = "cart",
    unit_dir: Path,
    systemctl: str,
    lock_path: Path | None,
    wait_timeout: float,
    poll_interval: float,
) -> int:
    collector_prefix, cleanup_prefix, _ = _window_prefixes(kind)
    collector_timer = f"{collector_prefix}{identifier}.timer"
    collector_service = f"{collector_prefix}{identifier}.service"
    cleanup_timer = f"{cleanup_prefix}{identifier}.timer"
    timer_path, cleanup_path, env_path = _window_paths(unit_dir, identifier, kind)

    # Stop only future timer activations. Never stop the collector service: the
    # final 16:00 run must be allowed to finish naturally.
    _systemctl(systemctl, ["stop", collector_timer], tolerate_unit_missing=True)
    try:
        wait_for_service_inactive(
            systemctl, collector_service, wait_timeout, poll_interval
        )
        verify_service_succeeded(systemctl, collector_service)
        wait_for_lock(lock_path, wait_timeout, poll_interval)
    except TimeoutError as exc:
        print(f"cleanup deferred: {exc}", file=sys.stderr)
        return 1

    _systemctl(
        systemctl, ["disable", "--now", collector_timer], tolerate_unit_missing=True
    )
    _systemctl(
        systemctl, ["disable", "--now", cleanup_timer], tolerate_unit_missing=True
    )
    for path in (timer_path, cleanup_path, env_path):
        path.unlink(missing_ok=True)
    _systemctl(systemctl, ["daemon-reload"])
    print(f"cleaned bounded cart window {identifier}")
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--window-id", required=True)
    parser.add_argument("--kind", choices=("cart", "enrollment"), default="cart")
    parser.add_argument("--unit-dir", type=Path, default=default_unit_dir())
    parser.add_argument("--systemctl", default=os.environ.get("SYSTEMCTL", "systemctl"))
    parser.add_argument("--lock-path", type=Path, default=None)
    parser.add_argument("--wait-timeout", type=float, default=1800.0)
    parser.add_argument("--poll-interval", type=float, default=1.0)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        return cleanup_window(
            args.window_id,
            kind=args.kind,
            unit_dir=args.unit_dir,
            systemctl=args.systemctl,
            lock_path=args.lock_path,
            wait_timeout=args.wait_timeout,
            poll_interval=args.poll_interval,
        )
    except (RuntimeError, ValueError) as exc:
        print(f"cleanup failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
