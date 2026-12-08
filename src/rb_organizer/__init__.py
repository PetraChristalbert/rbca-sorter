"""RB C-File Organizer package."""

from __future__ import annotations

from rb_organizer.models import (
    DocRule,
    FolderRule,
    LabelResult,
    LetterRule,
    NamingRules,
    PlannedMove,
    ReviewItem,
    RuleRef,
    SortingRules,
    SortPlan,
    TidyMapping,
    TidyRule,
    new_row_id,
)
from rb_organizer.rules import (
    RuleParseError,
    get_part_name,
    has_any_loose,
    load_naming_rules,
    load_sorting_rules,
    match_doc_rule,
    normalize_folder_path,
    read_rule_lines,
    squeeze_whitespace,
)

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "DocRule",
    "FolderRule",
    "LabelResult",
    "LetterRule",
    "NamingRules",
    "PlannedMove",
    "ReviewItem",
    "RuleParseError",
    "RuleRef",
    "SortPlan",
    "SortingRules",
    "TidyMapping",
    "TidyRule",
    "get_part_name",
    "has_any_loose",
    "load_naming_rules",
    "load_sorting_rules",
    "match_doc_rule",
    "new_row_id",
    "normalize_folder_path",
    "read_rule_lines",
    "squeeze_whitespace",
]
