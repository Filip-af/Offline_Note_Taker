# Offline Audio Transcriber

Fully offline, real-time system audio transcription for Windows 10/11.  
Captures Teams, Zoom, YouTube, any system audio — no cloud, no network, no data leaves your machine.

---

## Features

- **WASAPI loopback** — captures any audio playing through your speakers/headphones
- **Microphone mixing** — optionally blend mic input with system audio
- **faster-whisper** (default) — CPU-optimised Whisper with int8 quantisation; ~2× faster than OpenAI's original
- **Vosk** (optional) — ultra-low latency alternative, very small model
- **Voice Activity Detection** — skips silent chunks automatically
- **Noise reduction** — optional spectral gating (requires `noisereduce`)
- **Multiple output formats** — plain text, JSON, SQLite
- **Caption overlay** — semi-transparent always-on-top captions window (draggable)
- **Zero network activity** after initial model download

---

## Quick Start

### 1. Prerequisites

- Windows 10 or 11
- Python 3.10+ — download from [python.org](https://python.org)  
  ✅ Check **"Add Python to PATH"** during installation

### 2. Install

Double-click `setup.bat` — it installs all dependencies and pre-downloads the Whisper `base.en` model (~148 MB, one-time download).

### 3. Run

Double-click `run.bat` (or `python main.py` from a terminal).

---

## Audio Device Setup

The app needs a **loopback audio device** to capture system audio.

### Option A — Enable Stereo Mix (free, built-in)

1. Right-click the speaker icon in the taskbar → **Sounds**
2. Go to the **Recording** tab
3. Right-click in the empty area → **Show Disabled Devices**
4. Right-click **Stereo Mix** → **Enable**

> Stereo Mix is hidden by default on many Windows systems. If it doesn't appear, your audio driver may not support it — use Option B.

### Option B — VB-Cable Virtual Audio Device (free)

1. Download from [vb-audio.com/Cable](https://vb-audio.com/Cable/)
2. Install (requires admin)
3. Set **CABLE Input** as your default playback device temporarily, or use it as a virtual loopback target

### Option C — Run as Administrator

Some configurations (Teams, Zoom with exclusive mode) require admin rights for loopback capture:

```
Right-click run.bat → "Run as Administrator"
```

---

## Model Selection

| Model | Size | Speed (CPU) | Accuracy | Use Case |
|---|---|---|---|---|
| `tiny.en` | ~75 MB | Very fast | OK | Quick notes, meetings |
| `base.en` | ~148 MB | Fast | Good | **Default — best balance** |
| `small.en` | ~484 MB | Moderate | Better | High-accuracy transcription |
| `tiny` | ~75 MB | Very fast | OK | Multilingual |
| `base` | ~148 MB | Fast | Good | Multilingual |
| `small` | ~484 MB | Moderate | Better | Multilingual |

Models are downloaded once and cached at `%USERPROFILE%\.cache\audio_transcriber\models`.

---

## Output Files

Transcripts are saved to `Documents\Transcripts\` by default (configurable in Settings panel).

| Format | File | Notes |
|---|---|---|
| Text | `session_YYYYMMDD_HHMMSS.txt` | Human-readable, timestamped lines |
| JSON | `session_YYYYMMDD_HHMMSS.json` | Structured, includes source tags |
| SQLite | `transcripts.db` | All sessions in one queryable database |

---

## Settings Reference

| Setting | Description |
|---|---|
| Engine | `faster-whisper` (accuracy) or `vosk` (latency) |
| Whisper model | Model size — see table above |
| Language | `auto` or ISO code (`en`, `pl`, `de`, etc.) |
| Include microphone | Mix your mic with system audio |
| Chunk size | Audio segment length before transcription (3–10 s) |
| Noise reduction | Spectral gating to remove background hum |
| Voice activity detect. | Skip silent segments (faster, less hallucination) |
| Output format | text / json / sqlite / all |
| Caption overlay | Draggable always-on-top captions window |

---

## Troubleshooting

**"No WASAPI loopback device found"**  
→ Follow the Audio Device Setup section above.

**App crashes on start / "pyaudiowpatch not installed"**  
→ Run `setup.bat` again, or manually: `pip install pyaudiowpatch`

**"Failed to load engine"**  
→ Run `setup.bat`, or manually: `pip install faster-whisper`

**Transcription is slow**  
→ Switch to `tiny.en` model or change engine to `vosk`. Increase chunk size to 10 s.

**Teams / Zoom audio not captured**  
→ Try running as Administrator. Some apps use exclusive-mode audio that blocks loopback.

**Hallucinations / random text during silence**  
→ Enable **Voice Activity Detection** in settings.

---

## Security & Privacy

- All processing happens locally on your machine
- No audio is ever transmitted over the network
- Models are cached locally in `%USERPROFILE%\.cache\audio_transcriber`
- Transcripts are stored only in your chosen output folder
- The app does not communicate with any external service after initial model download

---

## Architecture

```
System Audio (WASAPI loopback)  ──┐
                                   ├──► AudioCapture (audio_capture.py)
Microphone (optional)          ──┘         │
                                           │ float32 @ 16 kHz chunks
                                           ▼
                               TranscriptionEngine (transcription.py)
                               ├── faster-whisper (CTranslate2, int8 CPU)
                               └── Vosk (Kaldi-based, offline)
                                           │
                                           │ (timestamp, text, source)
                                           ▼
                               StorageManager (storage.py)
                               ├── .txt  (plain text)
                               ├── .json (structured)
                               └── .db   (SQLite)
                                           │
                                           ▼
                               GUI (main.py — tkinter)
                               ├── Transcript view
                               ├── Level meter
                               ├── Settings panel
                               └── Caption overlay (optional)
```

---

## Requirements

```
pyaudiowpatch>=0.2.12
numpy>=1.24
faster-whisper>=1.0.0

# Optional:
vosk>=0.3.45
noisereduce>=3.0.0
scipy>=1.11
```

Python 3.10+ required. Windows 10/11 only (WASAPI loopback is Windows-specific).
