# PDF Editor

A personal, offline, open-source PDF toolkit covering organizing, editing, optimizing,
and converting PDFs, all running locally on your own machine. No internet connection is
required — the only thing that ever reaches the network is an optional, best-effort
check for newer releases, which fails silently if you're offline.

There are two ways to use it:

- **Web app** — a local browser-based app with a clickable page-thumbnail grid and a
  Recent Files history. Installer: `PDFEditorSetup.exe`.
- **Desktop app** ("PDF Editor (Desktop)") — a native PySide6 window with **every tool
  the web app has** (all 26), including the full Edit PDF editor, made to look like the
  web app. Installer: `PDFEditorDesktopSetup.exe`.

Every release on the Releases page has both installers; pick whichever you prefer. They
can be installed side by side.

**Windows may warn about the installer.** The installers are not code-signed (a signing
certificate costs money and this is a free, open project), so Windows SmartScreen can show
"Windows protected your PC" the first time you run one. Choose **More info** then **Run
anyway**. To be sure the file is genuine, download it only from this repository's Releases
page and check that the release was built by its GitHub Actions run (each release links
the run). Both apps check GitHub for a newer version at start-up (the only network call
they make, silent if you are offline); the desktop app shows a banner when one is out.
Set the environment variable `PDF_EDITOR_NO_UPDATE_CHECK=1` to turn the desktop check off.

Both share the same underlying PDF engine (`app/core/`), so results are identical
either way — they just differ in the UI. See [CHANGELOG.md](CHANGELOG.md) for what
changed in each release.

## Features

- **Organize** — Merge, Split, Remove pages, Extract pages, Reorder pages
- **Edit** — Rotate, Add watermark, Add page numbers, Crop, Redact, Sign, Fill PDF
  forms, Compare two PDFs, and **Edit PDF**: add text and images, draw freehand, draw
  shapes and arrows, highlight, and edit or restyle existing text in place — with undo /
  redo, copy / paste and arrow-key nudging
- **Optimize** — Compress, Repair a damaged file, Protect with a password, Unlock
  a password-protected file, OCR (adds a searchable text layer to scanned pages,
  with optional PDF/A conversion for long-term archiving)
- **Convert** — PDF to Image, PDF to Word, PDF to Markdown, PDF to PowerPoint,
  PDF to Excel, Images to PDF

## Easiest way to get it (Windows, no setup required)

