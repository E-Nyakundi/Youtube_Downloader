# YTD Improvements Analysis & Suggestions

## 1. PLAYLIST FORMAT SELECTION CODE REVIEW

### Current Implementation (video_downloader.py:220-260)
**Strengths:**
- ✅ Per-video quality validation before download
- ✅ Graceful fallback for unavailable qualities
- ✅ Handles audio-only format extraction (splits `137+140` → audio part)
- ✅ Skips videos with unavailable qualities with informative messages

**Issues & Limitations:**
1. **Format String is Hardcoded**: `"bestvideo+bestaudio/best"` doesn't handle user selection intelligently
2. **No Adaptive Bitrate Selection**: If selected quality unavailable, silently downloads "best" instead of next-best
3. **Single Format Per Playlist**: Can't mix qualities (e.g., 1080p for some videos, 720p for others with fallback)
4. **Audio-Only Split Logic is Fragile**: 
   - Assumes format always includes `+` for combined formats
   - No validation that audio part actually exists in available formats
5. **No Quality Ranking**: Doesn't understand that 1080p > 720p > 480p for fallback purposes

### Suggested Creative Solutions

#### A. Intelligent Format Fallback System
```python
def get_format_with_fallback(self, preferred_format, available_ids, audio_only=False):
    """
    Smart format selection with fallback chain:
    - Exact match → Next-best quality → Best available
    """
    QUALITY_HIERARCHY = {
        '1080': 5, '720': 4, '480': 3, '360': 2, '240': 1, '144': 0
    }
    
    # If exact match exists, use it
    if preferred_format in available_ids:
        return preferred_format
    
    # Extract quality level from preferred format (e.g., "22" → find similar quality)
    if audio_only:
        # Sort audio formats by bitrate
        audio_formats = sorted(available_ids, key=lambda x: int(x) if x.isdigit() else 0)
        return audio_formats[-1] if audio_formats else None
    
    # For video: rank available formats and pick closest match
    ranked = []
    for fmt_id in available_ids:
        for quality_str, rank in QUALITY_HIERARCHY.items():
            if quality_str in fmt_id:
                ranked.append((rank, fmt_id))
                break
    
    if ranked:
        ranked.sort(reverse=True)
        return ranked[0][1]  # Highest quality available
    
    return list(available_ids)[0] if available_ids else None
```

#### B. Multi-Quality Playlist Download Mode
```python
def download_playlist_adaptive(self, playlist_url, preferred_quality=None, 
                                fallback_chain=None, progress_cache_key=None):
    """
    Advanced mode: Try preferred quality, then fallback chain per video
    fallback_chain example: ["1080", "720", "480", "best"]
    """
    if fallback_chain is None:
        fallback_chain = ["best"]
    
    for idx, video in enumerate(videos):
        for fallback_fmt in fallback_chain:
            result = self.download_video(video_url, fallback_fmt, ...)
            if result:
                break  # Success, move to next video
        else:
            # All formats failed
            cache.set(..., {"status": "failed", "reason": "no-format-available"})
```

#### C. Format Info Enrichment API
```python
# In views.py - add new endpoint
@csrf_exempt
def api_get_format_details(request):
    """Returns detailed format metadata including compatibility matrix"""
    url = request.GET.get("url")
    details = VideoDetailsFetcher.get_video_details(url)
    
    if not details:
        return JsonResponse({"error": "Failed to fetch"}, status=400)
    
    # Build compatibility matrix
    formats_matrix = {
        "streams": details["streams"],
        "compatibility": {
            "all_common": len(details["streams"]),  # For playlists
            "audio_formats": [s for s in details["streams"] if "Audio" in s["label"]],
            "video_formats": [s for s in details["streams"] if "height" in s]
        },
        "estimated_filesize": sum(s.get("filesize", 0) for s in details["streams"][:3])
    }
    return JsonResponse(formats_matrix)
```

---

## 2. COOKIE AUTO-GET SYSTEM 🍪

