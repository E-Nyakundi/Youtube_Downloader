import os
import logging
import re
import yt_dlp
from time import sleep
from pydub import AudioSegment  # For audio conversion

logging.basicConfig(level=logging.INFO)


class VideoDownloader:
    def __init__(self, resume=False, audio_only=False, max_retries=5):
        self.resume = resume
        self.audio_only = audio_only
        self.max_retries = max_retries

    def sanitize_filename(self, title):
        """Make a safe filename for downloads"""
        sanitized_title = re.sub(r'[<>:"/\\|?*]', '', title)
        max_filename_length = 255
        if len(sanitized_title) > max_filename_length:
            sanitized_title = sanitized_title[:max_filename_length]
        return sanitized_title

    def download_video(self, video_url, selected_quality=None):
        """Download video or audio with selected quality, merging if necessary"""
        if self.audio_only:
            format_option = "bestaudio/best"
        else:
            format_option = selected_quality if selected_quality else "bestvideo+bestaudio/best"

        ydl_opts = {
            "format": format_option,
            "merge_output_format": "mp4",  # Always merge video+audio into mp4
            "outtmpl": os.path.join(
                os.path.expanduser("~"), "Downloads", "%(title)s.%(ext)s"
            ),
            "noplaylist": True,
            "quiet": False,
        }

        retries = 0
        while retries <= self.max_retries:
            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    result = ydl.extract_info(video_url, download=True)
                    filename = ydl.prepare_filename(result)
                    logging.info(f"Downloaded: {filename}")

                    # If audio-only requested but came as mp4, convert to mp3
                    if self.audio_only and filename.endswith(".mp4"):
                        self.convert_mp4_to_mp3(filename)

                    return filename
            except Exception as e:
                logging.error(f"Error occurred while downloading: {video_url}")
                logging.error(f"Error message: {str(e)}")
                retries += 1
                logging.info(
                    f"Retrying download for video: {video_url} (Retry {retries}/{self.max_retries})"
                )
                sleep(5 * retries)

        logging.warning(
            f"Max retries reached for video: {video_url}. Skipping download."
        )
        return None

    def download_playlist(self, playlist_url, selected_quality=None):
        """Download an entire playlist"""
        ydl_opts = {
            "format": selected_quality or "best",
            "merge_output_format": "mp4",
            "outtmpl": os.path.join(
                os.path.expanduser("~"),
                "Downloads",
                "%(playlist)s/%(title)s.%(ext)s",
            ),
            "quiet": False,
        }

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                result = ydl.extract_info(playlist_url, download=True)
                logging.info(f"Downloaded playlist: {result['title']}")
                return result
        except Exception as e:
            logging.error(f"Error occurred while downloading playlist: {playlist_url}")
            logging.error(f"Error message: {str(e)}")
            return None

    def convert_mp4_to_mp3(self, mp4_filename):
        """Convert MP4 to MP3 if audio-only was requested"""
        mp3_filename = mp4_filename.rsplit(".", 1)[0] + ".mp3"
        try:
            audio = AudioSegment.from_file(mp4_filename, format="mp4")
            audio.export(mp3_filename, format="mp3")
            os.remove(mp4_filename)
            logging.info(f"Converted {mp4_filename} to {mp3_filename}")
            return mp3_filename
        except Exception as e:
            logging.error(
                f"Error occurred while converting {mp4_filename} to mp3: {str(e)}"
            )
            return None


class VideoDetailsFetcher:
    @staticmethod
    def get_video_details(video_url):
        """Fetch details and build clean merged quality list"""
        ydl_opts = {"quiet": True, "format": "best"}

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                result = ydl.extract_info(video_url, download=False)
                formats = result.get("formats", [])

                streams = VideoDetailsFetcher.format_streams(formats)

                return {
                    "title": result.get("title"),
                    "thumbnail_url": result.get("thumbnail"),
                    "description": result.get("description"),
                    "streams": streams,
                }
        except Exception as e:
            logging.error(f"Error occurred while fetching video details for {video_url}")
            logging.error(f"Error message: {str(e)}")
            return None

    @staticmethod
    def get_playlist_details(playlist_url):
        """Fetch playlist metadata"""
        ydl_opts = {"quiet": True, "format": "best"}

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                result = ydl.extract_info(playlist_url, download=False)
                playlist_details = {
                    "title": result.get("title"),
                    "description": result.get("description"),
                    "thumbnail_url": result["entries"][0]["thumbnail"]
                    if result.get("entries")
                    else None,
                    "videos": [],
                }

                for video in result.get("entries", []):
                    video_details = {
                        "title": video.get("title"),
                        "thumbnail_url": video.get("thumbnail"),
                        "description": video.get("description"),
                        "qualities": [
                            f["format_id"] for f in video.get("formats", [])
                        ],
                    }
                    playlist_details["videos"].append(video_details)

                return playlist_details
        except Exception as e:
            logging.error(
                f"Error occurred while fetching playlist details for {playlist_url}"
            )
            logging.error(f"Error message: {str(e)}")
            return None

    @staticmethod
    def format_streams(formats):
        """Build a full, sorted, labeled list of audio + video qualities (show all codecs)"""
        streams = []

        # pick best audio for merging
        best_audio = None
        for f in formats:
            if f.get("acodec") != "none" and f.get("vcodec") == "none":
                if not best_audio or f.get("abr", 0) > best_audio.get("abr", 0):
                    best_audio = f

        # handle audio-only
        for f in formats:
            if f.get("vcodec") == "none" and f.get("acodec") != "none":
                abr = f.get("abr") or 0
                if abr < 64:  # skip very low bitrate junk
                    continue
                ext = f.get("ext", "").upper()
                label = f"Audio – {int(abr)} kbps ({ext})"
                size = f.get("filesize") or f.get("filesize_approx")
                streams.append(
                    {
                        "format_id": f["format_id"],
                        "label": label,
                        "filesize": size,
                    }
                )

        # handle video formats (keep all codecs)
        for f in formats:
            if f.get("vcodec") != "none":
                height = f.get("height")
                if not height:
                    continue

                resolution = f"{height}p"
                fps = f.get("fps")
                fps_str = f", {fps}fps" if fps else ""

                vcodec = f.get("vcodec", "")
                if "avc1" in vcodec:
                    codec_label = "AVC"
                elif "vp9" in vcodec:
                    codec_label = "VP9"
                elif "av01" in vcodec:
                    codec_label = "AV1"
                else:
                    codec_label = vcodec or "?"

                size = f.get("filesize") or f.get("filesize_approx")

                # progressive streams
                if f.get("acodec") != "none":
                    format_id = f["format_id"]
                else:
                    # video-only, merge with best audio
                    format_id = f"{f['format_id']}+{best_audio['format_id']}" if best_audio else f["format_id"]

                label = f"{resolution} ({codec_label}{fps_str})"

                streams.append(
                    {
                        "format_id": format_id,
                        "label": label,
                        "filesize": size,
                        "height": height,
                    }
                )

        # sort: audio first, then by resolution height ascending, then by codec name
        def sort_key(s):
            if "Audio" in s["label"]:
                return (0, 0, "")
            return (1, s.get("height", 0), s["label"])

        streams = sorted(streams, key=sort_key)

        return streams
