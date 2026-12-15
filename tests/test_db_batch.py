from __future__ import annotations

import sqlite3
import unittest

from scraper import db
from tests._helpers import make_memory_db


class _CountingConn:
    """sqlite3 wrapper that counts INSERT statements sent to execute()."""

    def __init__(self, raw: sqlite3.Connection) -> None:
        self._raw = raw
        self.insert_statements = 0

    def execute(self, sql: str, params=()):
        if sql.lstrip().upper().startswith("INSERT"):
            self.insert_statements += 1
        return self._raw.execute(sql, params)

    def executemany(self, sql: str, seq):
        raise AssertionError(
            "row-at-a-time executemany is a per-row network round trip on a "
            "remote libSQL connection; use db.insert_chunked instead"
        )

    def commit(self) -> None:
        self._raw.commit()


class SampleCountsBatchingTests(unittest.TestCase):
    def _conn(self, n_classes: int) -> _CountingConn:
        raw = make_memory_db()
        raw.executemany(
            "INSERT INTO classes (year, shtm_fg, deta_shtm_fg, term, sbjt_cd,"
            " lt_no, subh_cd, name, applied, quota)"
            " VALUES ('2026','U1','U2','T1',?,?,'000','c',?,30)",
            [(f"M{i:05d}", "001", i) for i in range(n_classes)],
        )
        raw.commit()
        return _CountingConn(raw)

    def test_samples_insert_in_chunks_not_per_row(self) -> None:
        conn = self._conn(250)

        inserted = db.sample_counts(
            conn, [("2026", "T1")], ts="2026-09-01T09:00:00",
            collect_cart=False, collect_enrolled=True,
        )

        self.assertEqual(inserted, 250)
        got = conn.execute("SELECT COUNT(*) FROM count_samples").fetchone()[0]
        self.assertEqual(got, 250)
        # 250 samples + 250 count_latest upserts at ~100 rows per statement,
        # plus the single count_passes row: a handful of INSERTs, never one
        # per row
        self.assertLessEqual(conn.insert_statements, 10)

    def test_default_sample_ts_uses_collection_timezone(self) -> None:
        """A runner whose clock is UTC must still stamp samples in the
        configured collection timezone, or the 인원 추이 series mixes offsets."""
        import datetime as dt
        import os
        from unittest import mock
        from zoneinfo import ZoneInfo

        conn = self._conn(1)
        with mock.patch.dict(os.environ, {"COLLECTION_TIMEZONE": "Asia/Seoul"}):
            db.sample_counts(conn, [("2026", "T1")],
                             collect_cart=False, collect_enrolled=True)
        ts = conn.execute("SELECT ts FROM count_samples").fetchone()[0]

        expected = dt.datetime.now(ZoneInfo("Asia/Seoul"))
        got = dt.datetime.fromisoformat(ts)
        self.assertIsNone(got.tzinfo)   # stored naive, like every existing row
        delta = abs((expected.replace(tzinfo=None) - got).total_seconds())
        self.assertLess(delta, 60, f"ts {ts} not in Asia/Seoul wall-clock time")



class InsertChunkedTests(unittest.TestCase):
    def _dst(self):
        conn = sqlite3.connect(":memory:")
        conn.execute("CREATE TABLE t (a INTEGER, b TEXT)")
        return conn

    def test_inserts_all_rows_across_chunks(self) -> None:
        dst = self._dst()
        rows = [(i, f"r{i}") for i in range(7)]
        statements = db.insert_chunked(dst, "t", ["a", "b"], rows, chunk_rows=3)
        self.assertEqual(dst.execute("SELECT a, b FROM t ORDER BY a").fetchall(), rows)
        self.assertEqual(statements, 3)  # 3 + 3 + 1

    def test_handles_empty_rows(self) -> None:
        dst = self._dst()
        self.assertEqual(db.insert_chunked(dst, "t", ["a", "b"], [], chunk_rows=3), 0)
        self.assertEqual(dst.execute("SELECT COUNT(*) FROM t").fetchone()[0], 0)

    def test_preserves_null_values(self) -> None:
        dst = self._dst()
        rows = [(1, None), (None, "x")]
        db.insert_chunked(dst, "t", ["a", "b"], rows, chunk_rows=10)
        self.assertEqual(dst.execute("SELECT a, b FROM t ORDER BY rowid").fetchall(), rows)


if __name__ == "__main__":
    unittest.main()
