#!/usr/bin/env python3
"""
YouTube ASCII Player
Plays any YouTube video in the terminal using colored ASCII characters.

Controls:
  SPACE       Pause / Resume
  ← →         Seek ±10 seconds
  ↑ ↓         Seek ±30 seconds
  m           Mute / Unmute
  + -         Volume up / down (10%)
  q / Ctrl+C  Quit
"""

import sys
import os
import time
import signal
import atexit
import subprocess
import shutil
import threading
import termios
import tty
import select
import cv2
import numpy as np
from PIL import Image
import yt_dlp

ASCII_CHARS = "$@B%8&WM#*oahkbdpqwmZO0QLCJUYXzcvunxrjft/\\|()1{}[]?-_+~<>i!lI;:,\"^`'. "
ASCII_LEN   = len(ASCII_CHARS)

# ── Shared playback state ────────────────────────────────────────────────────

_state_lock = threading.Lock()
_state = {
    "paused":     False,
    "quit":       False,
    "muted":      False,
    "volume":     80,
    "seek_delta": 0,
}


def _set(**kwargs):
    with _state_lock:
        _state.update(kwargs)


def _get(key):
    with _state_lock:
        return _state[key]


def _consume_seek():
    with _state_lock:
        delta = _state["seek_delta"]
        _state["seek_delta"] = 0
    return delta


# ── Terminal save/restore (called from signal & atexit too) ──────────────────

_saved_tty   = None
_tty_fd      = None


def _restore_terminal():
    """Always-safe terminal restore — called from finally, atexit, and signal."""
    try:
        if _saved_tty is not None and _tty_fd is not None:
            termios.tcsetattr(_tty_fd, termios.TCSADRAIN, _saved_tty)
    except Exception:
        pass
    # Show cursor, reset colors, move to a clean line
    try:
        sys.stdout.write("\033[?25h\033[0m\033[2J\033[H")
        sys.stdout.flush()
    except Exception:
        pass


def _signal_handler(sig, frame):
    _set(quit=True)
    _restore_terminal()
    sys.exit(0)


# ── Terminal helpers ─────────────────────────────────────────────────────────

def get_terminal_size():
    return shutil.get_terminal_size((120, 36))


def read_key(fd):
    """Read one keypress, including multi-byte arrow-key escape sequences."""
    ch = os.read(fd, 1)
    if ch == b"\x1b":
        r, _, _ = select.select([fd], [], [], 0.05)
        if r:
            ch2 = os.read(fd, 1)
            if ch2 == b"[":
                r2, _, _ = select.select([fd], [], [], 0.05)
                if r2:
                    ch3 = os.read(fd, 1)
                    return b"\x1b[" + ch3
            return ch2
        return b"\x1b"
    return ch


def keyboard_thread(fd):
    while not _get("quit"):
        r, _, _ = select.select([fd], [], [], 0.1)
        if not r:
            continue
        try:
            key = read_key(fd)
        except OSError:
            break

        if key in (b"q", b"\x1b", b"\x03"):   # q / ESC / Ctrl+C
            _set(quit=True)
        elif key == b" ":
            _set(paused=not _get("paused"))
        elif key == b"\x1b[D":                 # ←  seek -10s
            with _state_lock:
                _state["seek_delta"] -= 10
        elif key == b"\x1b[C":                 # →  seek +10s
            with _state_lock:
                _state["seek_delta"] += 10
        elif key == b"\x1b[A":                 # ↑  seek +30s
            with _state_lock:
                _state["seek_delta"] += 30
        elif key == b"\x1b[B":                 # ↓  seek -30s
            with _state_lock:
                _state["seek_delta"] -= 30
        elif key in (b"m", b"M"):
            _set(muted=not _get("muted"))
        elif key in (b"+", b"="):
            with _state_lock:
                _state["volume"] = min(100, _state["volume"] + 10)
        elif key in (b"-", b"_"):
            with _state_lock:
                _state["volume"] = max(0, _state["volume"] - 10)


# ── Video / audio helpers ────────────────────────────────────────────────────

