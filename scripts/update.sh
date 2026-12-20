#!/usr/bin/env bash
# Cloud counts merge + static data publication.
#
# The 10-minute 인원 pass runs on GitHub-hosted runners (cron-job.org ->
# collect-counts.yml -> scraper/cloud_collect.py -> cloud Turso), so the
# scheduled hourly run does NOT crawl sugang from this machine: it merges the
# cloud samples (pull_counts), overlays the newest sample onto the catalog
# rows (sync_counts), applies changed upcoming-term catalogs that the
# collect-catalog runner stored in the cloud (catalog_snapshot pull), and
# publishes. Set UPDATE_CRAWL=1 for an intentional catalog/평가방식 refresh of
# the current term, which only a local crawl collects.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
PY="${PY:-$ROOT/.venv/bin/python}"

# Keep the scheduled run on the same semester configuration as the counts
# collector. Explicit UPDATE_YEAR/UPDATE_SEM values still override the
# canonical collect.env values for an intentional one-off run.
if [ -f "$ROOT/collect.env" ]; then
  set -a
  . "$ROOT/collect.env"
  set +a
fi
UPDATE_YEAR="${UPDATE_YEAR:-${COUNT_YEAR:-}}"
UPDATE_SEM="${UPDATE_SEM:-${COUNT_SEM:-}}"
UPDATE_CRAWL="${UPDATE_CRAWL:-0}"
UPDATE_COLLECTIONS="${UPDATE_COLLECTIONS:-catalog,enrollment,grading}"
UPDATE_COLLECTIONS="${UPDATE_COLLECTIONS//[[:space:]]/}"
UPDATE_COLLECTIONS="${UPDATE_COLLECTIONS,,}"
if [ -z "$UPDATE_YEAR" ] || [ -z "$UPDATE_SEM" ]; then
  echo "error: set UPDATE_YEAR/UPDATE_SEM or COUNT_YEAR/COUNT_SEM in collect.env" >&2
  exit 2
fi
if [ "$UPDATE_CRAWL" = "1" ]; then
  if [ -z "$UPDATE_COLLECTIONS" ]; then
    echo "error: UPDATE_COLLECTIONS cannot be empty" >&2
    exit 2
  fi
  case ",$UPDATE_COLLECTIONS," in
    *,cart,*|*,all,*)
      echo "error: full update cannot collect cart; use the bounded cart worker" >&2
      exit 2
      ;;
  esac
fi

# Same backend selection as the Makefile and scripts/publish.sh, for the
# sample overlay below.
export DB_BACKEND="${DB_BACKEND:-turso}"
export TURSO_DATABASE_URL="${TURSO_DATABASE_URL:-data/turso.db}"

if [ "${CLASS_CHECKER_PROCESS_LOCK_HELD:-}" != "1" ]; then
  exec "$PY" -m scraper.process_lock --timeout "${CRAWL_LOCK_TIMEOUT:-900}" -- "$0" "$@"
fi

if [ "$UPDATE_CRAWL" = "1" ]; then
  make refresh YEAR="$UPDATE_YEAR" SEM="$UPDATE_SEM" COLLECT="$UPDATE_COLLECTIONS"
fi

# Merge cloud-collected count samples (GitHub Actions collector) into the local
# catalog. Scoped to a subshell so the remote TURSO_* credentials never leak
# into a local crawl above or the publish below.
#
# A failure here is NOT allowed to skip publication: local workers
# (scripts/update-counts.sh, the bounded window services) may have collected
# samples this hour, and pending trend commits in web/ are pushed by this run
# only. So the pull degrades to a warning, publication always happens, and the
# run reports failure at the very end if the data behind it turned out to be
# stale — loud, but never at the cost of shipping what we do have.
run_with_remote_env() {
  (
    set -a
    . "$ROOT/turso-remote.env"
    set +a
    "$@"
  )
}

PULL_FAILED=0
if [ -f "$ROOT/turso-remote.env" ]; then
  if ! run_with_remote_env "$PY" "$ROOT/scraper/pull_counts.py"; then
    PULL_FAILED=1
    echo "warn: cloud counts pull failed; publishing whatever is already local" >&2
  fi
