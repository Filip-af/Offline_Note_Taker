"""
Offline System Audio Transcription Tool
Main GUI application — Windows WASAPI loopback + Whisper/Vosk
"""

import tkinter as tk
from tkinter import ttk, scrolledtext, filedialog, messagebox
import threading
import queue
import time
import os
import sys
from datetime import datetime
from pathlib import Path

from audio_capture import AudioCapture
from transcription import TranscriptionEngine
from storage import StorageManager

BG_DARK     = "#0d0f14"
BG_PANEL    = "#141720"
BG_CARD     = "#1a1e2b"
ACCENT      = "#00e5ff"
ACCENT_DIM  = "#0097a7"
TEXT_MAIN   = "#e8eaf0"
TEXT_MUTED  = "#6b7280"
RED         = "#ff4757"
GREEN       = "#00e676"
ORANGE      = "#ffab40"

FONT_MONO   = ("Consolas", 10)
FONT_UI     = ("Segoe UI", 10)
FONT_SMALL  = ("Segoe UI", 9)
FONT_TITLE  = ("Segoe UI Semibold", 13)
FONT_LABEL  = ("Segoe UI", 9)


def enumerate_devices():
    """
    Return two lists:
      input_devices  — list of dicts with keys: index, name, rate
      loopback_devices — same, but loopback/stereo-mix devices only
    """
    input_devices    = []
    loopback_devices = []
    try:
        try:
            import pyaudiowpatch as pyaudio
        except ImportError:
            import pyaudio

        pa = pyaudio.PyAudio()

        # loopback devices via pyaudiowpatch API
        if hasattr(pa, "get_loopback_device_info_generator"):
            for info in pa.get_loopback_device_info_generator():
                if info.get("maxInputChannels", 0) > 0:
                    loopback_devices.append({
                        "index": info["index"],
                        "name":  info["name"][:48],
                        "rate":  int(info["defaultSampleRate"]),
                    })

        for i in range(pa.get_device_count()):
            try:
                info = pa.get_device_info_by_index(i)
                name = info.get("name", "")
                rate = int(info.get("defaultSampleRate", 44100))

                # standard input devices (mic, line-in, etc.)
                if info.get("maxInputChannels", 0) > 0:
                    name_low = name.lower()
                    is_loopback = any(k in name_low for k in
                                      ("loopback", "stereo mix",
                                       "what u hear", "wave out"))
                    if is_loopback:
                        # add to loopback list if not already there
                        if not any(d["index"] == i for d in loopback_devices):
                            loopback_devices.append({
                                "index": i,
                                "name":  name[:48],
                                "rate":  rate,
                            })
                    else:
                        input_devices.append({
                            "index": i,
                            "name":  name[:48],
                            "rate":  rate,
                        })
            except Exception:
                continue

        pa.terminate()
    except Exception:
        pass

    return input_devices, loopback_devices


class StatusBar(tk.Frame):
    def __init__(self, parent, **kw):
        super().__init__(parent, bg=BG_DARK, height=28, **kw)
        self.pack_propagate(False)
        self._dot = tk.Label(self, text="●", bg=BG_DARK, fg=TEXT_MUTED,
                             font=("Segoe UI", 10))
        self._dot.pack(side=tk.LEFT, padx=(10, 4))
        self._label = tk.Label(self, text="Idle", bg=BG_DARK, fg=TEXT_MUTED,
                               font=FONT_SMALL)
        self._label.pack(side=tk.LEFT)
        self._right = tk.Label(self, text="", bg=BG_DARK, fg=TEXT_MUTED,
                               font=FONT_SMALL)
        self._right.pack(side=tk.RIGHT, padx=10)

    def set(self, text, color=TEXT_MUTED, right=""):
        self._dot.config(fg=color)
        self._label.config(text=text, fg=color)
        self._right.config(text=right)


