"""Core data models for RB C-File Organizer."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field

DEFAULT_CUT_WORDS: tuple[str, ...] = (
    "with",
    "w/",
    "associated with",
    "secondary to",
    "due to",
    "related to",
    "as a result of",
    "caused by",
    "that is",
    "which",
)


def new_row_id() -> str:
    """Generate a unique hex identifier for planned/review rows."""
    return uuid.uuid4().hex


@dataclass
class RuleRef:
    """A non-blank, non-comment line read from a rules file with its 1-based line number."""

    line: int
    text: str


@dataclass
class LetterRule:
    """Part 2 entry in Sorting Rules.txt specifying a file-name token and page count to read."""

    name: str
    pages: int
    line: int = 0


@dataclass
class FolderRule:
    """A Part 1 (file name) or Part 4 (letter text) destination rule from Sorting Rules.txt."""

    primary: str
    fallback: str | None = None
    always_create: bool = False
    phrases: list[str] = field(default_factory=list)
    patterns: list[re.Pattern[str]] = field(default_factory=list)
    raw_header: str = ""
    line: int = 0
    for_type: str | None = None
    rename_to: str | None = None
    folders: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.folders and self.primary:
            self.folders = [self.primary]
            if self.fallback:
                self.folders.append(self.fallback)


@dataclass
class TidyMapping:
    """Target subfolder mapping for Part 5 tidy rules."""

    target: str
    phrases: list[str] = field(default_factory=list)
    patterns: list[re.Pattern[str]] = field(default_factory=list)


@dataclass
class TidyRule:
    """Part 5 rule splitting loose files in a folder between matching target(s) and a fallback."""

    source_folder: str
    mappings: list[TidyMapping] = field(default_factory=list)
    fallback: str | None = None

    @property
    def match_folder(self) -> str | None:
        """Primary matching target folder (Part 5 'Matching files go to = ...')."""
        return self.mappings[0].target if self.mappings else None


@dataclass
class SortingRules:
    """Parsed representation of Sorting Rules.txt."""

    by_name: list[FolderRule] = field(default_factory=list)
    letters: list[LetterRule] = field(default_factory=list)
    allowed: set[str] = field(default_factory=set)
    by_text: list[FolderRule] = field(default_factory=list)
    tidy: TidyRule | None = None
    allowed_display: dict[str, str] = field(default_factory=dict)

    def is_allowed(self, folder: str) -> bool:
        """Return True if a folder is permitted by Part 3 (or if Part 3 is empty)."""
        if not self.allowed:
            return True
        normalized = folder.strip().replace("\\", "/").strip("/").casefold()
        return normalized in self.allowed


@dataclass
class DocRule:
    """A Part 4 non-DBQ document matching rule from Naming Rules.txt.

    Evaluation semantics match Get-SimpleRuleResult in RB C-File Organizer.bat:
    OR within each condition list (title_phrases, anywhere_phrases, patterns)
    and AND across all non-empty condition lists.
    """

    label: str
    title_phrases: list[str] = field(default_factory=list)
    anywhere_phrases: list[str] = field(default_factory=list)
    patterns: list[re.Pattern[str]] = field(default_factory=list)
    line: int = 0


@dataclass
class NamingRules:
    """Parsed representation of Naming Rules.txt."""

    rename_contains: str = "C&P Exam"
    mo_label: str = "MO DBQ (CONDITION)"
    name_mo_by_condition: bool = True
    cut_words: list[str] = field(default_factory=lambda: list(DEFAULT_CUT_WORDS))
    keep_caps: set[str] = field(default_factory=set)
    max_pages: int = 6
    approved: set[str] = field(default_factory=set)
    dbq_titles: list[tuple[str, str]] = field(default_factory=list)
    doc_rules: list[DocRule] = field(default_factory=list)
    keep_mo_brackets: bool = False


@dataclass
class LabelResult:
    """Result of classifying a C&P exam PDF against NamingRules."""

    label: str | None
    confident: bool
    reason: str


@dataclass
class PlannedMove:
    """A planned sort and/or rename action for a single file."""

    row_id: str
    src_folder: str
    name: str
    new_name: str
    target_folder: str
    fallback_folder: str | None
    always_create: bool
    via: str
    action: str  # "SORT", "RENAME", "RENAME_AND_SORT"
    is_move: bool
    is_rename: bool
    file_path: str


@dataclass
class ReviewItem:
    """A review/attention/skip row shown in First Pass or Second Pass UI."""

    row_id: str
    file_path: str
    name: str
    src_folder: str
    action: str  # "SKIP", "SORT", "RENAME", "RENAME_AND_SORT"
    new_name: str
    target_folder: str
    check_status: str
    needs_attention: bool
    why: str
    copilot_raw: str | None = None


@dataclass
class SortPlan:
    """Complete dry-run plan for organizing a C-File."""

    cfile: str
    cfile_note: str | None = None
    moves: list[PlannedMove] = field(default_factory=list)
    skips: list[ReviewItem] = field(default_factory=list)
    stays: list[ReviewItem] = field(default_factory=list)
    unchanged_count: int = 0
    for_second_pass: list[ReviewItem] = field(default_factory=list)
