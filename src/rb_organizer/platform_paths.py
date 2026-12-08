"""Cross-platform application data, rules, report, and OS integration paths."""

from __future__ import annotations

import ctypes
import getpass
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

APP_NAME = "RB C-File Organizer"
LINUX_APP_DIR_NAME = "rb-cfile-organizer"

SORTING_RULES_FILE = "Sorting Rules.txt"
NAMING_RULES_FILE = "Naming Rules.txt"
COPILOT_PROMPT_FILE = "Copilot Prompt.txt"
README_FILE = "READ ME.txt"

UNSORTED_REPORT_DIR_NAME = "Unsorted Report"
DESKTOP_TEST_RUNS_DIR_NAME = "C-File Organizer Test Runs"

_REQUIRED_RULE_FILES: tuple[str, ...] = (SORTING_RULES_FILE, NAMING_RULES_FILE)
_SEED_RULE_FILES: tuple[str, ...] = (
    SORTING_RULES_FILE,
    NAMING_RULES_FILE,
    COPILOT_PROMPT_FILE,
    README_FILE,
)


def get_app_data_dir(create: bool = True) -> Path:
    """Return the local, non-synced, PII-safe application data directory.

    - macOS: ``~/Library/Application Support/RB C-File Organizer``
    - Windows: ``%LOCALAPPDATA%\\RB C-File Organizer``
    - Linux/other: ``~/.local/share/rb-cfile-organizer`` (respecting ``XDG_DATA_HOME``)
    """
    if sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support" / APP_NAME
    elif sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            base = Path(local_app_data) / APP_NAME
        else:
            base = Path.home() / "AppData" / "Local" / APP_NAME
    else:
        xdg_data = os.environ.get("XDG_DATA_HOME")
        if xdg_data:
            base = Path(xdg_data) / LINUX_APP_DIR_NAME
        else:
            base = Path.home() / ".local" / "share" / LINUX_APP_DIR_NAME

    if create:
        base.mkdir(parents=True, exist_ok=True)
    return base


def get_logs_dir(create: bool = True) -> Path:
    """Return the local logs directory (``<app_data>/logs``)."""
    path = get_app_data_dir(create=create) / "logs"
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def get_read_cache_dir(create: bool = True) -> Path:
    """Return the local PDF read-cache directory (``<app_data>/read-cache``)."""
    path = get_app_data_dir(create=create) / "read-cache"
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def get_settings_path() -> Path:
    """Return the path to ``settings.json`` in local app data."""
    return get_app_data_dir(create=True) / "settings.json"