class LevelMeter(tk.Canvas):
    def __init__(self, parent, **kw):
        super().__init__(parent, height=8, bg=BG_PANEL,
                         highlightthickness=0, **kw)
        self._level = 0.0
        self.after(60, self._draw)

    def update_level(self, level: float):
        self._level = max(0.0, min(1.0, level))

    def _draw(self):
        self.after(60, self._draw)
        w = self.winfo_width()
        if w < 2:
            return
        self.delete("all")
        filled = int(w * self._level)
        if filled > 0:
            color = GREEN if self._level < 0.7 else (ORANGE if self._level < 0.9 else RED)
            self.create_rectangle(0, 0, filled, 8, fill=color, outline="")
        for pct in (0.33, 0.66, 0.90):
            x = int(w * pct)
            self.create_line(x, 0, x, 8, fill=BG_DARK, width=1)


class TranscriptView(tk.Frame):
    def __init__(self, parent, **kw):
        super().__init__(parent, bg=BG_CARD, **kw)
        self._text = scrolledtext.ScrolledText(
            self,
            bg=BG_CARD, fg=TEXT_MAIN,
            insertbackground=ACCENT,
            font=FONT_MONO,
            wrap=tk.WORD,
            relief=tk.FLAT,
            padx=12, pady=10,
            selectbackground=ACCENT_DIM,
            state=tk.DISABLED,
            spacing1=2, spacing3=4
        )
        self._text.pack(fill=tk.BOTH, expand=True)
        self._text.tag_configure("ts",     foreground=ACCENT,    font=("Consolas", 9))
        self._text.tag_configure("text",   foreground=TEXT_MAIN, font=FONT_MONO)
        self._text.tag_configure("source", foreground=ORANGE,    font=("Consolas", 9))
        self._line_count  = 0
        self._auto_scroll = True

    def append(self, timestamp: str, text: str, source: str = "SYS"):
        self._text.config(state=tk.NORMAL)
        if self._line_count > 0:
            self._text.insert(tk.END, "\n")
        self._text.insert(tk.END, f"[{timestamp}] ", "ts")
        self._text.insert(tk.END, f"<{source}> ", "source")
        self._text.insert(tk.END, text, "text")
        self._line_count += 1
        if self._auto_scroll:
            self._text.see(tk.END)
        self._text.config(state=tk.DISABLED)

    def clear(self):
        self._text.config(state=tk.NORMAL)
        self._text.delete("1.0", tk.END)
        self._line_count = 0
        self._text.config(state=tk.DISABLED)

    def get_all(self) -> str:
        return self._text.get("1.0", tk.END)

    def set_autoscroll(self, val: bool):
        self._auto_scroll = val


