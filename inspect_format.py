from youtube_downloader.video_downloader import VideoDetailsFetcher
from youtube_downloader.formats import FormatHelper
url = 'https://youtu.be/NSdcG1e9APE?si=OA7UmIfOi6qMzBBM'
details = VideoDetailsFetcher.get_video_details(url)
print('details streams loaded:', bool(details and details.get('streams')))
streams = details['streams'] if details else []
print('stream count:', len(streams))
sample = [s for s in streams if s.get('format_id') and '137' in s.get('format_id')][:5]
print('sample 137 entries:', sample)
print('selected format resolve:', FormatHelper.get_ytdl_format('137+251', streams, audio_only=False))
print('select fallback:', FormatHelper.select_with_fallback('137+251', streams, audio_only=False))
print('extract quality:', FormatHelper._extract_quality_value('137+251'))
