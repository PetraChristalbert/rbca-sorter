"""Thread-safe PyWebView JS-to-Python API bridge for RB C-File Organizer."""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import traceback
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable

try:
    import webview  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    webview = None  # type: ignore[assignment]

from rb_organizer import __version__
from rb_organizer.control_file import copy_to_control_file, format_control_result
from rb_organizer.copilot import (
    STANDARD_FOLDERS,
    build_copilot_prompt,
    get_copilot_targets,
    parse_copilot_answer,
    verify_copilot_answer,
)
from rb_organizer.executor import (
    copy_cfile_for_test,
    get_last_batch,
    invoke_effective_plan,
    invoke_review_items,
    undo_batch,
    write_batch_log,
)
from rb_organizer.macos_fs import get_active_finder_folder, pick_folder_macos_native
from rb_organizer.models import NamingRules, PlannedMove, ReviewItem, SortingRules
from rb_organizer.pdf_reader import is_ocr_available
from rb_organizer.planner import (
    EffectivePlan,
    get_effective_plan,
    get_sort_plan,
    run_native_second_pass,
)
from rb_organizer.platform_paths import (
    get_copilot_prompt_path,
    get_naming_rules_path,
    get_readme_path,
    get_sorting_rules_path,
    load_settings,
    open_with_os,
    resolve_rules_dir,
    reveal_in_file_manager,
)
from rb_organizer.read_cache import ReadCache
from rb_organizer.reporting import write_unsorted_report
from rb_organizer.rules import load_naming_rules, load_sorting_rules
from rb_organizer.sorting import (
    abspath_path,
    resolve_cfile_folder_detailed,
    sanitize_filename,
)


def _is_admin_windows() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _copy_to_windows_clipboard(text: str) -> bool:
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    opened = False
    for _ in range(5):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.05)
    if not opened:
        return False
    try:
        user32.EmptyClipboard()
        encoded = text.encode("utf-16-le") + b"\x00\x00"
        h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
        if not h_mem:
            return False
        ptr = kernel32.GlobalLock(h_mem)
        if not ptr:
            kernel32.GlobalFree(h_mem)
            return False
        ctypes.memmove(ptr, encoded, len(encoded))
        kernel32.GlobalUnlock(h_mem)
        if not user32.SetClipboardData(CF_UNICODETEXT, h_mem):
            kernel32.GlobalFree(h_mem)
            return False
        return True
    finally:
        user32.CloseClipboard()


