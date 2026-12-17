# YTD — YouTube Downloader

YTD is a Django web application that inspects YouTube video and playlist URLs with `yt-dlp`, presents available video and audio formats, and starts downloads from a browser interface. Downloads are written to the server user's `Downloads` directory (or a playlist-named subdirectory) and progress is reported through Django's cache-backed polling API.

The project also includes browser-cookie extraction support, FFmpeg-based MP3 conversion, playlist quality sampling, an in-browser download history, and a Vercel deployment configuration.

**Repository:** https://github.com/E-Nyakundi/Youtube_Downloader  
**Current deployed URL metadata:** https://youtube-downloader-xi-wheat.vercel.app

## Executive overview

YTD is a small monolithic Django application with a server-rendered, JavaScript-enhanced interface. The application does not expose a public download queue or persistent download database. Instead:

- a Django view renders the main page;
- JSON endpoints use `yt-dlp` to inspect videos and playlists;
- downloads run in daemon threads;
- progress and playlist results are stored in Django's configured cache;
- the browser polls for progress and stores display history in `localStorage`;
- downloaded media is stored on the host filesystem.

The repository is suitable for a single-user local or small-hosted deployment, but its current architecture has important limitations for serverless platforms, concurrent users, and horizontally scaled deployments.

## Problem statement and motivation

The project provides a browser-based alternative to invoking `yt-dlp` directly for common YouTube downloads. It aims to reduce the setup required for selecting a quality and downloading a complete playlist while reporting partial playlist progress and handling audio conversion.

This README documents the implemented system only; no separate product specification or formal requirements document is present in the repository.

## Intended users and use cases

The implemented interface is intended for users who:

- download an individual YouTube video;
- inspect and choose an available video or audio stream;
- download an entire YouTube playlist;
- convert supported audio/video input into MP3;
- use cookies for age-restricted or access-controlled content available to their account.

The project does not implement accounts, per-user download workspaces, public sharing, or an administrative download queue. The Django admin is enabled because it is part of the default project configuration, but no application-specific models or admin registrations are implemented.

## Features and capabilities

### Implemented

- Fetch metadata for a YouTube video or playlist.
- Detect video and playlist URLs in the browser and automatically fetch on paste.
- List separate audio streams and video streams, including video-only plus best-audio combinations.
- Preserve separate format variants for AVC/H.264, H.265, VP9, AV1, and progressive formats when returned by `yt-dlp`.
- Choose a default quality, with preference for a height no greater than 1080p.
- Download a single video in the selected format.
- Download playlist entries sequentially into a sanitized playlist-named directory.
- Poll download progress with an overall percentage and status message.
- Retry a video download up to five times and progressively fall back to broader formats.
- Convert downloaded audio to MP3 at 192 kbps through `yt-dlp` post-processing or Pydub.
- Refresh YouTube cookies from Chrome, Edge, or Firefox with `browser_cookie3`.
- Report the age and availability of the project cookie file.
- Store the most recent eight display entries in browser `localStorage`.
- Render static assets with WhiteNoise.
- Provide a Vercel-oriented WSGI configuration.

### Partially implemented or limited

- **Playlist quality discovery:** samples every fifth playlist entry and returns exact common heights, or `best` when no exact common height exists.
- **Download retry behavior:** implemented for individual videos, but playlist fallback and overall status are not guaranteed to be consistent.
- **Resume support:** `continuedl=True` is passed to `yt-dlp`, but persistent, restartable application-level job state is not implemented.
- **Format options:** advanced helper code exists for audio formats, captions, thumbnail extraction, codecs, and subtitle modes, but the current web interface exposes video/audio selection rather than these helper's full capabilities.
- **Cookie refresh:** implemented only if `browser_cookie3` is installed and the browser profile and OS permit access.
- **MP3 conversion:** implemented for audio-only downloads and has Pydub fallback, but FFmpeg must be available on the host.

### Not implemented

