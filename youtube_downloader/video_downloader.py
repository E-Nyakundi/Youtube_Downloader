import os
import re
import logging
import threading
import concurrent.futures
from time import sleep

import yt_dlp
from pydub import AudioSegment

logger = logging.getLogger("youtube_downloader.video_downloader")
logger.setLevel(logging.INFO)


# ============================================================
# VIDEO DOWNLOADER
# ============================================================

class VideoDownloader:
    """Handles downloading of YouTube videos and playlists."""

    def __init__(self, resume=False, audio_only=False, max_retries=5, base_dir=None):
        self.resume = resume
        self.audio_only = audio_only
        self.max_retries = max_retries
        self.base_dir = base_dir or os.path.join(os.path.expanduser("~"), "Downloads")
        self.cookiefile = os.path.join(os.getcwd(), "cookies.txt")  # project root cookies

    # ----------------------------
    # Utils
    # ----------------------------

    @staticmethod
    def sanitize_filename(title):
        if not title:
            return "untitled"
        title = re.sub(r'[<>:"/\\|?*]', "", title).rstrip(" .")
        return title[:255]

    # ----------------------------
    # yt-dlp options
    # ----------------------------

    def _common_ydl_opts(self, outtmpl, progress_hooks=None, noplaylist=True, fmt=None):
        opts = {
            "outtmpl": outtmpl,
            "continuedl": bool(self.resume),
            "merge_output_format": "mp4",
            "noplaylist": bool(noplaylist),
            "progress_hooks": progress_hooks or [],
            "quiet": True,
            "ignoreerrors": True,
            # Improve resilience for fragmented/dash downloads
            "retries": 10,
            "fragment_retries": 10,
            "skip_unavailable_fragments": True,
            "age_limit": 99,  # Allow age-restricted content
            "cookiefile": self.cookiefile,  # use cookies.txt
            "extractor_args": {
                "youtube": {"innertube_client": "web", "player_skip": ["js"]}
            },
            "http_headers": {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/121.0.0.0 Safari/537.36"
                )
            },
        }

        if fmt:
            opts["format"] = fmt

        return opts

    # ----------------------------
    # Video download
    # ----------------------------

    def download_video(self, video_url, selected_quality=None, progress_cache_key=None, playlist_folder=None):
        fmt = "bestaudio[abr<=128]/bestaudio" if self.audio_only else (selected_quality or "bestvideo+bestaudio/best")
        # Allow selecting a specific audio format id when audio_only is requested.
        if self.audio_only:
            # if user supplied a combined format like '137+140', pick the audio part
            if selected_quality and "+" in selected_quality:
                audio_part = selected_quality.split("+", 1)[1]
                fmt = audio_part
                print(f"Audio-only requested; using audio part '{audio_part}' from '{selected_quality}'")
            else:
                fmt = selected_quality or "bestaudio[abr<=128]/bestaudio"
        else:
            fmt = selected_quality or "bestvideo+bestaudio/best"
        print(f"Starting download for {video_url} with format: {fmt}, audio_only: {self.audio_only}")
        
        # Use playlist_folder if provided, otherwise use base_dir
        output_dir = playlist_folder or self.base_dir
        outtmpl = os.path.join(output_dir, "%(title)s.%(ext)s")
        os.makedirs(output_dir, exist_ok=True)

        def hook(d):
            if not progress_cache_key:
                return
            try:
                from django.core.cache import cache
                if d.get("status") == "downloading":
                    pct = d.get("_percent_str", "0%").replace("%", "")
                    try:
                        pct = int(float(pct))
                    except Exception:
                        pct = 0
                    # Include more details about the download
                    filename = d.get("filename", "").split("\\")[-1] if d.get("filename") else "downloading"
                    eta = d.get("_eta_str", "")
                    speed = d.get("_speed_str", "")
                    message = f"{filename} - {speed} {eta}"
                    cache.set(progress_cache_key, {
                        "status": "downloading", 
                        "percent": pct,
                        "message": message
                    }, 3600)
                elif d.get("status") == "finished":
                    cache.set(progress_cache_key, {
                        "status": "processing", 
                        "percent": 100,
                        "message": "Processing downloaded file..."
                    }, 3600)
            except Exception:
                logger.exception("progress hook failed")

        opts = self._common_ydl_opts(outtmpl, [hook] if progress_cache_key else [], True, fmt)
        tried_formats = [fmt]

        for attempt in range(1, self.max_retries + 1):
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(video_url, download=True)
                    if not info:
                        return None

                    # Log the actual quality being downloaded
                    format_note = info.get('format_note', 'unknown')
                    abr = info.get('abr')
                    height = info.get('height')
                    if abr:
                        quality_str = f"{abr}kb/s audio"
                    elif height:
                        quality_str = f"{height}p"
                    else:
                        quality_str = format_note
                    print(f"Downloading {video_url} at {quality_str}")

                    filename = ydl.prepare_filename(info)

                    if self.audio_only:
                        # convert any downloaded audio container to mp3
                        if not filename.lower().endswith(".mp3"):
                            print(f"Converting {filename} to MP3")
                            return self.convert_to_mp3(filename)
                        else:
                            print(f"Downloaded file: {filename}")
                            return filename

                    print(f"Downloaded file: {filename}")
                    return filename

            except Exception as e:
                error_str = str(e)
                # Log full exception for debugging
                logger.exception(f"Download error (attempt {attempt}): {e}")
                # Handle a common transient fragment error more aggressively
                if "Did not get any data blocks" in error_str:
                    # short backoff and retry
                    if attempt == self.max_retries:
                        return None
                    sleep(1 * attempt)
                    continue

                if attempt == self.max_retries:
                    return None
                sleep(2 * attempt)

        return None

    # ----------------------------
    # Playlist download
    # ----------------------------

    def download_playlist(self, playlist_url, selected_quality=None, progress_cache_key=None):
        # Safer playlist downloader: iterate videos and validate selected_quality per video.
        os.makedirs(self.base_dir, exist_ok=True)

        # Fetch playlist entries quickly
        plist = VideoDetailsFetcher.get_playlist_details_fast(playlist_url)
        if not plist or not plist.get("videos"):
            # fallback to default behavior if fast fetch fails
            outtmpl = os.path.join(self.base_dir, "%(playlist)s", "%(title)s.%(ext)s")
            opts = self._common_ydl_opts(outtmpl, [], noplaylist=False, fmt=(selected_quality or "bestvideo+bestaudio/best"))
            for attempt in range(1, self.max_retries + 1):
                try:
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        return ydl.extract_info(playlist_url, download=True)
                except Exception as e:
                    logger.warning(f"Playlist retry {attempt}: {e}")
                    sleep(3 * attempt)
            return None

        videos = plist["videos"]
        total = len(videos)
        completed = 0

        from django.core.cache import cache

        # Create playlist folder using the playlist title
        playlist_title = plist.get("title") or "Playlist"
        playlist_title = self.sanitize_filename(playlist_title)
        playlist_folder = os.path.join(self.base_dir, playlist_title)
        os.makedirs(playlist_folder, exist_ok=True)

        for idx, v in enumerate(videos, start=1):
            video_url = v.get("url")
            if not video_url:
                continue

            # fetch latest streams for this video and verify selected_quality exists
            details = VideoDetailsFetcher.get_video_details(video_url)
            if not details:
                cache.set(progress_cache_key, {"status": "skipped", "percent": int((completed/total)*100), "message": f"failed to fetch details for {video_url}"}, 3600)
                continue

            available_ids = {s.get("format_id") for s in details["streams"] if s.get("format_id")}

            # If audio_only was requested, ensure an audio stream is available
            if self.audio_only:
                has_audio = any((s for s in details["streams"] if "Audio" in s.get("label", "")))
                if not has_audio:
                    cache.set(progress_cache_key, {"status": "skipped", "percent": int((completed/total)*100), "message": f"no audio for {v.get('title') or video_url}"}, 3600)
                    continue

            # If a specific quality was requested, ensure it's available for this video
            if selected_quality:
                if selected_quality not in available_ids:
                    cache.set(progress_cache_key, {"status": "skipped", "percent": int((completed/total)*100), "message": f"{selected_quality} unavailable for {v.get('title') or video_url}"}, 3600)
                    continue

            # Download this single video with validated format to the playlist folder
            cache.set(progress_cache_key, {"status": "downloading", "percent": int((completed/total)*100), "message": f"[{idx}/{total}] downloading {v.get('title') or video_url}"}, 3600)
            result = self.download_video(video_url, selected_quality, progress_cache_key, playlist_folder)
            if result:
                completed += 1
                cache.set(progress_cache_key, {"status": "downloading", "percent": int((completed/total)*100), "message": f"[{idx}/{total}] completed {v.get('title') or video_url}"}, 3600)
            else:
                cache.set(progress_cache_key, {"status": "failed", "percent": int((completed/total)*100), "message": f"[{idx}/{total}] failed to download {v.get('title') or video_url}"}, 3600)

        cache.set(progress_cache_key, {"status": "finished", "percent": 100, "message": f"Playlist saved to: {playlist_folder}"}, 3600)
        return True

    # ----------------------------
    # Audio conversion
    # ----------------------------

    @staticmethod
    def convert_to_mp3(input_file):
        """Convert any audio-containing file to MP3 and remove the source file."""
        mp3_file = input_file.rsplit(".", 1)[0] + ".mp3"
        try:
            AudioSegment.from_file(input_file).export(mp3_file, format="mp3")
            try:
                os.remove(input_file)
            except Exception:
                pass
            return mp3_file
        except Exception:
            logger.exception("mp3 conversion failed")
            return None