class SettingsPanel(tk.Frame):
    def __init__(self, parent, input_devices, loopback_devices, **kw):
        super().__init__(parent, bg=BG_PANEL, **kw)
        self._input_devices    = input_devices
        self._loopback_devices = loopback_devices
        self._build()

    def _section(self, text):
        tk.Label(self, text=text.upper(), bg=BG_PANEL,
                 fg=TEXT_MUTED, font=("Segoe UI", 8, "bold")).pack(
            anchor=tk.W, padx=12, pady=(14, 2))
        tk.Frame(self, bg=ACCENT_DIM, height=1).pack(fill=tk.X, padx=12, pady=(0, 8))

    def _row(self, label, widget_factory):
        row = tk.Frame(self, bg=BG_PANEL)
        row.pack(fill=tk.X, padx=12, pady=3)
        tk.Label(row, text=label, bg=BG_PANEL, fg=TEXT_MAIN,
                 font=FONT_LABEL, width=18, anchor=tk.W).pack(side=tk.LEFT)
        var, w = widget_factory(row)
        w.pack(side=tk.RIGHT, fill=tk.X, expand=True)
        return var

    def _combo(self, parent, values, default):
        var = tk.StringVar(value=default)
        cb = ttk.Combobox(parent, textvariable=var, values=values,
                          state="readonly", font=FONT_SMALL, width=16)
        return var, cb

    def _check(self, parent, default):
        var = tk.BooleanVar(value=default)
        cb  = tk.Checkbutton(parent, variable=var, bg=BG_PANEL,
                             fg=TEXT_MAIN, activebackground=BG_PANEL,
                             selectcolor=BG_CARD, activeforeground=ACCENT,
                             relief=tk.FLAT, cursor="hand2")
        return var, cb

    def _device_combo(self, parent, devices, prefer_default=True):
        """Build a combobox from a list of device dicts."""
        if not devices:
            labels = ["(none found)"]
            default = labels[0]
        else:
            labels  = [f"[{d['index']}] {d['name']}" for d in devices]
            default = labels[0]
        var = tk.StringVar(value=default)
        cb  = ttk.Combobox(parent, textvariable=var, values=labels,
                           state="readonly", font=FONT_SMALL, width=16)
        return var, cb

    def _build(self):
        # ── Audio devices ────────────────────────────────────────────────
        self._section("Audio Devices")

        # Loopback (output to capture)
        row = tk.Frame(self, bg=BG_PANEL)
        row.pack(fill=tk.X, padx=12, pady=3)
        tk.Label(row, text="System audio", bg=BG_PANEL, fg=TEXT_MAIN,
                 font=FONT_LABEL, width=18, anchor=tk.W).pack(side=tk.LEFT)
        lb_labels = ([f"[{d['index']}] {d['name']}" for d in self._loopback_devices]
                     if self._loopback_devices else ["(none found)"])
        self.loopback_var = tk.StringVar(value=lb_labels[0])
        lb_cb = ttk.Combobox(row, textvariable=self.loopback_var,
                             values=lb_labels, state="readonly",
                             font=FONT_SMALL, width=16)
        lb_cb.pack(side=tk.RIGHT, fill=tk.X, expand=True)

        # Mic enable toggle
        mic_row = tk.Frame(self, bg=BG_PANEL)
        mic_row.pack(fill=tk.X, padx=12, pady=3)
        tk.Label(mic_row, text="Include microphone", bg=BG_PANEL, fg=TEXT_MAIN,
                 font=FONT_LABEL, width=18, anchor=tk.W).pack(side=tk.LEFT)
        self.include_mic_var = tk.BooleanVar(value=True)   # ON by default
        mic_chk = tk.Checkbutton(mic_row, variable=self.include_mic_var,
                                 bg=BG_PANEL, fg=TEXT_MAIN,
                                 activebackground=BG_PANEL,
                                 selectcolor=BG_CARD,
                                 activeforeground=ACCENT,
                                 relief=tk.FLAT, cursor="hand2",
                                 command=self._on_mic_toggle)
        mic_chk.pack(side=tk.RIGHT)

        # Mic device selector
        self._mic_row = tk.Frame(self, bg=BG_PANEL)
        self._mic_row.pack(fill=tk.X, padx=12, pady=3)
        tk.Label(self._mic_row, text="Microphone", bg=BG_PANEL, fg=TEXT_MAIN,
                 font=FONT_LABEL, width=18, anchor=tk.W).pack(side=tk.LEFT)
        mic_labels = ([f"[{d['index']}] {d['name']}" for d in self._input_devices]
                      if self._input_devices else ["(none found)"])
        self.mic_var = tk.StringVar(value=mic_labels[0])
        self._mic_cb = ttk.Combobox(self._mic_row, textvariable=self.mic_var,
                                    values=mic_labels, state="readonly",
                                    font=FONT_SMALL, width=16)
        self._mic_cb.pack(side=tk.RIGHT, fill=tk.X, expand=True)

        # Refresh button
        ref_row = tk.Frame(self, bg=BG_PANEL)
        ref_row.pack(fill=tk.X, padx=12, pady=(2, 6))
        tk.Button(ref_row, text="⟳  Refresh device list",
                  bg=BG_CARD, fg=TEXT_MUTED,
                  relief=tk.FLAT, font=FONT_SMALL, cursor="hand2",
                  command=self._refresh_devices).pack(side=tk.RIGHT)

        # ── Engine ───────────────────────────────────────────────────────
        self._section("Transcription Engine")
        self.engine_var = self._row("Engine", lambda p: self._combo(
            p, ["faster-whisper", "vosk"], "faster-whisper"))
        self.model_var = self._row("Whisper model", lambda p: self._combo(
            p, ["tiny", "tiny.en", "base", "base.en", "small", "small.en"],
            "base.en"))
        self.language_var = self._row("Language", lambda p: self._combo(
            p, ["auto", "en", "pl", "de", "fr", "es", "it", "pt", "nl"],
            "en"))

        # ── Audio processing ─────────────────────────────────────────────
        self._section("Audio Processing")
        self.chunk_var = self._row("Chunk size (s)", lambda p: self._combo(
            p, ["3", "5", "7", "10"], "5"))
        self.noise_var = self._row("Noise reduction",
                                   lambda p: self._check(p, False))
        self.vad_var   = self._row("Voice activity detect.",
                                   lambda p: self._check(p, True))

        # ── Storage ──────────────────────────────────────────────────────
        self._section("Storage")
        self.format_var = self._row("Output format", lambda p: self._combo(
            p, ["text", "json", "sqlite", "all"], "text"))

        row = tk.Frame(self, bg=BG_PANEL)
        row.pack(fill=tk.X, padx=12, pady=3)
        tk.Label(row, text="Output folder", bg=BG_PANEL, fg=TEXT_MAIN,
                 font=FONT_LABEL, width=18, anchor=tk.W).pack(side=tk.LEFT)
        self.out_dir_var = tk.StringVar(
            value=str(Path.home() / "Documents" / "Transcripts"))
        tk.Entry(row, textvariable=self.out_dir_var,
                 bg=BG_CARD, fg=TEXT_MAIN, insertbackground=ACCENT,
                 relief=tk.FLAT, font=FONT_SMALL).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 4))
        tk.Button(row, text="…", bg=BG_CARD, fg=ACCENT,
                  relief=tk.FLAT, font=FONT_SMALL, cursor="hand2",
                  command=self._browse).pack(side=tk.RIGHT)

        # ── Display ──────────────────────────────────────────────────────
        self._section("Display")
        self.autoscroll_var = self._row("Auto-scroll",
                                        lambda p: self._check(p, True))
        self.overlay_var    = self._row("Caption overlay",
                                        lambda p: self._check(p, False))

    def _on_mic_toggle(self):
        """Grey out mic selector when mic is disabled."""
        state = "readonly" if self.include_mic_var.get() else "disabled"
        self._mic_cb.config(state=state)

    def _refresh_devices(self):
        input_devs, loopback_devs = enumerate_devices()
        self._input_devices    = input_devs
        self._loopback_devices = loopback_devs

        lb_labels = ([f"[{d['index']}] {d['name']}" for d in loopback_devs]
                     if loopback_devs else ["(none found)"])
        # update loopback combo
        for widget in self.winfo_children():
            pass  # combobox refs stored below

        mic_labels = ([f"[{d['index']}] {d['name']}" for d in input_devs]
                      if input_devs else ["(none found)"])
        self._mic_cb["values"] = mic_labels
        if mic_labels:
            self.mic_var.set(mic_labels[0])

    def _browse(self):
        d = filedialog.askdirectory(initialdir=self.out_dir_var.get())
        if d:
            self.out_dir_var.set(d)

    def _parse_device_index(self, var_value: str) -> int | None:
        """Extract numeric index from '[3] Device Name' string."""
        try:
            return int(var_value.split("]")[0].strip("["))
        except Exception:
            return None

    def get_config(self) -> dict:
        return {
            "engine":           self.engine_var.get(),
            "model":            self.model_var.get(),
            "language":         self.language_var.get(),
            "include_mic":      self.include_mic_var.get(),
            "mic_device_idx":   self._parse_device_index(self.mic_var.get()),
            "loopback_device_idx": self._parse_device_index(self.loopback_var.get()),
            "chunk_secs":       int(self.chunk_var.get()),
            "noise_red":        self.noise_var.get(),
            "vad":              self.vad_var.get(),
            "format":           self.format_var.get(),
            "out_dir":          self.out_dir_var.get(),
            "autoscroll":       self.autoscroll_var.get(),
            "overlay":          self.overlay_var.get(),
        }