- Persistent download history or database records.
- Authentication or authorization for downloads and management endpoints.
- WebSockets or server-sent events for real-time progress.
- Durable background jobs or a distributed task queue.
- Per-user configuration, storage, or quotas.
- Automatic cleanup, download expiration, or upload/download delivery from a server endpoint.
- A documented or maintained public API contract.

## Technology stack

| Area | Technology |
|---|---|
| Language | Python |
| Web framework | Django 5.2.6 |
| YouTube extraction | `yt-dlp` |
| Audio processing | Pydub and FFmpeg |
| Cookie extraction | `browser_cookie3` |
| Frontend | HTML, CSS, vanilla JavaScript, jQuery |
| Static file serving | WhiteNoise |
| Database | SQLite 3 |
| Cache | Django's default cache configuration (locmem cache when no cache backend override is set) |
| Deployment | Vercel Python WSGI configuration |
| CI | GitHub Actions |

The repository has two dependency manifests:

- `requirements.txt` is the fuller, pinned root manifest and includes Django, `yt-dlp`, Pydub, `python-dotenv`, SQL parsing support, timezone data, WhiteNoise, and `asgiref`.
- `YTD/requirements.txt` is a smaller duplicate manifest that pins Django 5.2.6 and `yt-dlp` 2024.11.11.

The root manifest has UTF-16 encoding. `browser-cookie3` is imported by application code but is not listed in either manifest.

## Architecture

```mermaid
flowchart LR
    Browser[Browser UI] -->|POST metadata URL| Views[Django JSON views]
    Views --> Fetcher[VideoDetailsFetcher]
    Fetcher --> YTDLP[yt-dlp]
    YTDLP --> YouTube[YouTube]

    Browser -->|POST download request| Views
    Views -->|daemon thread| Worker[VideoDownloader]
    Worker --> YTDLP
    YTDLP --> Media[(Downloads directory)]

    Worker -->|progress/status| Cache[Django cache]
    Browser -->|poll progress| Views
    Views --> Cache

    Browser -->|history| LocalStorage[(Browser localStorage)]
    Views --> Cookies[CookieManager]
    Cookies --> BrowserProfiles[(Chrome/Edge/Firefox cookies)]
    Cookies --> CookieFile[(cookies.txt)]
```

### Request flow

1. The browser validates that the supplied URL points to `youtube.com` or `youtu.be`.
2. `api/playlist-details/` sends the URL to `VideoDetailsFetcher`.
3. `yt-dlp` first attempts a flat playlist extraction. If that fails or returns no entries, the view fetches a single-video metadata result instead.
4. For playlists, a daemon thread samples entries and computes qualities common to the sample.
5. The browser receives the initial result and polls `api/playlist-qualities/` until common qualities are available.
6. Starting a download creates a canonical progress key based on the video ID, or the URL itself for other inputs.
7. A daemon thread starts `VideoDownloader`, updates Django's cache through progress hooks and explicit status writes, and ends with `finished`, `failed`, or item-specific `skipped` states.

### Current data storage model

There are no application database models. Django's built-in `auth`, `admin`, `contenttypes`, and `sessions` tables can exist in `db.sqlite3`, but no migration under `youtube_downloader/migrations/` creates project-specific tables. Runtime download state is cached and media is stored on disk.

## Repository structure

```text
.
├── YTD/
│   ├── settings.py          # Django project settings
│   ├── urls.py              # Project-level routes
│   ├── wsgi.py / asgi.py
│   └── requirements.txt     # Smaller alternate dependency manifest
├── youtube_downloader/
│   ├── views.py             # Page and JSON endpoints
│   ├── urls.py              # Application routes
│   ├── video_downloader.py  # yt-dlp metadata/download workers
│   ├── formats.py           # Format selection and fallback helpers
│   ├── cookie_manager.py    # Cookie status and browser extraction
│   ├── forms.py             # Legacy Django form definitions
│   ├── models.py            # No application models
│   ├── tests.py             # Currently no tests
│   ├── templates/           # Main and playlist templates
│   └── static/              # Application CSS and placeholder assets
├── .github/workflows/
│   └── django.yml           # GitHub Actions Django test workflow
├── staticfiles/             # Previously collected static assets
├── staticfiles_build/       # Vercel/static-build collection target
├── requirements.txt         # Root dependency manifest
├── build_file.sh            # Static collection script
├── vercel.json              # Vercel build and routing configuration
├── manage.py
├── start_server.py
├── setup.ps1
├── inspect_format.py        # Manual format-selection diagnostic
├── fetch_cookies.py         # Selenium cookie-loading utility
└── IMPROVEMENTS.md          # Improvement notes and proposed ideas
```

