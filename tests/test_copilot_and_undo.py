"""Unit tests for Copilot parser/verifier, execution, .DS_Store-aware Undo, and Control File."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from rb_organizer.control_file import copy_to_control_file
from rb_organizer.copilot import parse_copilot_answer
from rb_organizer.executor import (
    get_last_batch,
    invoke_effective_plan,
    undo_batch,
    write_batch_log,
)
from rb_organizer.planner import get_effective_plan, get_sort_plan
from rb_organizer.read_cache import ReadCache
from rb_organizer.rules import load_naming_rules, load_sorting_rules

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestCopilotAndUndo(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.sort_rules = load_sorting_rules(REPO_ROOT / "rules" / "Sorting Rules.txt")
        cls.name_rules = load_naming_rules(REPO_ROOT / "rules" / "Naming Rules.txt")

    def test_parse_copilot_answer_variants(self) -> None:
        raw = (
            "- VA Treatment Records / 20241020 - C&P Exam - 00660.pdf -> "
            "20241020 - C&P Exam - DBQ Knee and Lower Leg - 00660.pdf\n"
            "Miscellaneous / 20240106 - UNKNOWN - 00060.pdf -> "
            "20240106 - ILER IES - 00060.pdf | MOVE TO: Service Records\n"
            "NOTES:\n"
            "All files checked.\n"
        )
        parsed = parse_copilot_answer(raw)
        self.assertEqual(len(parsed.rows), 2)
        self.assertEqual(parsed.rows[0].folder, "VA Treatment Records")
        self.assertEqual(
            parsed.rows[0].new_name,
            "20241020 - C&P Exam - DBQ Knee and Lower Leg - 00660.pdf",
        )
        self.assertEqual(parsed.rows[1].move_to, "Service Records")
        self.assertEqual(parsed.notes, ["All files checked."])

    def test_execute_and_undo_with_ds_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfile = base / "Vet" / "C-File"
            misc = cfile / "Miscellaneous"
            misc.mkdir(parents=True)
            src_file = misc / "20240101 - DD214 - 00010.pdf"
            src_file.write_bytes(b"dummy pdf content")

            logs_dir = base / "logs"
            cache = ReadCache(cache_dir=base / "cache")

            plan = get_sort_plan(
                cfile,
                do_sort=True,
                do_rename=False,
                sort_rules=self.sort_rules,
                name_rules=self.name_rules,
                read_cache=cache,
                fast_only=True,
            )
            eff = get_effective_plan(plan, create_folders=True)

            with patch("rb_organizer.executor.get_logs_dir", return_value=logs_dir):
                exec_res = invoke_effective_plan(eff, read_cache=cache)
                self.assertEqual(len(exec_res.fails), 0)
                moved_file = cfile / "Service Records" / "20240101 - DD214 - 00010.pdf"
                self.assertTrue(moved_file.is_file())
                self.assertFalse(src_file.exists())

                # Simulate macOS Finder leaving .DS_Store in the newly created folder
                (cfile / "Service Records" / ".DS_Store").write_bytes(b"\x00\x00")

                log_path = write_batch_log(cfile, exec_res.done)
                self.assertIsNotNone(log_path)

                last = get_last_batch()
                self.assertIsNotNone(last)
                assert last is not None
                undo_res = undo_batch(last, read_cache=cache)
                self.assertEqual(len(undo_res.fails), 0)
                self.assertEqual(undo_res.undone, 1)
                self.assertTrue(src_file.is_file())
                self.assertFalse((cfile / "Service Records").exists())

    def test_control_file_copy_and_idempotent_resync(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vet = Path(tmp) / "Veteran"
            cfile = vet / "C-File"
            (cfile / "Service Records").mkdir(parents=True)
            f1 = cfile / "Service Records" / "20240101 - DD214 - 00010.pdf"
            f1.write_bytes(b"hello")

            res1 = copy_to_control_file(cfile)
            self.assertTrue(res1.created)
            self.assertEqual(res1.copied, 1)
            self.assertEqual(res1.same, 0)

            res2 = copy_to_control_file(cfile)
            self.assertFalse(res2.created)
            self.assertEqual(res2.copied, 0)
            self.assertEqual(res2.same, 1)

    def test_case_only_rename_and_partial_undo_preserves_log(self) -> None:
        from rb_organizer.executor import _safe_move_or_rename

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            src = base / "sample.pdf"
            dst = base / "Sample.pdf"
            src.write_bytes(b"abc")
            _safe_move_or_rename(src, dst)
            self.assertTrue(dst.is_file())
            self.assertEqual(dst.name, "Sample.pdf")

            # Partial undo failure should NOT rename batch_*.csv to *_undone.csv
            logs_dir = base / "logs"
            logs_dir.mkdir()
            with patch("rb_organizer.executor.get_logs_dir", return_value=logs_dir):
                from rb_organizer.executor import BatchEntry

                log_p = write_batch_log(
                    base,
                    [BatchEntry(action="Move", from_path=str(src), to_path=str(base / "missing.pdf"))],
                )
                assert log_p is not None
                last = get_last_batch()
                assert last is not None
                undo_res = undo_batch(last)
                self.assertEqual(len(undo_res.fails), 1)
                self.assertTrue(log_p.is_file())

    def test_api_run_first_pass_and_undo_end_to_end(self) -> None:
        from rb_organizer.api import OrganizerApi

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfile = base / "C-File"
            misc = cfile / "Miscellaneous"
            vatr = cfile / "VA Treatment Records"
            misc.mkdir(parents=True)
            vatr.mkdir(parents=True)
            (misc / "20240101 - DD214 - 00010.pdf").write_bytes(b"%PDF-1.4\n")

            logs_dir = base / "logs"
            with (
                patch("rb_organizer.executor.get_logs_dir", return_value=logs_dir),
                patch("rb_organizer.api.get_sorting_rules_path", return_value=REPO_ROOT / "rules" / "Sorting Rules.txt"),
                patch("rb_organizer.api.get_naming_rules_path", return_value=REPO_ROOT / "rules" / "Naming Rules.txt"),
                patch("rb_organizer.api.write_unsorted_report", return_value=None),
            ):
                api = OrganizerApi()
                res = api.run_first_pass(str(cfile), test_run=False, create_folders=True, all_folders=False)
                self.assertTrue(res["ok"], res)
                self.assertEqual(res["first_pass"]["executed_count"], 1)
                self.assertEqual(res["first_pass"]["error_count"], 0)
                moved = cfile / "Service Records" / "20240101 - DD214 - 00010.pdf"
                self.assertTrue(moved.is_file())
                self.assertEqual(res["first_pass"]["moves"][0]["current_path"], str(moved.resolve()))

                undo_res = api.undo_last_batch()
                self.assertTrue(undo_res["ok"], undo_res)
                self.assertEqual(undo_res["result"]["undone"], 1)
                self.assertTrue((misc / "20240101 - DD214 - 00010.pdf").is_file())

    def test_simulation_mode_leaves_disk_untouched(self) -> None:
        from rb_organizer.api import OrganizerApi

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cfile = base / "C-File"
            misc = cfile / "Miscellaneous"
            vatr = cfile / "VA Treatment Records"
            misc.mkdir(parents=True)
            vatr.mkdir(parents=True)
            src_pdf = misc / "20240101 - DD214 - 00010.pdf"
            src_pdf.write_bytes(b"%PDF-1.4\n")

            with (
                patch("rb_organizer.api.get_sorting_rules_path", return_value=REPO_ROOT / "rules" / "Sorting Rules.txt"),
                patch("rb_organizer.api.get_naming_rules_path", return_value=REPO_ROOT / "rules" / "Naming Rules.txt"),
            ):
                api = OrganizerApi()
                res = api.run_first_pass(
                    str(cfile), test_run=False, create_folders=True, all_folders=False, simulate=True
                )
                self.assertTrue(res["ok"], res)
                self.assertTrue(res["simulated"])
                self.assertEqual(res["first_pass"]["executed_count"], 1)
                # File must NOT have been moved, and Service Records must NOT have been created
                self.assertTrue(src_pdf.is_file())
                self.assertFalse((cfile / "Service Records").exists())
                self.assertFalse((base / "Control File").exists())


if __name__ == "__main__":
    unittest.main()
