import json
import threading
from urllib.parse import urlparse, parse_qs

from django.core.cache import cache
from django.http import JsonResponse, HttpResponseBadRequest
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt

from .video_downloader import VideoDownloader, VideoDetailsFetcher
import logging

logger = logging.getLogger(__name__)


def index(request):
    return render(request, "youtube_downloader/index.html")


@csrf_exempt
def api_playlist_details(request):
    if request.method != "POST":
        return HttpResponseBadRequest("POST only")

    url = json.loads(request.body).get("url")
    if not url:
        return HttpResponseBadRequest("Missing url")

    # Try fetching playlist details first
    details = VideoDetailsFetcher.get_playlist_details_fast(url)
    
    # If playlist fails, fallback to single video
    if not details:
        video = VideoDetailsFetcher.get_video_details(url)
        if not video:
            return JsonResponse({"error": "Failed to fetch video/playlist details"}, status=400)
        return JsonResponse(video)

    # Cache playlist details immediately
    cache.set(f"playlist:{url}", details, 3600)
    cache.set(f"qualities:{url}", [], 60)

    # Worker thread to fetch common qualities asynchronously
    def worker():
        try:
            q = VideoDetailsFetcher.get_common_playlist_qualities(details["videos"])
            cache.set(f"qualities:{url}", q, 3600)
        except Exception:
            cache.set(f"qualities:{url}", [], 3600)

    threading.Thread(target=worker, daemon=True).start()
    return JsonResponse(details)


def api_get_qualities(request):
    url = request.GET.get("url")
    return JsonResponse({"qualities": cache.get(f"qualities:{url}", [])})


@csrf_exempt
def api_start_playlist_download(request):
    data = json.loads(request.body)
    url = data.get("url")
    quality = data.get("quality")
    audio_only = bool(data.get("audio_only"))

    if not url:
        return HttpResponseBadRequest("Missing url")

    # Validate requested quality is actually available before starting background work
    try:
        # Determine whether this is a playlist (best-effort): prefer explicit 'list=' then fallback to fast lookup
        is_playlist = "list=" in url
        plist_details = None
        if not is_playlist:
            plist_details = VideoDetailsFetcher.get_playlist_details_fast(url)
            if plist_details:
                is_playlist = True

        if is_playlist:
            # try cached qualities first (keyed by the original url)
            cached = cache.get(f"qualities:{url}", None)
            if cached is None:
                # use playlist details if we fetched them above, else attempt to fetch
                details = plist_details or VideoDetailsFetcher.get_playlist_details_fast(url)
                if details:
                    cached = VideoDetailsFetcher.get_common_playlist_qualities(details.get("videos", []))
                else:
                    cached = []

            # cached may be list of dicts {id,label} or list of ids
            available_ids = set()
            for q in cached:
                if isinstance(q, dict):
                    available_ids.add(q.get("id"))
                else:
                    available_ids.add(q)

            if quality:
                if quality not in available_ids:
                    return JsonResponse({"error": "Selected quality is not available for this playlist."}, status=400)

        else:
            # single video - fetch details and ensure quality exists (or audio present)
            details = VideoDetailsFetcher.get_video_details(url)
            if not details:
                return JsonResponse({"error": "Failed to fetch video details"}, status=400)

            # build available ids and detect audio streams
            available_ids = {s.get("format_id") for s in details.get("streams", []) if s.get("format_id")}
            has_audio = any(("Audio" in s.get("label", "") or (s.get("format_id") and "+" not in s.get("format_id") and s.get("height") is None)) for s in details.get("streams", []))

            if quality:
                if quality not in available_ids:
                    return JsonResponse({"error": "Selected quality is not available for this video."}, status=400)
                # if audio_only, ensure the selected quality is an audio-only stream
                if audio_only:
                    matched = [s for s in details.get("streams", []) if s.get("format_id") == quality]
                    if not matched or not any(("Audio" in s.get("label", "") or s.get("height") is None) for s in matched):
                        return JsonResponse({"error": "Selected quality is not an audio-only format for this video."}, status=400)

            if audio_only and not has_audio:
                return JsonResponse({"error": "No audio-only stream available for this video."}, status=400)
    except Exception:
        # If validation fails unexpectedly, log and proceed to background worker which will handle errors
        logger.exception("Validation error in api_start_playlist_download")
        pass

    # create a canonical progress key (prefer video id when possible)
    def extract_video_id(u):
        try:
            p = urlparse(u)
            qs = parse_qs(p.query)
            if qs.get("v"):
                return qs.get("v")[0]
            # youtu.be short links
            if p.netloc and "youtu.be" in p.netloc and p.path:
                return p.path.lstrip("/")
            # direct id
            if isinstance(u, str) and len(u) in (11, 12):
                return u
        except Exception:
            pass
        return None

    prog_key = None
    vid = extract_video_id(url)
    if vid:
        prog_key = f"progress:{vid}"
    else:
        prog_key = f"progress:{url}"

    def worker(progress_key=prog_key):
        try:
            d = VideoDownloader(audio_only=audio_only)
            if "list=" in url:
                d.download_playlist(url, quality, progress_key)
            else:
                d.download_video(url, quality, progress_key)
            cache.set(progress_key, {"status": "finished", "percent": 100}, 3600)
            # also set the raw-url key for compatibility
            cache.set(f"progress:{url}", {"status": "finished", "percent": 100}, 3600)
        except Exception:
            cache.set(progress_key, {"status": "failed", "percent": 0}, 3600)
            cache.set(f"progress:{url}", {"status": "failed", "percent": 0}, 3600)

    threading.Thread(target=worker, daemon=True).start()
    return JsonResponse({"status": "started", "progress_key": prog_key})


def api_download_progress(request):
    url = request.GET.get("url")
    # Be tolerant: callers may pass the raw URL or a key. Try several variants.
    try:
        keys_to_try = [f"progress:{url}", url]
        if url and url.startswith("progress:"):
            keys_to_try.insert(0, url)
            keys_to_try.append(url.replace("progress:", "", 1))

        for k in keys_to_try:
            val = cache.get(k)
            if val is not None:
                return JsonResponse(val)
    except Exception:
        logger.exception("Error reading progress cache")

    return JsonResponse({"status": "idle", "percent": 0})
