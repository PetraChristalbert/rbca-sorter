"""PyWebView desktop entrypoint for RB C-File Organizer."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import webview

from rb_organizer.api import OrganizerApi
from rb_organizer.read_cache import purge_old_files


def _locate_index_html() -> Path:
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "rb_organizer" / "ui" / "index.html")
    candidates.append(Path(__file__).resolve().parent / "ui" / "index.html")
    for p in candidates:
        if p.is_file():
            return p
    raise FileNotFoundError("Could not locate UI index.html.")


def _extract_dropped_path(event: Any) -> str | None:
    if not isinstance(event, dict):
        return None
    dt = event.get("dataTransfer")
    if not isinstance(dt, dict):
        return None
    files = dt.get("files")
    if not isinstance(files, list) or not files:
        return None
    first = files[0]
    if not isinstance(first, dict):
        return None
    full = first.get("pywebviewFullPath") or first.get("path")
    return str(full).rstrip("\r\n") if full else None


def main() -> None:
    purge_old_files(days=7)

    api = OrganizerApi()
    index_html = _locate_index_html()
    window = webview.create_window(
        "RB C-File Organizer",
        url=index_html.as_uri(),
        js_api=api,
        width=1160,
        height=760,
        min_size=(920, 620),
    )
    api._attach_window(window)

    def _on_drop(event: Any) -> None:
        dropped = _extract_dropped_path(event)
        if not dropped:
            payload = {
                "error": (
                    "Could not read the dropped folder path. "
                    "If it is inside a ZIP file, extract it first, or use Browse Folder."
                )
            }
        elif dropped.lower().endswith(".zip"):
            payload = {"error": "Folder is inside a ZIP file. Extract it first, then drop the folder."}
        else:
            payload = {"path": dropped}
        try:
            window.evaluate_js(f"window.__rbFolderDropped({json.dumps(payload)})")
        except Exception:
            pass

    def _on_drag(_event: Any) -> None:
        pass

    def _bind_drop_handlers() -> None:
        try:
            doc = window.dom.document
            doc.events.dragover += _on_drag
            doc.events.drop += _on_drop
        except Exception:
            pass

    def _on_closing() -> None:
        api.request_cancel_silent()

    window.events.loaded += _bind_drop_handlers
    window.events.closing += _on_closing
    webview.start()


if __name__ == "__main__":
    main()