elif [ "$UPDATE_CRAWL" != "1" ]; then
  PULL_FAILED=1
  echo "warn: turso-remote.env is missing; publishing whatever is already local" >&2
fi

# Catalog drift (scraper/roster_drift.py): the collector records live classes
# the catalog lacks and catalog classes gone from the live search. Once the
# registration/change periods are over, a persistent, not-yet-handled drift
# re-crawls the collected term, re-seeds its cloud roster, and marks the drift
# handled; otherwise the catalog is left alone. A failed attempt is retried
# next run and fails this one at the end (alert).
DRIFT_FAILED=0
if [ "$UPDATE_CRAWL" != "1" ] && [ "$PULL_FAILED" = "0" ] && [ -f "$ROOT/turso-remote.env" ]; then
  decision="$("$PY" -m scraper.roster_drift --year "$UPDATE_YEAR" --semester "$UPDATE_SEM" --check)" \
    || decision="none"
  read -r drift_action drift_sig <<<"$decision"
  if [ "$drift_action" = "crawl" ]; then
    echo "catalog drift $drift_sig: crawling $UPDATE_YEAR $UPDATE_SEM"
    if make refresh YEAR="$UPDATE_YEAR" SEM="$UPDATE_SEM" COLLECT="catalog,enrollment,grading" \
        && run_with_remote_env "$PY" -m scraper.reseed_roster --year "$UPDATE_YEAR" --semester "$UPDATE_SEM" \
        && "$PY" -m scraper.roster_drift --year "$UPDATE_YEAR" --semester "$UPDATE_SEM" \
             --mark-handled "$drift_sig"; then
      UPDATE_CRAWL=1          # the catalog moved: export every term below
    else
      DRIFT_FAILED=1
      echo "warn: catalog drift crawl failed; it is retried next run" >&2
    fi
  fi
fi

# Upcoming terms (collect.env UPCOMING_TERMS, e.g. "2026:winter 2027:spring"):
# sugang lists a coming term's catalog and 평가방식 long before its timetable.
# The collect-catalog runner reads them into the cloud table catalog_snapshots;
# this run only rebuilds the terms whose snapshot changed (scraper/
# catalog_snapshot.py pull) and publishes — it never crawls them. --dest is the
# local file captured before the cloud credentials replace TURSO_DATABASE_URL.
# Exit 0 = nothing changed, 4 = a term was rebuilt, 3 = a snapshot not
# refreshed for 30 h (runner stopped); 3 and any other failure still publish
# and fail the run at the end (alert).
CATALOG_FAILED=0
CATALOG_PULLED=0
LOCAL_DB="$TURSO_DATABASE_URL"
if [ -f "$ROOT/turso-remote.env" ]; then
  catalog_status=0
  run_with_remote_env "$PY" -m scraper.catalog_snapshot pull --dest "$LOCAL_DB" \
    || catalog_status=$?
  case "$catalog_status" in
    0) ;;
    4) CATALOG_PULLED=1 ;;
    3) CATALOG_PULLED=1; CATALOG_FAILED=1 ;;
    *) CATALOG_FAILED=1
       echo "warn: upcoming-term catalog pull failed; publishing without it" >&2 ;;
  esac
fi

# Syllabus attachment links: the collect-syllabus runner (daily 01:40 KST)
# writes one row per term to the cloud table syllabus_attach_snapshots; this
# run copies changed rows into the local file (scraper/syllabus_attach.py pull)
# and the export below turns them into web/data/syllabus/. Exit 0 = nothing
# changed, 4 = rows applied (both fine: the export runs every time), 3 = a
# target term not refreshed for 48 h (runner stopped); 3 and any other failure
# still publish and fail the run at the end (alert).
SYLLABUS_FAILED=0
if [ -f "$ROOT/turso-remote.env" ]; then
  syllabus_status=0
  run_with_remote_env "$PY" -m scraper.syllabus_attach pull --dest "$LOCAL_DB" \
    || syllabus_status=$?
  case "$syllabus_status" in
    0|4) ;;
    *) SYLLABUS_FAILED=1
       echo "warn: syllabus attachment pull failed or is stale; publishing without it" >&2 ;;
  esac
fi

