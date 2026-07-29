import os
import re
import logging
import threading
import concurrent.futures
from time import sleep

import yt_dlp
from pydub import AudioSegment

from .cookie_manager import CookieManager
from .formats import FormatHelper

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
        self.cookiefile = CookieManager.COOKIE_FILE

    # ----------------------------
    # Utils
    # ----------------------------

    @staticmethod
    def sanitize_filename(title):
        if not title:
            return "untitled"
        title = re.sub(r'[<>:"/\\|?*]', "", title).rstrip(" .")
        return title[:255]

    def _cleanup_partial_files(self, filepath):
        if not filepath:
            return
        candidates = [filepath]
        if not filepath.lower().endswith(".part"):
            candidates.append(f"{filepath}.part")
        for candidate in candidates:
            try:
                if os.path.exists(candidate):
                    os.remove(candidate)
            except OSError:
                pass

    def _is_audio_only_result(self, info):
        if self.audio_only:
            return False
        if info.get("height") is not None:
            return False
        if info.get("vcodec") == "none":
            return True
        for requested in info.get("requested_downloads") or []:
            if requested.get("height") is None or requested.get("vcodec") == "none":
                return True
        return False

    # ----------------------------
    # yt-dlp options
    # ----------------------------

    def _common_ydl_opts(self, outtmpl, progress_hooks=None, noplaylist=True, fmt=None, ignore_errors=True):
        opts = {
            "outtmpl": outtmpl,
            "continuedl": bool(self.resume),
            "noplaylist": bool(noplaylist),
            "progress_hooks": progress_hooks or [],
            "quiet": True,
            "ignoreerrors": bool(ignore_errors),
            # Improve resilience for fragmented/dash downloads
            "retries": 10,
            "fragment_retries": 10,
            "skip_unavailable_fragments": True,
            "age_limit": 99,  # Allow age-restricted content
            "cookiefile": self.cookiefile,  # use cookies.txt
            "extractor_args": {
                "youtube": {
                    "innertube_client": ["android", "ios", "web"],   # use multiple clients to avoid SABR issues
                    "player_skip": ["js", "configs"],  # skip problematic player extraction
                }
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

        if self.audio_only:
            opts["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "192",
                }
            ]
        else:
            opts["merge_output_format"] = "mp4"
            opts["recode_video"] = "mp4"

        return opts

    # ----------------------------
    # Format selection helpers
    # ----------------------------

    def get_format_with_fallback(self, preferred_format, streams, audio_only=False, fallback_chain=None):
        return FormatHelper.select_with_fallback(preferred_format, streams, audio_only=audio_only, fallback_chain=fallback_chain)

    # ----------------------------
    # Video download
    # ----------------------------

    def download_video(self, video_url, selected_quality=None, progress_cache_key=None, playlist_folder=None):
        retry_count = [0]
        current_percent = [0]
        fmt = FormatHelper.DEFAULT_AUDIO if self.audio_only else FormatHelper.DEFAULT_VIDEO

        if selected_quality:
            details = VideoDetailsFetcher.get_video_details(video_url)
            streams = details["streams"] if details and details.get("streams") else []
            fmt = FormatHelper.get_ytdl_format(selected_quality, streams, audio_only=self.audio_only)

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
                    current_percent[0] = pct
                    filename = d.get("filename", "").split("\\")[-1] if d.get("filename") else "downloading"
                    eta = d.get("_eta_str", "")
                    speed = d.get("_speed_str", "")
                    retry_label = f" [Retry {retry_count[0]}/{self.max_retries}]" if retry_count[0] else ""
                    message = f"{filename}{retry_label} - {speed} {eta}".strip()
                    cache.set(progress_cache_key, {
                        "status": "downloading",
                        "percent": pct,
                        "message": message,
                        "speed": speed,
                        "retry_count": retry_count[0],
                    }, 3600)
                elif d.get("status") == "finished":
                    cache.set(progress_cache_key, {
                        "status": "processing",
                        "percent": 100,
                        "message": "Processing downloaded file...",
                        "retry_count": retry_count[0],
                    }, 3600)
            except Exception:
                logger.exception("progress hook failed")

        opts = self._common_ydl_opts(outtmpl, [hook] if progress_cache_key else [], True, fmt, ignore_errors=False)
        fallback_fmt = FormatHelper.DEFAULT_AUDIO if self.audio_only else FormatHelper.DEFAULT_VIDEO
        safe_fallback_fmt = FormatHelper.SAFER_VIDEO if not self.audio_only else FormatHelper.DEFAULT_AUDIO
        initial_fmt = fmt
        tried_formats = [fmt]
        downloaded_filename = None

        for attempt in range(1, self.max_retries + 1):
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(video_url, download=True)
                    if not info:
                        return None

                    requested = info.get("requested_downloads") or []
                    filename = ydl.prepare_filename(info)
                    if requested and requested[0].get("filepath"):
                        filename = requested[0]["filepath"]
                    downloaded_filename = filename

                    if self._is_audio_only_result(info):
                        self._cleanup_partial_files(filename)
                        raise RuntimeError("Video download returned audio-only stream")

                    format_note = info.get('format_note', 'unknown')
                    abr = info.get('abr')
                    height = info.get('height')
                    if height is not None:
                        quality_str = f"{height}p"
                        if abr:
                            quality_str += f" @ {abr}kb/s"
                    elif abr:
                        quality_str = f"{abr}kb/s audio"
                    else:
                        quality_str = format_note
                    print(f"Downloading {video_url} at {quality_str} (format_id={info.get('format_id', 'unknown')})")

                    if self.audio_only:
                        mp3_file = os.path.splitext(filename)[0] + ".mp3"
                        if filename.lower().endswith(".mp3") and os.path.exists(filename):
                            print(f"Downloaded file: {filename}")
                            return filename
                        if os.path.exists(mp3_file):
                            print(f"Downloaded file: {mp3_file}")
                            return mp3_file
                        if os.path.exists(filename):
                            print(f"Converting {filename} to MP3")
                            return self.convert_to_mp3(filename)
                        logger.warning(f"Audio-only file not found after yt-dlp: {filename}")
                        return None

                    print(f"Downloaded file: {filename}")
                    return filename

            except Exception as e:
                retry_count[0] = attempt
                error_str = str(e)
                logger.exception(f"Download error (attempt {attempt}): {e}")
                if downloaded_filename:
                    self._cleanup_partial_files(downloaded_filename)
                if progress_cache_key:
                    try:
                        from django.core.cache import cache
                        cache.set(progress_cache_key, {
                            "status": "retrying",
                            "percent": current_percent[0],
                            "message": f"Retry {attempt}/{self.max_retries}: {error_str[:120]}",
                            "retry_count": attempt,
                        }, 3600)
                    except Exception:
                        pass

                if fmt != fallback_fmt:
                    if fmt == initial_fmt and attempt < 3:
                        print(
                            f"Selected quality failed on attempt {attempt}; retrying the same format to preserve requested quality: {fmt}"
                        )
                        sleep(1)
                        continue

                    next_fmt = None
                    if attempt == 3 and fmt != safe_fallback_fmt:
                        next_fmt = safe_fallback_fmt
                        print(
                            f"Selected quality still failing on attempt {attempt}; falling back to safe progressive format: {next_fmt}"
                        )
                    elif attempt >= 4 and fmt != fallback_fmt:
                        next_fmt = fallback_fmt
                        print(f"Selected quality still failing; trying broader safer format: {fallback_fmt}")

                    if next_fmt:
                        fmt = next_fmt
                        opts = self._common_ydl_opts(outtmpl, [hook] if progress_cache_key else [], True, fmt)
                        tried_formats.append(fmt)
                        sleep(1)
                        continue

                if "Did not get any data blocks" in error_str:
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

    def download_playlist(self, playlist_url, selected_quality=None, progress_cache_key=None, fallback_chain=None):
        # Safer playlist downloader: iterate videos and validate selected_quality per video.
        os.makedirs(self.base_dir, exist_ok=True)

        # Fetch playlist entries quickly
        plist = VideoDetailsFetcher.get_playlist_details_fast(playlist_url)
        if not plist or not plist.get("videos"):
            outtmpl = os.path.join(self.base_dir, "%(playlist)s", "%(title)s.%(ext)s")
            opts = self._common_ydl_opts(outtmpl, [], noplaylist=False, fmt=(selected_quality or "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best"))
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

        playlist_title = plist.get("title") or "Playlist"
        playlist_title = self.sanitize_filename(playlist_title)
        playlist_folder = os.path.join(self.base_dir, playlist_title)
        os.makedirs(playlist_folder, exist_ok=True)

        for idx, v in enumerate(videos, start=1):
            video_url = v.get("url")
            if not video_url:
                continue

            details = VideoDetailsFetcher.get_video_details(video_url)
            if not details:
                cache.set(progress_cache_key, {"status": "skipped", "percent": int((completed/total)*100), "message": f"failed to fetch details for {video_url}"}, 3600)
                continue

            available_ids = {s.get("format_id") for s in details["streams"] if s.get("format_id")}

            if self.audio_only:
                has_audio = any((s for s in details["streams"] if "Audio" in s.get("label", "") or s.get("height") is None))
                if not has_audio:
                    cache.set(progress_cache_key, {"status": "skipped", "percent": int((completed/total)*100), "message": f"no audio for {v.get('title') or video_url}"}, 3600)
                    continue

            chosen_quality = self.get_format_with_fallback(selected_quality, details["streams"], audio_only=self.audio_only, fallback_chain=fallback_chain)
            if not chosen_quality:
                cache.set(progress_cache_key, {"status": "skipped", "percent": int((completed/total)*100), "message": f"no valid format available for {v.get('title') or video_url}"}, 3600)
                continue

            fallback_note = ""
            if selected_quality and chosen_quality != selected_quality:
                fallback_note = f" (fallback to {chosen_quality})"

            cache.set(progress_cache_key, {"status": "downloading", "percent": int((completed/total)*100), "message": f"[{idx}/{total}] downloading {v.get('title') or video_url}{fallback_note}"}, 3600)
            result = self.download_video(video_url, chosen_quality, progress_cache_key, playlist_folder)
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

    cookiefile = CookieManager.COOKIE_FILE

    @staticmethod
    def _ydl_opts(flat=False):
        return {
            "quiet": True,
            "skip_download": True,
            "extract_flat": flat,
            "ignoreerrors": True,
            "age_limit": 99,
            "cookiefile": VideoDetailsFetcher.cookiefile,
            "extractor_args": {
                "youtube": {
                    "innertube_client": ["ios", "web", "android"],  # try multiple clients for better format detection
                    "player_skip": ["js", "configs"],
                }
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

        sample = videos[::step] or videos

        def fetch(video):
            d = VideoDetailsFetcher.get_video_details(video["url"])
            if not d:
                return set()
            qualities = {f"{s['height']}p" for s in d["streams"] if s.get("height")}
            if any("Audio" in s.get("label", "") or s.get("height") is None for s in d["streams"]):
                qualities.add("audio")
            return qualities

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

        common_qualities = set.intersection(*sets)
        if not common_qualities:
            # If no exact common height, fall back to best available.
            return [{'id': 'best', 'label': 'Best available'}]

        labels = []
        if 'audio' in common_qualities:
            labels.append({'id': 'audio', 'label': 'Audio only'})
            common_qualities.remove('audio')

        sorted_heights = sorted(
            (q for q in common_qualities if q.endswith('p')),
            key=lambda label: int(label.rstrip('p')),
            reverse=True,
        )

        labels.extend([{'id': q, 'label': q} for q in sorted_heights])
        return labels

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
                label = f"Audio – {int(abr)} kbps" if abr else "Audio"
                streams.append({
                    "format_id": f["format_id"],
                    "label": label,
                    "filesize": f.get("filesize") or f.get("filesize_approx"),
                    "has_audio": True,
                    "has_video": False,
                    "type": "audio_only",
                    "abr": abr,
                })

        for f in formats:
            if f.get("vcodec") != "none" and f.get("height"):
                has_audio = f.get("acodec") != "none"
                height = f["height"]
                if has_audio:
                    fid = f["format_id"]
                    label = f"{height}p (video+audio)"
                    stream_type = "progressive"
                else:
                    if best_audio:
                        fid = f"{f['format_id']}+{best_audio['format_id']}"
                        label = f"{height}p (video-only + {int(best_audio.get('abr') or 0)} kbps audio)"
                    else:
                        fid = f["format_id"]
                        label = f"{height}p (video-only)"
                    stream_type = "video_only"
                streams.append({
                    "format_id": fid,
                    "label": label,
                    "height": height,
                    "filesize": f.get("filesize") or f.get("filesize_approx"),
                    "has_audio": has_audio or bool(best_audio),
                    "has_video": True,
                    "type": stream_type,
                    "vcodec": f.get("vcodec"),
                    "acodec": f.get("acodec"),
                })

        return sorted(
            streams,
            key=lambda x: (
                0 if x.get("type") == "audio_only" else 1,
                x.get("height", 0),
                x.get("abr", 0),
            ),
            reverse=True,
        )
