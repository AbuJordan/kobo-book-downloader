# Plan: Kobo Book & Audiobook Downloader — Windows GUI Executable

## 1. Current State of the Repository

Based on an inspection of `AbuJordan/kobo-book-downloader` (`v0.15.0`):

- **Audiobook downloads already exist in the backend, but not in the UI:**
  - `kobodl/kobo.py` (`Kobo.__DownloadAudiobook`) fetches the audiobook manifest JSON, downloads each part in `data['Spine']`, zero-pads filenames, and parses chapter titles from `data['Navigation']`.
  - `kobodl/actions.py` (`__TagAudiobook` / `__TagAudiobookFile`) uses `mutagen` to write ID3 tags (`TIT2`, `TALB`, `TPE1`, `TRCK`, `APIC` cover art) and renames MP3 files with chapter titles.
  - `kobodl/kobo.py` (`Kobo.DownloadCover`) saves `cover.jpg` (1200×1200).
- **Why audiobooks currently appear unsupported:**
  - `kobodl/templates/books.j2` renders audiobooks as plain text with a `🎧` icon and no download button.
  - `kobodl/app.py` (`downloadBook`) calls Flask's `send_from_directory(...)`, which only works for a single `.epub` file — not a folder of audiobook parts.
  - `kobodl/actions.py` explicitly notes `# TODO: support audiobook downloads from web`.
  - The pre-built `kobodl-windows.exe` in `.github/workflows/release.yml` is CLI-only (no desktop window).
- **Audiobook & core reliability gaps to fix:**
  - `__DownloadAudiobook` uses `click.progressbar(..., file=sys.stderr)` instead of a reusable progress callback.
  - Individual spine part requests in `__DownloadAudiobook` do not call `response.raise_for_status()` before writing to disk.
  - No resume/skip-existing-part logic for large multi-part audiobooks.
  - `__DownloadAudiobook` uses `os.mkdir(outputPath)` instead of `os.makedirs(outputPath, exist_ok=True)`.
  - `GetBookOrBooks` uses `os.path.exists(outputFilePath)` to skip already-downloaded items when bulk downloading, which can treat a partially failed audiobook folder as "complete".
  - `kobodl/settings.py` defaults to `~/.config/kobodl.json` (or `~`), rather than `%APPDATA%\kobodl\kobodl.json` on Windows.
  - `Globals.Settings` and `requests.Session` are not managed for concurrent background downloads.

---

## 2. Target Architecture

Decouple download logic from both Click (CLI) and Flask/GUI so the CLI continues to work while powering a clean Windows desktop app.

```text
kobodl/
├── core/ (or refactored existing modules)
│   ├── kobo.py            # Kobo API client (add progress/cancel hooks, raise_for_status, resume)
│   ├── actions.py         # Library sync, ebook & audiobook download/tagging orchestration
│   ├── downloader.py      # Background job queue, thread-safe progress state, cancellation
│   └── settings.py        # Windows %APPDATA% path + app preferences (output dir, format str, etc.)
├── ui/ (desktop GUI layer)
│   └── ...                # Desktop window & views (see Section 3)
├── app.py                 # Local HTTP API (if using pywebview)
├── commands/              # Existing CLI commands (kept compatible)
└── gui_main.py            # Entry point for the Windows GUI executable
```

### Key Architectural Decisions

- **GUI Framework Recommendation: `pywebview` + local Flask backend**
  - Uses Windows 10/11's built-in Edge WebView2 runtime — small executable, modern UI, crisp tables/cards/cover art, no Electron bloat.
  - Directly reuses `kobodl/app.py` and preserves the web-based Kobo activation workflow.
  - *Alternative:* `CustomTkinter` (pure Python, no WebView2 dependency, slightly more limited for rich library views) or `PySide6` (native Qt feel, adds ~40–60 MB to the `.exe`).
- **Download directly to disk instead of browser `send_from_directory`:**
  - Because this is a local desktop app, both `.epub` ebooks and multi-part audiobook folders save straight to the user's chosen output folder (no need to zip huge audiobooks or pipe them through a browser download).
- **Single-instance local server with dynamic port:**
  - Bind Flask strictly to `127.0.0.1` on an ephemeral free port (`port=0`) inside a daemon thread, and point `pywebview` at `http://127.0.0.1:<port>`.

---

## 3. Feature & UX Design (Intuitive GUI)

1. **First-Run & Accounts View**
   - Guided **Add Kobo Account** flow:
     - Displays the activation code in large copyable text.
     - One-click **Open `kobo.com/activate` in Browser** button.
     - Automatic background polling (with clear status indicator) that adds the account once activation finishes.
   - Multi-account management: view, rename/label (fallback to `UserKey[:8]` when Kobo omits email), remove, and switch active account filter.