# Representative-professor emails (scraper/backfill_rep_email.py --scheduled):
# the export keys a professor's identity by a hash of the 대표교수 email, so a
# new term or class without one splits professors from their history. Ask
# sugang (cc103ajax, local file only — the email never leaves it) for classes
# with no cached row, errored rows, and email-less rows whose catalog now names
# a professor; at most REP_EMAIL_LIMIT per run (~10/s) so the shared lock is
# not held for long. Exit 0 = no email changed, 4 = an email changed (export
# every term), 3 = some requests failed (retried next run); 3 and any other
# failure still publish and fail the run at the end (alert).
REP_EMAIL_FAILED=0
REP_EMAIL_CHANGED=0
rep_email_status=0
"$PY" "$ROOT/scraper/backfill_rep_email.py" --scheduled --db "$LOCAL_DB" \
  --limit "${REP_EMAIL_LIMIT:-3000}" || rep_email_status=$?
case "$rep_email_status" in
  0) ;;
  4) REP_EMAIL_CHANGED=1 ;;
  3) REP_EMAIL_CHANGED=1; REP_EMAIL_FAILED=1 ;;
  *) REP_EMAIL_FAILED=1
     echo "warn: professor email top-up failed; publishing without it" >&2 ;;
esac

# Copy the newest sample onto the catalog's volatile columns: the static export
# reads them off `classes`, which no longer moves on its own without a crawl.
# With no fresh input this run, ask it to report staleness as an exit code.
SYNC_STALE=0
SYNC_ARGS=(--year "$UPDATE_YEAR" --semester "$UPDATE_SEM")
if [ "$PULL_FAILED" = "1" ] && [ "$UPDATE_CRAWL" != "1" ]; then
  SYNC_ARGS+=(--fail-if-stale)
fi
# `if ! cmd` would swallow the code (the negation itself succeeds), and the
# distinction between 3 (stale) and anything else is the point here.
sync_status=0
"$PY" -m scraper.sync_counts "${SYNC_ARGS[@]}" || sync_status=$?
if [ "$sync_status" = "3" ]; then
  SYNC_STALE=1
elif [ "$sync_status" != "0" ]; then
  exit "$sync_status"
fi

# Without a crawl only the collected term moved (counts overlay + trend), so
# only it is exported; a crawl may change any term and the explore index, and
# a pulled upcoming term may be new to index.json, and a changed professor
# email moves identities in every term and the explore index. A full export takes 10–20 s
# and an unchanged file produces no commit.
EXPORT_SCOPE="current"
[ "$UPDATE_CRAWL" = "1" ] && EXPORT_SCOPE="all"
[ "$CATALOG_PULLED" = "1" ] && EXPORT_SCOPE="all"
[ "$REP_EMAIL_CHANGED" = "1" ] && EXPORT_SCOPE="all"
# publish.sh exits 5 when it published but skipped a syllabus term: keep going
# so the checks below still run, and exit 5 last. Other failures abort as before.
publish_status=0
YEAR="$UPDATE_YEAR" SEM="$UPDATE_SEM" EXPORT_SCOPE="$EXPORT_SCOPE" \
PUBLISH_COMMIT_MESSAGE="${PUBLISH_COMMIT_MESSAGE:-chore(data): update}" \
  "$ROOT/scripts/publish.sh" full || publish_status=$?
if [ "$publish_status" != "0" ] && [ "$publish_status" != "5" ]; then
  exit "$publish_status"
fi

if [ "$DRIFT_FAILED" = "1" ]; then
  echo "error: published, but the catalog drift crawl failed" >&2
  exit 1
fi
if [ "$CATALOG_FAILED" = "1" ]; then
  echo "error: published, but the upcoming-term catalog pull failed or is stale" >&2
  exit 1
fi
if [ "$SYLLABUS_FAILED" = "1" ]; then
  echo "error: published, but the syllabus attachment pull failed or is stale" >&2
  exit 1
fi
if [ "$REP_EMAIL_FAILED" = "1" ]; then
  echo "error: published, but the professor email top-up failed" >&2
  exit 1
fi
if [ "$SYNC_STALE" = "1" ]; then
  echo "error: published, but no fresh counts arrived and the collection window is open" >&2
  exit 1
fi
if [ "$publish_status" = "5" ]; then
  exit 5
fi
