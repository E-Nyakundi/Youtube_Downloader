import copy
import re
from typing import Any, Dict, Iterable, List, Optional

AUDIO_FORMATS = ("m4a", "mp3", "opus", "wav", "flac")
CAPTION_MODES = ("auto_only", "manual_only", "prefer_manual", "prefer_auto")

CODEC_FILTER_MAP = {
    "h264": "[vcodec~='^(h264|avc)']",
    "h265": "[vcodec~='^(h265|hevc)']",
    "av1":  "[vcodec~='^av0?1']",
    "vp9":  "[vcodec~='^vp0?9']",
}


def _normalize_caption_mode(mode: str) -> str:
    mode = (mode or "").strip()
    return mode if mode in CAPTION_MODES else "prefer_manual"


def _normalize_subtitle_language(language: str) -> str:
    language = (language or "").strip()
    return language or "en"


class FormatHelper:
    
    DEFAULT_VIDEO = "best[ext=mp4]/bestvideo[ext=mp4]+bestaudio[ext=m4a]/best"
    SAFER_VIDEO = "best[ext=mp4]"  # forces progressive
    
    #DEFAULT_VIDEO = "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/bestvideo+bestaudio"
    #SAFER_VIDEO = "best[ext=mp4]/bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio"
    DEFAULT_AUDIO = "bestaudio[ext=m4a]/bestaudio"

    @staticmethod
    def _extract_quality_value(value: Any) -> Optional[int]:
        if not value:
            return None
        match = re.search(r"(\d{3,4})", str(value))
        return int(match.group(1)) if match else None

    @classmethod
    def best_audio_format(cls, streams: Iterable[Dict[str, Any]]) -> Optional[str]:
        audio_streams = [s for s in streams if "Audio" in s.get("label", "") or s.get("height") is None]
        if not audio_streams:
            return None
        audio_streams.sort(key=lambda s: s.get("abr", 0), reverse=True)
        return audio_streams[0].get("format_id")

    @classmethod
    def best_video_format(cls, streams: Iterable[Dict[str, Any]]) -> Optional[str]:
        video_streams = [s for s in streams if s.get("height")]
        if not video_streams:
            return None
        video_streams.sort(key=lambda s: s.get("height", 0), reverse=True)
        return video_streams[0].get("format_id")

    @classmethod
    def _format_for_height(
        cls,
        height: int,
        streams: Iterable[Dict[str, Any]],
        audio_only: bool = False,
        codec: str = "auto",
    ) -> str:
        if audio_only:
            return cls.DEFAULT_AUDIO

        # Prefer progressive streams at the requested height.
        # Avoid raw combined format IDs like `137+251` that are reported as
        # having both audio and video but are not true progressive streams.
        progressive = next(
            (
                s
                for s in streams
                if s.get("height") == height
                and s.get("has_audio")
                and s.get("has_video")
                and isinstance(s.get("format_id"), str)
                and "+" not in s.get("format_id")
            ),
            None,
        )
        if progressive:
            return progressive.get("format_id")

        codec_filter = CODEC_FILTER_MAP.get(codec, "")
        return f"bestvideo{codec_filter}[height<={height}][ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/bestvideo+bestaudio"

    @classmethod
    def _select_id_or_fallback(
        cls,
        selected_format: str,
        streams: Iterable[Dict[str, Any]],
        audio_only: bool,
        codec: str = "auto",
    ) -> Optional[str]:
        available_ids = {s.get("format_id") for s in streams if s.get("format_id")}
        if selected_format in available_ids:
            stream = next((s for s in streams if s.get("format_id") == selected_format), None)
            if not stream:
                return selected_format
            if audio_only:
                if stream.get("has_audio"):
                    return selected_format
                return cls.DEFAULT_AUDIO
            if stream.get("has_audio") and stream.get("has_video"):
                # Avoid brittle raw IDs like `137+251` when they represent a video-only
                # stream combined with best audio. Use a height-based selector instead.
                if stream.get("type") == "video_only" or "+" in selected_format:
                    return cls._format_for_height(stream.get("height"), streams, codec=codec)
                return selected_format
            if stream.get("has_video"):
                return cls._format_for_height(stream.get("height"), streams, codec=codec)

    @classmethod
    def select_with_fallback(
        cls,
        preferred_format: Optional[str],
        streams: Iterable[Dict[str, Any]],
        audio_only: bool = False,
        fallback_chain: Optional[List[str]] = None,
        codec: str = "auto",
    ) -> Optional[str]:
        available_ids = {s.get("format_id") for s in streams if s.get("format_id")}

        if preferred_format:
            preferred_format = str(preferred_format).strip()
            if preferred_format.lower() in {"audio", "audio-only", "audio only"}:
                return cls.best_audio_format(streams) or cls.DEFAULT_AUDIO

            selected = cls._select_id_or_fallback(preferred_format, streams, audio_only)
            if selected:
                return selected

            if audio_only and "+" in preferred_format:
                audio_part = preferred_format.split("+", 1)[1]
                selected = cls._select_id_or_fallback(audio_part, streams, audio_only)
                if selected:
                    return selected

            if preferred_format.lower().startswith("best"):
                return cls.best_audio_format(streams) if audio_only else cls.best_video_format(streams)

            quality_value = cls._extract_quality_value(preferred_format)
            if quality_value is not None:
                return cls._format_for_height(quality_value, streams, audio_only=audio_only, codec=codec)

        fallback_chain = fallback_chain or []
        for candidate in fallback_chain:
            if not candidate:
                continue
            candidate = str(candidate).strip()
            if candidate.lower() in {"audio", "audio-only", "audio only"}:
                return cls.best_audio_format(streams) or cls.DEFAULT_AUDIO
            selected = cls._select_id_or_fallback(candidate, streams, audio_only, codec=codec)
            if selected:
                return selected
            candidate_value = cls._extract_quality_value(candidate)
            if candidate_value is not None:
                return cls._format_for_height(candidate_value, streams, audio_only=audio_only, codec=codec)

        if audio_only:
            return cls.best_audio_format(streams) or cls.DEFAULT_AUDIO
        return cls.best_video_format(streams) or cls.DEFAULT_VIDEO

    @classmethod
    def get_ytdl_format(
        cls,
        selected_quality: Optional[str],
        streams: Iterable[Dict[str, Any]] = (),
        audio_only: bool = False,
        codec: str = "auto",
    ) -> str:
        if audio_only:
            return cls.best_audio_format(streams) or cls.DEFAULT_AUDIO

        if selected_quality:
            selected = str(selected_quality).strip()
            if selected.lower() in {"audio", "audio-only", "audio only"}:
                return cls.best_audio_format(streams) or cls.DEFAULT_AUDIO
            if selected.lower().startswith("best"):
                return cls.DEFAULT_VIDEO
            selected_id = cls.select_with_fallback(selected_quality, streams, audio_only=False, codec=codec)
            if selected_id:
                return selected_id
            quality_value = cls._extract_quality_value(selected)
            if quality_value is not None:
                codec_filter = CODEC_FILTER_MAP.get(codec, "")
                return f"bestvideo{codec_filter}[height<={quality_value}][ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/bestvideo+bestaudio"

        return cls.DEFAULT_VIDEO

    @classmethod
    def get_ytdl_opts(
        cls,
        download_type: str,
        codec: str,
        fmt: str,
        quality: str,
        ytdl_opts: dict,
        subtitle_language: str = "en",
        subtitle_mode: str = "prefer_manual",
    ) -> dict:
        download_type = (download_type or "video").strip().lower()
        fmt = (fmt or "any").strip().lower()
        subtitle_language = _normalize_subtitle_language(subtitle_language)
        subtitle_mode = _normalize_caption_mode(subtitle_mode)
        opts = copy.deepcopy(ytdl_opts)
        postprocessors = []

        if download_type == "audio":
            if fmt not in AUDIO_FORMATS:
                raise ValueError(f"Unknown audio format {fmt}")
            postprocessors.append({
                "key": "FFmpegExtractAudio",
                "preferredcodec": fmt,
                "preferredquality": 0 if quality == "best" else quality,
            })

        if download_type == "thumbnail":
            opts["skip_download"] = True
            opts["writethumbnail"] = True
            postprocessors.append({"key": "FFmpegThumbnailsConvertor", "format": "jpg", "when": "before_dl"})

        if download_type == "captions":
            opts["skip_download"] = True
            requested_subtitle_format = fmt if fmt else "srt"
            if requested_subtitle_format == "txt":
                requested_subtitle_format = "srt"
            opts["subtitlesformat"] = requested_subtitle_format
            if subtitle_mode == "manual_only":
                opts["writesubtitles"] = True
                opts["writeautomaticsub"] = False
                opts["subtitleslangs"] = [subtitle_language]
            elif subtitle_mode == "auto_only":
                opts["writesubtitles"] = False
                opts["writeautomaticsub"] = True
                opts["subtitleslangs"] = [f"{subtitle_language}-orig", subtitle_language]
            elif subtitle_mode == "prefer_auto":
                opts["writesubtitles"] = True
                opts["writeautomaticsub"] = True
                opts["subtitleslangs"] = [f"{subtitle_language}-orig", subtitle_language]
            else:
                opts["writesubtitles"] = True
                opts["writeautomaticsub"] = True
                opts["subtitleslangs"] = [subtitle_language, f"{subtitle_language}-orig"]

        opts["postprocessors"] = postprocessors + (opts.get("postprocessors") if isinstance(opts.get("postprocessors"), list) else [])
        return opts

    @classmethod
    def choose_default_quality(cls, streams: Iterable[Dict[str, Any]], audio_only: bool = False) -> Optional[str]:
        if audio_only:
            return cls.best_audio_format(streams) or cls.DEFAULT_AUDIO

        video_streams = [s for s in streams if s.get("height")]
        if not video_streams:
            return cls.DEFAULT_VIDEO

        available_heights = sorted({s["height"] for s in video_streams if s.get("height")}, reverse=True)
        for height in available_heights:
            if height <= 1080:
                match = next((s for s in video_streams if s.get("height") == height), None)
                if match:
                    return match.get("format_id")

        video_streams.sort(key=lambda s: (s.get("height", 0), s.get("filesize", 0)), reverse=True)
        return video_streams[0].get("format_id")

    @classmethod
    def normalize_audio_quality(cls, selected_quality: Optional[str]) -> str:
        if not selected_quality:
            return cls.DEFAULT_AUDIO
        selected_quality = str(selected_quality).strip()
        if "+" in selected_quality:
            return selected_quality.split("+", 1)[1]
        if selected_quality.lower().startswith("best") or "audio" in selected_quality.lower():
            return selected_quality
        return cls.DEFAULT_AUDIO

    @classmethod
    def sort_quality_options(cls, qualities: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        def sort_key(item: Dict[str, Any]) -> tuple:
            label = item.get("label", "")
            numeric = cls._extract_quality_value(label) or 0
            is_audio = "audio" in label.lower()
            return (0 if not is_audio else 1, numeric, item.get("id", ""))

        return sorted(qualities, key=sort_key, reverse=True)
