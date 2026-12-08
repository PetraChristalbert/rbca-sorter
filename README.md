# RB C-File Organizer

A fast, cross-platform (**macOS** & **Windows**) desktop application for organizing veteran VA Claim Files (**C-Files**), renaming C&P exam PDFs, and syncing a flat **Control File** mirror.

## What Is This For?
When a veteran's VA Claim File (C-File) is downloaded, documents are often mixed into `Miscellaneous` or given generic filenames like `20241020 - C&P Exam - 00660.pdf`.

**RB C-File Organizer** automatically:
- Moves documents into the right C-File folders (e.g., `Service Records`, `Decision Letters`, `VA Treatment Records`, `Original Claim/0995-526-ITF`).
- Renames C&P exams and Medical Opinions to clear, standardized names (e.g., `20241020 - C&P Exam - DBQ Knee and Lower Leg - 00660.pdf`).
- Keeps a flat **Control File** copy up to date and lets you **Undo** any batch for 7 days.

```mermaid
flowchart LR
    A["1. Drop C-File or Veteran Folder"] --> B["First Pass (Instant Auto-Sort & Rename)"]
    B --> C{"Scanned PDFs Left?"}
    C -- "No" --> F["Control File Synced + 7-Day Undo"]
    C -- "Yes" --> D["2. Second Pass"]
    D --> D1["Option A: Copilot in Egnyte"]
    D --> D2["Option B: Built-in Mac/Windows OCR"]
    D1 --> E["3. Review & Click 'Rename and Sort'"]
    D2 --> E
    E --> F
```

---

## Simple Setup Guide (From GitHub ZIP)

> **No manual Python installation required.** The 1-click launchers automatically download standalone Python 3.12 and all required libraries on the very first run.

### Windows
1. Download this repository as a **ZIP** from GitHub (`Code` → `Download ZIP`) and **extract (unzip)** the folder.
2. Open the extracted folder and **double-click `Launch Windows.bat`**.
   - If Windows SmartScreen pops up (*"Windows protected your PC"*), click **More info** → **Run anyway**.
   - *(Tip: Do **not** use "Run as administrator", because Windows blocks dragging folders from File Explorer into elevated apps.)*
3. **Wait ~30–60 seconds** on the first run while it automatically downloads Python 3.12 and dependencies.
4. **When it's done**, the white **RB C-File Organizer** window opens automatically. Next time, double-clicking `Launch Windows.bat` opens it in ~1 second.

### macOS
1. Download this repository as a **ZIP** from GitHub (`Code` → `Download ZIP`) and **double-click the ZIP** to unzip it.
2. **Right-click the unzipped folder** (`rbca-sorter-main`) → choose **New Terminal at Folder** *(or **Services → New Terminal at Folder**)*.
3. Paste this one-time command and press **Enter**:
   ```bash
   xattr -cr . && chmod +x "Launch Mac.command" && ./"Launch Mac.command"
   ```
   *(This clears the GitHub download lock, enables the launcher, and starts setup — no `cd` needed.)*
4. **Wait ~30–60 seconds** on the first run while it automatically downloads standalone Python 3.12 and dependencies (Apple Vision OCR + PyMuPDF + PyWebView).
5. **When it's done**, the white **RB C-File Organizer** window opens automatically. From then on, simply **double-click `Launch Mac.command`** in Finder anytime (~1 second).

---

## How It Works (The Workflow)

1. **Drop a Folder (First Pass — Automatic)**
   - Tick **Test run on a Desktop copy** if you want to test safely on a copy first.
   - Drag and drop a **C-File** (or **Veteran**) folder onto the drop box, or click **Browse Folder**.
   - The app immediately sorts loose files and `Miscellaneous` using [Sorting Rules.txt](rules/Sorting%20Rules.txt), tidies `Original Claim` into `0995-526-ITF` / `Other Claim Files`, and renames digital C&P Exam & Medical Opinion PDFs using [Naming Rules.txt](rules/Naming%20Rules.txt).

2. **Leftover Scans (Second Pass — Copilot or Built-in OS OCR)**
   - Any scanned/image PDFs that First Pass couldn't read go to **2. Second Pass**.
   - **Option A — Copilot in Egnyte**: Click **Copy Renaming/Sorting Prompt**, paste into Copilot, paste Copilot's reply back, and click **Submit Response** (the app verifies every line).
   - **Option B — Native OS OCR**: Click **Use Native OS OCR** to read the scanned pages locally using **Apple Vision** (macOS) or **Windows WinRT OCR** (Windows).

3. **Review, Apply & Control File**
   - Review or edit any **New Name** / **Target Folder** inline, then click **Rename and Sort**.
   - The app automatically copies all final files flat into the sibling **Control File** folder (using timestamp-preserving `shutil.copy2`) and keeps a **7-day Undo** log (**Undo Last Batch**).

---

## Full Guide & Rule Files
- **[guide.txt](guide.txt)**: Complete user, AI-ready, and troubleshooting reference (including macOS Gatekeeper & Windows SmartScreen details).
- **Rules**: [Sorting Rules.txt](rules/Sorting%20Rules.txt), [Naming Rules.txt](rules/Naming%20Rules.txt), [Copilot Prompt.txt](rules/Copilot%20Prompt.txt).

## Standalone Builds & Tests (Optional, For Developers)
- **macOS `.app` bundle**: `./packaging/build_macos.sh` → `dist/RB C-File Organizer.app`
- **Windows `.exe`**: `.\packaging\build_windows.ps1` → `dist\RB C-File Organizer.exe`
- **Unit Tests**: `PYTHONPATH=src python3 -m unittest discover -s tests -v`
