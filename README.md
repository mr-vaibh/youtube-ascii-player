# YouTube ASCII Player

Play any YouTube video in your terminal as colored ASCII, with synced audio and full playback controls.

## Features

- Streams video directly from YouTube (no download) via `yt-dlp`
- Truecolor (24-bit) ASCII rendering that adapts to your terminal size
- Synced audio playback through `ffplay`
- Pause, seek, volume, and mute controls
- Progress bar with elapsed / total time

## Requirements

- Python 3.9+
- [`ffmpeg`](https://ffmpeg.org/) (provides `ffplay` for audio)
- A terminal that supports 24-bit ANSI color (most modern terminals do)

Install `ffmpeg`:

```bash
# macOS
brew install ffmpeg

# Debian / Ubuntu
sudo apt install ffmpeg
```

## Installation

```bash
git clone https://github.com/mr-vaibh/youtube-ascii-player.git
cd youtube-ascii-player
pip install -r requirements.txt
```

## Usage

```bash
python player.py '<youtube-url>'
```

Example:

```bash
python player.py 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'
```

## Controls

| Key          | Action              |
| ------------ | ------------------- |
| `SPACE`      | Pause / Resume      |
| `←` / `→`    | Seek ±10 seconds    |
| `↑` / `↓`    | Seek ±30 seconds    |
| `m`          | Mute / Unmute       |
| `+` / `-`    | Volume up / down    |
| `q` / `Ctrl+C` | Quit              |

## Tips

- Make your terminal window as large as possible for the best visual quality.
- A smaller font size produces a sharper image.
- The player caps video resolution at 480p — the terminal is the bottleneck, not the stream.

## License

MIT
