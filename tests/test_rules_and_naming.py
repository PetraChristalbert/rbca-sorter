"""Unit tests for rule parsers and C&P exam / MO DBQ naming engine."""

from __future__ import annotations

import unittest
from pathlib import Path

from rb_organizer.naming import get_condition_case, get_exam_label
from rb_organizer.rules import load_naming_rules, load_sorting_rules, normalize_folder_path

REPO_ROOT = Path(__file__).resolve().parents[1]
SORT_RULES_PATH = REPO_ROOT / "rules" / "Sorting Rules.txt"
NAME_RULES_PATH = REPO_ROOT / "rules" / "Naming Rules.txt"


class TestRulesAndNaming(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.sort_rules = load_sorting_rules(SORT_RULES_PATH)
        cls.name_rules = load_naming_rules(NAME_RULES_PATH)

    def test_sorting_rules_loaded_and_normalized(self) -> None:
        self.assertGreaterEqual(len(self.sort_rules.by_name), 10)
        self.assertIsNotNone(self.sort_rules.tidy)
        assert self.sort_rules.tidy is not None
        self.assertEqual(self.sort_rules.tidy.source_folder, "Original Claim")
        self.assertEqual(self.sort_rules.tidy.match_folder, "Original Claim/0995-526-ITF")
        self.assertEqual(self.sort_rules.tidy.fallback, "Original Claim/Other Claim Files")
        for rule in self.sort_rules.by_name:
            self.assertNotIn("\\", rule.primary)

    def test_normalize_folder_path(self) -> None:
        self.assertEqual(
            normalize_folder_path(r"Original Claim\0995-526-ITF"),
            "Original Claim/0995-526-ITF",
        )
        self.assertEqual(normalize_folder_path("  VA Treatment Records/ "), "VA Treatment Records")

    def test_naming_rules_loaded(self) -> None:
        self.assertIn("DBQ Knee and Lower Leg", self.name_rules.approved)
        self.assertIn(self.name_rules.mo_label, self.name_rules.approved)
        self.assertIn("PTSD", self.name_rules.keep_caps)
        self.assertGreaterEqual(len(self.name_rules.dbq_titles), 50)
        self.assertGreaterEqual(len(self.name_rules.doc_rules), 25)

    def test_condition_case_preserves_apostrophes(self) -> None:
        self.assertEqual(
            get_condition_case("veteran's left knee condition", self.name_rules),
            "Veteran's Left Knee Condition",
        )
        self.assertEqual(
            get_condition_case("ptsd and gerd of the esophagus", self.name_rules),
            "PTSD and GERD of the Esophagus",
        )

    def test_standard_dbq_urinary_tract_and_mental_disorders(self) -> None:
        text_urinary = (
            "Urinary Tract (Including Kidney, Bladder, Urethra) Conditions\n"
            "Disability Benefits Questionnaire\n"
        )
        res = get_exam_label(text_urinary, self.name_rules)
        self.assertTrue(res.confident)
        self.assertEqual(res.label, "DBQ Urinary Tract")

        text_mental = (
            "Mental Disorders (Other Than PTSD and Eating Disorders)\n"
            "Disability Benefits Questionnaire\n"
        )
        res_m = get_exam_label(text_mental, self.name_rules)
        self.assertTrue(res_m.confident)
        self.assertEqual(res_m.label, "DBQ Mental Disorders")

    def test_mo_dbq_cause_vs_condition(self) -> None:
        text = (
            "Medical Opinion Disability Benefits Questionnaire\n"
            "Section II - Restatement of Requested Opinion\n"
            "Is the Veteran's sleep apnea at least as likely as not proximately due to PTSD?\n"
            "Indicate type of exam: DBQ RESP Sleep Apnea\n"
        )
        res = get_exam_label(text, self.name_rules)
        self.assertTrue(res.confident)
        self.assertEqual(res.label, "MO DBQ (Sleep Apnea)")

    def test_mo_dbq_multiple_conditions_and_side_first(self) -> None:
        text = (
            "Medical Opinion Disability Benefits Questionnaire\n"
            "Section 1 - Restatement of Requested Opinion\n"
            "Does the Veteran have a diagnosis of the Veteran's claimed conditions, "
            "to include: A) Migraine B) Fibromyalgia that is at least as likely as not...\n"
        )
        res = get_exam_label(text, self.name_rules)
        self.assertTrue(res.confident)
        self.assertEqual(res.label, "MO DBQ (Migraine; Fibromyalgia)")

        text_side = (
            "Medical Opinion Disability Benefits Questionnaire\n"
            "Section II - Restatement of Requested Opinion\n"
            "Is the Veteran's ankle condition (right) at least as likely as not incurred in service?\n"
        )
        res_side = get_exam_label(text_side, self.name_rules)
        self.assertTrue(res_side.confident)
        self.assertEqual(res_side.label, "MO DBQ (Right Ankle)")

    def test_imaging_body_part_extraction(self) -> None:
        text = (
            "Diagnostic Radiology Report\n"
            "Exam: Three views of the ankle right\n"
            "Findings: No acute fracture.\n"
            "Impression: Normal right ankle.\n"
        )
        res = get_exam_label(text, self.name_rules)
        self.assertTrue(res.confident)
        self.assertEqual(res.label, "Imaging (Right Ankle)")


if __name__ == "__main__":
    unittest.main()