def get_stream_info(youtube_url):
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "format": (
            "bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]"
            "/bestvideo[height<=480]+bestaudio/best[height<=480]"
        ),
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(youtube_url, download=False)

    title    = info.get("title", "Unknown")
    fps      = float(info.get("fps") or 24)
    duration = float(info.get("duration") or 0)

    video_url = None
    audio_url = None
    for fmt in reversed(info.get("formats", [])):
        vcodec = fmt.get("vcodec", "none")
        acodec = fmt.get("acodec", "none")
        h      = fmt.get("height") or 9999
        if vcodec != "none" and acodec == "none" and h <= 480 and not video_url:
            video_url = fmt["url"]
        if acodec != "none" and vcodec == "none" and not audio_url:
            audio_url = fmt["url"]

    if not video_url:
        video_url = info.get("url") or info["formats"][-1]["url"]

    return video_url, audio_url, title, fps, duration


def start_audio(audio_url, offset=0.0, volume=80, muted=False):
    if not audio_url:
        return None
    vol = 0 if muted else int(volume)
    cmd = ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", "-volume", str(vol)]
    if offset > 0.5:
        cmd += ["-ss", f"{offset:.2f}"]
    cmd.append(audio_url)
    try:
        return subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except FileNotFoundError:
        return None


def stop_audio(proc):
    if proc and proc.poll() is None:
        proc.terminate()


# ── Rendering ────────────────────────────────────────────────────────────────

def frame_to_ascii(frame, width, height, start_row):
    """
    Convert frame to ASCII and return a string that explicitly positions every
    row via ANSI cursor codes and clears to EOL — no newlines, no wrapping.
    """
    img = Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    img = img.resize((width, height), Image.LANCZOS)
    arr = np.array(img)

    buf = []
    for row_idx, row in enumerate(arr):
        # Move cursor to the exact row/col for this line
        buf.append(f"\033[{start_row + row_idx};1H")
        for r, g, b in row:
            brightness = int(0.299 * r + 0.587 * g + 0.114 * b)
            char = ASCII_CHARS[int(brightness * (ASCII_LEN - 1) / 255)]
            buf.append(f"\033[38;2;{r};{g};{b}m{char}")
        buf.append("\033[0m\033[K")   # reset color + erase rest of line

    return "".join(buf)


def fmt_time(seconds):
    seconds = max(0, int(seconds))
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def draw_controls(term_w, term_h, elapsed, duration, fps, calc_w, calc_h):
    paused = _get("paused")
    muted  = _get("muted")
    volume = _get("volume")

    # Row term_h-2 — progress bar
    bar_w    = max(1, term_w - 22)
    progress = min(1.0, (elapsed / duration) if duration else 0)
    filled   = int(bar_w * progress)
    bar      = "\033[32m" + "█" * filled + "\033[90m" + "░" * (bar_w - filled) + "\033[0m"
    time_str = f" \033[97m{fmt_time(elapsed)}\033[90m/{fmt_time(duration)}\033[0m"

    # Row term_h-1 — status
    play_icon = "\033[33m⏸ PAUSED \033[0m" if paused else "\033[32m▶ PLAYING\033[0m"
    vol_str   = "\033[90m MUTED\033[0m" if muted else f"\033[36m 🔊{volume:3d}%\033[0m"
    meta      = f"\033[90m  {calc_w}×{calc_h} {fps:.0f}fps\033[0m"

    # Row term_h — key hints
    hints = "\033[90m [SPC]Pause [←→]±10s [↑↓]±30s [m]Mute [+/-]Vol [q]Quit\033[0m"

    return (
        f"\033[{term_h - 2};1H\033[K" + bar + time_str +
        f"\033[{term_h - 1};1H\033[K" + play_icon + vol_str + meta +
        f"\033[{term_h};1H\033[K"     + hints
    )


# ── Main playback loop ───────────────────────────────────────────────────────

