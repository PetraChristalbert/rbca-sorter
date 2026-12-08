# RB C-File Organizer

A fast, cross-platform (**macOS** & **Windows**) desktop application for organizing veteran VA Claim Files (**C-Files**), renaming C&P exam PDFs, and syncing a flat **Control File** mirror.

Built with **Python 3.11+**, **PyWebView** (clean white-themed UI), **PyMuPDF** (in-process multi-threaded PDF text extraction), and zero-setup native OS text recognition (**Apple Vision** on macOS, **Windows WinRT OCR** on Windows).

---

## Key Features
- **First Pass (Automatic)**: Sorts loose files and `Miscellaneous` by filename/letter rules, tidies `Original Claim` into `0995-526-ITF` and `Other Claim Files`, and renames digital C&P Exam & Medical Opinion DBQ PDFs in-process.
- **Second Pass (Copilot or Native OS OCR)**:
  - **Option A — Copilot in Egnyte**: Copies a pre-built prompt + remaining file list to your clipboard, parses Copilot's output, and verifies every suggestion against document text before applying.
  - **Option B — Native OS OCR**: Reads remaining scanned/image PDFs locally using **Apple Vision** (macOS) or **Windows WinRT OCR** (Windows) with automatic 90°/180°/270° rotation handling.
- **Safety & Privacy**:
  - **Test Run Mode**: Copies the C-File to `Desktop/C-File Organizer Test Runs/<veteran>` and works only on the copy.
  - **7-Day Undo**: Reverses First Pass or Second Pass batches (with `.DS_Store`-aware folder cleanup).
  - **Local-Only Logs & Cache**: Undo logs and read cache are stored locally (`~/Library/Application Support/RB C-File Organizer` on macOS, `%LOCALAPPDATA%\RB C-File Organizer` on Windows) and auto-purged after 7 days.
  - **Control File Sync**: Copies final files flat into a sibling `Control File` folder using timestamp-preserving `shutil.copy2`.
- **100% Rule-Compatible**: Uses editable [Sorting Rules.txt](rules/Sorting%20Rules.txt), [Naming Rules.txt](rules/Naming%20Rules.txt), and [Copilot Prompt.txt](rules/Copilot%20Prompt.txt).

---

## Documentation
- **[guide.txt](guide.txt)**: Complete, AI-ready user & technical guide (including first-time macOS Gatekeeper & Windows SmartScreen instructions).

---

## Quick Start (1-Click Launchers)
1. Install **Python 3.11+** ([macOS](https://www.python.org/downloads/macos/) / [Windows](https://www.python.org/downloads/windows/) — check *Add python.exe to PATH* on Windows).
2. **macOS (first time after downloading ZIP from GitHub)**:
   macOS quarantines downloaded scripts and ZIPs strip executable permissions. Run once in Terminal:
   ```bash
   cd ~/Downloads/rbca-sorter-main
   xattr -cr .
   chmod +x "Launch Mac.command"
   ./"Launch Mac.command"
   ```
   After that, double-click **`Launch Mac.command`** in Finder anytime.
3. **Windows**: Double-click **`Launch Windows.bat`**.

The launcher automatically creates `.venv`, installs dependencies once, and opens the app.

---

## Running From Terminal (Python 3.11+)

### macOS
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e .
PYTHONPATH=src python3 -m rb_organizer.app
```

### Windows (PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e .
$env:PYTHONPATH = "src"
python -m rb_organizer.app
```

---

## Building Standalone Executables (Zero-Setup for End Users)
- **macOS (`.app` bundle)**: Run `./packaging/build_macos.sh` on a Mac → outputs `dist/RB C-File Organizer.app`.
- **Windows (`.exe`)**: Run `.\packaging\build_windows.ps1` on Windows → outputs `dist\RB C-File Organizer.exe`.

> **First-Time Launch Note**: See Section 7 of [guide.txt](guide.txt) if macOS Gatekeeper or Windows SmartScreen prompts on first launch.

---

## Running Tests
```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