def _copy_to_clipboard(text: str) -> None:
    if sys.platform == "darwin":
        subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=True)
        return
    if sys.platform == "win32":
        if _copy_to_windows_clipboard(text):
            return
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value $input"],
                input=text.encode("utf-8"),
                check=True,
            )
            return
        except Exception:
            subprocess.run(["clip"], input=text.encode("mbcs", errors="replace"), check=True)
            return
    for cmd in (["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
        try:
            subprocess.run(cmd, input=text.encode("utf-8"), check=True)
            return
        except FileNotFoundError:
            continue
    raise RuntimeError("No clipboard utility found on this system.")


def _serialize_move(mv: PlannedMove, current_path: str | None = None) -> dict[str, Any]:
    return {
        "row_id": mv.row_id,
        "src_folder": mv.src_folder,
        "name": mv.name,
        "new_name": mv.new_name,
        "target_folder": mv.target_folder,
        "fallback_folder": mv.fallback_folder,
        "always_create": mv.always_create,
        "via": mv.via,
        "action": mv.action,
        "is_move": mv.is_move,
        "is_rename": mv.is_rename,
        "file_path": mv.file_path,
        "current_path": current_path or mv.file_path,
    }


def _serialize_review(item: ReviewItem) -> dict[str, Any]:
    return asdict(item)


class OrganizerApi:
    """Thread-safe PyWebView JS API bridge."""

    def __init__(self) -> None:
        self._window: Any = None
        self._lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._busy = False
        self._session_generation = 0
        self._read_cache = ReadCache()

        self._active_cfile: str | None = None
        self._simulate_mode: bool = False
        self._sort_rules: SortingRules | None = None
        self._name_rules: NamingRules | None = None
        self._row_index: dict[str, ReviewItem] = {}
        self._second_pass_items: list[ReviewItem] = []
        self._attention_items: list[ReviewItem] = []

    def _attach_window(self, window: Any) -> None:
        self._window = window

    def request_cancel_silent(self) -> None:
        """Signal scan cancellation without calling evaluate_js (safe during teardown)."""
        self._cancel_event.set()

    def _emit_progress(
        self,
        kind: str,
        done: int,
        total: int,
        message: str,
        *,
        done_all: bool = False,
    ) -> None:
        win = self._window
        if win is None:
            return
        payload = {
            "kind": kind,
            "done": int(done),
            "total": int(total),
            "message": message,
            "done_all": done_all,
        }
        try:
            win.evaluate_js(f"window.__rbProgress({json.dumps(payload)})")
        except Exception:
            pass

    def _make_progress_cb(self, kind: str) -> Callable[[int, int, str], None]:
        def _cb(done: int, total: int, msg: str) -> None:
            self._emit_progress(kind, done, total, msg, done_all=False)

        return _cb

    def _last_batch_info(self) -> dict[str, Any] | None:
        b = get_last_batch()
        if b is None:
            return None
        return {
            "file": str(b.file_path),
            "cfile": b.cfile,
            "when": b.when.isoformat(),
            "count": len(b.rows),
        }

    def get_initial_state(self) -> dict[str, Any]:
        return {
            "ok": True,
            "version": __version__,
            "platform": sys.platform,
            "is_admin_windows": _is_admin_windows(),
            "standard_folders": list(STANDARD_FOLDERS),
            "last_batch": self._last_batch_info(),
            "rules_dir": str(resolve_rules_dir()),
            "ocr_available": is_ocr_available(),
            "settings": load_settings(),
        }

    def browse_folder(self) -> str | None:
        if sys.platform == "darwin":
            native = pick_folder_macos_native()
            if native:
                return native
        win = self._window
        if win is None or webview is None:
            return None
        dialog_type = getattr(webview, "FOLDER_DIALOG", None)
        if dialog_type is None:
            fd = getattr(webview, "FileDialog", None)
            dialog_type = getattr(fd, "FOLDER", None)
        if dialog_type is None:
            return None
        try:
            sel = win.create_file_dialog(dialog_type)
        except Exception:
            return None
        if not sel:
            return None
        return str(sel[0]) if isinstance(sel, (list, tuple)) else str(sel)

    def pick_finder_folder(self) -> dict[str, Any]:
        """Get the active Finder folder path on macOS."""
        if sys.platform != "darwin":
            return {"ok": False, "error": "Finder integration is only available on macOS."}
        path = get_active_finder_folder()
        if not path:
            return {
                "ok": False,
                "error": "Could not read the active Finder window. Open the C-File folder in Finder first.",
            }
        return {"ok": True, "path": path}

    def cancel_scan(self) -> dict[str, Any]:
        self._cancel_event.set()
        return {"ok": True}

    def run_first_pass(
        self,
        folder_path: str,
        test_run: bool = False,
        create_folders: bool = True,
        all_folders: bool = False,
        simulate: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            if self._busy:
                return {"ok": False, "error": "Another operation is already in progress."}
            self._busy = True
            self._cancel_event.clear()
            gen = self._session_generation

        try:
            res_detail = resolve_cfile_folder_detailed(folder_path)
            if res_detail.cfile_path is None:
                return {"ok": False, "error": res_detail.error or "Invalid C-File folder."}
            cfile_path = res_detail.cfile_path
            cfile_note = res_detail.note
            is_sim = bool(simulate)

            if test_run and not is_sim:
                self._emit_progress("first_pass", 0, 1, "Copying folder to Desktop for test run...")
                cfile_path = copy_cfile_for_test(cfile_path)

            sort_rules = load_sorting_rules(get_sorting_rules_path())
            name_rules = load_naming_rules(get_naming_rules_path())

            plan = get_sort_plan(
                cfile_path,
                do_sort=True,
                do_rename=True,
                sort_rules=sort_rules,
                name_rules=name_rules,
                read_cache=self._read_cache,
                fast_only=True,
                all_folders=bool(all_folders),
                progress_cb=self._make_progress_cb("first_pass"),
                cancel_event=self._cancel_event,
            )
            eff: EffectivePlan = get_effective_plan(plan, create_folders=bool(create_folders))

            control_info: dict[str, Any] | None = None
            targets = get_copilot_targets(cfile_path, name_rules)

            if is_sim:
                serialized_moves = [_serialize_move(mv, mv.file_path) for mv in eff.moves]
                error_count = 0
                control_info = {
                    "ok": True,
                    "summary": "Simulation mode: Control File sync skipped (no files modified).",
                    "total": 0,
                }
            else:
                exec_res = invoke_effective_plan(eff, read_cache=self._read_cache)
                if exec_res.done:
                    write_batch_log(eff.cfile, exec_res.done)

                # Remap any moved files in skips / stays / for_second_pass
                moved_map = {
                    os.path.normcase(os.path.abspath(e.from_path)): e.to_path
                    for e in exec_res.done
                    if e.action in ("Move", "Rename") and e.from_path
                }
                for item in eff.skips + eff.stays + eff.for_second_pass:
                    key = os.path.normcase(os.path.abspath(item.file_path))
                    if key in moved_map:
                        new_p = Path(moved_map[key])
                        item.file_path = str(new_p)
                        item.name = new_p.name
                        try:
                            rel = abspath_path(new_p.parent).relative_to(abspath_path(eff.cfile))
                            item.src_folder = "" if rel.as_posix() == "." else rel.as_posix()
                        except ValueError:
                            pass

                write_unsorted_report(eff.cfile, eff)

                targets = get_copilot_targets(eff.cfile, name_rules)
                if not targets:
                    ctrl_res = copy_to_control_file(
                        eff.cfile, progress_cb=self._make_progress_cb("control_file")
                    )
                    control_info = {
                        "ok": len(ctrl_res.fails) == 0,
                        "summary": format_control_result(ctrl_res),
                        "total": ctrl_res.total,
                    }

                serialized_moves = [
                    _serialize_move(mv, exec_res.remapped_paths.get(mv.row_id))
                    for mv in eff.moves
                    if mv.row_id in exec_res.succeeded_row_ids
                ]
                error_count = len(exec_res.fails)

            # Deduplicate: only show items in manual/attention if they aren't in for_second_pass
            sp_ids = {it.row_id for it in eff.for_second_pass}
            attention = [
                it
                for it in (eff.skips + eff.stays)
                if it.needs_attention and it.row_id not in sp_ids
            ]

            with self._lock:
                if gen != self._session_generation:
                    return {"ok": False, "cancelled": True, "error": None}
                self._active_cfile = eff.cfile
                self._simulate_mode = is_sim
                self._sort_rules = sort_rules
                self._name_rules = name_rules
                self._second_pass_items = list(eff.for_second_pass)
                self._attention_items = list(attention)
                self._row_index = {
                    it.row_id: it for it in (self._second_pass_items + self._attention_items)
                }

            return {
                "ok": True,
                "cancelled": False,
                "simulated": is_sim,
                "cfile": eff.cfile,
                "cfile_note": cfile_note,
                "first_pass": {
                    "moves": serialized_moves,
                    "executed_count": len(serialized_moves),
                    "error_count": error_count,
                    "unchanged_count": eff.unchanged_count,
                },
                "second_pass": {
                    "rows": [_serialize_review(it) for it in self._second_pass_items],
                    "attention": [_serialize_review(it) for it in self._attention_items],
                    "target_count": len(targets),
                },
                "control_file": control_info,
                "last_batch": self._last_batch_info(),
            }
        except InterruptedError:
            return {"ok": False, "cancelled": True, "error": None}
        except Exception as exc:
            traceback.print_exc()
            return {"ok": False, "error": str(exc)}
        finally:
            self._emit_progress("first_pass", 0, 0, "", done_all=True)
            with self._lock:
                self._busy = False

    def copy_copilot_prompt(self) -> dict[str, Any]:
        with self._lock:
            cfile = self._active_cfile
            name_rules = self._name_rules
        if not cfile or name_rules is None:
            return {"ok": False, "error": "Load a C-File first."}
        try:
            targets = get_copilot_targets(cfile, name_rules)
            if not targets:
                return {"ok": False, "error": "No files remaining for Copilot."}
            prompt = build_copilot_prompt(targets, get_copilot_prompt_path())
            _copy_to_clipboard(prompt)
            return {"ok": True, "chars": len(prompt), "target_count": len(targets)}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def submit_copilot_answer(self, answer_text: str) -> dict[str, Any]:
        with self._lock:
            cfile = self._active_cfile
            sort_rules = self._sort_rules
            name_rules = self._name_rules
            existing_stays = [it for it in self._attention_items if it.why == "Not sorted. No sorting rule matches it."]
        if not cfile or sort_rules is None or name_rules is None:
            return {"ok": False, "error": "Load a C-File first."}
        try:
            targets = get_copilot_targets(cfile, name_rules)
            parsed = parse_copilot_answer(answer_text)
            if not parsed.rows:
                return {
                    "ok": False,
                    "error": "No valid lines found. Paste Copilot's full output (Folder / old.pdf -> new.pdf).",
                }
            checked = verify_copilot_answer(
                cfile, parsed, targets, sort_rules, name_rules, self._read_cache
            )
            combined_attention = list(checked.attention) + existing_stays
            with self._lock:
                self._second_pass_items = list(checked.items)
                self._attention_items = combined_attention
                self._row_index = {
                    it.row_id: it for it in (self._second_pass_items + self._attention_items)
                }
            matched = sum(1 for it in checked.items if it.action != "SKIP")
            return {
                "ok": True,
                "rows": [_serialize_review(it) for it in self._second_pass_items],
                "attention": [_serialize_review(it) for it in self._attention_items],
                "notes": checked.notes,
                "matched_count": matched,
                "attention_count": len(self._attention_items),
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def run_native_ocr(self) -> dict[str, Any]:
        with self._lock:
            if self._busy:
                return {"ok": False, "error": "Another operation is already in progress."}
            cfile = self._active_cfile
            sort_rules = self._sort_rules
            name_rules = self._name_rules
            sp_items = list(self._second_pass_items)
            gen = self._session_generation
            if not cfile or sort_rules is None or name_rules is None:
                return {"ok": False, "error": "Load a C-File first."}
            self._busy = True
            self._cancel_event.clear()

        try:
            # Build ReviewItem targets from remaining Copilot targets
            targets_raw = get_copilot_targets(cfile, name_rules)
            existing_by_path = {
                os.path.normcase(os.path.abspath(it.file_path)): it for it in sp_items
            }
            targets: list[ReviewItem] = []
            for t in targets_raw:
                key = os.path.normcase(os.path.abspath(t.path))
                if key in existing_by_path:
                    targets.append(existing_by_path[key])
                else:
                    targets.append(
                        ReviewItem(
                            row_id=t.path,
                            file_path=t.path,
                            name=t.name,
                            src_folder=t.folder,
                            action="SKIP",
                            new_name="NA",
                            target_folder="NA",
                            check_status="",
                            needs_attention=False,
                            why="",
                        )
                    )

            ocr_results = run_native_second_pass(
                cfile,
                targets,
                sort_rules,
                name_rules,
                self._read_cache,
                progress_cb=self._make_progress_cb("ocr"),
                cancel_event=self._cancel_event,
            )
            review_rows = [it for it in ocr_results if not it.needs_attention]
            attention_rows = [it for it in ocr_results if it.needs_attention]

            with self._lock:
                if gen != self._session_generation:
                    return {"ok": False, "cancelled": True, "error": None}
                self._second_pass_items = review_rows
                self._attention_items = attention_rows
                self._row_index = {it.row_id: it for it in (review_rows + attention_rows)}

            matched = sum(1 for it in review_rows if it.action != "SKIP")
            return {
                "ok": True,
                "cancelled": False,
                "rows": [_serialize_review(it) for it in review_rows],
                "attention": [_serialize_review(it) for it in attention_rows],
                "matched_count": matched,
                "attention_count": len(attention_rows),
            }
        except InterruptedError:
            return {"ok": False, "cancelled": True, "error": None}
        except Exception as exc:
            traceback.print_exc()
            return {"ok": False, "error": str(exc)}
        finally:
            self._emit_progress("ocr", 0, 0, "", done_all=True)
            with self._lock:
                self._busy = False

    def execute_second_pass(self, rows: list[dict[str, Any]]) -> dict[str, Any]:
        with self._lock:
            if self._busy:
                return {"ok": False, "error": "Another operation is already in progress."}
            cfile = self._active_cfile
            is_sim = self._simulate_mode
            if not cfile:
                return {"ok": False, "error": "No active C-File loaded."}
            if is_sim:
                return {
                    "ok": True,
                    "summary": "Simulation mode is active — Control File sync skipped (read-only).",
                    "total": 0,
                }
            self._busy = True

        try:
            edited_items: list[ReviewItem] = []
            skipped_count = 0
            validation_errors: dict[str, str] = {}

            with self._lock:
                row_map = dict(self._row_index)

            for raw in rows:
                row_id = str(raw.get("row_id", ""))
                item = row_map.get(row_id)
                if item is None:
                    continue
                action = str(raw.get("action", "SKIP")).upper()
                if action == "SKIP":
                    skipped_count += 1
                    continue

                raw_name = str(raw.get("new_name", "NA")).strip() or "NA"
                raw_target = str(raw.get("target_folder", "NA")).strip() or "NA"

                if raw_name != "NA":
                    if "/" in raw_name or "\\" in raw_name or ".." in raw_name:
                        validation_errors[row_id] = "Filename cannot contain path separators."
                        continue
                    raw_name = sanitize_filename(raw_name)
                    if not raw_name.lower().endswith(".pdf") and item.name.lower().endswith(".pdf"):
                        raw_name += ".pdf"

                if raw_target != "NA" and (".." in raw_target.split("/") or ".." in raw_target.split("\\")):
                    validation_errors[row_id] = "Invalid target folder."
                    continue

                item.action = action
                item.new_name = raw_name
                item.target_folder = raw_target
                edited_items.append(item)

            with self._lock:
                cfile = self._active_cfile
                is_sim = self._simulate_mode
            if not cfile:
                return {"ok": False, "error": "No active C-File loaded."}

            if is_sim:
                results_by_id: dict[str, dict[str, Any]] = {}
                for rid, err in validation_errors.items():
                    results_by_id[rid] = {"ok": False, "error": err}
                for item in edited_items:
                    results_by_id[item.row_id] = {
                        "ok": True,
                        "error": None,
                        "current_path": item.file_path,
                    }
                return {
                    "ok": True,
                    "simulated": True,
                    "results": results_by_id,
                    "executed_count": len(edited_items),
                    "skipped_count": skipped_count,
                    "error_count": len(validation_errors),
                    "control_file": {
                        "ok": True,
                        "summary": "Simulation mode: no files were moved or renamed.",
                        "total": 0,
                    },
                    "last_batch": self._last_batch_info(),
                }

            exec_res = invoke_review_items(cfile, edited_items, read_cache=self._read_cache)
            if exec_res.done:
                write_batch_log(cfile, exec_res.done)

            ctrl_res = copy_to_control_file(
                cfile, progress_cb=self._make_progress_cb("control_file")
            )
            control_info = {
                "ok": len(ctrl_res.fails) == 0,
                "summary": format_control_result(ctrl_res),
                "total": ctrl_res.total,
            }

            results_by_id: dict[str, dict[str, Any]] = {}
            for rid, err in validation_errors.items():
                results_by_id[rid] = {"ok": False, "error": err}
            for item in edited_items:
                rid = item.row_id
                if rid in exec_res.failed_row_ids:
                    results_by_id[rid] = {"ok": False, "error": exec_res.failed_row_ids[rid]}
                else:
                    new_p = exec_res.remapped_paths.get(rid, item.file_path)
                    item.file_path = new_p
                    item.name = Path(new_p).name
                    results_by_id[rid] = {"ok": True, "error": None, "current_path": new_p}

            return {
                "ok": True,
                "results": results_by_id,
                "executed_count": len(exec_res.succeeded_row_ids),
                "skipped_count": skipped_count,
                "error_count": len(exec_res.fails) + len(validation_errors),
                "control_file": control_info,
                "last_batch": self._last_batch_info(),
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            self._emit_progress("second_pass", 0, 0, "", done_all=True)
            with self._lock:
                self._busy = False

    def undo_last_batch(self) -> dict[str, Any]:
        with self._lock:
            if self._busy:
                return {"ok": False, "error": "Cannot undo while another operation is running."}
            self._busy = True
        try:
            batch = get_last_batch()
            if batch is None:
                return {"ok": False, "error": "No previous batch found to undo."}
            res = undo_batch(batch, read_cache=self._read_cache)
            return {
                "ok": True,
                "result": {"undone": res.undone, "fails": list(res.fails)},
                "last_batch": self._last_batch_info(),
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            with self._lock:
                self._busy = False

    def sync_control_file(self) -> dict[str, Any]:
        with self._lock:
            if self._busy:
                return {"ok": False, "error": "Another operation is already in progress."}
            cfile = self._active_cfile
            is_sim = self._simulate_mode
            if not cfile:
                return {"ok": False, "error": "No active C-File loaded."}
            if is_sim:
                return {
                    "ok": True,
                    "summary": "Simulation mode is active — Control File sync skipped (read-only).",
                    "total": 0,
                }
            self._busy = True
        try:
            ctrl_res = copy_to_control_file(
                cfile, progress_cb=self._make_progress_cb("control_file")
            )
            return {
                "ok": len(ctrl_res.fails) == 0,
                "summary": format_control_result(ctrl_res),
                "total": ctrl_res.total,
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            self._emit_progress("control_file", 0, 0, "", done_all=True)
            with self._lock:
                self._busy = False

    def reset_session(self) -> dict[str, Any]:
        self._cancel_event.set()
        with self._lock:
            self._session_generation += 1
            self._active_cfile = None
            self._second_pass_items = []
            self._attention_items = []
            self._row_index = {}
        self._read_cache.clear_session()
        return {"ok": True}

    def open_file(self, path: str) -> dict[str, Any]:
        try:
            open_with_os(path)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def reveal_file(self, path: str) -> dict[str, Any]:
        try:
            reveal_in_file_manager(path)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_read_text(self, path: str) -> dict[str, Any]:
        raw = str(path or "").strip()
        if not raw:
            return {"ok": False, "error": "No file path provided."}
        try:
            report = self._read_cache.get_read_text_report(raw)
            return {
                "ok": True,
                "title": Path(raw).name,
                "text": report or "(No cached text available for this file yet.)",
            }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def open_rule_file(self, kind: str) -> dict[str, Any]:
        try:
            mapping = {
                "sorting": get_sorting_rules_path,
                "naming": get_naming_rules_path,
                "copilot": get_copilot_prompt_path,
                "readme": get_readme_path,
                "folder": resolve_rules_dir,
            }
            fn = mapping.get(kind)
            if fn is None:
                return {"ok": False, "error": f"Unknown rule target: {kind}"}
            target = fn()
            if not target.exists():
                return {"ok": False, "error": f"File not found: {target}"}
            open_with_os(target)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
