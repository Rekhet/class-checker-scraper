from __future__ import annotations

import unittest

from scraper import export_json as ej


class RecentTermIdentityTests(unittest.TestCase):
    """A term collected after the last rep-email backfill must not split a
    professor from their email-era history (2026-12-17 usability test #15)."""

    def setUp(self) -> None:
        self.synth = ej._synth_id("이상열", "기계공학부")
        self.email = ej._email_id("someone@snu.ac.kr")

    def test_email_less_offering_joins_the_unique_email_identity(self) -> None:
        resolve = ej._build_resolver({"merges": [], "splits": []}, {self.synth: {self.email}})
        self.assertEqual(resolve("이상열", "기계공학부", ("2027", "U000200001U000300001"), None), self.email)
        self.assertEqual(resolve("이상열", "기계공학부", ("2025", "U000200002U000300001"),
                                 "someone@snu.ac.kr"), self.email)

    def test_homonyms_with_two_emails_stay_synthetic(self) -> None:
        other = ej._email_id("other@snu.ac.kr")
        resolve = ej._build_resolver({"merges": [], "splits": []}, {self.synth: {self.email, other}})
        self.assertEqual(resolve("이상열", "기계공학부", ("2027", "U000200001U000300001"), None), self.synth)

    def test_curated_split_still_wins_on_the_synthetic_path(self) -> None:
        identity = {"merges": [], "splits": [{"name": "이상열", "dept": "기계공학부",
                                              "cutoffTerm": "2020-1", "before": "old", "after": "new"}]}
        resolve = ej._build_resolver(identity, {self.synth: {self.email}})
        self.assertEqual(resolve("이상열", "기계공학부", ("2027", "U000200001U000300001"), None), "new")


class AlternateEmailTests(unittest.TestCase):
    """2026-12-20: one person under two school addresses, linked by profEmail2."""

    def _conn(self, rows):
        import sqlite3
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("""CREATE TABLE class_rep_email (year, shtm_fg, deta_shtm_fg, sbjt_cd, lt_no,
            subh_cd, rep_email, rep_email2, prof_nm, ok)""")
        for i, (e1, e2, name) in enumerate(rows):
            conn.execute("INSERT INTO class_rep_email VALUES ('2026','U1','U3',?, '001','000',?,?,?,1)",
                         (f"C{i}", e1, e2, f"{name} (대표교수)"))
        return conn

    def test_alternate_equal_to_another_school_email_merges_same_name(self) -> None:
        conn = self._conn([("a@snu.ac.kr", "x@mail.com", "김현철"),
                           ("a@snu.ac.kr", None, "김현철"),
                           ("b@snu.ac.kr", "a@snu.ac.kr", "김현철")])
        emails = set(ej._load_rep_emails(conn).values())
        self.assertEqual(emails, {"a@snu.ac.kr"})            # the busier address wins

    def test_different_names_never_merge(self) -> None:
        conn = self._conn([("office@snu.ac.kr", None, "홍길동"),
                           ("b@snu.ac.kr", "office@snu.ac.kr", "김철수")])
        self.assertEqual(set(ej._load_rep_emails(conn).values()), {"office@snu.ac.kr", "b@snu.ac.kr"})


if __name__ == "__main__":
    unittest.main()