Generated static directories and Python bytecode directories are tracked in the repository; they should not be treated as source of truth over the application source and templates.

## Detailed implementation

### Format discovery

`VideoDetailsFetcher.format_streams()` converts raw `yt-dlp` format records into UI-friendly records:

- audio-only records become `Audio – <bitrate> kbps`;
- progressive video records with audio remain single format IDs;
- video-only records are paired with the highest-bitrate audio stream as `<video format ID>+<audio format ID>`;
- repeated or different codec variants are preserved from the `yt-dlp` format list.

`FormatHelper` can select an exact format ID, fall back by height, choose progressive streams at a requested height, prefer a codec filter, or choose the best available video/audio stream.

### Download retry and fallback

Individual downloads begin with the selected format or a default format. Each attempt is backed by `continuedl=True` and `ignoreerrors=False`. The retry logic:

1. retries the initial format for the first two retries;
2. on attempt three switches to a safer progressive MP4 format;
3. on later attempts switches to a broader default format;
4. stops after `max_retries` attempts.

For playlists, every entry is inspected independently. The code chooses a compatible format per entry and skips entries for which details or a format cannot be obtained.

### Cookies

`CookieManager.COOKIE_FILE` is rooted at `cookies.txt` in the repository. A cookie file younger than 24 hours is considered fresh. Refresh attempts use Chrome, Edge, then Firefox through `browser_cookie3`, writing only YouTube-domain cookies in Netscape format.

The repository contains cookie-named files and a JSON cookie file. These should be reviewed and treated as potentially sensitive. They should not be used as credentials in documentation or logs and should be removed from version control if they contain live session data.

### Progress

Progress is cache data shaped by keys such as `progress:<video ID>` or `progress:<URL>`. `yt-dlp` download hooks emit `downloading` and `processing` states. Playlist workers emit item positions and overall completion percentages. The browser polls every 400–600 ms and stores completed or failed display entries locally.

The cache is not a persistent queue: process restarts, serverless instance replacement, or cache backend eviction can lose progress and active job coordination.

## APIs

| Method | Route | Purpose |
|---|---|---|
| `GET` | `/` | Render the main page and ensure the cookie file is fresh |
| `POST` | `/api/playlist-details/` | Fetch video or playlist details |
| `GET` | `/api/playlist-qualities/` | Read asynchronously discovered common playlist qualities |
| `POST` | `/api/start-playlist-download/` | Start a video or playlist download worker |
| `GET` | `/api/download-progress/` | Read status and progress for a download key |
| `GET` | `/api/format-details/` | Return a video's streams and estimated size hint |
| `GET` | `/api/cookie-status/` | Report cookie file existence and age |
| `POST` | `/api/refresh-cookies/` | Attempt browser cookie extraction |
| `GET/POST` | `/admin/` | Django administrator routes |

The JSON endpoints are not a versioned API and do not implement authentication or per-user authorization.

### Start download payload

```json
{
  "url": "https://www.youtube.com/watch?v=...",
  "quality": "137+251",
  "fallback_chain": ["1080", "720", "best"],
  "audio_only": false
}
```

`quality`, `fallback_chain`, and `audio_only` are optional; `url` is required. The response contains a `progress_key`.

## Database and data flow

The application has no project data model and no project migrations. Its SQLite database file is used by Django's built-in applications only unless migrations or models are added. Django cache entries are transient and browser history is isolated to the user's browser.

Downloaded files are not exposed through a Django media route. They are stored directly in `~/Downloads/<playlist title>/` for playlists or `~/Downloads/` for single videos.

