from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scraper"))
import backfill_rep_email as bre  # noqa: E402

OLD = "2026-07-01T00:00:00Z"
NEW = "2099-01-01T00:00:00Z"


def _key(year, sem, code):
    return (year, sem, "U000300001", code, "001", "000")


class ScheduledRepEmailTests(unittest.TestCase):
    """scripts/update.sh tops up professor emails every run (2026-12-20)."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "t.db"
        conn = sqlite3.connect(self.db)
        conn.execute("""CREATE TABLE classes (year TEXT, shtm_fg TEXT, deta_shtm_fg TEXT,
            sbjt_cd TEXT, lt_no TEXT, subh_cd TEXT, professor TEXT)""")
        bre.ensure_table(conn)
        rows = {
            "NEWCLASS": ("2027", "U000200001", "", None),            # no row yet
            "ERRORED": ("2026", "U000200002", "김교수", (0, None, OLD)),
            "ASSIGNED": ("2026", "U000200002", "이교수", (1, None, OLD)),  # prof assigned since
            "UNASSIGNED": ("2027", "U000200001", "", (1, None, OLD)),     # still no professor
            "FRESH": ("2026", "U000200002", "박교수", (1, None, NEW)),     # asked recently
            "HASEMAIL": ("2025", "U000200001", "최교수", (1, "c@snu.ac.kr", OLD)),
        }
        for code, (year, sem, prof, cached) in rows.items():
            key = _key(year, sem, code)
            conn.execute("INSERT INTO classes VALUES (?,?,?,?,?,?,?)", (*key, prof))
            if cached:
                ok, email, at = cached
                conn.execute("""INSERT INTO class_rep_email (year, shtm_fg, deta_shtm_fg,
                    sbjt_cd, lt_no, subh_cd, rep_email, ok, fetched_at)
                    VALUES (?,?,?,?,?,?,?,?,?)""", (*key, email, ok, at))
        conn.commit()
        conn.close()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _codes(self, work):
        return [k[3] for k in work]

    def test_scheduled_worklist_picks_new_errored_and_newly_assigned_rows(self) -> None:
        conn = sqlite3.connect(self.db)
        work = bre.worklist(conn, False, None, recheck_before="2026-12-17T00:00:00Z")
        conn.close()
        # newest term first; recently asked, still-unassigned and emailed rows stay
        self.assertEqual(self._codes(work), ["NEWCLASS", "ASSIGNED", "ERRORED"])

    def test_plain_backfill_worklist_is_unchanged(self) -> None:
        conn = sqlite3.connect(self.db)
        self.assertEqual(self._codes(bre.worklist(conn, False, None)), ["NEWCLASS"])
        self.assertEqual(self._codes(bre.worklist(conn, True, None)), ["ERRORED", "NEWCLASS"])
        conn.close()

    def _run(self, answers):
        def fake_fetch(_http, key):
            email = answers.get(key[3])
            if email == "NOANSWER":
                return None
            if email == "FAIL":
                return {"ok": 0, "http_status": -1, "rep_email": None, "rep_email2": None,
                        "prof_nm": None, "list03_rowcnt": None}
            return {"ok": 1, "http_status": 201, "rep_email": email, "rep_email2": None,
                    "prof_nm": "x" if email else None, "list03_rowcnt": "1"}
        argv = ["backfill_rep_email.py", "--scheduled", "--db", str(self.db), "--rps", "0"]
        with mock.patch.object(sys, "argv", argv), \
             mock.patch.object(bre.snu_session, "mint_session",
                               return_value={"cookies": {}, "ua": "t"}) as self.mint, \
             mock.patch.object(bre, "fetch_one", side_effect=fake_fetch), \
             mock.patch("builtins.print"):
            return bre.main()

    def test_exit_4_when_an_email_was_stored(self) -> None:
        self.assertEqual(self._run({"ASSIGNED": "lee@snu.ac.kr"}), bre.EXIT_CHANGED)
        conn = sqlite3.connect(self.db)
        row = conn.execute("SELECT rep_email, ok FROM class_rep_email WHERE sbjt_cd='ASSIGNED'").fetchone()
        conn.close()
        self.assertEqual(row, ("lee@snu.ac.kr", 1))

    def test_exit_0_when_no_email_changed(self) -> None:
        self.assertEqual(self._run({}), 0)

    def test_exit_3_when_a_request_failed(self) -> None:
        self.assertEqual(self._run({"NEWCLASS": "FAIL", "ASSIGNED": "lee@snu.ac.kr"}), bre.EXIT_FAILED)

    def test_a_class_without_an_answer_is_cached_and_does_not_fail_the_run(self) -> None:
        # sugang answers some old classes with no JSON even on a fresh session
        self.assertEqual(self._run({"ERRORED": "NOANSWER", "ASSIGNED": "lee@snu.ac.kr"}),
                         bre.EXIT_CHANGED)
        conn = sqlite3.connect(self.db)
        row = conn.execute("SELECT ok, http_status FROM class_rep_email WHERE sbjt_cd='ERRORED'").fetchone()
        conn.close()
        self.assertEqual(row, (1, -2))
        self.assertEqual(self.mint.call_count, 2)      # one re-mint for that class

    def test_many_unanswered_classes_fail_the_run(self) -> None:
        conn = sqlite3.connect(self.db)
        for i in range(12):
            conn.execute("INSERT INTO classes VALUES (?,?,?,?,?,?,?)",
                         (*_key("2027", "U000200001", f"NA{i:02d}"), ""))
        conn.commit()
        conn.close()
        answers = {f"NA{i:02d}": "NOANSWER" for i in range(12)}
        self.assertEqual(self._run(answers), bre.EXIT_FAILED)

    def test_nothing_to_do_mints_no_session(self) -> None:
        conn = sqlite3.connect(self.db)
        conn.execute("DELETE FROM classes WHERE sbjt_cd IN ('NEWCLASS','ERRORED','ASSIGNED')")
        conn.commit()
        conn.close()
        self.assertEqual(self._run({}), 0)
        self.mint.assert_not_called()


if __name__ == "__main__":
    unittest.main()
