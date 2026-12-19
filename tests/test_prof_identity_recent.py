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


if __name__ == "__main__":
    unittest.main()