class CaptionOverlay(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.title("")
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.attributes("-alpha", 0.82)
        self.configure(bg="black")
        sw = self.winfo_screenwidth()
        sh = self.winfo_screenheight()
        w, h = 900, 90
        self.geometry(f"{w}x{h}+{(sw-w)//2}+{sh-h-80}")
        self.bind("<ButtonPress-1>", self._start_drag)
        self.bind("<B1-Motion>", self._drag)
        self._label = tk.Label(self, text="Listening…",
                               bg="black", fg="white",
                               font=("Segoe UI", 16),
                               wraplength=860, justify=tk.CENTER)
        self._label.pack(expand=True, fill=tk.BOTH, padx=20, pady=10)
        self._label.bind("<ButtonPress-1>", self._start_drag)
        self._label.bind("<B1-Motion>", self._drag)

    def _start_drag(self, e):
        self._ox, self._oy = e.x_root - self.winfo_x(), e.y_root - self.winfo_y()

    def _drag(self, e):
        self.geometry(f"+{e.x_root-self._ox}+{e.y_root-self._oy}")

    def update_text(self, text: str):
        self._label.config(text=text[-200:] if len(text) > 200 else text)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Offline Audio Transcriber")
        self.configure(bg=BG_DARK)
        self.minsize(920, 600)
        self.geometry("1100x720")

        self._recording    = False
        self._q            = queue.Queue()
        self._capture      = None
        self._engine       = None
        self._storage      = None
        self._overlay_win  = None
        self._session_text = []
        self._chunk_count  = 0
        self._session_start: datetime | None = None

        # enumerate devices once on startup
        self._status_var = tk.StringVar(value="Scanning audio devices…")
        self._input_devices, self._loopback_devices = enumerate_devices()

        self._apply_ttk_theme()
        self._build_ui()
        self._poll_queue()

    def _apply_ttk_theme(self):
        s = ttk.Style(self)
        s.theme_use("clam")
        s.configure("TCombobox",
                    fieldbackground=BG_CARD, background=BG_CARD,
                    foreground=TEXT_MAIN, arrowcolor=ACCENT,
                    bordercolor=BG_PANEL, lightcolor=BG_PANEL,
                    darkcolor=BG_PANEL, relief="flat", padding=3)
        s.map("TCombobox",
              fieldbackground=[("readonly", BG_CARD)],
              foreground=[("readonly", TEXT_MAIN)])

    def _build_ui(self):
        # title bar
        title_bar = tk.Frame(self, bg=BG_DARK, height=52)
        title_bar.pack(fill=tk.X)
        title_bar.pack_propagate(False)
        tk.Label(title_bar, text="◈", bg=BG_DARK, fg=ACCENT,
                 font=("Segoe UI", 18)).pack(side=tk.LEFT, padx=(14, 6), pady=10)
        tk.Label(title_bar, text="OFFLINE AUDIO TRANSCRIBER",
                 bg=BG_DARK, fg=TEXT_MAIN,
                 font=("Segoe UI Semibold", 12, "bold")).pack(side=tk.LEFT, pady=10)
        self._engine_badge = tk.Label(title_bar, text="● Engine not loaded",
                                      bg=BG_DARK, fg=TEXT_MUTED, font=FONT_SMALL)
        self._engine_badge.pack(side=tk.LEFT, padx=18, pady=10)
        tk.Frame(self, bg="#252a3a", height=1).pack(fill=tk.X)

        # paned layout
        paned = tk.PanedWindow(self, orient=tk.HORIZONTAL, bg=BG_DARK,
                               sashwidth=4, sashrelief=tk.FLAT, handlesize=0)
        paned.pack(fill=tk.BOTH, expand=True)

        left = tk.Frame(paned, bg=BG_PANEL, width=270)
        left.pack_propagate(False)
        paned.add(left, minsize=240)

        self._settings = SettingsPanel(
            left,
            input_devices=self._input_devices,
            loopback_devices=self._loopback_devices,
        )
        self._settings.pack(fill=tk.BOTH, expand=True)
        self._settings.autoscroll_var.trace_add("write", self._on_autoscroll_change)

        right = tk.Frame(paned, bg=BG_DARK)
        paned.add(right, minsize=500)

        # control strip
        ctrl = tk.Frame(right, bg=BG_DARK, height=50)
        ctrl.pack(fill=tk.X)
        ctrl.pack_propagate(False)
        btn_cfg = dict(relief=tk.FLAT, cursor="hand2",
                       font=("Segoe UI Semibold", 10), padx=18, pady=6)

        self._btn_start = tk.Button(ctrl, text="▶  START",
                                    bg=GREEN, fg=BG_DARK,
                                    command=self._start, **btn_cfg)
        self._btn_start.pack(side=tk.LEFT, padx=(12, 4), pady=8)

        self._btn_stop = tk.Button(ctrl, text="■  STOP",
                                   bg=RED, fg="white",
                                   command=self._stop, state=tk.DISABLED,
                                   **btn_cfg)
        self._btn_stop.pack(side=tk.LEFT, padx=4, pady=8)

        tk.Button(ctrl, text="⬇  Export", bg=BG_CARD, fg=TEXT_MAIN,
                  command=self._export, **btn_cfg).pack(side=tk.LEFT, padx=4, pady=8)
        tk.Button(ctrl, text="🗑  Clear", bg=BG_CARD, fg=TEXT_MUTED,
                  command=self._clear, **btn_cfg).pack(side=tk.LEFT, padx=4, pady=8)

        self._stats_var = tk.StringVar(value="")
        tk.Label(ctrl, textvariable=self._stats_var,
                 bg=BG_DARK, fg=TEXT_MUTED, font=FONT_SMALL).pack(
            side=tk.RIGHT, padx=14)

        # level meter
        meter_row = tk.Frame(right, bg=BG_PANEL, height=22)
        meter_row.pack(fill=tk.X)
        meter_row.pack_propagate(False)
        tk.Label(meter_row, text="LEVEL", bg=BG_PANEL, fg=TEXT_MUTED,
                 font=("Segoe UI", 7, "bold"), width=6).pack(side=tk.LEFT, padx=(12, 0))
        self._meter = LevelMeter(meter_row)
        self._meter.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(4, 12), pady=7)

        self._transcript = TranscriptView(right)
        self._transcript.pack(fill=tk.BOTH, expand=True, padx=1, pady=(1, 0))

        self._status = StatusBar(self)
        self._status.pack(fill=tk.X, side=tk.BOTTOM)

        # show device count in status
        n_lb  = len(self._loopback_devices)
        n_mic = len(self._input_devices)
        if n_lb == 0:
            self._status.set("No loopback device found — enable Stereo Mix", RED)
        else:
            self._status.set(
                f"Ready — {n_lb} loopback device(s), {n_mic} microphone(s) found",
                ACCENT_DIM)

    def _on_autoscroll_change(self, *_):
        self._transcript.set_autoscroll(self._settings.autoscroll_var.get())

    def _start(self):
        cfg = self._settings.get_config()
        self._status.set("Loading transcription engine…", ORANGE)
        self.update_idletasks()

        try:
            self._engine = TranscriptionEngine(
                engine=cfg["engine"],
                model=cfg["model"],
                language=cfg["language"],
                vad=cfg["vad"]
            )
            self._engine.load()
        except Exception as exc:
            messagebox.showerror("Engine Error",
                                 f"Failed to load engine:\n{exc}\n\n"
                                 "Run setup.bat first to install dependencies.")
            self._status.set(f"Error: {exc}", RED)
            return

        os.makedirs(cfg["out_dir"], exist_ok=True)
        self._storage = StorageManager(cfg["out_dir"], cfg["format"])
        self._session_start = datetime.now()
        self._storage.start_session(self._session_start)

        if cfg["overlay"]:
            if self._overlay_win is None or not self._overlay_win.winfo_exists():
                self._overlay_win = CaptionOverlay(self)
        elif self._overlay_win and self._overlay_win.winfo_exists():
            self._overlay_win.destroy()

        try:
            self._capture = AudioCapture(
                chunk_secs=cfg["chunk_secs"],
                include_mic=cfg["include_mic"],
                noise_reduction=cfg["noise_red"],
                transcript_queue=self._q,
                level_callback=self._meter.update_level,
                engine=self._engine,
                loopback_device_idx=cfg["loopback_device_idx"],
                mic_device_idx=cfg["mic_device_idx"],
            )
            self._capture.start()
        except Exception as exc:
            messagebox.showerror("Audio Error",
                                 f"Failed to start audio capture:\n{exc}")
            self._status.set(f"Audio error: {exc}", RED)
            return

        self._recording = True
        self._chunk_count = 0
        self._session_text.clear()
        self._btn_start.config(state=tk.DISABLED)
        self._btn_stop.config(state=tk.NORMAL)

        model_label = (f"{cfg['engine']}:{cfg['model']}"
                       if cfg['engine'] == 'faster-whisper' else cfg['engine'])
        self._engine_badge.config(text=f"● {model_label}", fg=ACCENT)
        self._status.set("Recording…", GREEN,
                         right=self._session_start.strftime("%H:%M:%S"))

    def _stop(self):
        self._recording = False
        if self._capture:
            self._capture.stop()
            self._capture = None
        if self._storage:
            self._storage.close_session()
            self._storage = None
        self._btn_start.config(state=tk.NORMAL)
        self._btn_stop.config(state=tk.DISABLED)
        self._meter.update_level(0.0)
        self._engine_badge.config(text="● Engine not loaded", fg=TEXT_MUTED)
        self._status.set("Session saved.", ACCENT_DIM,
                         right=f"{self._chunk_count} segments")

    def _export(self):
        raw = self._transcript.get_all().strip()
        if not raw:
            messagebox.showinfo("Export", "No transcript to export.")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".txt",
            filetypes=[("Text", "*.txt"), ("All files", "*.*")],
            initialfile=f"transcript_{datetime.now():%Y%m%d_%H%M%S}.txt")
        if path:
            Path(path).write_text(raw, encoding="utf-8")
            self._status.set(f"Exported to {path}", ACCENT_DIM)

    def _clear(self):
        self._transcript.clear()
        self._session_text.clear()
        self._chunk_count = 0
        self._stats_var.set("")

    def _poll_queue(self):
        try:
            while True:
                item = self._q.get_nowait()
                if isinstance(item, tuple):
                    ts, text, source = item
                    self._transcript.append(ts, text, source)
                    self._session_text.append(f"[{ts}] <{source}> {text}")
                    if self._storage:
                        self._storage.write(ts, text, source)
                    self._chunk_count += 1
                    self._stats_var.set(
                        f"{self._chunk_count} segments  |  "
                        f"{sum(len(s) for s in self._session_text):,} chars")
                    if self._overlay_win and self._overlay_win.winfo_exists():
                        self._overlay_win.update_text(text)
                elif isinstance(item, dict) and item.get("type") == "error":
                    self._status.set(f"⚠ {item['msg']}", RED)
        except queue.Empty:
            pass
        self.after(80, self._poll_queue)

    def on_close(self):
        if self._recording:
            self._stop()
        self.destroy()


if __name__ == "__main__":
    app = App()
    app.protocol("WM_DELETE_WINDOW", app.on_close)
    app.mainloop()