# ============================================================
# DETAILS FETCHER
# ============================================================

class VideoDetailsFetcher:
    """Fetch metadata, stream qualities, and playlist information."""

    cookiefile = os.path.join(os.getcwd(), "cookies.txt")

    @staticmethod
    def _ydl_opts(flat=False):
        return {
            "quiet": True,
            "skip_download": True,
            "extract_flat": flat,
            "ignoreerrors": True,
            "age_limit": 99,  # Allow age-restricted content
            "cookiefile": VideoDetailsFetcher.cookiefile,  # use cookies.txt
            "extractor_args": {
                "youtube": {"innertube_client": "web", "player_skip": ["js"]}
            },
        }

    # ----------------------------
    # Video details
    # ----------------------------

    @staticmethod
    def get_video_details(video_url):
        try:
            with yt_dlp.YoutubeDL(VideoDetailsFetcher._ydl_opts()) as ydl:
                info = ydl.extract_info(video_url, download=False)

            if not info or not info.get("formats"):
                return None

            streams = VideoDetailsFetcher.format_streams(info["formats"])

            return {
                "id": info.get("id"),
                "title": info.get("title"),
                "description": info.get("description"),
                "thumbnail_url": info.get("thumbnail"),
                "streams": streams,
            }
        except Exception:
            logger.exception("get_video_details failed")
            return None

    # ----------------------------
    # Playlist details (FAST)
    # ----------------------------

    @staticmethod
    def get_playlist_details_fast(playlist_url):
        try:
            with yt_dlp.YoutubeDL(VideoDetailsFetcher._ydl_opts(flat=True)) as ydl:
                info = ydl.extract_info(playlist_url, download=False)

            if not info or "entries" not in info:
                return None

            videos = []
            for e in info["entries"]:
                if not e:
                    continue
                vid = e.get("id")
                if not vid:
                    continue
                videos.append({
                    "id": vid,
                    "title": e.get("title"),
                    "url": f"https://www.youtube.com/watch?v={vid}",
                    "thumbnail": e.get("thumbnail"),
                })

            return {
                "id": info.get("id"),
                "title": info.get("title"),
                "thumbnail_url": info.get("thumbnail"),
                "videos": videos,
                "video_count": len(videos),
            }
        except Exception:
            logger.exception("get_playlist_details_fast failed")
            return None

    # ----------------------------
    # Common playlist qualities
    # ----------------------------

    @staticmethod
    def get_common_playlist_qualities(videos, step=5):
        if not videos:
            return []

        sample = videos[::step]

        def fetch(video):
            d = VideoDetailsFetcher.get_video_details(video["url"])
            if not d:
                return set()
            return {s["format_id"] for s in d["streams"] if s.get("format_id")}

        sets = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            futures = [ex.submit(fetch, v) for v in sample]
            for f in concurrent.futures.as_completed(futures):
                try:
                    r = f.result()
                    if r:
                        sets.append(r)
                except Exception:
                    pass

        if not sets:
            return []

        common_qualities = sorted(set.intersection(*sets))
        if common_qualities:
            # Get labels from the first video
            d = VideoDetailsFetcher.get_video_details(sample[0]["url"])
            if d:
                label_map = {s["format_id"]: s.get("label", s["format_id"]) for s in d["streams"]}
                return [{'id': q, 'label': label_map.get(q, q)} for q in common_qualities]
            else:
                return [{'id': q, 'label': q} for q in common_qualities]
        return []

    # ----------------------------
    # Stream formatting
    # ----------------------------

    @staticmethod
    def format_streams(formats):
        streams = []
        best_audio = None

        for f in formats:
            if f.get("vcodec") == "none" and f.get("acodec") != "none":
                if not best_audio or (f.get("abr") or 0) > (best_audio.get("abr") or 0):
                    best_audio = f

        for f in formats:
            if f.get("vcodec") == "none" and f.get("acodec") != "none":
                abr = f.get("abr") or 0
                if abr < 64:
                    continue
                streams.append({
                    "format_id": f["format_id"],
                    "label": f"Audio – {int(abr)} kbps",
                    "filesize": f.get("filesize") or f.get("filesize_approx"),
                })

        for f in formats:
            if f.get("vcodec") != "none" and f.get("height"):
                fid = (
                    f["format_id"]
                    if f.get("acodec") != "none"
                    else f"{f['format_id']}+{best_audio['format_id']}" if best_audio else f["format_id"]
                )
                streams.append({
                    "format_id": fid,
                    "label": f"{f['height']}p",
                    "height": f["height"],
                    "filesize": f.get("filesize") or f.get("filesize_approx"),
                })

        return sorted(streams, key=lambda x: (x.get("height", 0)))
