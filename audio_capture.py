"""
audio_capture.py
Captures system audio (and optionally mic) via Windows WASAPI loopback.
Requires: pyaudiowpatch, numpy, scipy (optional for noise reduction)
"""

from __future__ import annotations
import threading
import queue
import time
import numpy as np
from datetime import datetime
from typing import Callable, Optional


SAMPLE_RATE    = 16000
CHANNELS       = 1
SAMPLE_WIDTH   = 2
FRAMES_PER_BUF = 1024


class AudioCapture:

    def __init__(
        self,
        chunk_secs: int,
        include_mic: bool,
        noise_reduction: bool,
        transcript_queue: queue.Queue,
        level_callback: Callable[[float], None],
        engine,
        loopback_device_idx: Optional[int] = None,
        mic_device_idx: Optional[int] = None,
    ):
        self._chunk_secs         = chunk_secs
        self._include_mic        = include_mic
        self._noise_reduction    = noise_reduction
        self._q                  = transcript_queue
        self._level_cb           = level_callback
        self._engine             = engine
        self._loopback_device_idx = loopback_device_idx
        self._mic_device_idx     = mic_device_idx
        self._stop_event         = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self):
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=6)

    def _run(self):
        try:
            import pyaudiowpatch as pyaudio
        except ImportError:
            try:
                import pyaudio
            except ImportError:
                self._q.put({"type": "error", "msg": "pyaudiowpatch not installed."})
                return

        pa = pyaudio.PyAudio()

        # ── Loopback device ──────────────────────────────────────────────
        loopback_info = self._get_loopback_info(pa, self._loopback_device_idx)
        if loopback_info is None:
            self._q.put({"type": "error",
                         "msg": "No WASAPI loopback device found. "
                                "Enable Stereo Mix or install VB-Cable."})
            pa.terminate()
            return

        sys_rate     = int(loopback_info["defaultSampleRate"])
        sys_channels = min(int(loopback_info["maxInputChannels"]), 2)
        print(f"[Loopback] Using: {loopback_info['name']} at {sys_rate} Hz")

        try:
            sys_stream = pa.open(
                format=pyaudio.paInt16,
                channels=sys_channels,
                rate=sys_rate,
                input=True,
                input_device_index=loopback_info["index"],
                frames_per_buffer=FRAMES_PER_BUF,
            )
        except Exception as exc:
            self._q.put({"type": "error", "msg": f"Cannot open loopback: {exc}"})
            pa.terminate()
            return

        # ── Mic stream ───────────────────────────────────────────────────
        mic_stream = None
        mic_rate   = 44100
        if self._include_mic:
            try:
                mic_info = self._get_mic_info(pa, self._mic_device_idx)
                mic_rate = int(mic_info["defaultSampleRate"])
                mic_stream = pa.open(
                    format=pyaudio.paInt16,
                    channels=1,
                    rate=mic_rate,
                    input=True,
                    input_device_index=mic_info["index"],
                    frames_per_buffer=FRAMES_PER_BUF,
                )
                print(f"[Mic] Opened: {mic_info['name']} at {mic_rate} Hz")
            except Exception as exc:
                print(f"[Mic] Open failed: {exc}")
                mic_stream = None

        # ── Capture loop ─────────────────────────────────────────────────
        chunk_frames            = self._chunk_secs * sys_rate
        sys_buffer: list[bytes] = []
        mic_buffer: list[bytes] = []
        collected               = 0

        while not self._stop_event.is_set():

            # read system audio
            try:
                raw = sys_stream.read(FRAMES_PER_BUF, exception_on_overflow=False)
            except Exception:
                time.sleep(0.01)
                continue

            sys_buffer.append(raw)
            collected += FRAMES_PER_BUF

            # read mic audio
            if mic_stream:
                try:
                    if mic_stream.get_read_available() >= FRAMES_PER_BUF:
                        mic_buffer.append(
                            mic_stream.read(FRAMES_PER_BUF, exception_on_overflow=False))
                except Exception as exc:
                    print(f"[Mic] Read error: {exc}")

            # level meter
            try:
                arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
                rms = np.sqrt(np.mean(arr ** 2)) / 32768.0
                self._level_cb(min(rms * 6.0, 1.0))
            except Exception:
                pass

            # not enough audio yet
            if collected < chunk_frames:
                continue

            # reset before any early continues
            audio_bytes = b"".join(sys_buffer)
            sys_buffer.clear()
            collected = 0

            # preprocess system audio
            audio_np = self._preprocess(audio_bytes, sys_rate, sys_channels)

            # mix mic if available
            if mic_stream and mic_buffer:
                mic_bytes = b"".join(mic_buffer)
                mic_buffer.clear()
                mic_np  = self._preprocess(mic_bytes, mic_rate, 1)
                min_len = min(len(audio_np), len(mic_np))
                print(f"[Mix] sys={len(audio_np)}  mic={len(mic_np)}  using={min_len}")
                if min_len > 0:
                    audio_np = (audio_np[:min_len] * 0.6 +
                                mic_np[:min_len]  * 0.4).astype(np.float32)

            # noise reduction
            if self._noise_reduction:
                audio_np = self._reduce_noise(audio_np)

            # silence gate
            rms = np.sqrt(np.mean(audio_np ** 2))
            if rms < 0.001:
                continue

            # transcribe
            ts     = datetime.now().strftime("%H:%M:%S")
            source = "SYS+MIC" if (mic_stream and self._include_mic) else "SYS"
            try:
                text = self._engine.transcribe(audio_np)
                if text and text.strip():
                    self._q.put((ts, text.strip(), source))
            except Exception as exc:
                self._q.put({"type": "error", "msg": f"Transcription: {exc}"})

        # cleanup
        sys_stream.stop_stream()
        sys_stream.close()
        if mic_stream:
            mic_stream.stop_stream()
            mic_stream.close()
        pa.terminate()
        self._level_cb(0.0)

    # ── Device resolution ────────────────────────────────────────────────

    def _get_loopback_info(self, pa, preferred_idx: Optional[int]) -> Optional[dict]:
        """Return loopback device info, using preferred_idx if provided."""
        # use the explicitly selected device index
        if preferred_idx is not None:
            try:
                info = pa.get_device_info_by_index(preferred_idx)
                if info.get("maxInputChannels", 0) > 0:
                    return info
            except Exception:
                pass

        # fall back to pyaudiowpatch auto-detection
        if hasattr(pa, "get_loopback_device_info_generator"):
            for info in pa.get_loopback_device_info_generator():
                if info.get("maxInputChannels", 0) > 0:
                    return info

        # last resort: name-based search
        for i in range(pa.get_device_count()):
            try:
                info = pa.get_device_info_by_index(i)
                name = info.get("name", "").lower()
                if any(k in name for k in ("loopback", "stereo mix",
                                           "what u hear", "wave out")):
                    if info.get("maxInputChannels", 0) > 0:
                        return info
            except Exception:
                continue
        return None

    def _get_mic_info(self, pa, preferred_idx: Optional[int]) -> dict:
        """Return mic device info, using preferred_idx if provided."""
        if preferred_idx is not None:
            try:
                info = pa.get_device_info_by_index(preferred_idx)
                if info.get("maxInputChannels", 0) > 0:
                    return info
            except Exception:
                pass
        return pa.get_default_input_device_info()

    # ── Audio processing ─────────────────────────────────────────────────

    @staticmethod
    def _preprocess(raw_bytes: bytes, src_rate: int,
                    src_channels: int) -> np.ndarray:
        audio = np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32) / 32768.0
        if src_channels == 2:
            audio = audio.reshape(-1, 2).mean(axis=1)
        if src_rate != SAMPLE_RATE:
            audio = AudioCapture._resample(audio, src_rate, SAMPLE_RATE)
        peak = np.max(np.abs(audio))
        if peak > 0.001:
            audio = audio / peak * 0.95
        return audio.astype(np.float32)

    @staticmethod
    def _resample(audio: np.ndarray, from_rate: int, to_rate: int) -> np.ndarray:
        ratio   = to_rate / from_rate
        new_len = int(len(audio) * ratio)
        if new_len == len(audio):
            return audio
        indices = np.linspace(0, len(audio) - 1, new_len)
        return np.interp(indices, np.arange(len(audio)), audio)

    @staticmethod
    def _reduce_noise(audio: np.ndarray) -> np.ndarray:
        try:
            import noisereduce as nr
            return nr.reduce_noise(y=audio, sr=SAMPLE_RATE).astype(np.float32)
        except ImportError:
            pass
        try:
            from scipy.signal import butter, filtfilt
            b, a = butter(2, 80 / (SAMPLE_RATE / 2), btype='high')
            return filtfilt(b, a, audio).astype(np.float32)
        except ImportError:
            pass
        return audio.astype(np.float32)