## Configuration and environment variables

| Name | Purpose | Default |
|---|---|---|
| `SECRET_KEY` | Django signing key | Repository contains a development fallback key |
| `DEBUG` | Enables Django debug mode only when exactly `"True"` | `"False"` |

No database URL, cache URL, storage bucket, or cookie-path environment variable is implemented. The cookie file path and download directory are derived in Python code.

Do not place live credentials or cookies in environment variables or tracked files for this project. Generate a deployment-specific `SECRET_KEY` and keep it outside the repository.

## Installation and setup

### Prerequisites

- Python 3.10 or newer is the practical baseline for Django 5.2.
- FFmpeg for audio conversion and merged media processing.
- A compatible browser profile for optional automatic cookie extraction.
- Network access to YouTube.

The CI workflow currently tests Python 3.7–3.9, but Django 5.2.6 requires a newer Python runtime. Keep this discrepancy in mind and update the workflow before relying on CI.

### Linux or macOS

```bash
git clone https://github.com/E-Nyakundi/Youtube_Downloader.git
cd Youtube_Downloader
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install browser-cookie3
python manage.py migrate
python manage.py runserver
```

The root `requirements.txt` is UTF-16; use the command above rather than hand-editing it. `browser-cookie3` must be installed separately because it is imported but absent from the manifests.

Install FFmpeg using the package manager appropriate to the host, for example:

```bash
# Debian/Ubuntu
sudo apt-get update && sudo apt-get install -y ffmpeg
```

### Windows PowerShell

```powershell
git clone https://github.com/E-Nyakundi/Youtube_Downloader.git
cd Youtube_Downloader
py -m venv .venv
.\\.venv\\Scripts\\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip install browser-cookie3
python manage.py migrate
python manage.py runserver
```

Install FFmpeg and add it to `PATH`, for example with Chocolatey:

```powershell
choco install ffmpeg
```

`setup.ps1` contains additional setup guidance, but it regenerates `requirements.txt` from the active environment and is not the recommended reproducible setup path.

## Usage

1. Start Django and open `http://127.0.0.1:8000/`.
2. Paste a `youtube.com` or `youtu.be` URL.
3. Wait for metadata and quality discovery.
4. Select a format and optionally enable **Audio only**.
5. Start the download.
6. Watch polling progress.
7. Find downloaded files in `~/Downloads` or a playlist-named subdirectory.

Playlist quality options are calculated in a background thread. If no exact common quality is found, the UI offers `Best available`.

## Testing and validation

The repository's only Django test module contains no test methods:

```text
youtube_downloader/tests.py
```

The GitHub Actions workflow runs `python manage.py test` under Python 3.7, 3.8, and 3.9, with dependencies from the root manifest. The workflow is present but is not a sufficient integration test suite.

Useful local checks:

```bash
python manage.py check
python manage.py test
python manage.py migrate
python manage.py runserver
```

Manual format behavior can be inspected with:

```bash
python inspect_format.py
```

That script probes a hard-coded video URL and is diagnostic rather than a formal test.

## Deployment

### Vercel

`vercel.json`:

- declares a Python build for `YTD/wsgi.py`;
- declares a static build;
- routes `/static/*` to static assets;
- routes all other paths to the WSGI app.

Important deployment concerns:

- The static build references `build_files.sh`, while the tracked script is named `build_file.sh`.
- The Vercel configuration uses Python 3.9, while Django 5.2.6 is incompatible with that runtime matrix.
- The application writes to `~/Downloads`, caches progress in memory, and may use a writable SQLite file. These choices are not durable or portable in serverless environments.
- `ALLOWED_HOSTS` is limited to `.vercel.app`, `127.0.0.1`, and `.now.sh`.
- WhiteNoise requires static collection before deployment.

### Django server

For a local or persistent host, a conventional WSGI server may be used after static collection:

```bash
export SECRET_KEY='replace-with-a-generated-secret'
export DEBUG='False'
python manage.py collectstatic --noinput
python manage.py migrate
python manage.py runserver
```

