<p align="center">
  <img src="docs/app-icon.png" alt="Kobo Book & Audiobook Downloader" width="120" height="120" />
</p>

<h1 align="center">Kobo Book &amp; Audiobook Downloader</h1>

<p align="center">
  A standalone desktop app (Windows &amp; macOS) and CLI tool to back up your legally purchased <strong>ebooks (<code>.epub</code>)</strong> and <strong>audiobooks (tagged <code>.mp3</code> chapters + cover art)</strong> directly to your computer.
</p>

<p align="center">
  <a href="https://github.com/AbuJordan/kobo-book-downloader/releases/latest">
    <img src="https://img.shields.io/github/v/release/AbuJordan/kobo-book-downloader?style=for-the-badge&label=Latest%20Release" alt="Latest Release" />
  </a>
  <a href="https://github.com/AbuJordan/kobo-book-downloader/actions/workflows/release.yml">
    <img src="https://img.shields.io/github/actions/workflow/status/AbuJordan/kobo-book-downloader/release.yml?style=for-the-badge&label=Builds" alt="Build Status" />
  </a>
  <img src="https://img.shields.io/badge/License-Unlicense-blue?style=for-the-badge" alt="License" />
</p>

---

## Download the Desktop App

No Python or technical setup required — download the app for your system from the [latest release](https://github.com/AbuJordan/kobo-book-downloader/releases/latest):

| Platform | Download | Notes |
| --- | --- | --- |
| **Windows (64-bit)** | [**Download `KoboDownloader-windows.exe`**](https://github.com/AbuJordan/kobo-book-downloader/releases/latest/download/KoboDownloader-windows.exe) | Double-click to run. If Windows SmartScreen appears, click **More info → Run anyway** (unsigned open-source app). |
| **macOS** | [**Download `KoboDownloader-macos.zip`**](https://github.com/AbuJordan/kobo-book-downloader/releases/latest/download/KoboDownloader-macos.zip) | Unzip and drag `KoboDownloader.app` to Applications. On first launch, right-click → **Open** (or run `xattr -cr /Applications/KoboDownloader.app`). |

> CLI-only bundles (`kobodl-windows.exe`, `kobodl-macos`, `kobodl-ubuntu`) are also attached to every release for scripting and headless use.

---

## Features

- **Intuitive Desktop GUI (Windows & macOS):** Clean, modern desktop window with dark/light mode and no terminal required.
- **Full Audiobook Support in the GUI:** Browse, filter, and download audiobooks directly to disk with live part-by-part chapter progress, automatic resume for interrupted downloads, high-resolution `cover.jpg`, and embedded ID3 chapter tags (`TIT2`, `TALB`, `TPE1`, `TRCK`, cover art).
- **DRM-Free Ebook Backups:** Downloads your Kobo ebooks as standalone `.epub` files ready for KOReader, Calibre, or any e-reader.
- **Batch Downloads & Queue Management:** Select multiple ebooks and/or audiobooks, queue downloads, cancel or retry failed items, and click **Open Folder** to jump straight to your files.
- **Organized Downloads Folder:** Defaults to **`Documents/Kobo Downloads`**, with a native folder picker and customizable filename/subfolder templates (`{Author}/{Title}`, `{Author} - {Title} {ShortRevisionId}`, etc.).
- **Multi-Account Support:** Connect one or more Kobo accounts using Kobo's official web activation flow (`kobo.com/activate`) — your password is never entered or stored in this app.
- **Full CLI Compatibility:** Preserves all `kobodl` CLI commands (`kobodl user`, `kobodl book`, `kobodl serve`) plus `kobodl gui`.

---

## Quick Start (Desktop App)

1. **Launch** `KoboDownloader-windows.exe` (Windows) or `KoboDownloader.app` (macOS).
2. **Connect your Kobo account:** Click **Start Activation**, click **Open `kobo.com/activate`**, sign in on Kobo's website, and enter the 6-digit code shown in the app.
3. **Browse & Filter:** Your ebooks and audiobooks load automatically. Use the search bar and filter pills (**All**, **Ebooks**, **Audiobooks**, **Downloaded**, **Archived**) to find titles.
4. **Download:** Click **Download** on any ebook or audiobook (or check multiple items and click **Download Selected**). Files save to `Documents/Kobo Downloads` by default, or any folder you choose in **Settings**.

---

## Building from Source

### Windows
```powershell
git clone https://github.com/AbuJordan/kobo-book-downloader.git
cd kobo-book-downloader
.\build_windows.ps1
```
Output: `dist\KoboDownloader-windows.exe`

### macOS
```bash
git clone https://github.com/AbuJordan/kobo-book-downloader.git
cd kobo-book-downloader
chmod +x build_macos.sh
./build_macos.sh
```
Output: `dist/KoboDownloader-macos.zip`

### Running from Python (Development)
```bash
python -m venv .venv
# Activate your venv, then:
pip install -e ".[gui]"
kobodl-gui          # Launch desktop GUI
kobodl --help       # Use CLI
```

---

## CLI Usage

All original CLI commands continue to work:

```bash
# Manage accounts
kobodl user add
kobodl user list
kobodl user rm email@domain.com

# List and download books (ebooks & audiobooks)
kobodl book list
kobodl book list --read
kobodl book get <revision-id>
kobodl book get --get-all --output-dir "/path/to/library" --format-str "{Author}/{Title}"

# Launch the desktop GUI or local web server
kobodl gui
kobodl serve
```

---

## Credits & Legal Note

Forked from [brandonadavis/kobo-book-downloader](https://github.com/brandonadavis/kobo-book-downloader) and originally based on [TnS-hun/kobo-book-downloader](https://github.com/TnS-hun/kobo-book-downloader).

This project is an independent open-source tool and is not affiliated with or endorsed by Rakuten Kobo. Use it only to back up content you have legally purchased for personal, non-commercial use.
