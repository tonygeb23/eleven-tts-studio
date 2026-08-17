# ElevenLabs TTS Studio

An accessible desktop app for ElevenLabs text-to-speech, built with wxPython for
keyboard-only and screen-reader users (NVDA / JAWS / Narrator).

Bring your own [ElevenLabs](https://elevenlabs.io) API key — the app prompts on
first launch and stores it locally on your machine. Nothing is sent anywhere
except to the ElevenLabs API.

Built by [Tony Gebhard](https://github.com/tonygeb23), a blind developer, and
tested with real screen readers — accessibility is the point, not an
afterthought. Companion to [restream-a11y](https://github.com/tonygeb23/restream-a11y).

## Features

- **Voice picker** — a searchable, arrow-key list of every voice on your account.
- **Compose box** — a large multiline editor with a live character count.
- **Model selector** — pulls your account's available TTS models.
- **Model-aware voice settings** — the available stability, similarity, speed,
  style, and speaker boost controls update automatically for the selected model,
  with a button to restore that model's recommended defaults.
- **Generate / Play / Pause / Stop / Save** — all wired to buttons *and* shortcuts.
- **History** — every generation is saved and replayable; reload text into the editor,
  replay the audio, or delete items. History and audio persist between sessions.
- **Fully accessible** — every control has an accessible name, an access key
  (Alt+letter), voice-setting descriptions explain their effects, and status
  changes are spoken via the status bar and focus moves.

## Setup

```powershell
# From this folder:
py -m pip install -r requirements.txt
py eleven_tts_app.py
```

On first launch you'll be asked for your **ElevenLabs API key** (found in your
ElevenLabs account under *Profile → API Key*). It is stored locally at
`~/.eleven_tts/config.json`. You can also set the `ELEVENLABS_API_KEY`
environment variable instead.

## Keyboard shortcuts

| Shortcut | Action |
|----------|--------|
| Ctrl+K | Set API key |
| Ctrl+Shift+V | Choose voice |
| Ctrl+R | Refresh voice list |
| Ctrl+G | Generate speech |
| Ctrl+P | Play / Pause |
| Ctrl+. | Stop |
| Ctrl+S | Save audio as… |
| F1 | Shortcut help |
| Tab / Shift+Tab | Move between controls |

## Where things live

- Config + API key: `~/.eleven_tts/config.json`
- History index: `~/.eleven_tts/history.json`
- Cached audio: `~/.eleven_tts/audio/`

## Notes

- Networking uses only the Python standard library, so **wxPython is the only
  dependency**.
- Playback uses `wx.media.MediaCtrl` (Windows Media backend on Windows), which
  supports MP3 with play/pause/stop natively — no extra binaries needed.