2. **Library View (Ebooks & Audiobooks)**
   - Unified searchable, sortable table or card view with:
     - Filter pills: **All**, **Ebooks**, **Audiobooks**, **Read/Finished**, **Archived**.
     - Account filter dropdown (when multiple accounts exist).
     - Sort by **Title**, **Author**, **Date Added**.
     - Checkboxes for batch selection + **Download Selected** button.
     - Visual status badge per item: *Not Downloaded*, *Queued*, *Downloading (part X/Y)*, *Downloaded*, or *Failed (Retry)*.
   - Optional cover thumbnail display using `Kobo.DownloadCover` with local disk caching.
   - **Refresh Library** button with loading state and clear error feedback.

3. **Audiobook Download Experience**
   - Direct download button on every audiobook (enabled alongside ebooks).
   - Multi-part progress tracking: overall percentage, current chapter/part (`Part 4 of 23`), bytes downloaded, and estimated status.
   - **Cancel** and **Retry Failed** controls per job.
   - Automatic resume: skip spine parts that already exist and match expected size (or write to `.part` and atomically rename on completion).
   - Post-download actions: **Open Folder** button right on the completed item.
   - *Optional Phase 2:* Combine MP3 chapters into a single `.m4b` with embedded chapter markers & cover art using bundled or user-provided `ffmpeg`.

4. **Downloads Queue / Activity Panel**
   - Persistent queue panel (or drawer/tab) showing active, queued, completed, and failed downloads with per-item progress bars and error details.
   - Configurable concurrency (default: 1–2 concurrent items; 1 audiobook at a time to avoid hitting Kobo rate limits).

5. **Settings View**
   - **Output Directory** picker (native Windows folder dialog via `pywebview` / `tkinter.filedialog`).
   - **Filename / Folder Format Template** editor with live preview (e.g., `{Author}/{Title}` or `{Author} - {Title} {ShortRevisionId}`).
   - Toggle: *Include archived/read books* and *Include previews*.
   - Toggle: *Download cover art (`cover.jpg`) & write ID3 tags for audiobooks* (on by default).
   - Toggle: *Debug logging* + **Open Config Folder** / **Open Log Folder** buttons.

---

## 4. Phased Implementation Plan

### Phase 1: Clone & Harden Backend (Core + Audiobooks)
1. Clone `https://github.com/AbuJordan/kobo-book-downloader` into the workspace and confirm `uv sync` + existing CLI work on Windows.
2. Refactor `kobodl/kobo.py`:
   - Add optional `progress_cb(info)` and `cancel_event: threading.Event` parameters to `Download`, `__DownloadToFile`, and `__DownloadAudiobook`.
   - Call `response.raise_for_status()` on every spine part download in `__DownloadAudiobook`.
   - Write each part/file to a temporary `.downloading` file and atomically rename (`os.replace`) when complete so failed downloads never look finished.
   - Use `os.makedirs(outputPath, exist_ok=True)` instead of `os.mkdir(outputPath)`.
   - Guard against missing `ContentUrls`/`DownloadUrls` and surface clear user-friendly error messages.
3. Refactor `kobodl/actions.py`:
   - Pass progress/cancel hooks through `GetBookOrBooks` and add an audiobook completeness check (e.g., `.complete` marker or verifying all spine files exist).
   - Keep `__TagAudiobook` best-effort and emit progress status (`"Tagging chapters..."`).
   - Allow fetching a book list once and caching it per session so downloading multiple items doesn't trigger redundant full `library_sync` calls (with an explicit refresh option).
4. Update `kobodl/settings.py`:
   - Default config path on Windows to `%APPDATA%\kobodl\kobodl.json` (while still supporting `--config` and auto-detecting legacy `~/.config/kobodl.json`).
   - Persist UI preferences (`output_dir`, `format_str`, `include_read`, `include_previews`, `concurrency`) alongside `users` using a backwards-compatible schema.
   - Add a `threading.Lock` around `Settings.Save()`.

### Phase 2: Background Download Manager & Local API
1. Create `kobodl/downloader.py`:
   - Thread-safe job queue backed by `concurrent.futures.ThreadPoolExecutor`.
   - Job states: `queued`, `downloading`, `tagging`, `completed`, `failed`, `cancelled`.
   - Methods: `enqueue(user, book)`, `cancel(job_id)`, `retry(job_id)`, `clear_completed()`, `list_jobs()`.
