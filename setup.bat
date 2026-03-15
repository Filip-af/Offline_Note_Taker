@echo off
setlocal enabledelayedexpansion

title Offline Audio Transcriber — Setup
color 0B

echo.
echo  ========================================================
echo   OFFLINE AUDIO TRANSCRIBER — Windows Setup
echo  ========================================================
echo.

:: ── Check Python ──────────────────────────────────────────────────────────
echo [1/5] Checking Python installation...
python --version >nul 2>&1
if errorlevel 1 (
    echo  ERROR: Python not found.
    echo  Please install Python 3.10 or later from https://python.org
    echo  Make sure to check "Add Python to PATH" during installation.
    pause
    exit /b 1
)
for /f "tokens=*" %%v in ('python --version 2^>^&1') do echo  Found: %%v

:: Check Python version is 3.10+
python -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)"
if errorlevel 1 (
    echo  ERROR: Python 3.10+ required.
    pause
    exit /b 1
)

:: ── Check pip ─────────────────────────────────────────────────────────────
echo.
echo [2/5] Checking pip...
python -m pip --version >nul 2>&1
if errorlevel 1 (
    echo  Installing pip...
    python -m ensurepip --upgrade
)
python -m pip install --upgrade pip --quiet

:: ── Install dependencies ──────────────────────────────────────────────────
echo.
echo [3/5] Installing Python packages...
echo  This may take a few minutes on first run (downloading model ~150 MB).
echo.

pip install pyaudiowpatch --quiet
if errorlevel 1 (
    echo  WARNING: pyaudiowpatch failed. Trying fallback pyaudio...
    pip install pyaudio --quiet
)

pip install numpy --quiet
if errorlevel 1 (
    echo  ERROR: numpy install failed.
    pause
    exit /b 1
)

pip install faster-whisper --quiet
if errorlevel 1 (
    echo  ERROR: faster-whisper install failed.
    echo  Try manually:  pip install faster-whisper
    pause
    exit /b 1
)

:: Optional: vosk
set /p VOSK_INSTALL="  Install Vosk as well? (y/N): "
if /i "!VOSK_INSTALL!"=="y" (
    pip install vosk --quiet
    echo  Vosk installed.
)

:: Optional: noise reduction
set /p NR_INSTALL="  Install noise reduction (scipy + noisereduce)? (y/N): "
if /i "!NR_INSTALL!"=="y" (
    pip install scipy noisereduce --quiet
    echo  Noise reduction installed.
)

:: ── Pre-download Whisper model ────────────────────────────────────────────
echo.
echo [4/5] Pre-downloading Whisper 'base.en' model (~148 MB)...
echo  (This runs once; model is cached locally at ~\\.cache\audio_transcriber)
echo.
python -c "from faster_whisper import WhisperModel; WhisperModel('base.en', device='cpu', compute_type='int8', download_root='%USERPROFILE%/.cache/audio_transcriber/models')"
if errorlevel 1 (
    echo  WARNING: Model pre-download failed. Will retry on first launch.
) else (
    echo  Model ready.
)

:: ── Check audio setup ─────────────────────────────────────────────────────
echo.
echo [5/5] Checking audio setup...
python -c "
import pyaudiowpatch as pyaudio
pa = pyaudio.PyAudio()
found = False
for i in range(pa.get_device_count()):
    info = pa.get_device_info_by_index(i)
    name = info.get('name', '').lower()
    if 'loopback' in name or 'stereo mix' in name:
        print(f'  FOUND loopback device: {info[\"name\"]}')
        found = True
        break
if not found:
    print('  WARNING: No loopback device found automatically.')
    print('  You may need to enable Stereo Mix in Windows Sound settings,')
    print('  or install a Virtual Audio Cable (VB-Cable is free).')
pa.terminate()
" 2>nul || echo  Could not check audio (run app to test).

:: ── Done ──────────────────────────────────────────────────────────────────
echo.
echo  ========================================================
echo   Setup complete!
echo.
echo   To launch the app:
echo     python main.py
echo.
echo   Or double-click  run.bat
echo  ========================================================
echo.

:: Create a convenient run.bat
echo @echo off > run.bat
echo cd /d "%%~dp0" >> run.bat
echo python main.py >> run.bat
echo pause >> run.bat

pause
