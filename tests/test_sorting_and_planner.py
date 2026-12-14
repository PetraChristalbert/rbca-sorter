"""Unit tests for sorting helpers, filename sanitization, and planner."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from rb_organizer.planner import get_effective_plan, get_sort_plan
from rb_organizer.read_cache import ReadCache
from rb_organizer.rules import load_naming_rules, load_sorting_rules
from rb_organizer.sorting import (
    find_folder_by_name,
    find_subfolder,
    resolve_cfile_folder,
    sanitize_filename,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestSortingAndPlanner(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.sort_rules = load_sorting_rules(REPO_ROOT / "rules" / "Sorting Rules.txt")
        cls.name_rules = load_naming_rules(REPO_ROOT / "rules" / "Naming Rules.txt")

    def test_sanitize_filename_windows_safe(self) -> None:
        self.assertEqual(sanitize_filename("Scars / Disfigurement"), "Scars - Disfigurement")
        self.assertEqual(sanitize_filename("Sleep Study & CPAP"), "Sleep Study and CPAP")
        self.assertEqual(sanitize_filename('Bad:File*Name?"<>|'), "BadFileName")

    def test_case_insensitive_folder_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            vet = Path(tmp) / "Doe, John"
            cfile = vet / "C-File"
            (cfile / "miscellaneous").mkdir(parents=True)
            (cfile / "VA Treatment Records").mkdir(parents=True)

            resolved = resolve_cfile_folder(vet)
            self.assertIsNotNone(resolved)
            assert resolved is not None
            cfile_path, note = resolved
            self.assertEqual(cfile_path.resolve(), cfile.resolve())
            self.assertIsNotNone(note)

            misc = find_subfolder(cfile_path, "Miscellaneous")
            self.assertIsNotNone(misc)
            assert misc is not None
            self.assertEqual(misc.name, "miscellaneous")

    def test_find_folder_by_name_rules(self) -> None:
        hit = find_folder_by_name("20240101 - DD214 - 00010.pdf", self.sort_rules)
        self.assertIsNotNone(hit)
        assert hit is not None
        self.assertEqual(hit[0].primary, "Service Records")

        hit_claim = find_folder_by_name("20240101 - VA 21-526EZ - 00020.pdf", self.sort_rules)
        self.assertIsNotNone(hit_claim)
        assert hit_claim is not None
        self.assertEqual(hit_claim[0].primary, "Original Claim/0995-526-ITF")

    def test_planner_sorts_misc_and_tidies_original_claim(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfile = Path(tmp) / "C-File"
            misc = cfile / "Miscellaneous"
            orig = cfile / "Original Claim"
            vatr = cfile / "VA Treatment Records"
            misc.mkdir(parents=True)
            orig.mkdir(parents=True)
            vatr.mkdir(parents=True)

            (misc / "20240101 - DD-214 - 00010.pdf").write_bytes(b"%PDF-1.4\n")
            (orig / "20240102 - 20-0995 - 00020.pdf").write_bytes(b"%PDF-1.4\n")
            (orig / "20240103 - Random Letter - 00030.pdf").write_bytes(b"%PDF-1.4\n")

            cache = ReadCache(cache_dir=Path(tmp) / "cache")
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
            targets = {m.name: m.target_folder for m in eff.moves}
            self.assertEqual(targets["20240101 - DD-214 - 00010.pdf"], "Service Records")
            self.assertEqual(targets["20240102 - 20-0995 - 00020.pdf"], "Original Claim/0995-526-ITF")
            self.assertEqual(
                targets["20240103 - Random Letter - 00030.pdf"],
                "Original Claim/Other Claim Files",
            )

    def test_symlinked_mount_cfile_preserves_mount_prefix(self) -> None:
        import os

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            real_target = base / "real_egnyte_store" / "Vet" / "C-File"
            (real_target / "Miscellaneous").mkdir(parents=True)
            (real_target / "VA Treatment Records").mkdir(parents=True)
            (real_target / "Miscellaneous" / "20240101 - DD214 - 00010.pdf").write_bytes(b"%PDF-1.4\n")

            mount_link = base / "Volumes" / "rocketbenefits"
            mount_link.parent.mkdir(parents=True)
            os.symlink(base / "real_egnyte_store", mount_link)

            mounted_cfile = mount_link / "Vet" / "C-File"
            resolved = resolve_cfile_folder(str(mounted_cfile))
            self.assertIsNotNone(resolved)
            assert resolved is not None
            self.assertEqual(str(resolved[0]), str(mounted_cfile))

            cache = ReadCache(cache_dir=base / "cache")
            plan = get_sort_plan(
                resolved[0],
                do_sort=True,
                do_rename=False,
                sort_rules=self.sort_rules,
                name_rules=self.name_rules,
                read_cache=cache,
                fast_only=True,
            )
            eff = get_effective_plan(plan, create_folders=True)
            self.assertEqual(len(eff.moves), 1)
            self.assertTrue(eff.moves[0].file_path.startswith(str(mounted_cfile)))

    def test_trailing_space_and_nfc_nfd_reconciliation(self) -> None:
        import unicodedata

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            # Trailing space in client folder name + NFC accented character
            client_dir = base / ("José García ")
            cfile = client_dir / "C-File"
            (cfile / "Service Records").mkdir(parents=True)

            # Query with NFD (as macOS Cocoa emits) while disk has NFC
            nfd_query = unicodedata.normalize("NFD", str(cfile))
            resolved = resolve_cfile_folder(nfd_query)
            self.assertIsNotNone(resolved)
            assert resolved is not None
            self.assertEqual(resolved[0].name, "C-File")
            self.assertEqual(resolved[0].parent.name, "José García ")


if __name__ == "__main__":
    unittest.main()