2. Expand `kobodl/app.py` with JSON API endpoints:
   - `GET/POST/DELETE /api/users` and activation polling endpoints.
   - `GET /api/books` (supports `refresh=1`, `user`, `include_read`, `type`).
   - `GET /api/books/<product_id>/cover` (cached local cover proxy).
   - `POST /api/downloads` (single or batch ebooks/audiobooks), `GET /api/downloads`, `POST /api/downloads/<id>/cancel`, `POST /api/downloads/<id>/retry`.
   - `GET/PUT /api/settings`, `POST /api/open-folder` (opens file/folder in Windows Explorer).

### Phase 3: Desktop GUI (`pywebview` + Frontend)
1. Add `pywebview` to `pyproject.toml` dependencies (optional group or main dep).
2. Redesign templates/static assets (or build a lightweight single-page UI served by Flask) with clean, responsive styling, dark/light mode, and no external CDN dependency so the `.exe` works cleanly offline.
3. Implement `kobodl/gui_main.py`:
   - Starts Flask on `127.0.0.1:0` in a daemon thread.
   - Opens a `pywebview` window titled **Kobo Downloader** with a native JS API bridge for folder picker (`create_file_dialog`) and external links (`webbrowser.open`).
   - Gracefully shuts down active downloads/server when the window closes.
4. Bundle a custom `.ico` app icon.

### Phase 4: Windows Executable Packaging & CI
1. Add a PyInstaller spec file (`kobodl-gui.spec`):
   - `console=False` (no black CMD window popping up).
   - Collect `kobodl` templates/static files, `mutagen`, `pycryptodome`, and `webview` data/hidden imports.
   - Bundle `kobodl.ico` and Windows version info metadata.
2. Test local build on Windows:
   - Verify clean launch on a fresh Windows profile (no Python installed).
   - Verify `kobo.com/activate` browser handoff & token save in `%APPDATA%\kobodl\kobodl.json`.
   - Verify single `.epub` download, single multi-part audiobook download, tagging/cover art, cancel/resume, and batch download.
   - Check `--onefile` startup speed vs `--onedir` (or an Inno Setup installer wrapping `--onedir` for instant startup and fewer antivirus false positives).
3. Update `.github/workflows/release.yml`:
   - Build both the CLI binary (`kobodl-windows.exe`) and the GUI binary (`kobodl-gui-windows.exe` or installer zip) on tagged releases.

### Phase 5 (Optional Enhancements)
- **Single-file `.m4b` audiobook export:** Concatenate MP3 chapters into an `.m4b` with chapter metadata and cover art via `ffmpeg` (auto-detected on `PATH` or user-configured path).
- **Multi-chapter-per-part support:** Handle `Navigation` entries with `Offset > 0` (currently ignored in `__DownloadAudiobook`).
- **Download history / "Already Downloaded" detection:** Track downloaded `RevisionId`s in `%APPDATA%\kobodl\history.json` so renamed files/folders still show accurate status.
- **System tray / minimize to tray** during long audiobook downloads.
- **In-app update check** against GitHub Releases.

---

## 5. Risks & Considerations

- **WebView2 runtime:** Pre-installed on Windows 11 and most Windows 10 machines; the GUI startup script should show a clear error dialog linking to the Microsoft WebView2 installer if missing.
- **Antivirus false positives:** Unsigned PyInstaller `--onefile` executables are occasionally flagged by Windows Defender. Using `--onedir` + an installer (or documenting the SmartScreen prompt) significantly reduces friction.
- **Kobo API & token expiration:** Reuse the existing `ReauthenticationHook` (`__RefreshAuthentication`) and avoid aggressive parallel requests when downloading large audiobook libraries.
- **Path length limits on Windows:** `__SanitizeString` currently truncates names to 100 chars; ensure full paths for deeply nested `{Author}/{Title}/01 - Chapter Name.mp3` stay safely within Windows limits (or enable long-path-safe truncation).
- **Backward compatibility:** Keep existing CLI commands (`kobodl user ...`, `kobodl book ...`, `kobodl serve`) working so nothing in upstream forks breaks.

---

## 6. Verification Checklist

- [ ] `uv run kobodl book list` and `uv run kobodl book get` continue to work unchanged.
- [ ] GUI launches without a console window on Windows.
- [ ] Account activation completes and persists across app restarts.
- [ ] Library displays both ebooks and audiobooks with accurate filters and search.
- [ ] Downloading an ebook saves a DRM-free `.epub` to the selected folder.
- [ ] Downloading an audiobook saves all parts to a subfolder, embeds ID3 tags + cover art, and shows live part-by-part progress.
- [ ] Cancelling and re-running an audiobook download resumes cleanly without re-downloading finished parts.
- [ ] Built `.exe` runs cleanly outside the dev environment (from a separate folder with no Python/venv active).