### Current State
- Requires manual export from browser via extension
- File stored as `cookies.txt` in project root
- Used by yt_dlp for age-restricted content

### Creative Improvements

#### A. Automated Cookie Fetch from Browser Profile
```python
# New: youtube_downloader/cookie_manager.py

import os
import sqlite3
import json
from pathlib import Path
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2

class BrowserCookieExtractor:
    """Extract YouTube cookies directly from browser cache"""
    
    @staticmethod
    def extract_chrome_cookies():
        """Pull cookies from Chrome/Edge user profile"""
        chrome_paths = [
            Path.home() / "AppData/Local/Google/Chrome/User Data/Default/Cookies",
            Path.home() / "AppData/Local/Microsoft/Edge/User Data/Default/Cookies",
        ]
        
        for cookie_db in chrome_paths:
            if cookie_db.exists():
                return BrowserCookieExtractor._parse_chrome_db(cookie_db)
        return None
    
    @staticmethod
    def extract_firefox_cookies():
        """Pull cookies from Firefox profile"""
        firefox_dir = Path.home() / "AppData/Roaming/Mozilla/Firefox/Profiles"
        if firefox_dir.exists():
            for profile in firefox_dir.glob("*/"):
                cookies_db = profile / "cookies.sqlite"
                if cookies_db.exists():
                    return BrowserCookieExtractor._parse_firefox_db(cookies_db)
        return None
    
    @staticmethod
    def _parse_chrome_db(cookie_db):
        """Parse Chrome's encrypted SQLite cookie database"""
        # Chrome uses Windows DPAPI for encryption on Windows
        try:
            conn = sqlite3.connect(cookie_db)
            cursor = conn.cursor()
            cursor.execute("SELECT name, value, expires_utc FROM cookies WHERE host_key='.youtube.com'")
            cookies = []
            for name, value, expires in cursor.fetchall():
                if expires > int(time.time() * 1000000):  # Not expired
                    cookies.append(f"{name}={value}")
            conn.close()
            return "; ".join(cookies) if cookies else None
        except Exception as e:
            logger.warning(f"Failed to extract Chrome cookies: {e}")
            return None
    
    @staticmethod
    def _parse_firefox_db(cookie_db):
        """Parse Firefox's SQLite cookie database"""
        try:
            conn = sqlite3.connect(cookie_db)
            cursor = conn.cursor()
            cursor.execute("SELECT name, value, expiry FROM moz_cookies WHERE host='.youtube.com'")
            cookies = []
            for name, value, expiry in cursor.fetchall():
                if expiry > time.time():  # Not expired
                    cookies.append(f"{name}={value}")
            conn.close()
            return "; ".join(cookies) if cookies else None
        except Exception as e:
            logger.warning(f"Failed to extract Firefox cookies: {e}")
            return None

class CookieManager:
    """Unified cookie management system"""
    COOKIE_FILE = os.path.join(os.getcwd(), "cookies.txt")
    COOKIE_CACHE_FILE = os.path.join(os.getcwd(), ".cookie_cache")
    COOKIE_REFRESH_HOURS = 24
    
    @classmethod
    def ensure_cookies_fresh(cls):
        """Auto-refresh cookies if stale"""
        if os.path.exists(cls.COOKIE_FILE):
            mtime = os.path.getmtime(cls.COOKIE_FILE)
            age_hours = (time.time() - mtime) / 3600
            
            if age_hours < cls.COOKIE_REFRESH_HOURS:
                return True  # Fresh enough
        
        # Try auto-extract
        return cls.auto_refresh_cookies()
    
    @classmethod
    def auto_refresh_cookies(cls):
        """Attempt automatic cookie refresh"""
        extractor = BrowserCookieExtractor()
        
        # Try Chrome first, then Firefox
        cookies = (extractor.extract_chrome_cookies() or 
                  extractor.extract_firefox_cookies())
        
        if cookies:
            with open(cls.COOKIE_FILE, 'w') as f:
                f.write(cookies)
            logger.info("✅ Auto-refreshed YouTube cookies from browser")
            return True
        
        logger.warning("⚠️ Could not auto-refresh cookies - using existing or none")
        return os.path.exists(cls.COOKIE_FILE)

# New endpoint in views.py
@csrf_exempt
def api_refresh_cookies(request):
    """Manually trigger cookie refresh"""
    success = CookieManager.auto_refresh_cookies()
    if success:
        return JsonResponse({"status": "success", "message": "Cookies refreshed"})
    return JsonResponse({
        "status": "warning", 
        "message": "Could not auto-refresh. Using existing cookies or none."
    }, status=202)
```