Download and run the installer from the
[latest release](https://github.com/W-Hin/pdf_editor/releases/latest) —
`PDFEditorSetup.exe`. It installs the **web app** to your user folder (no admin rights
needed), adds a Start Menu entry, and optionally a Desktop shortcut. No Python, no Node,
nothing else to install. The app checks for newer releases on launch and shows a
banner if one's available — updating just means running the newer installer.

Everything below is for building it from source instead.

## Requirements

- **Python 3.11+**
- **Node.js + npm** — only needed for the web app's frontend, and only to build it
  (not needed at runtime once built)
- **Tesseract + Ghostscript** (only for the OCR/PDF-to-PDF/A tools) — the packaged
  Windows installer bundles trimmed copies of both, so end users never need to
  install anything. Building from source instead, `app/core/ocr.py` only looks
  under a git-ignored `ocr_binaries/` folder at the repo root (it does not fall
  back to a system-wide install on `PATH`) — install Tesseract and Ghostscript via
  their normal installers, then run `scripts/vendor_ocr_binaries.py` once to
  populate that folder. Every other tool works without either.

## Setup

Clone the repo, then from the project root:

```bash
python -m venv venv
venv/Scripts/python -m pip install -r requirements.txt
```

(On macOS/Linux, use `venv/bin/python` instead of `venv/Scripts/python` throughout
this document.)

### Web app (recommended)

Build the frontend once (re-run this only when the frontend source changes):

```bash
cd web/frontend
npm install
npm run build
cd ../..
```

Then launch the app:

```bash
venv/Scripts/python -m web.launch
```

This starts a local server at `http://127.0.0.1:8756` and opens it in your default
browser automatically. Leave the terminal window open while you use the app — closing
it stops the server. To stop it manually, press `Ctrl+C` in that terminal.

**Or use the packaged version** — no Python/Node needed at runtime once built:

```bash
venv/Scripts/pyinstaller --name PDFEditorWeb --onedir --console \
  --collect-all uvicorn --collect-all fastapi --collect-all starlette \
  --collect-data pymupdf --collect-submodules pymupdf.layout --collect-data pymupdf4llm \
  --collect-all ocrmypdf --copy-metadata ocrmypdf \
  --add-data "web/frontend/dist;frontend/dist" --add-data "VERSION;." \
  --add-data "ocr_binaries;ocr_binaries" -y web/launch.py
```

This produces `dist/PDFEditorWeb/PDFEditorWeb.exe`. Run it directly, or create a
Desktop shortcut to it with `venv/Scripts/python scripts/create_desktop_shortcut.py`
(this is also the script's default target). A console window stays open while the
server runs — close it to stop the app.

**Using it:**

- Pick a tool from the home screen (grouped into Organize / Edit / Optimize / Convert).
- Drop in a PDF (or image files, for **Images to PDF**) — you'll see a real
  thumbnail grid of its pages.
  - **Remove pages** / **Extract pages**: click a page thumbnail to select it (checkmark
    badge appears), click again to deselect.
  - **Reorder pages**: drag thumbnails into the order you want.
  - Every other tool just shows the pages as a preview while you set options.
- Click **Run**, then **Download** the result once it finishes.
- **Recent Files** (top-right nav) lists everything the app has produced, with
  download and delete buttons.

**Where files go:** every output is saved to `~/Documents/PDF Editor Output/` (on
Windows: `C:\Users\<you>\Documents\PDF Editor Output\`), never overwriting your
original input files. That folder is also where the Recent Files history
(`history.json`) lives.

### Desktop app

```bash
venv/Scripts/python -m app.main
```

This opens the PySide6 desktop window directly — no browser, no server (or install it
with `PDFEditorDesktopSetup.exe`). Tools are grouped Organize / Edit / Optimize / Convert
on the home screen, matching the web app, and open inside the same window with a Back
link. **Recent Files** (top-right) lists every file the tools have produced, kept in a
small local SQLite database (`%LOCALAPPDATA%\PDFEditor\history.db`); it stores only
names and paths, never the PDFs themselves, and Remove only forgets an entry. It has a
search box (file name, tool or folder) and shows 50 at a time with **Show more**.

**Edit PDF** works on all pages at once (scroll through them). Pick a mode, then work
directly on the page:

- The toolbar is one row: **Select, Edit Text, Draw, Shapes, Highlight, Insert Image,
  Add Text, Eraser**, then undo/redo, Arrange (bring to front / send to back), clipboard
  buttons and the active tool's options. It scrolls sideways in a narrow window.
- **Add Text** — click to place a box and type. **Insert Image** — click, pick a picture.
- **Draw** has a Pen and a freehand **Highlighter**; **Shapes** (rectangle / ellipse /
  line / arrow, optionally filled) and **Highlight** — drag on the page; each tool has
  its own colour (and width) row. Even a click leaves a dot, and drawing over an existing
  line draws instead of selecting it.
- **Eraser** — drag across a hand-drawn line or highlight to erase it (one Undo restores
  the whole sweep). **Select** — drag across empty space to pick several items of any
  kind; Delete removes them, dragging moves them together, arrows nudge them, Esc
  deselects. Drawings are only selectable with the Select tool.
- **Edit Text** — double-click an existing line of text to edit it in place. Select part
  of it and use the family / size / **B** / *I* controls to restyle just that part;
  **Revert** restores the original.
- Click any element to select it, then drag to move, use the corner handle to resize
  (where it applies), or the small red button to delete. Arrow keys nudge (hold Shift for
  bigger steps); Ctrl+Z / Ctrl+Y undo and redo; Ctrl+C / Ctrl+X / Ctrl+V copy, cut and
  paste (edited text can't be copied). The toolbar buttons do the same, plus bring-to-front
  and send-to-back.
- Press **Run** to write `<name>_edited.pdf`.

The web app's Edit PDF works the same way, with the same one-row toolbar.

The release workflow (`.github/workflows/release.yml`) builds both installers and runs
the packaged desktop app's self-test (`PDFEditorDesktop.exe --smoke <report>`: main window,
PDF to Markdown, OCR) before publishing. `scripts/create_desktop_shortcut.py` can create a
Desktop shortcut for a from-source run.

## Running tests

```bash
venv/Scripts/python -m pytest -v
```

This runs the full suite — `app/core/`'s tests (used by both apps), `app/ui/`'s
tests (desktop-only interactive-widget behavior), and `web/backend/`'s tests (the
web app's own routes).

## Project layout

```
app/            — desktop app (PySide6) + the shared core PDF logic (app/core/)
web/backend/    — FastAPI backend for the web app, reuses app/core/ unchanged
web/frontend/   — React (Vite) frontend for the web app
web/launch.py   — starts the web app's local server and opens your browser
tests/          — pytest suite for both apps
docs/           — design specs and implementation plans for both builds
scripts/        — Desktop-shortcut creation script, and the one-time OCR-binary
                  vendoring script used to prepare the packaged installer
```

## Notes

- Everything runs entirely on your own machine — no data ever leaves it.
- `app/core/` uses PyMuPDF, which is AGPL-3.0 licensed. That's a non-issue for this
  personal, non-commercial project; see `docs/superpowers/specs/2026-09-01-pdf-editor-design.md`
  for the reasoning if you're curious.
