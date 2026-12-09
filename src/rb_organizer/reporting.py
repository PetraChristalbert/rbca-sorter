"""Daily per-user Unsorted Report CSV writer with 30-day retention."""

from __future__ import annotations

import csv
import os
import re
import time
from datetime import datetime
from pathlib import Path

from rb_organizer.planner import EffectivePlan
from rb_organizer.platform_paths import get_current_username, get_unsorted_report_dir

REPORT_KEEP_DAYS = 30
_DATE_PREFIX_RE = re.compile(r"^\d{8}\s*-\s*")
_ID_SUFFIX_RE = re.compile(r"\s*-\s*\d+(?:_\w+)?\.pdf$", re.IGNORECASE)


def get_doc_type(name: str) -> str:
    """Extract document type from 'YYYYMMDD - Doc Type - ID.pdf'."""
    t = _DATE_PREFIX_RE.sub("", name)
    return _ID_SUFFIX_RE.sub("", t)


def _same_path(a: str, b: str) -> bool:
    if not a or not b:
        return False
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def write_unsorted_report(cfile: str | Path, eff: EffectivePlan) -> Path | None:
    """Write or update today's per-user Unsorted Report CSV (never raises)."""
    try:
        report_dir = get_unsorted_report_dir(create=True)
        user = get_current_username()
        today = datetime.now().strftime("%Y-%m-%d")
        csv_path = report_dir / f"{today} - {user}.csv"
        cfile_str = os.path.abspath(str(cfile))

        rows: list[dict[str, str]] = []
        if csv_path.is_file():
            with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
                for r in csv.DictReader(handle):
                    if not _same_path(r.get("C-File", ""), cfile_str):
                        rows.append(dict(r))

        when = datetime.now().strftime("%Y-%m-%d %H:%M")
        for item in eff.skips:
            rows.append(
                {
                    "When": when,
                    "PA": user,
                    "List": "Attention",
                    "Document type": get_doc_type(item.name),
                    "File": item.name,
                    "Why": item.why,
                    "C-File": cfile_str,
                }
            )
        for item in eff.stays:
            rows.append(
                {
                    "When": when,
                    "PA": user,
                    "List": "Unsorted",
                    "Document type": get_doc_type(item.name),
                    "File": item.name,
                    "Why": item.why,
                    "C-File": cfile_str,
                }
            )

        if rows:
            fieldnames = ["When", "PA", "List", "Document type", "File", "Why", "C-File"]
            with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows)
        elif csv_path.is_file():
            csv_path.unlink()

        cutoff = time.time() - (REPORT_KEEP_DAYS * 86400)
        for f in report_dir.glob("*.csv"):
            try:
                if f.is_file() and f.stat().st_mtime < cutoff:
                    f.unlink()
            except OSError:
                pass

        return csv_path if rows else None
    except Exception:
        return None