#### B. Cookie Status Dashboard Widget
```html
<!-- Add to index.html template -->
<div id="cookie-status" class="cookie-widget" style="
    position: fixed;
    top: 10px;
    right: 10px;
    padding: 8px 12px;
    border-radius: 4px;
    font-size: 12px;
    background: #f0f0f0;
    border-left: 3px solid #888;
    z-index: 9999;
">
    <span id="cookie-icon">🍪</span>
    <span id="cookie-text">Checking cookies...</span>
    <button id="refresh-cookies-btn" style="
        margin-left: 8px;
        padding: 2px 6px;
        background: #007bff;
        color: white;
        border: none;
        border-radius: 3px;
        cursor: pointer;
        font-size: 11px;
    ">Refresh</button>
</div>

<script>
// Check cookie status on page load
function checkCookieStatus() {
    $.ajax({
        url: "{% url 'youtube_downloader:api_cookie_status' %}",
        method: "GET",
        success: function(data) {
            const widget = $("#cookie-status");
            if (data.fresh) {
                widget.css("border-left-color", "#28a745");
                $("#cookie-text").text(`🍪 Fresh (${data.age_hours.toFixed(1)}h old)`);
            } else if (data.exists) {
                widget.css("border-left-color", "#ffc107");
                $("#cookie-text").text(`🍪 Stale (${data.age_hours.toFixed(1)}h old)`);
            } else {
                widget.css("border-left-color", "#dc3545");
                $("#cookie-text").text("🍪 Missing");
            }
        }
    });
}

$("#refresh-cookies-btn").on("click", function() {
    $.ajax({
        url: "{% url 'youtube_downloader:api_refresh_cookies' %}",
        method: "POST",
        headers: { "X-CSRFToken": getCookie('csrftoken') },
        success: function(data) {
            alert("✅ Cookies refreshed!");
            setTimeout(checkCookieStatus, 1000);
        },
        error: function() {
            alert("❌ Auto-refresh failed. Export cookies manually.");
        }
    });
});

$(document).ready(checkCookieStatus);
setInterval(checkCookieStatus, 300000); // Check every 5 minutes
</script>
```

---

## 3. ADVANCED PROGRESS METER 📊

### Current State
- Simple text + basic HTML5 `<progress>` bar
- Shows percentage, status, and single message line
- Limited visual feedback for playlists

### Creative Enhancements

