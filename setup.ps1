# setup.ps1
Write-Host "🚀 Setting up YouTube Downloader Project" -ForegroundColor Green

# Check Python installation
$pythonVersion = python --version
if (-not $pythonVersion) {
    Write-Host "❌ Python not found. Please install Python 3.8+ first." -ForegroundColor Red
    exit 1
}
Write-Host "✅ Python found: $pythonVersion" -ForegroundColor Green

# Remove old venv if exists
if (Test-Path .venv) {
    Write-Host "Removing old virtual environment..." -ForegroundColor Yellow
    Remove-Item -Recurse -Force .venv
}

# Create new virtual environment
Write-Host "Creating new virtual environment..." -ForegroundColor Yellow
python -m venv venv

# Activate venv
Write-Host "Activating virtual environment..." -ForegroundColor Yellow
.\venv\Scripts\Activate.ps1

# Upgrade pip
Write-Host "Upgrading pip..." -ForegroundColor Yellow
python -m pip install --upgrade pip

# Install core dependencies
Write-Host "Installing core dependencies..." -ForegroundColor Yellow
$packages = @(
    "Django==5.2.6",
    "yt-dlp==2024.11.11", 
    "pydub==0.25.1",
    "ffmpeg-python==0.2.0",
    "whitenoise==6.6.0",
    "python-dotenv==1.0.0"
)

foreach ($package in $packages) {
    Write-Host "Installing $package..." -ForegroundColor Cyan
    python -m pip install $package
}

# Generate requirements.txt
Write-Host "Generating requirements.txt..." -ForegroundColor Yellow
python -m pip freeze > requirements.txt

# Check if requirements.txt was created
if (Test-Path requirements.txt) {
    $reqContent = Get-Content requirements.txt
    Write-Host "✅ requirements.txt created with $($reqContent.Count) packages" -ForegroundColor Green
} else {
    Write-Host "❌ Failed to create requirements.txt" -ForegroundColor Red
}

# System requirements instructions
Write-Host "`n🔧 Additional System Setup Required:" -ForegroundColor Yellow
Write-Host "="*50 -ForegroundColor Yellow
Write-Host "1. Install FFmpeg (required for audio conversion):" -ForegroundColor White
Write-Host "   Run as Administrator: choco install ffmpeg" -ForegroundColor Cyan
Write-Host "`n2. YouTube Cookies Setup:" -ForegroundColor White
Write-Host "   a) Install 'Get cookies.txt LOCALLY' Chrome extension" -ForegroundColor Cyan
Write-Host "   b) Log into YouTube in Chrome" -ForegroundColor Cyan
Write-Host "   c) Export cookies as 'yt_cookies.txt' in project root" -ForegroundColor Cyan
Write-Host "`n3. Database Setup:" -ForegroundColor White
Write-Host "   python manage.py migrate" -ForegroundColor Cyan
Write-Host "`n4. Run Development Server:" -ForegroundColor White
Write-Host "   python manage.py runserver" -ForegroundColor Cyan
Write-Host "="*50 -ForegroundColor Yellow

Write-Host "`n✅ Setup complete! Run the commands above to continue." -ForegroundColor Green