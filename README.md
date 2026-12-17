# qBittorrent TMDB Organizer

> 🇮🇹 [Leggi in Italiano](README.it.md)

> **Tired of installing Sonarr, Radarr, Plex and a dozen other apps just to keep your library organized?**  
> Want movies and TV shows to automatically sort themselves into the right folders — with the official title, ready for Kodi — after every qBittorrent download, without touching anything?  
> **This project does exactly that. Nothing else.**

Two Python scripts that hook into qBittorrent and automatically organize your downloads into **MOVIES** and **TV SHOWS** folders, using the [TMDB](https://www.themoviedb.org/) API to fetch official titles.

You can use a single default inbox: `tmdb_prepare.py` automatically detects the
media type and selects `MOVIES/` or `SERIES/`.

---

## 📦 Available scripts

### ⭐ `tmdb_prepare.py` — Recommended

Runs when a torrent is added. With automatic starting disabled, it sets the correct folder before starting the download, so the file is downloaded **directly to its final destination**. If the torrent has already started, the script requests a stop and waits for confirmation before changing its location.

**Advantages:**
- No file move after download
- No extra recheck — only qBittorrent's native one on completion
- Faster and more efficient, especially for large files (4K, UHD)
- Automatic cleanup of folders left without videos on every new torrent added
- Automatic movie/series classification from the inbox

### `tmdb_organizer.py` — Migration / manual use

Runs **after** the download. Moves already-downloaded torrents into the correct folders based on TMDB.

It asks qBittorrent itself to rename the torrent's root folder and move it, so **every file** (subtitles, `.nfo`, `Season N/` subfolders) stays consistent with the torrent. Torrents whose destination already contains the same files are skipped, and origin folders left without any video are removed. The library folders `FILM_DIR`/`SERIE_DIR` are never removed. With `--ok` it also runs the same library cleanup as `tmdb_prepare.py` at the end.

**When to use it:**
- To organize torrents **already downloaded** in the past with wrong paths
- For a one-time migration of an existing library
- If you want to manually reorganize a batch of files

> **In short:** use `tmdb_prepare.py` for new downloads, use `tmdb_organizer.py` only if you have an existing library to reorganize.

---

## ✨ How `tmdb_prepare.py` works

```
1. Add the torrent stopped/paused to the default inbox
         ↓
2. qBittorrent fires "Run on torrent added" → launches tmdb_prepare.py
         ↓
3. Confirm the torrent is stopped, then remove folders left without videos
         ↓
4. Script detects episode/season markers or uses TMDB multi-search
         ↓
5. Selects MOVIES or SERIES and creates the final folder
         ↓
6. Set the path and wait for the destination and stopped state to be confirmed
         ↓
7. Start the torrent in the confirmed destination
         ↓
8. Native completion recheck — just that, nothing else
```

### Resulting structure

```
<FILM_DIR>/
├── Movie Title (Year)/
│   └── Movie.Title.Year.quality.mkv
└── Another Movie (Year)/
    └── Another.Movie.Year.quality.mkv

<SERIE_DIR>/
├── Series Name/
│   ├── Series.Name.S01E01.mkv
│   └── Series.Name.S01E02.mkv
└── Another Series/
    ├── Another.Series.S02E01.mkv
    └── Another.Series.S02E02.mkv
```

Kodi will automatically read this structure and download posters, plots and metadata without any extra configuration.

---

## 🗑️ Automatic cleanup of folders without videos

qBittorrent has no native "on torrent deleted" event, so when you delete a torrent with its files, its folder stays on disk, often with leftovers: `.nfo`, subtitles, hidden files written by media players (for example the resume position saved by Nova Player), `._*` files from macOS or `@eaDir` from Synology.

**Every time you add a new torrent**, `tmdb_prepare.py` scans `MOVIES/` and `SERIES/` and applies these rules:

- **Movie or series folder** (directly inside `MOVIES/` or `SERIES/`): removed together with everything in it when it contains **no video file**, at any depth. Hidden files (`.name`) never count as videos.
- **Subfolder of a movie or series that is kept**: removed only if it holds nothing but hidden or OS metadata files, so subtitles and extras of a movie you still have are never deleted.
- Folders used by a torrent still listed in qBittorrent, including downloads in progress (`.!qB` files count as videos), are never touched.
- Folders changed in the last 60 seconds (`CLEANUP_MIN_AGE`, configurable), symlinks and the `MOVIES/`/`SERIES/` folders themselves are never removed. If qBittorrent cannot list its torrents, cleanup is skipped.

Video extensions: `.mkv .mp4 .avi .m4v .mov .wmv .ts .m2ts .mpg .mpeg .webm .flv .vob .iso`. Each removal is printed in the log, together with any error such as a missing permission.

No extra service, no cron job, no additional configuration. The simple act of adding a new torrent keeps the library clean. 🧹

---

## 📋 Requirements

- Python 3.8+ — **no external packages**, standard library only
- qBittorrent with Web UI enabled
- Free TMDB API Key → [themoviedb.org/settings/api](https://www.themoviedb.org/settings/api)

---

## ⚙️ Configuration

Every setting lives in one **CONFIGURATION** block, at the same place at the top
of both scripts (between `# == CONFIGURAZIONE` and `# == FINE CONFIGURAZIONE`).
The block is identical in `tmdb_prepare.py` and `tmdb_organizer.py` (a test checks
it) and nothing else in the code is a setting: to change behaviour, edit only that
block and copy it over when you update the scripts. Besides the folders below it
holds the qBittorrent and TMDB timeouts and retries (`QB_*`, `TMDB_*`), the TMDB
language, `START_AFTER_SET`, `CLEANUP_MIN_AGE` and the video extensions.
`INBOX_DIR` is used by `tmdb_prepare.py` for torrents that need automatic
classification:

```python
QB_URL     = "http://localhost:8080"           # qBittorrent Web UI URL and port
TMDB_TOKEN = "YOUR_TMDB_READ_ACCESS_TOKEN"     # See below
INBOX_DIR  = "/path/to/your/media"              # Default incoming folder
FILM_DIR   = "/path/to/your/MOVIES/folder"     # Folder where you save movies
SERIE_DIR  = "/path/to/your/SERIES/folder"     # Folder where you save TV shows
```

### TMDB Token

1. Register at [themoviedb.org](https://www.themoviedb.org/signup)
2. Go to **Settings → API**
3. Copy the **Read Access Token** (the long one, not the API key)
4. Paste it into the file or export it as an environment variable (more secure):

```bash
export TMDB_TOKEN="eyJ..."
```

### Web UI credentials (optional)

If your qBittorrent Web UI requires login (i.e. you haven't enabled "Bypass authentication for clients on localhost"), export the credentials as environment variables:

```bash
export QB_USER="username"
export QB_PASS="password"
```

---

## ⚡ qBittorrent Integration

### ⭐ tmdb_prepare.py — Torrent added

1. Open **qBittorrent → Tools → Options → Downloads**
2. Enable **"Run external program on torrent added"**
3. Enter:

```
python3 /path/to/tmdb_prepare.py --hash %I
```

**Add new torrents in the stopped/paused state** (disable automatic starting).
The torrent-added hook does not block qBittorrent from starting a download before
the script runs. The script starts handled torrents after preparing their destination;
torrents outside the configured folders are ignored and must be started separately.

The script waits for three consecutive stopped/paused status readings, one second
apart, and confirms the final `save_path` before starting. It does not start while
qBittorrent reports `moving` or checking states, and skips `setLocation` when the
path is already correct. Each wait has a 120-second timeout (`QB_STATE_TIMEOUT`);
errors, a missing torrent, or an unconfirmed destination prevent the start command.
A temporary incomplete-download folder may differ from the final save path.

Before moving, the script also checks the torrent's files against the destination
folder (including a leftover `.!qB` partial file). `setLocation` overwrites, so if
any file already exists there the torrent is **not moved or started**: it stays
paused and the script reports the conflicting path. Resolve it by hand (remove the
duplicate or move the torrent elsewhere) and run the script again. If qBittorrent
cannot list the torrent's files (for example a magnet link without metadata yet),
the script warns that conflicts were not checked and carries on.

These checks reduce overlapping operations; they do not prevent activity before
the hook starts.

### tmdb_organizer.py — Manual use or migration

```bash
# Dry run — preview with no changes
python3 tmdb_organizer.py

# Real execution on all torrents
python3 tmdb_organizer.py --ok

# Single specific torrent
python3 tmdb_organizer.py --ok --hash XXXXXXXXXX
```

### Parameters summary — `tmdb_organizer.py`

| Parameter | Description |
|-----------|-------------|
| *(none)* | Dry run — preview only |
| `--ok` | Real execution |
| `--hash XXXX` | Only the torrent with that hash |
| `--ok --hash XXXX` | Real execution on a single torrent |

---

## 🛡️ Safety

`tmdb_prepare.py` only handles torrents whose save path is exactly `INBOX_DIR`,
or is already under `FILM_DIR` or `SERIE_DIR`. Other paths are ignored. If an
inbox torrent cannot be classified, it stays in its original folder and remains
paused.

`tmdb_organizer.py` continues to handle only content already stored under
`FILM_DIR` or `SERIE_DIR`.

---

## 🚫 No fallback, no duplicate folders

When TMDB finds no match, nothing is renamed or moved: `tmdb_prepare.py` leaves
the torrent paused where it is, and `tmdb_organizer.py` leaves it untouched. No
folder is ever named after the raw filename.

To keep one folder per title:

- both scripts use the same title cleanup (a test checks they stay identical);
- for series, the year is removed from the title and is only used to prefer the
  TMDB result with the same first air year, so later seasons still find the
  right show;
- before creating a folder, an existing one with the same name apart from
  case, accents, punctuation and (for series) the year is reused, e.g.
  `Star Wars - Andor` for `Star Wars: Andor`.

---

## 📦 Zero dependencies

The scripts use only the Python standard library: nothing to install, no `pip`, no `apt`. Just copy them and they work on any system with Python 3.8+.

---

## 🖥️ Tested on

- Raspberry Pi OS (Debian Bookworm)
- qBittorrent-nox 4.x with Web UI
- qBittorrent WebUI API 5.x (`stop`/`start`) and 4.1–4.6 (`pause`/`resume`)
- Python 3.11

---

## ⚠️ Disclaimer

This project was born out of personal passion and for hobbyist use.

qBittorrent is a legitimate open-source tool used to download content distributed via the BitTorrent protocol: **public domain movies and shows, Creative Commons licensed releases, Linux distributions, open-source software, and any other content you have the rights to download.**

These scripts are a **simple file organizer**: they don't download anything, don't index trackers, and don't facilitate any illegal activity. They only rename and move files already present on your disk, consulting TMDB solely to retrieve the official title.

**Anyone using this software must do so exclusively with content they have the rights to, in compliance with copyright laws in force in their country.  
The author disclaims all liability for uses that do not comply with applicable law.**

---

## ⚖️ License

Released under the [MIT License](LICENSE): you may use, copy, modify, merge,
publish, distribute, sublicense, and sell copies of the software. Every copy or
substantial portion must retain the original copyright notice and the license,
thereby preserving attribution to **SiNaPsEr0x**.