#### A. Multi-Level Progress Meter
```html
<!-- Enhanced progress display in index.html -->
<div class="advanced-progress" id="progress" style="
    max-width: 500px;
    margin: 20px auto;
    padding: 15px;
    border-radius: 8px;
    background: linear-gradient(135deg, #f5f7fa 0%, #c3cfe2 100%);
    box-shadow: 0 4px 6px rgba(0,0,0,0.1);
">
    <!-- Overall Progress -->
    <div class="progress-section">
        <div class="progress-header">
            <span class="status-badge" id="status-badge">Starting</span>
            <span class="progress-percent" id="overall-percent">0%</span>
        </div>
        <progress id="overall-progress" value="0" max="100" 
            style="width: 100%; height: 20px; margin: 10px 0;"></progress>
        <div class="progress-timing">
            <span id="elapsed">00:00</span>
            <span id="eta">ETA: calculating...</span>
            <span id="speed">- MB/s</span>
        </div>
    </div>
    
    <!-- Current Item (for playlists) -->
    <div id="current-item-section" style="display: none; margin-top: 15px;">
        <div class="progress-item-header">
            <span id="item-title">Item 1/50</span>
            <span id="item-size">0 MB</span>
        </div>
        <progress id="item-progress" value="0" max="100" 
            style="width: 100%; height: 10px;"></progress>
        <div id="item-message" style="font-size: 11px; margin-top: 5px; color: #666;"></div>
    </div>
    
    <!-- Statistics Panel -->
    <div id="stats-panel" style="
        display: none;
        margin-top: 12px;
        padding: 10px;
        background: rgba(255,255,255,0.7);
        border-radius: 4px;
        font-size: 12px;
    ">
        <div style="display: grid; grid-template-columns: 1fr 1fr; gap: 10px;">
            <div>📥 <span id="stat-downloaded">0 MB</span></div>
            <div>📊 <span id="stat-total">0 MB</span></div>
            <div>⏱️ <span id="stat-elapsed">0m 0s</span></div>
            <div>✓ <span id="stat-completed">0</span> items</div>
        </div>
    </div>
    
    <!-- Detailed Item List (for playlists) -->
    <div id="items-list" style="
        display: none;
        margin-top: 12px;
        max-height: 150px;
        overflow-y: auto;
        background: rgba(255,255,255,0.5);
        border-radius: 4px;
        padding: 8px;
    ">
        <!-- Items added dynamically -->
    </div>
</div>

<style>
.progress-section {
    background: white;
    padding: 10px;
    border-radius: 6px;
}

.progress-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 8px;
}

.status-badge {
    padding: 3px 8px;
    border-radius: 3px;
    font-size: 11px;
    font-weight: bold;
    color: white;
}

.status-badge.downloading {
    background: #3498db;
}

.status-badge.finished {
    background: #27ae60;
}

.status-badge.failed {
    background: #e74c3c;
}

.status-badge.skipped {
    background: #95a5a6;
}

.progress-timing {
    display: flex;
    justify-content: space-between;
    font-size: 11px;
    color: #666;
    margin-top: 5px;
}

.item-entry {
    padding: 4px 6px;
    border-bottom: 1px solid #eee;
    font-size: 11px;
    display: flex;
    justify-content: space-between;
}

.item-entry.completed { color: #27ae60; }
.item-entry.failed { color: #e74c3c; }
.item-entry.skipped { color: #95a5a6; }
</style>

<script>
const ProgressTracker = {
    startTime: null,
    lastUpdateTime: null,
    lastPercent: 0,
    totalItems: 0,
    completedItems: 0,
    downloadedBytes: 0,
    totalBytes: 0,
    
    init() {
        this.startTime = Date.now();
        this.lastUpdateTime = this.startTime;
    },
    
    update(data) {
        const now = Date.now();
        const elapsed = (now - this.startTime) / 1000;
        const elapsedStr = this.formatTime(elapsed);
        
        // Update percentages
        $("#overall-percent").text(data.percent + "%");
        $("#overall-progress").val(data.percent);
        
        // Update status badge
        const badge = $("#status-badge")
            .removeClass("downloading finished failed skipped")
            .addClass(data.status)
            .text(data.status.charAt(0).toUpperCase() + data.status.slice(1));
        
        // Calculate speed and ETA
        if (data.percent > this.lastPercent) {
            const timeForPercent = (now - this.lastUpdateTime) / 1000;
            const percentPerSecond = (data.percent - this.lastPercent) / timeForPercent;
            const remainingPercent = 100 - data.percent;
            const etaSeconds = remainingPercent / (percentPerSecond || 0.1);
            
            $("#elapsed").text(elapsedStr);
            $("#eta").text(`ETA: ${this.formatTime(etaSeconds)}`);
            
            this.lastPercent = data.percent;
            this.lastUpdateTime = now;
        }
        
        // Parse message for item info
        const msgMatch = data.message.match(/\[(\d+)\/(\d+)\]/);
        if (msgMatch) {
            this.totalItems = parseInt(msgMatch[2]);
            this.completedItems = parseInt(msgMatch[1]);
            
            $("#current-item-section").show();
            $("#stats-panel").show();
            $("#items-list").show();
            
            $("#item-title").text(`Item ${msgMatch[1]}/${msgMatch[2]}`);
            $("#stat-completed").text(this.completedItems);
        }
        
        $("#item-message").html(data.message);
    },
    
    formatTime(seconds) {
        const h = Math.floor(seconds / 3600);
        const m = Math.floor((seconds % 3600) / 60);
        const s = Math.floor(seconds % 60);
        
        if (h > 0) {
            return `${h}h ${m}m ${s}s`;
        }
        return `${m}m ${s}s`;
    }
};

// Use in pollProgress
const pollProgress = (progressKey, progressEl) => {
    ProgressTracker.init();
    let lastPercent = -1;
    const poll = () => {
        $.get("{% url 'youtube_downloader:api_download_progress' %}", { url: progressKey })
            .done(resp => {
                if (!resp) return;
                ProgressTracker.update(resp);
                
                if (resp.status !== "finished" && resp.status !== "error" && resp.status !== "failed") {
                    setTimeout(poll, 300);
                }
            })
            .fail(() => setTimeout(poll, 500));
    };
    poll();
};
</script>
```

