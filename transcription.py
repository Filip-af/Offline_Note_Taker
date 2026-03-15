"""
transcription.py
Offline speech-to-text engine wrapper.
Supports:
  - faster-whisper  (CPU-optimised Whisper via CTranslate2)
  - vosk            (very low latency, fully offline)
"""

from __future__ import annotations
import os
import json
import time
import tempfile
import numpy as np
from pathlib import Path
from typing import Optional


MODELS_DIR = Path.home() / ".cache" / "audio_transcriber" / "models"


class TranscriptionEngine:
    """
    Unified wrapper around faster-whisper and vosk.
    Call load() before transcribe().
    """

    def __init__(
        self,
        engine: str = "faster-whisper",
        model: str = "base.en",
        language: str = "en",
        vad: bool = True,
        device: str = "cpu",
    ):
        self._engine_name = engine
        self._model_name  = model
        self._language    = None if language == "auto" else language
        self._vad         = vad
        self._device      = device

        self._whisper = None
        self._vosk_model = None
        self._vosk_rec   = None

    # ─────────────────────────────────────────
    def load(self):
        """Download (first time) and load the model into memory."""
        if self._engine_name == "faster-whisper":
            self._load_whisper()
        elif self._engine_name == "vosk":
            self._load_vosk()
        else:
            raise ValueError(f"Unknown engine: {self._engine_name}")

    # ─────────────────────────────────────────
    def transcribe(self, audio: np.ndarray) -> str:
        """
        Transcribe a mono float32 array sampled at 16 kHz.
        Returns a plain-text string.
        """
        if self._engine_name == "faster-whisper":
            return self._transcribe_whisper(audio)
        elif self._engine_name == "vosk":
            return self._transcribe_vosk(audio)
        return ""

    # ─────────────────────────────────────────
    #  faster-whisper
    # ─────────────────────────────────────────
    def _load_whisper(self):
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            raise ImportError(
                "faster-whisper not installed.\n"
                "Run:  pip install faster-whisper"
            )

        MODELS_DIR.mkdir(parents=True, exist_ok=True)

        # faster-whisper downloads to HuggingFace cache or explicit download_root
        print(f"[Engine] Loading faster-whisper model '{self._model_name}' on {self._device}…")
        t0 = time.time()
        self._whisper = WhisperModel(
            self._model_name,
            device=self._device,
            compute_type="int8",          # int8 quantisation → ~2× faster on CPU
            download_root=str(MODELS_DIR),
            local_files_only=False,       # download if missing
            num_workers=2,
        )
        print(f"[Engine] Model loaded in {time.time() - t0:.1f}s")

    def _transcribe_whisper(self, audio: np.ndarray) -> str:
        if self._whisper is None:
            return ""

        segments, _info = self._whisper.transcribe(
            audio,
            language=self._language,
            beam_size=3,
            vad_filter=self._vad,
            vad_parameters={"min_silence_duration_ms": 300},
            condition_on_previous_text=True,
            temperature=0.0,
            word_timestamps=False,
            no_speech_threshold=0.5,
            log_prob_threshold=-1.0,
            compression_ratio_threshold=2.4,
        )
        return " ".join(seg.text.strip() for seg in segments).strip()

    # ─────────────────────────────────────────
    #  Vosk
    # ─────────────────────────────────────────
    def _load_vosk(self):
        try:
            from vosk import Model, KaldiRecognizer
        except ImportError:
            raise ImportError(
                "vosk not installed.\n"
                "Run:  pip install vosk"
            )

        lang_map = {
            "en": "vosk-model-small-en-us-0.15",
            "pl": "vosk-model-small-pl-0.22",
            "de": "vosk-model-small-de-0.15",
            "fr": "vosk-model-small-fr-pguyot-0.3",
            "es": "vosk-model-small-es-0.42",
        }
        model_name = lang_map.get(self._language or "en",
                                  "vosk-model-small-en-us-0.15")
        model_path = MODELS_DIR / model_name

        if not model_path.exists():
            self._download_vosk_model(model_name, model_path)

        print(f"[Engine] Loading Vosk model from {model_path}…")
        from vosk import Model, KaldiRecognizer
        self._vosk_model = Model(str(model_path))
        self._vosk_rec   = KaldiRecognizer(self._vosk_model, 16000)
        self._vosk_rec.SetWords(True)
        print("[Engine] Vosk model ready.")

    @staticmethod
    def _download_vosk_model(name: str, dest: Path):
        """Download Vosk model from alphacephei CDN."""
        import urllib.request, zipfile, io

        MODELS_DIR.mkdir(parents=True, exist_ok=True)
        url = f"https://alphacephei.com/vosk/models/{name}.zip"
        print(f"[Engine] Downloading Vosk model {name}…")
        data = urllib.request.urlopen(url).read()   # noqa: S310
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            zf.extractall(MODELS_DIR)
        print("[Engine] Vosk model downloaded.")

    def _transcribe_vosk(self, audio: np.ndarray) -> str:
        if self._vosk_rec is None:
            return ""

        # Convert float32 to int16 bytes
        pcm = (audio * 32767).astype(np.int16).tobytes()

        self._vosk_rec.AcceptWaveform(pcm)
        result = json.loads(self._vosk_rec.Result())
        self._vosk_rec.Reset()
        return result.get("text", "").strip()