def play(youtube_url):
    global _saved_tty, _tty_fd

    print("\033[1mFetching video info...\033[0m")

    try:
        video_url, audio_url, title, fps, duration = get_stream_info(youtube_url)
    except Exception as e:
        print(f"Error: Could not fetch video — {e}")
        sys.exit(1)

    cap = cv2.VideoCapture(video_url)
    if not cap.isOpened():
        print("Error: Could not open video stream.")
        sys.exit(1)

    vid_w      = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))  or 640
    vid_h      = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or 360
    actual_fps = cap.get(cv2.CAP_PROP_FPS) or fps

    ts         = get_terminal_size()
    term_w     = ts.columns
    term_h     = ts.lines

    # Reserve 4 rows: row 1 = title, rows term_h-2..term_h = controls
    display_h = term_h - 4
    CHAR_RATIO = 0.45
    calc_h = int(term_w * CHAR_RATIO * vid_h / vid_w)
    if calc_h > display_h:
        calc_h = display_h
        calc_w = int(calc_h * vid_w / (vid_h * CHAR_RATIO))
    else:
        calc_w = term_w
    calc_w = max(1, min(calc_w, term_w))
    calc_h = max(1, calc_h)

    # ── Set up terminal ───────────────────────────────────────────────────
    _tty_fd    = sys.stdin.fileno()
    _saved_tty = termios.tcgetattr(_tty_fd)
    atexit.register(_restore_terminal)
    signal.signal(signal.SIGINT,  _signal_handler)
    signal.signal(signal.SIGTERM, _signal_handler)
    tty.setraw(_tty_fd)

    kb = threading.Thread(target=keyboard_thread, args=(_tty_fd,), daemon=True)
    kb.start()

    # Hide cursor, clear screen, draw title
    sys.stdout.write("\033[?25l\033[2J")
    sys.stdout.write(f"\033[1;1H\033[1;36m {title[:term_w - 2]}\033[0m\033[K")
    sys.stdout.flush()

    audio_proc  = start_audio(audio_url, volume=_get("volume"), muted=_get("muted"))
    frame_delay = 1.0 / actual_fps
    start_time  = time.time()
    frame_count = 0
    pause_start = None
    elapsed     = 0.0
    last_volume = _get("volume")
    last_muted  = _get("muted")

    try:
        while cap.isOpened() and not _get("quit"):

            # ── Volume / mute change ───────────────────────────────────────
            cur_vol, cur_muted = _get("volume"), _get("muted")
            if cur_vol != last_volume or cur_muted != last_muted:
                stop_audio(audio_proc)
                audio_proc  = start_audio(audio_url, offset=elapsed,
                                          volume=cur_vol, muted=cur_muted)
                start_time  = time.time() - elapsed
                frame_count = int(elapsed * actual_fps)
                last_volume, last_muted = cur_vol, cur_muted

            # ── Seek ───────────────────────────────────────────────────────
            delta = _consume_seek()
            if delta:
                elapsed      = max(0.0, min(duration or 1e9, elapsed + delta))
                target_frame = int(elapsed * actual_fps)
                cap.set(cv2.CAP_PROP_POS_FRAMES, target_frame)
                frame_count  = target_frame
                start_time   = time.time() - elapsed
                stop_audio(audio_proc)
                audio_proc = start_audio(audio_url, offset=elapsed,
                                         volume=_get("volume"), muted=_get("muted"))

            # ── Pause ──────────────────────────────────────────────────────
            if _get("paused"):
                if pause_start is None:
                    pause_start = time.time()
                    stop_audio(audio_proc)
                    audio_proc = None
                sys.stdout.write(draw_controls(term_w, term_h, elapsed, duration,
                                               actual_fps, calc_w, calc_h))
                sys.stdout.flush()
                time.sleep(0.1)
                continue
            else:
                if pause_start is not None:
                    start_time  += time.time() - pause_start
                    pause_start  = None
                    audio_proc = start_audio(audio_url, offset=elapsed,
                                             volume=_get("volume"), muted=_get("muted"))

            # ── Read & render frame ────────────────────────────────────────
            ret, frame = cap.read()
            if not ret:
                break

            ascii_frame = frame_to_ascii(frame, calc_w, calc_h, start_row=2)
            elapsed     = time.time() - start_time
            ctrl        = draw_controls(term_w, term_h, elapsed, duration,
                                        actual_fps, calc_w, calc_h)

            sys.stdout.write(ascii_frame + ctrl)
            sys.stdout.flush()

            frame_count += 1
            drift = (frame_count * frame_delay) - (time.time() - start_time)
            if drift > 0:
                time.sleep(drift)

    finally:
        _set(quit=True)
        cap.release()
        stop_audio(audio_proc)
        _restore_terminal()
        print("Playback ended.")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python player.py <youtube-url>")
        print("Example: python player.py 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'")
        sys.exit(1)

    play(sys.argv[1])