The repository does not include a Gunicorn/Uvicorn manifest, Dockerfile, reverse-proxy configuration, or production service definition.

## Security and reliability considerations

- Django's CSRF middleware is active. Several API methods are explicitly exempted with `@csrf_exempt`; this should be reviewed before exposing the app outside a trusted network.
- URL input is checked at the browser level and metadata is passed to `yt-dlp` by the server. Server-side allow-list validation is currently limited and can be strengthened.
- Download errors are logged, but worker exceptions are not returned with detailed user-facing status beyond a generic cache state.
- Cookie files and browser extraction represent sensitive account-session data. Files containing live cookies must not be committed or shared.
- SQLite and Django's default in-memory cache are not suitable for serverless scale-out or durable job state.
- The fallback download directory is outside the application repository and is not protected as per-user storage.
- FFmpeg and `yt-dlp` process external input and media. Process isolation and resource limits should be added for untrusted/public use.
- The repository includes a fallback Django `SECRET_KEY` in source. Production deployments must override it.

## Engineering challenges and trade-offs

- **Daemon threads instead of a task queue:** simple to implement and zero-dependency for a local host, but no persistence, retry audit, or process isolation.
- **Cache polling instead of WebSockets:** easy to deploy with Django, but inefficient and unreliable across cache/process boundaries.
- **Sequential playlist downloads:** predictable and simple, but slow for large playlists and unable to parallelize independently.
- **Per-entry metadata fetches:** improves format accuracy but adds many extraction calls for playlists.
- **Flat playlist extraction:** obtains titles and IDs quickly, but may omit full format information until each entry is inspected.
- **Raw format-ID pairing:** preserves available streams, but depends on `yt-dlp` format IDs and can change when YouTube changes its format catalog.
- **Host filesystem downloads:** avoids a storage abstraction, but is incompatible with ephemeral/serverless deployments.

## Known limitations

- No formal license file is present.
- No automated application tests exist.
- No database migrations or application models exist.
- No persistent download queue or history exists.
- No protected API or user identity model exists.
- Browser refresh and cookie extraction depend on local browser profile access.
- Live YouTube extraction behavior can change independently of the application.
- The download endpoint writes to the server and may not expose files through a web download response.
- Large playlists and videos require long-running server workers.
- The deployment configuration contains filename/runtime mismatches.
- The tracked cookie-named files should be treated as sensitive and reviewed.
- `IMPROVEMENTS.md` mixes implemented proposals with speculative ideas and should not be considered a project roadmap.

## Future development roadmap

The repository's `IMPROVEMENTS.md` proposes, but does not establish as approved work:

- native WebSocket or server-sent progress updates;
- a durable download queue and database history;
- adaptive, ranked fallback chains;
- stronger per-format compatibility matrices;
- browser-cookie extraction improvements;
- richer per-item and throughput statistics;
- cleanup, retention, and user-facing download delivery.

No committed issue, milestone, or roadmap establishes delivery dates or priorities.

## Author and contribution information

The repository owner is `E-Nyakundi`. No dedicated contribution guide, code of conduct, license, maintainer contact, or changelog is present.

Before contributing:

1. run `python manage.py check` and `python manage.py test`;
2. avoid committing generated `staticfiles/`, bytecode, database data, cookies, or downloaded media;
3. update this README when routes, models, configuration names, or setup requirements change;
4. confirm network-dependent behavior against the current `yt-dlp` version.

## Outstanding questions

1. Is Django 5.2.6 and the latest `yt-dlp` root manifest the intended production baseline, or should `YTD/requirements.txt` be removed or synchronized?
2. Which Python runtime and FFmpeg version are used for the deployed Vercel instance?
3. Is the live application intended to run on Vercel, persist locally, or target both environments?
4. Which tracked cookie-named files contain live or reusable session data, and can they be removed from version control?
5. Are downloads intended to remain server files, or should the browser receive a download response?
6. What license should be applied to the repository?
7. Should `browser-cookie3` be added to the dependency manifests and supported across browser/OS combinations?