#### B. Smart Retry Indicator
```python
# In progress hook - track retries
def download_video(...):
    retry_count = [0]  # Use list to track in closure
    
    def hook(d):
        if d.get("status") == "downloading":
            # Track and display retry attempts
            retry_indicator = ""
            if retry_count[0] > 0:
                retry_indicator = f" [Retry {retry_count[0]}/{self.max_retries}]"
            
            cache.set(progress_cache_key, {
                "status": "downloading",
                "percent": pct,
                "message": f"{filename}{retry_indicator} - {speed} {eta}",
                "retry_count": retry_count[0]
            }, 3600)
    
    # Increment retry counter
    for attempt in range(1, self.max_retries + 1):
        try:
            # ... download logic
        except Exception as e:
            retry_count[0] = attempt
            if attempt < self.max_retries:
                cache.set(progress_cache_key, {
                    "status": "retrying",
                    "percent": current_percent,
                    "message": f"Connection failed: {str(e)[:50]}... Retry {attempt}/{self.max_retries} in {2*attempt}s"
                }, 3600)
```

---

## 4. IMPLEMENTATION PRIORITY

### Quick Wins (1-2 hours)
1. ✅ Cookie status widget + manual refresh endpoint
2. ✅ Enhanced progress display with timing
3. ✅ Retry indicator in progress message

### Medium Effort (2-4 hours)
1. ✅ Format fallback system
2. ✅ Browser cookie auto-extraction
3. ✅ Multi-item progress tracking

### Advanced (4+ hours)
1. ✅ Adaptive playlist mode with fallback chains
2. ✅ Detailed format compatibility matrix API
3. ✅ Download history & resume functionality
4. ✅ WebSocket-based real-time progress (instead of polling)

---

## 5. USAGE EXAMPLES

### Using Improved Format Selection
```javascript
// Frontend - suggest fallback when quality unavailable
$("#download-btn").click(function() {
    $.ajax({
        url: "/api/start-playlist-download/",
        method: "POST",
        data: JSON.stringify({
            url: sourceUrl,
            quality: selectedQuality,
            fallback_chain: ["1080", "720", "480", "best"],  // NEW
            audio_only: audioOnly
        }),
        ...
    });
});
```

### Using Auto Cookie Refresh
```python
# In views.py startup
def index(request):
    CookieManager.ensure_cookies_fresh()  # Auto-refresh if stale
    return render(request, "youtube_downloader/index.html")
```

### Monitoring Progress with Advanced Meter
- Visual ETA countdown
- Per-item statistics for playlists
- Color-coded status indicators
- Real-time speed/throughput display
