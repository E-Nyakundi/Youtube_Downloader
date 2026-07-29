import json
import threading
from urllib.parse import urlparse, parse_qs

from django.core.cache import cache
from django.http import JsonResponse, HttpResponseBadRequest
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt

from .video_downloader import VideoDownloader, VideoDetailsFetcher
from .cookie_manager import CookieManager
from .formats import FormatHelper
import logging

logger = logging.getLogger(__name__)


def index(request):
    CookieManager.ensure_cookies_fresh()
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
        video["default_quality"] = FormatHelper.choose_default_quality(video.get("streams", []))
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
    qualities = cache.get(f"qualities:{url}", []) or []
    if isinstance(qualities, list):
        qualities = FormatHelper.sort_quality_options(qualities)
    return JsonResponse({"qualities": qualities})


@csrf_exempt
def api_start_playlist_download(request):
    data = json.loads(request.body)
    url = data.get("url")
    quality = data.get("quality")
    fallback_chain = data.get("fallback_chain") or []
    if isinstance(fallback_chain, str):
        fallback_chain = [fallback_chain]
    audio_only = bool(data.get("audio_only"))

    if not url:
        return HttpResponseBadRequest("Missing url")

    # Validate requested quality is actually available before starting background work
    try:
        # Determine whether this is a playlist (best-effort): prefer fast playlist lookup, but also accept any URL containing 'list='.
        plist_details = VideoDetailsFetcher.get_playlist_details_fast(url)
        is_playlist = bool(plist_details or "list=" in url)

        if is_playlist:
            # Do not reject playlist downloads just because one selected quality is not available on every entry.
            # The downloader will attempt the requested quality and fallback gracefully per item.
            if audio_only and quality:
                # audio-only should still be allowed; download worker will resolve the correct audio format.
                pass
        else:
            details = VideoDetailsFetcher.get_video_details(url)
            if not details:
                return JsonResponse({"error": "Failed to fetch video details"}, status=400)

            has_audio = any(("Audio" in s.get("label", "") or (s.get("format_id") and "+" not in s.get("format_id") and s.get("height") is None)) for s in details.get("streams", []))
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
            d = VideoDownloader(resume=True, audio_only=audio_only)
            if "list=" in url:
                d.download_playlist(url, quality, progress_key, fallback_chain=fallback_chain)
            else:
                d.download_video(url, quality, progress_key)
            cache.set(progress_key, {"status": "finished", "percent": 100}, 3600)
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


def api_get_format_details(request):
    if request.method != "GET":
        return HttpResponseBadRequest("GET only")

    url = request.GET.get("url")
    if not url:
        return HttpResponseBadRequest("Missing url")

    details = VideoDetailsFetcher.get_video_details(url)
    if not details:
        return JsonResponse({"error": "Failed to fetch video details"}, status=400)

    audio_formats = [s for s in details.get("streams", []) if "Audio" in s.get("label", "") or s.get("height") is None]
    video_formats = [s for s in details.get("streams", []) if s.get("height") is not None]
    estimated = sum(s.get("filesize", 0) or 0 for s in details.get("streams", [])[:3])

    return JsonResponse({
        "id": details.get("id"),
        "title": details.get("title"),
        "streams": details.get("streams"),
        "default_quality": FormatHelper.choose_default_quality(details.get("streams", [])),
        "compatibility": {
            "all_common": len(details.get("streams", [])),
            "audio_formats": audio_formats,
            "video_formats": video_formats,
        },
        "estimated_filesize": estimated,
    })


def api_cookie_status(request):
    if request.method != "GET":
        return HttpResponseBadRequest("GET only")
    return JsonResponse(CookieManager.get_cookie_status())


@csrf_exempt
def api_refresh_cookies(request):
    if request.method != "POST":
        return HttpResponseBadRequest("POST only")

    success = CookieManager.auto_refresh_cookies()
    status_code = 200 if success else 202
    return JsonResponse({
        "status": "success" if success else "warning",
        "message": "Cookies refreshed." if success else "Could not auto-refresh cookies.",
        "cookie_status": CookieManager.get_cookie_status(),
    }, status=status_code)
