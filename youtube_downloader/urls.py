from django.urls import path
from . import views

app_name = "youtube_downloader"

urlpatterns = [
    path("", views.index, name="index"),
    path("api/playlist-details/", views.api_playlist_details, name="api_playlist_details"),
    path("api/playlist-qualities/", views.api_get_qualities, name="api_get_qualities"),
    path("api/start-playlist-download/", views.api_start_playlist_download, name="api_start_playlist_download"),
    path("api/download-progress/", views.api_download_progress, name="api_download_progress"),
    path("api/format-details/", views.api_get_format_details, name="api_get_format_details"),
    path("api/cookie-status/", views.api_cookie_status, name="api_cookie_status"),
    path("api/refresh-cookies/", views.api_refresh_cookies, name="api_refresh_cookies"),
]