def load_settings() -> dict[str, Any]:
    """Load user settings from ``settings.json``, returning ``{}`` if missing or invalid."""
    settings_path = get_app_data_dir(create=False) / "settings.json"
    if not settings_path.is_file():
        return {}
    try:
        raw = json.loads(settings_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(settings: dict[str, Any]) -> None:
    """Persist user settings to ``settings.json`` atomically."""
    settings_path = get_settings_path()
    payload = json.dumps(settings, indent=2, sort_keys=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(settings_path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_name, settings_path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def is_app_translocated(path: str | Path) -> bool:
    """Return True if *path* resides under macOS Gatekeeper App Translocation."""
    normalized = str(path).replace("\\", "/")
    return "/AppTranslocation/" in normalized or "/apptranslocation/" in normalized.lower()


def _has_required_rules(directory: Path) -> bool:
    """Return True if *directory* contains both Sorting Rules.txt and Naming Rules.txt."""
    if not directory.is_dir():
        return False
    return all((directory / name).is_file() for name in _REQUIRED_RULE_FILES)


def _find_macos_app_bundle(executable_path: Path) -> Path | None:
    """Walk upward from *executable_path* to find an enclosing ``.app`` bundle."""
    for candidate in (executable_path, *executable_path.parents):
        if candidate.suffix.lower() == ".app" and candidate.is_dir():
            return candidate
    return None


def _get_repo_root() -> Path:
    """Return the repository root directory when running from source."""
    # src/rb_organizer/platform_paths.py -> parents[2] is repo root
    parents = Path(__file__).resolve().parents
    return parents[2] if len(parents) > 2 else parents[-1]


def _get_tier1_sibling_dir() -> Path | None:
    """Return the Tier 1 sibling directory (or None if App Translocated)."""
    if getattr(sys, "frozen", False):
        exe_path = Path(sys.executable).resolve()
        if is_app_translocated(exe_path):
            return None
        if sys.platform == "darwin":
            bundle = _find_macos_app_bundle(exe_path)
            if bundle is not None:
                if is_app_translocated(bundle):
                    return None
                return bundle.parent
        return exe_path.parent
    return _get_repo_root()


def get_bundled_rules_dir() -> Path | None:
    """Locate bundled default rules in PyInstaller MEIPASS, macOS .app Resources, or repo."""
    candidates: list[Path] = []

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        meipass_path = Path(meipass)
        candidates.append(meipass_path / "rules")
        candidates.append(meipass_path)

    if getattr(sys, "frozen", False):
        exe_path = Path(sys.executable).resolve()
        if sys.platform == "darwin":
            bundle = _find_macos_app_bundle(exe_path)
            if bundle is not None:
                candidates.append(bundle / "Contents" / "Resources" / "rules")
                candidates.append(bundle / "Contents" / "Resources")
        candidates.append(exe_path.parent / "rules")
        candidates.append(exe_path.parent)

    repo_root = _get_repo_root()
    candidates.append(repo_root / "rules")
    candidates.append(repo_root)

    for candidate in candidates:
        if _has_required_rules(candidate):
            return candidate

    for candidate in candidates:
        if candidate.is_dir() and any((candidate / f).is_file() for f in _SEED_RULE_FILES):
            return candidate

    return None


def _seed_user_rules_dir(target_dir: Path) -> None:
    """Copy missing default rule/prompt files into Tier 2 ``<app_data>/rules``."""
    target_dir.mkdir(parents=True, exist_ok=True)
    source_dir = get_bundled_rules_dir()
    if source_dir is None or source_dir.resolve() == target_dir.resolve():
        return

    for filename in _SEED_RULE_FILES:
        src = source_dir / filename
        dst = target_dir / filename
        if src.is_file() and not dst.exists():
            try:
                shutil.copy2(src, dst)
            except OSError:
                pass


def resolve_rules_dir() -> Path:
    """Resolve the active rules directory using the 3-tier hierarchy.

    - Tier 0: ``custom_rules_dir`` from ``settings.json`` (if valid and has both rule files).
    - Tier 1: Sibling directory (exe parent on Windows, ``.app`` parent on macOS skipping
      ``/AppTranslocation/``, or repo root in dev mode) if both rule files exist there.
    - Tier 2: User App Data ``rules/`` directory, auto-seeded on first run from bundled defaults.
    """
    settings = load_settings()
    custom_raw = settings.get("custom_rules_dir")
    if isinstance(custom_raw, str) and custom_raw.strip():
        custom_dir = Path(custom_raw).expanduser()
        if not is_app_translocated(custom_dir) and _has_required_rules(custom_dir):
            return custom_dir

    tier1 = _get_tier1_sibling_dir()
    if tier1 is not None and not is_app_translocated(tier1) and _has_required_rules(tier1):
        return tier1

    tier2 = get_app_data_dir(create=True) / "rules"
    _seed_user_rules_dir(tier2)
    return tier2


def get_sorting_rules_path() -> Path:
    """Return the resolved path to ``Sorting Rules.txt``."""
    return resolve_rules_dir() / SORTING_RULES_FILE


def get_naming_rules_path() -> Path:
    """Return the resolved path to ``Naming Rules.txt``."""
    return resolve_rules_dir() / NAMING_RULES_FILE


def get_copilot_prompt_path() -> Path:
    """Return the resolved path to ``Copilot Prompt.txt``."""
    primary = resolve_rules_dir() / COPILOT_PROMPT_FILE
    if primary.is_file():
        return primary
    bundled = get_bundled_rules_dir()
    if bundled is not None and (bundled / COPILOT_PROMPT_FILE).is_file():
        return bundled / COPILOT_PROMPT_FILE
    return primary


def get_readme_path() -> Path:
    """Return the resolved path to ``READ ME.txt``."""
    primary = resolve_rules_dir() / README_FILE
    if primary.is_file():
        return primary
    bundled = get_bundled_rules_dir()
    if bundled is not None and (bundled / README_FILE).is_file():
        return bundled / README_FILE
    return primary


def _is_dir_writable(directory: Path) -> bool:
    """Probe whether *directory* can be created and written to."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        fd, probe_path = tempfile.mkstemp(prefix=".rb_write_probe_", dir=str(directory))
        os.close(fd)
        os.unlink(probe_path)
        return True
    except OSError:
        return False


def get_unsorted_report_dir(create: bool = True) -> Path:
    """Return ``resolve_rules_dir() / 'Unsorted Report'`` if writable, else App Data fallback."""
    primary = resolve_rules_dir() / UNSORTED_REPORT_DIR_NAME
    if not create:
        if primary.is_dir():
            return primary
        return get_app_data_dir(create=False) / UNSORTED_REPORT_DIR_NAME
    if _is_dir_writable(primary):
        return primary
    fallback = get_app_data_dir(create=True) / UNSORTED_REPORT_DIR_NAME
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


def _get_windows_known_folder_desktop() -> Path | None:
    """Resolve ``FOLDERID_Desktop`` via ``SHGetKnownFolderPath`` on Windows.

    Handles OneDrive-redirected Desktop paths reliably.
    """
    if sys.platform != "win32":
        return None

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_ulong),
            ("Data2", ctypes.c_ushort),
            ("Data3", ctypes.c_ushort),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    # FOLDERID_Desktop: {B4BFCC3A-DB2C-424C-B029-7FE99A87C641}
    folderid_desktop = _GUID(
        0xB4BFCC3A,
        0xDB2C,
        0x424C,
        (ctypes.c_ubyte * 8)(0xB0, 0x29, 0x7F, 0xE9, 0x9A, 0x87, 0xC6, 0x41),
    )

    try:
        shell32 = ctypes.windll.shell32
        ole32 = ctypes.windll.ole32
        shell32.SHGetKnownFolderPath.argtypes = [
            ctypes.POINTER(_GUID),
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        ole32.CoTaskMemFree.restype = None

        path_ptr = ctypes.c_void_p()
        hr = shell32.SHGetKnownFolderPath(
            ctypes.byref(folderid_desktop),
            0,
            None,
            ctypes.byref(path_ptr),
        )
        if hr == 0 and path_ptr.value:
            try:
                resolved = ctypes.wstring_at(path_ptr.value)
                if resolved:
                    return Path(resolved)
            finally:
                ole32.CoTaskMemFree(path_ptr)
    except Exception:
        return None
    return None


def get_desktop_dir() -> Path:
    """Return the user's Desktop directory (OneDrive-aware on Windows)."""
    if sys.platform == "win32":
        known = _get_windows_known_folder_desktop()
        if known is not None:
            return known
    return Path.home() / "Desktop"


def get_current_username() -> str:
    """Return the current OS username for reports and logs."""
    for env_key in ("USERNAME", "USER"):
        value = os.environ.get(env_key, "").strip()
        if value:
            return value
    try:
        user = getpass.getuser().strip()
        if user:
            return user
    except Exception:
        pass
    return "unknown"


def open_with_os(path: str | Path) -> None:
    """Open a file or folder with the operating system's default application."""
    target = Path(path)
    if sys.platform == "win32":
        os.startfile(str(target))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(target)])
    else:
        subprocess.Popen(["xdg-open", str(target)])


def reveal_in_file_manager(path: str | Path) -> None:
    """Reveal a file or folder in Finder (macOS), Explorer (Windows), or default file manager."""
    target = Path(path).resolve()
    if sys.platform == "win32":
        if target.is_file():
            subprocess.Popen(["explorer.exe", f"/select,{target}"])
        else:
            subprocess.Popen(["explorer.exe", str(target)])
    elif sys.platform == "darwin":
        if target.is_file():
            subprocess.Popen(["open", "-R", str(target)])
        else:
            subprocess.Popen(["open", str(target)])
    else:
        folder = target if target.is_dir() else target.parent
        subprocess.Popen(["xdg-open", str(folder)])
