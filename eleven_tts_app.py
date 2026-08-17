#!/usr/bin/env python3
"""
ElevenLabs TTS Studio — an accessible desktop app for ElevenLabs text-to-speech.

Built for keyboard-only and screen-reader users (NVDA / JAWS / Narrator).
Every control has an accessible name, every action has a keyboard shortcut, and
status changes are announced through the status bar plus focus movement.

Dependencies:
    pip install wxPython

Networking uses only the Python standard library (urllib), so wxPython is the
only third-party requirement.

Author: Tony Gebhard (https://github.com/tonygeb23) — MIT licensed.
"""

import os
import json
import threading
import tempfile
import datetime
import urllib.request
import urllib.parse
import urllib.error

import wx
import wx.media


# --------------------------------------------------------------------------- #
#  Configuration / storage
# --------------------------------------------------------------------------- #

APP_NAME = "ElevenLabs TTS Studio"
CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".eleven_tts")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
HISTORY_PATH = os.path.join(CONFIG_DIR, "history.json")
AUDIO_DIR = os.path.join(CONFIG_DIR, "audio")

API_BASE = "https://api.elevenlabs.io/v1"
DEFAULT_MODEL = "eleven_multilingual_v2"
MAX_HISTORY = 100

DEFAULT_VOICE_SETTINGS = {
    "stability": 0.5,
    "similarity_boost": 0.75,
    "style": 0.0,
    "use_speaker_boost": True,
    "speed": 1.0,
}
V3_STABILITY_OPTIONS = (
    ("Creative", 0.0,
     "More emotional and expressive, but more prone to hallucinations."),
    ("Natural", 0.5,
     "Balanced and neutral, and closest to the original voice recording."),
    ("Robust", 1.0,
     "Most stable and consistent, but less responsive to directional prompts."),
)

SETTING_DESCRIPTIONS = {
    "stability": (
        "Lower values allow more emotional variation. Higher values are more "
        "consistent but can sound monotonous."),
    "similarity_boost": (
        "Higher values follow the original voice more closely, but can reproduce "
        "artifacts from the source recording."),
    "style": (
        "Amplifies the speaker's original style. Values above zero can increase "
        "latency and reduce stability."),
    "use_speaker_boost": (
        "Improves similarity to the original speaker, with slightly higher "
        "latency."),
    "speed": (
        "Speech speed in percent, from 70 to 120. 100 is normal speed; lower "
        "values are slower and higher values are faster."),
}

# Optional build-time key for personal/kiosk builds. Leave empty for normal
# use — the app prompts on first run (Ctrl+K) or reads ELEVENLABS_API_KEY
# from the environment.
EMBEDDED_API_KEY = ""


def model_setting_capabilities(model):
    """Return the voice-setting controls supported by a TTS model."""
    if model.get("model_id") == "eleven_v3":
        return {
            "stability": True,
            "similarity_boost": False,
            "style": False,
            "use_speaker_boost": False,
            "speed": False,
            "v3_stability": True,
        }
    return {
        "stability": True,
        "similarity_boost": True,
        "style": bool(model.get("can_use_style", False)),
        "use_speaker_boost": bool(model.get("can_use_speaker_boost", False)),
        "speed": True,
        "v3_stability": False,
    }


def default_voice_settings_for_model(model):
    """Return a fresh set of documented default settings for a model."""
    capabilities = model_setting_capabilities(model)
    return {
        key: value for key, value in DEFAULT_VOICE_SETTINGS.items()
        if capabilities.get(key)
    }


def voice_settings_payload(model, settings):
    """Filter settings so unsupported fields are never sent to ElevenLabs."""
    capabilities = model_setting_capabilities(model)
    return {
        key: settings[key] for key in DEFAULT_VOICE_SETTINGS
        if capabilities.get(key) and key in settings
    }


def ensure_dirs():
    os.makedirs(CONFIG_DIR, exist_ok=True)
    os.makedirs(AUDIO_DIR, exist_ok=True)


def load_config():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (FileNotFoundError, ValueError):
        return {}


def save_config(cfg):
    ensure_dirs()
    with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)


def load_history():
    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (FileNotFoundError, ValueError):
        return []


def save_history(items):
    ensure_dirs()
    with open(HISTORY_PATH, "w", encoding="utf-8") as fh:
        json.dump(items, fh, indent=2)


# --------------------------------------------------------------------------- #
#  ElevenLabs API client (stdlib only)
# --------------------------------------------------------------------------- #

class ElevenLabsError(Exception):
    """Raised for any API or network failure, with a human-readable message."""


class ElevenLabsClient:
    def __init__(self, api_key):
        self.api_key = (api_key or "").strip()

    def _request(self, method, path, extra_headers=None, data=None, query=None,
                 timeout=60):
        url = API_BASE + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        headers = {"xi-api-key": self.api_key}
        if extra_headers:
            headers.update(extra_headers)
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            msg = body
            try:
                parsed = json.loads(body)
                detail = parsed.get("detail", parsed)
                if isinstance(detail, dict):
                    msg = detail.get("message", json.dumps(detail))
                else:
                    msg = str(detail)
            except ValueError:
                pass
            raise ElevenLabsError(f"Server error {exc.code}: {msg}")
        except urllib.error.URLError as exc:
            raise ElevenLabsError(f"Network error: {exc.reason}")
        except Exception as exc:  # noqa: BLE001 - surface anything to the UI
            raise ElevenLabsError(str(exc))

    def list_voices(self):
        raw = self._request("GET", "/voices")
        data = json.loads(raw)
        return data.get("voices", [])

    def list_models(self):
        raw = self._request("GET", "/models")
        return json.loads(raw)

    def check_key(self):
        """Return the account's subscription info; raises on a bad key."""
        raw = self._request("GET", "/user/subscription")
        return json.loads(raw)

    def text_to_speech(self, voice_id, text, model_id, voice_settings,
                       output_format="mp3_44100_128"):
        body = json.dumps({
            "text": text,
            "model_id": model_id,
            "voice_settings": voice_settings,
        }).encode("utf-8")
        headers = {"accept": "audio/mpeg", "content-type": "application/json"}
        return self._request(
            "POST", f"/text-to-speech/{voice_id}",
            extra_headers=headers, data=body,
            query={"output_format": output_format}, timeout=120,
        )


# --------------------------------------------------------------------------- #
#  Accessibility helpers
# --------------------------------------------------------------------------- #

class NamedAccessible(wx.Accessible):
    """Expose an explicit accessible name through MSAA so screen readers
    announce the control properly (wx.Window.SetName alone is not reliably
    surfaced to NVDA/JAWS for sliders on Windows)."""

    def __init__(self, name, description=""):
        super().__init__()
        self._name = name
        self._description = description

    def GetName(self, childId):
        # childId 0 is the control itself; 1..n are its items (list rows,
        # etc.). Only name the control — delegate item names back to the
        # default provider, or every list row would announce as the list name.
        if childId == 0:
            return (wx.ACC_OK, self._name)
        return (wx.ACC_NOT_IMPLEMENTED, "")

    def GetDescription(self, childId):
        if childId == 0 and self._description:
            return (wx.ACC_OK, self._description)
        return (wx.ACC_NOT_IMPLEMENTED, "")


def set_accessible_name(ctrl, name, description=""):
    """Attach accessible text to a control and keep the provider alive."""
    ctrl.SetName(name)
    accessible_text = f"{name}. {description}" if description else name
    ctrl.SetToolTip(accessible_text)  # secondary announcement path
    ctrl.SetHelpText(accessible_text)  # JAWS reads help text on some controls
    try:
        acc = NamedAccessible(name, description)
        ctrl.SetAccessible(acc)
        ctrl._named_accessible = acc  # prevent garbage collection
    except Exception:
        pass  # non-Windows or MSAA unavailable; name/tooltip still apply


def set_accessible_description(ctrl, description):
    """Update a control description and notify assistive technologies."""
    accessible_text = f"{ctrl.GetName()}. {description}"
    ctrl.SetToolTip(accessible_text)
    ctrl.SetHelpText(accessible_text)
    accessible = getattr(ctrl, "_named_accessible", None)
    if accessible is not None:
        accessible._description = description
    try:
        wx.Accessible.NotifyEvent(
            wx.ACC_EVENT_OBJECT_DESCRIPTIONCHANGE,
            ctrl,
            wx.OBJID_CLIENT,
            wx.ACC_SELF,
        )
    except Exception:
        pass


# --------------------------------------------------------------------------- #
#  API-key dialog
# --------------------------------------------------------------------------- #

class ApiKeyDialog(wx.Dialog):
    """All controls are parented directly to the dialog. (Mixing an inner
    panel's sizer with dialog-parented buttons breaks layout/hit-testing.)"""

    def __init__(self, parent, current_key=""):
        super().__init__(parent, title="ElevenLabs API Key",
                         style=wx.DEFAULT_DIALOG_STYLE)
        vbox = wx.BoxSizer(wx.VERTICAL)

        info = wx.StaticText(
            self,
            label=("Paste your ElevenLabs API key below. You can find it in your "
                   "ElevenLabs account under Profile + API Key."),
        )
        info.Wrap(420)
        vbox.Add(info, 0, wx.ALL, 12)

        lbl = wx.StaticText(self, label="&API key:")
        vbox.Add(lbl, 0, wx.LEFT | wx.RIGHT, 12)

        self.key_ctrl = wx.TextCtrl(self, value=current_key,
                                    style=wx.TE_PROCESS_ENTER, size=(400, -1))
        set_accessible_name(self.key_ctrl, "API key")
        self.key_ctrl.SetHint("xi-...")
        vbox.Add(self.key_ctrl, 0, wx.ALL | wx.EXPAND, 12)

        btns = self.CreateButtonSizer(wx.OK | wx.CANCEL)
        vbox.Add(btns, 0, wx.ALL | wx.ALIGN_RIGHT, 12)

        self.SetSizerAndFit(vbox)
        self.Centre()

        self.key_ctrl.Bind(wx.EVT_TEXT_ENTER, lambda e: self.EndModal(wx.ID_OK))
        self.key_ctrl.SetFocus()

    def get_key(self):
        return self.key_ctrl.GetValue().strip()


# --------------------------------------------------------------------------- #
#  Voice picker dialog
# --------------------------------------------------------------------------- #

class VoicePickerDialog(wx.Dialog):
    """Searchable, keyboard-navigable list of voices."""

    def __init__(self, parent, voices, selected_id=None):
        super().__init__(parent, title="Choose a Voice",
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
                         size=(520, 480))
        self.all_voices = voices
        self.filtered = list(voices)
        self.selected_voice = None

        # Everything is parented directly to the dialog — no inner panel.
        vbox = wx.BoxSizer(wx.VERTICAL)

        search_lbl = wx.StaticText(self, label="&Filter voices (type to search):")
        vbox.Add(search_lbl, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)

        self.search = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        set_accessible_name(self.search, "Filter voices")
        vbox.Add(self.search, 0, wx.ALL | wx.EXPAND, 10)

        list_lbl = wx.StaticText(self, label="&Voices:")
        vbox.Add(list_lbl, 0, wx.LEFT | wx.RIGHT, 10)

        self.listbox = wx.ListBox(self, style=wx.LB_SINGLE)
        set_accessible_name(self.listbox, "Voices")
        vbox.Add(self.listbox, 1, wx.ALL | wx.EXPAND, 10)

        self.detail = wx.StaticText(self, label="")
        vbox.Add(self.detail, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 10)

        btns = self.CreateButtonSizer(wx.OK | wx.CANCEL)
        ok_btn = wx.Window.FindWindowById(wx.ID_OK, self)
        if ok_btn:
            ok_btn.SetLabel("&Use this voice")
        vbox.Add(btns, 0, wx.ALL | wx.ALIGN_RIGHT, 10)

        self.SetSizer(vbox)

        self.search.Bind(wx.EVT_TEXT, self.on_search)
        self.search.Bind(wx.EVT_TEXT_ENTER, lambda e: self.listbox.SetFocus())
        self.listbox.Bind(wx.EVT_LISTBOX, self.on_select)
        self.listbox.Bind(wx.EVT_LISTBOX_DCLICK, lambda e: self.EndModal(wx.ID_OK))
        self.Bind(wx.EVT_BUTTON, self.on_ok, id=wx.ID_OK)

        self.populate(selected_id)
        self.search.SetFocus()

    def populate(self, selected_id=None):
        self.listbox.Clear()
        for v in self.filtered:
            cat = v.get("category", "")
            label = v.get("name", "Unnamed")
            if cat:
                label += f"  ({cat})"
            self.listbox.Append(label)
        if self.filtered:
            idx = 0
            if selected_id:
                for i, v in enumerate(self.filtered):
                    if v.get("voice_id") == selected_id:
                        idx = i
                        break
            self.listbox.SetSelection(idx)
            self.update_detail(idx)

    def on_search(self, _evt):
        term = self.search.GetValue().strip().lower()
        if term:
            self.filtered = [
                v for v in self.all_voices
                if term in v.get("name", "").lower()
                or term in v.get("category", "").lower()
                or term in json.dumps(v.get("labels", {})).lower()
            ]
        else:
            self.filtered = list(self.all_voices)
        self.populate()

    def update_detail(self, idx):
        if 0 <= idx < len(self.filtered):
            v = self.filtered[idx]
            labels = v.get("labels", {}) or {}
            desc = ", ".join(f"{k}: {val}" for k, val in labels.items())
            text = f"{v.get('name', '')}"
            if desc:
                text += f" — {desc}"
            self.detail.SetLabel(text)

    def on_select(self, _evt):
        self.update_detail(self.listbox.GetSelection())

    def on_ok(self, evt):
        idx = self.listbox.GetSelection()
        if idx == wx.NOT_FOUND or idx >= len(self.filtered):
            wx.Bell()
            return
        self.selected_voice = self.filtered[idx]
        evt.Skip()


# --------------------------------------------------------------------------- #
#  Main frame
# --------------------------------------------------------------------------- #

class MainFrame(wx.Frame):
    def __init__(self):
        super().__init__(None, title=APP_NAME, size=(900, 720))

        ensure_dirs()
        self.config = load_config()
        self.history = load_history()

        self.client = None
        self.voices = []
        self.models = []
        self.model_settings = {}
        self.active_model_id = None
        self.current_voice = None          # dict from /voices
        self.current_audio_bytes = None    # last generated mp3 bytes
        self.temp_audio_path = None        # temp file used for playback
        self.busy = False

        self._build_menu()
        self._build_ui()
        self._build_media()
        self.CreateStatusBar()
        self.SetStatusText("Ready. Press Ctrl+K to set your API key.")

        self.Centre()
        self.Show()

        # Restore API key: saved config first, then environment, then any
        # build-time embedded key. If none is found, prompt on first run.
        api_key = (self.config.get("api_key")
                   or os.environ.get("ELEVENLABS_API_KEY", "")
                   or EMBEDDED_API_KEY)
        if api_key:
            self.client = ElevenLabsClient(api_key)
            self.refresh_voices_async()
            self.refresh_models_async()
        else:
            wx.CallAfter(self.prompt_api_key, first_run=True)

        # Restore last voice choice.
        self._pending_voice_id = self.config.get("last_voice_id")
        self.refresh_history_list()
        self.text_ctrl.SetFocus()

    # -- UI construction ----------------------------------------------------- #

    def _build_menu(self):
        menubar = wx.MenuBar()

        file_menu = wx.Menu()
        self.mi_key = file_menu.Append(wx.ID_ANY, "Set &API Key…\tCtrl+K")
        file_menu.AppendSeparator()
        self.mi_save = file_menu.Append(wx.ID_SAVE, "&Save Audio As…\tCtrl+S")
        file_menu.AppendSeparator()
        exit_item = file_menu.Append(wx.ID_EXIT, "E&xit\tAlt+F4")
        menubar.Append(file_menu, "&File")

        voice_menu = wx.Menu()
        self.mi_choose = voice_menu.Append(wx.ID_ANY, "&Choose Voice…\tCtrl+Shift+V")
        self.mi_refresh = voice_menu.Append(wx.ID_ANY, "&Refresh Voices\tCtrl+R")
        menubar.Append(voice_menu, "&Voice")

        gen_menu = wx.Menu()
        self.mi_generate = gen_menu.Append(wx.ID_ANY, "&Generate Speech\tCtrl+G")
        gen_menu.AppendSeparator()
        self.mi_play = gen_menu.Append(wx.ID_ANY, "&Play / Pause\tCtrl+P")
        self.mi_stop = gen_menu.Append(wx.ID_ANY, "S&top\tCtrl+.")
        menubar.Append(gen_menu, "&Speech")

        help_menu = wx.Menu()
        self.mi_shortcuts = help_menu.Append(wx.ID_ANY, "&Keyboard Shortcuts\tF1")
        self.mi_about = help_menu.Append(wx.ID_ABOUT, "&About")
        menubar.Append(help_menu, "&Help")

        self.SetMenuBar(menubar)

        self.Bind(wx.EVT_MENU, self.on_set_key, self.mi_key)
        self.Bind(wx.EVT_MENU, self.on_save, self.mi_save)
        self.Bind(wx.EVT_MENU, lambda e: self.Close(), exit_item)
        self.Bind(wx.EVT_MENU, self.on_choose_voice, self.mi_choose)
        self.Bind(wx.EVT_MENU, lambda e: self.refresh_voices_async(), self.mi_refresh)
        self.Bind(wx.EVT_MENU, self.on_generate, self.mi_generate)
        self.Bind(wx.EVT_MENU, self.on_play_pause, self.mi_play)
        self.Bind(wx.EVT_MENU, self.on_stop, self.mi_stop)
        self.Bind(wx.EVT_MENU, self.on_shortcuts, self.mi_shortcuts)
        self.Bind(wx.EVT_MENU, self.on_about, self.mi_about)

    def _build_ui(self):
        panel = wx.Panel(self)
        self.panel = panel
        outer = wx.BoxSizer(wx.HORIZONTAL)

        # ---- Left column: compose + controls ---- #
        left = wx.BoxSizer(wx.VERTICAL)

        # Voice row
        voice_row = wx.BoxSizer(wx.HORIZONTAL)
        self.voice_label = wx.StaticText(panel, label="Voice: (none selected)")
        f = self.voice_label.GetFont()
        f.MakeBold()
        self.voice_label.SetFont(f)
        voice_row.Add(self.voice_label, 1, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.voice_btn = wx.Button(panel, label="Choose &Voice…")
        self.voice_btn.SetName("Choose voice")
        self.voice_btn.SetToolTip("Open the list of available voices (Ctrl+Shift+V)")
        voice_row.Add(self.voice_btn, 0)
        left.Add(voice_row, 0, wx.EXPAND | wx.ALL, 8)

        # Model row
        model_row = wx.BoxSizer(wx.HORIZONTAL)
        model_lbl = wx.StaticText(panel, label="&Model:")
        model_row.Add(model_lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 8)
        self.model_choice = wx.Choice(panel, choices=[DEFAULT_MODEL])
        set_accessible_name(self.model_choice, "Model")
        self.model_choice.SetSelection(0)
        model_row.Add(self.model_choice, 1)
        left.Add(model_row, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        # Text box
        text_lbl = wx.StaticText(panel, label="&Text to speak:")
        left.Add(text_lbl, 0, wx.LEFT | wx.RIGHT, 8)
        self.text_ctrl = wx.TextCtrl(
            panel, style=wx.TE_MULTILINE | wx.TE_RICH2, size=(-1, 220))
        set_accessible_name(self.text_ctrl, "Text to speak")
        left.Add(self.text_ctrl, 1, wx.EXPAND | wx.ALL, 8)

        self.char_label = wx.StaticText(panel, label="0 characters")
        left.Add(self.char_label, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

        # Action buttons
        action_row = wx.BoxSizer(wx.HORIZONTAL)
        self.generate_btn = wx.Button(panel, label="&Generate Speech")
        self.generate_btn.SetName("Generate speech")
        self.play_btn = wx.Button(panel, label="&Play")
        self.play_btn.SetName("Play")
        self.play_btn.Enable(False)
        self.stop_btn = wx.Button(panel, label="S&top")
        self.stop_btn.SetName("Stop")
        self.stop_btn.Enable(False)
        self.save_btn = wx.Button(panel, label="&Save Audio…")
        self.save_btn.SetName("Save audio")
        self.save_btn.Enable(False)
        for b in (self.generate_btn, self.play_btn, self.stop_btn, self.save_btn):
            action_row.Add(b, 0, wx.RIGHT, 8)
        left.Add(action_row, 0, wx.ALL, 8)

        # Voice settings (the visible controls depend on the selected model)
        settings_box = wx.StaticBox(panel, label="Voice settings")
        sb_sizer = wx.StaticBoxSizer(settings_box, wx.VERTICAL)
        settings_parent = settings_box
        self.settings_sizer = sb_sizer
        self.setting_rows = {}
        self.stability = self._add_slider(
            settings_parent, sb_sizer, "Sta&bility", 50, "stability")
        self.v3_stability = self._add_choice(
            settings_parent, sb_sizer, "Sta&bility",
            [name for name, _, _ in V3_STABILITY_OPTIONS],
            1, "v3_stability")
        self.similarity = self._add_slider(
            settings_parent, sb_sizer, "S&imilarity boost", 75,
            "similarity_boost")
        self.style = self._add_slider(
            settings_parent, sb_sizer, "St&yle exaggeration", 0, "style")
        self.speed = self._add_slider(
            settings_parent, sb_sizer, "Speed adj&ustment", 100, "speed", 70, 120)
        self.speaker_boost = wx.CheckBox(
            settings_parent, label="Speaker b&oost")
        self.speaker_boost.SetValue(True)
        set_accessible_name(
            self.speaker_boost, "Speaker boost",
            SETTING_DESCRIPTIONS["use_speaker_boost"])
        speaker_row = wx.BoxSizer(wx.HORIZONTAL)
        speaker_row.Add(self.speaker_boost, 0)
        sb_sizer.Add(speaker_row, 0, wx.EXPAND | wx.ALL, 6)
        self.setting_rows["use_speaker_boost"] = speaker_row
        self.reset_settings_btn = wx.Button(
            settings_parent, label="&Reset Settings")
        set_accessible_name(
            self.reset_settings_btn,
            "Reset voice settings for the selected model",
            "Restores the documented defaults for the current model only.")
        sb_sizer.Add(self.reset_settings_btn, 0, wx.ALL, 6)
        outer.Add(left, 3, wx.EXPAND)

        # ---- Right column: settings + history ---- #
        right = wx.BoxSizer(wx.VERTICAL)
        right.Add(sb_sizer, 0, wx.EXPAND | wx.ALL, 8)
        hist_lbl = wx.StaticText(panel, label="&History:")
        right.Add(hist_lbl, 0, wx.LEFT | wx.RIGHT | wx.TOP, 8)
        self.history_list = wx.ListBox(panel, style=wx.LB_SINGLE)
        set_accessible_name(self.history_list, "History")
        right.Add(self.history_list, 1, wx.EXPAND | wx.ALL, 8)

        hist_btns = wx.BoxSizer(wx.HORIZONTAL)
        self.hist_play_btn = wx.Button(panel, label="P&lay Selected")
        self.hist_play_btn.SetName("Play selected history item")
        self.hist_load_btn = wx.Button(panel, label="Load to &Editor")
        self.hist_load_btn.SetName("Load history item to editor")
        self.hist_del_btn = wx.Button(panel, label="&Delete")
        self.hist_del_btn.SetName("Delete history item")
        for b in (self.hist_play_btn, self.hist_load_btn, self.hist_del_btn):
            hist_btns.Add(b, 0, wx.RIGHT, 6)
        right.Add(hist_btns, 0, wx.ALL, 8)

        outer.Add(right, 2, wx.EXPAND)

        panel.SetSizer(outer)

        # Bindings
        self.voice_btn.Bind(wx.EVT_BUTTON, self.on_choose_voice)
        self.model_choice.Bind(wx.EVT_CHOICE, self.on_model_changed)
        self.v3_stability.Bind(wx.EVT_CHOICE, self.on_v3_stability_changed)
        self.reset_settings_btn.Bind(wx.EVT_BUTTON, self.on_reset_settings)
        self.Bind(wx.EVT_CHAR_HOOK, self.on_char_hook)
        self.generate_btn.Bind(wx.EVT_BUTTON, self.on_generate)
        self.play_btn.Bind(wx.EVT_BUTTON, self.on_play_pause)
        self.stop_btn.Bind(wx.EVT_BUTTON, self.on_stop)
        self.save_btn.Bind(wx.EVT_BUTTON, self.on_save)
        self.text_ctrl.Bind(wx.EVT_TEXT, self.on_text_changed)
        self.history_list.Bind(wx.EVT_LISTBOX_DCLICK, self.on_hist_play)
        self.hist_play_btn.Bind(wx.EVT_BUTTON, self.on_hist_play)
        self.hist_load_btn.Bind(wx.EVT_BUTTON, self.on_hist_load)
        self.hist_del_btn.Bind(wx.EVT_BUTTON, self.on_hist_delete)

        self.configure_model_settings(self._default_model_info(), remember_current=False)

    def _add_slider(self, panel, sizer, label, default, key,
                    minimum=0, maximum=100):
        plain = label.replace("&", "")
        row = wx.BoxSizer(wx.HORIZONTAL)
        lbl = wx.StaticText(panel, label=label + ":", size=(150, -1))
        row.Add(lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        slider = wx.Slider(panel, value=default, minValue=minimum, maxValue=maximum,
                           style=wx.SL_HORIZONTAL | wx.SL_LABELS)
        # Wire the name into the MSAA layer so tabbing announces e.g.
        # "Stability, slider, 50" instead of just "slider".
        set_accessible_name(slider, plain, SETTING_DESCRIPTIONS[key])
        row.Add(slider, 1, wx.ALIGN_CENTER_VERTICAL)
        sizer.Add(row, 0, wx.EXPAND | wx.ALL, 6)
        self.setting_rows[key] = row
        return slider

    def _add_choice(self, panel, sizer, label, choices, default, key):
        plain = label.replace("&", "")
        row = wx.BoxSizer(wx.HORIZONTAL)
        lbl = wx.StaticText(panel, label=label + ":", size=(150, -1))
        row.Add(lbl, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        choice = wx.Choice(panel, choices=choices)
        choice.SetSelection(default)
        description = "Choose how expressive or consistent Eleven v3 should be."
        set_accessible_name(choice, plain, description)
        row.Add(choice, 1, wx.ALIGN_CENTER_VERTICAL)
        sizer.Add(row, 0, wx.EXPAND | wx.ALL, 6)
        self.setting_rows[key] = row
        return choice

    def _build_media(self):
        # Hidden audio backend. It still loads and plays while not shown.
        try:
            self.media = wx.media.MediaCtrl(
                self.panel, style=wx.SIMPLE_BORDER,
                szBackend=wx.media.MEDIABACKEND_WMP10)
        except Exception:
            self.media = wx.media.MediaCtrl(self.panel)
        self.media.Hide()
        self.pending_play = False
        self.media.Bind(wx.media.EVT_MEDIA_LOADED, self.on_media_loaded)
        self.media.Bind(wx.media.EVT_MEDIA_FINISHED, self.on_media_finished)
        self.media.Bind(wx.media.EVT_MEDIA_STOP, self.on_media_finished)

    def on_char_hook(self, evt):
        if (wx.Platform != "__WXMAC__"
                and evt.GetModifiers() == wx.MOD_ALT
                and evt.GetKeyCode() == ord("U")
                and self.speed.IsShownOnScreen()):
            self.speed.SetFocus()
            return
        evt.Skip()

    # -- Accessibility helper ------------------------------------------------ #

    def announce(self, message, focus_ctrl=None):
        """Update the status bar and optionally move focus so a screen reader
        speaks the new state."""
        self.SetStatusText(message)
        status_bar = self.GetStatusBar()
        if status_bar is not None:
            status_bar.SetName(message)
            status_bar.SetHelpText(message)
            try:
                wx.Accessible.NotifyEvent(
                    wx.ACC_EVENT_OBJECT_NAMECHANGE,
                    status_bar,
                    wx.OBJID_CLIENT,
                    wx.ACC_SELF,
                )
            except Exception:
                pass
        if focus_ctrl is not None:
            focus_ctrl.SetFocus()

    # -- API key ------------------------------------------------------------- #

    def prompt_api_key(self, first_run=False):
        if first_run:
            wx.MessageBox(
                "Welcome! To get started, enter your ElevenLabs API key.",
                APP_NAME, wx.OK | wx.ICON_INFORMATION)
        self.on_set_key(None)

    def on_set_key(self, _evt):
        current = self.config.get("api_key", "")
        dlg = ApiKeyDialog(self, current)
        if dlg.ShowModal() == wx.ID_OK:
            key = dlg.get_key()
            if key:
                self.config["api_key"] = key
                save_config(self.config)
                self.client = ElevenLabsClient(key)
                self.announce("API key saved. Loading voices…")
                self.refresh_voices_async()
                self.refresh_models_async()
        dlg.Destroy()

    def require_client(self):
        if not self.client or not self.client.api_key:
            self.announce("No API key set. Press Ctrl+K to add one.")
            wx.Bell()
            return False
        return True

    # -- Voices -------------------------------------------------------------- #

    def refresh_voices_async(self):
        if not self.require_client():
            return
        self.announce("Loading voices…")

        def work():
            try:
                voices = self.client.list_voices()
                wx.CallAfter(self.on_voices_loaded, voices)
            except ElevenLabsError as exc:
                wx.CallAfter(self.on_error, f"Could not load voices. {exc}")

        threading.Thread(target=work, daemon=True).start()

    def on_voices_loaded(self, voices):
        self.voices = voices
        # Auto-select a remembered or first voice.
        want = getattr(self, "_pending_voice_id", None) or self.config.get("last_voice_id")
        chosen = None
        if want:
            chosen = next((v for v in voices if v.get("voice_id") == want), None)
        if not chosen and voices:
            chosen = voices[0]
        if chosen:
            self.set_current_voice(chosen)
        self.announce(f"{len(voices)} voices loaded.")

    def refresh_models_async(self):
        if not self.require_client():
            return

        def work():
            try:
                models = self.client.list_models()
                wx.CallAfter(self.on_models_loaded, models)
            except ElevenLabsError:
                pass  # Non-fatal; keep the default model.

        threading.Thread(target=work, daemon=True).start()

    def on_models_loaded(self, models):
        tts_models = [m for m in models if m.get("can_do_text_to_speech", True)]
        if not tts_models:
            return
        if self.active_model_id:
            previous = self.model_by_id(self.active_model_id)
            self.model_settings[self.active_model_id] = (
                self._read_setting_controls(previous))
        self.models = tts_models
        labels = [m.get("name", m.get("model_id", "?")) for m in tts_models]
        self.model_choice.Set(labels)
        # Select the previous or default model.
        want = self.config.get("last_model_id", DEFAULT_MODEL)
        idx = next((i for i, m in enumerate(tts_models)
                    if m.get("model_id") == want), 0)
        self.model_choice.SetSelection(idx)
        self.configure_model_settings(tts_models[idx], remember_current=False)

    def _default_model_info(self):
        return {
            "model_id": DEFAULT_MODEL,
            "name": "Eleven Multilingual v2",
            "can_use_style": True,
            "can_use_speaker_boost": True,
        }

    def model_by_id(self, model_id):
        return next((m for m in self.models
                     if m.get("model_id") == model_id),
                    self._default_model_info())

    def selected_model(self):
        if self.models:
            idx = self.model_choice.GetSelection()
            if 0 <= idx < len(self.models):
                return self.models[idx]
        return self._default_model_info()

    def selected_model_id(self):
        return self.selected_model().get("model_id", DEFAULT_MODEL)

    def _read_setting_controls(self, model):
        capabilities = model_setting_capabilities(model)
        settings = {}
        if capabilities["v3_stability"]:
            idx = self.v3_stability.GetSelection()
            if idx == wx.NOT_FOUND:
                idx = 1
            settings["stability"] = V3_STABILITY_OPTIONS[idx][1]
        else:
            settings["stability"] = self.stability.GetValue() / 100.0
        if capabilities["similarity_boost"]:
            settings["similarity_boost"] = self.similarity.GetValue() / 100.0
        if capabilities["style"]:
            settings["style"] = self.style.GetValue() / 100.0
        if capabilities["use_speaker_boost"]:
            settings["use_speaker_boost"] = self.speaker_boost.GetValue()
        if capabilities["speed"]:
            settings["speed"] = self.speed.GetValue() / 100.0
        return settings

    def _write_setting_controls(self, model, settings):
        capabilities = model_setting_capabilities(model)
        stability = settings.get("stability", DEFAULT_VOICE_SETTINGS["stability"])
        if capabilities["v3_stability"]:
            idx = min(range(len(V3_STABILITY_OPTIONS)),
                      key=lambda i: abs(V3_STABILITY_OPTIONS[i][1] - stability))
            self.v3_stability.SetSelection(idx)
            set_accessible_description(
                self.v3_stability, V3_STABILITY_OPTIONS[idx][2])
        else:
            self.stability.SetValue(round(stability * 100))
        self.similarity.SetValue(round(settings.get(
            "similarity_boost", DEFAULT_VOICE_SETTINGS["similarity_boost"]) * 100))
        self.style.SetValue(round(settings.get(
            "style", DEFAULT_VOICE_SETTINGS["style"]) * 100))
        self.speaker_boost.SetValue(settings.get(
            "use_speaker_boost", DEFAULT_VOICE_SETTINGS["use_speaker_boost"]))
        self.speed.SetValue(round(settings.get(
            "speed", DEFAULT_VOICE_SETTINGS["speed"]) * 100))

    def configure_model_settings(self, model, remember_current=True, announce=False):
        if remember_current and self.active_model_id:
            previous = self.model_by_id(self.active_model_id)
            self.model_settings[self.active_model_id] = self._read_setting_controls(previous)

        model_id = model.get("model_id", DEFAULT_MODEL)
        capabilities = model_setting_capabilities(model)
        settings = self.model_settings.get(
            model_id, default_voice_settings_for_model(model))
        self._write_setting_controls(model, settings)
        for key, row in self.setting_rows.items():
            visible = capabilities.get(key, False)
            if key == "stability" and capabilities["v3_stability"]:
                visible = False
            self.settings_sizer.Show(row, visible, recursive=True)
        self.active_model_id = model_id
        self.settings_sizer.Layout()
        self.panel.Layout()

        if announce:
            visible = []
            if capabilities["v3_stability"]:
                visible.append("stability profile")
            else:
                visible.extend(("stability", "similarity", "speed"))
                if capabilities["style"]:
                    visible.append("style")
                if capabilities["use_speaker_boost"]:
                    visible.append("speaker boost")
            name = model.get("name", model_id)
            self.announce(
                f"Model set to {name}. Available settings: {', '.join(visible)}.")

    def on_model_changed(self, evt):
        self.configure_model_settings(
            self.selected_model(), remember_current=True, announce=True)
        evt.Skip()

    def on_v3_stability_changed(self, evt):
        idx = self.v3_stability.GetSelection()
        if idx != wx.NOT_FOUND:
            name, _value, description = V3_STABILITY_OPTIONS[idx]
            set_accessible_description(self.v3_stability, description)
            self.announce(f"Stability {name}. {description}")
        evt.Skip()

    def on_reset_settings(self, _evt):
        model = self.selected_model()
        model_id = model.get("model_id", DEFAULT_MODEL)
        defaults = default_voice_settings_for_model(model)
        self.model_settings[model_id] = defaults
        self._write_setting_controls(model, defaults)
        name = model.get("name", model_id)
        self.announce(f"Voice settings reset for {name}.")

    def on_choose_voice(self, _evt):
        if not self.voices:
            if self.require_client():
                self.refresh_voices_async()
                self.announce("Fetching voices, please try again in a moment.")
            return
        sel_id = self.current_voice.get("voice_id") if self.current_voice else None
        dlg = VoicePickerDialog(self, self.voices, sel_id)
        if dlg.ShowModal() == wx.ID_OK and dlg.selected_voice:
            self.set_current_voice(dlg.selected_voice)
        dlg.Destroy()

    def set_current_voice(self, voice):
        self.current_voice = voice
        name = voice.get("name", "Unknown")
        cat = voice.get("category", "")
        label = f"Voice: {name}"
        if cat:
            label += f" ({cat})"
        self.voice_label.SetLabel(label)
        self.config["last_voice_id"] = voice.get("voice_id")
        save_config(self.config)
        self.announce(f"Voice set to {name}.")

    # -- Generation ---------------------------------------------------------- #

    def current_voice_settings(self):
        model = self.selected_model()
        return voice_settings_payload(model, self._read_setting_controls(model))

    def on_generate(self, _evt):
        if not self.require_client():
            return
        if not self.current_voice:
            self.announce("Choose a voice first. Press Ctrl+Shift+V.")
            wx.Bell()
            return
        text = self.text_ctrl.GetValue().strip()
        if not text:
            self.announce("Type some text to speak first.")
            self.text_ctrl.SetFocus()
            wx.Bell()
            return
        if self.busy:
            wx.Bell()
            return

        self.set_busy(True)
        self.announce("Generating speech…")
        voice_id = self.current_voice.get("voice_id")
        voice_name = self.current_voice.get("name", "voice")
        model_id = self.selected_model_id()
        settings = self.current_voice_settings()

        def work():
            try:
                audio = self.client.text_to_speech(
                    voice_id, text, model_id, settings)
                wx.CallAfter(self.on_generated, audio, text, voice_id,
                             voice_name, model_id)
            except ElevenLabsError as exc:
                wx.CallAfter(self.on_error, f"Generation failed. {exc}")

        threading.Thread(target=work, daemon=True).start()

    def on_generated(self, audio, text, voice_id, voice_name, model_id):
        self.set_busy(False)
        self.current_audio_bytes = audio

        # Persist audio to the history folder.
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        fname = f"tts-{stamp}.mp3"
        fpath = os.path.join(AUDIO_DIR, fname)
        try:
            with open(fpath, "wb") as fh:
                fh.write(audio)
        except OSError:
            fpath = None

        entry = {
            "id": stamp,
            "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
            "text": text,
            "voice_id": voice_id,
            "voice_name": voice_name,
            "model_id": model_id,
            "audio_path": fpath,
        }
        self.history.insert(0, entry)
        self.history = self.history[:MAX_HISTORY]
        save_history(self.history)
        self.config["last_model_id"] = model_id
        save_config(self.config)
        self.refresh_history_list()

        self.play_btn.Enable(True)
        self.save_btn.Enable(True)
        self.announce(
            f"Speech ready with {voice_name}. Press Ctrl+P to play, "
            f"Ctrl+S to save.", self.play_btn)
        # Auto-play the fresh result.
        self.play_bytes(audio)

    # -- Playback ------------------------------------------------------------ #

    def play_bytes(self, audio_bytes):
        """Write bytes to a temp file and load into the media control."""
        try:
            if self.temp_audio_path and os.path.exists(self.temp_audio_path):
                try:
                    os.remove(self.temp_audio_path)
                except OSError:
                    pass
            fd, path = tempfile.mkstemp(suffix=".mp3")
            with os.fdopen(fd, "wb") as fh:
                fh.write(audio_bytes)
            self.temp_audio_path = path
            self.load_and_play(path)
        except OSError as exc:
            self.on_error(f"Could not prepare audio for playback. {exc}")

    def load_and_play(self, path):
        self.pending_play = True
        if not self.media.Load(path):
            self.on_error("The media backend could not load the audio file.")
            self.pending_play = False

    def on_media_loaded(self, _evt):
        if self.pending_play:
            self.pending_play = False
            self.media.Play()
            self.play_btn.SetLabel("&Pause")
            self.play_btn.Enable(True)
            self.stop_btn.Enable(True)
            self.SetStatusText("Playing…")

    def on_media_finished(self, _evt):
        self.play_btn.SetLabel("&Play")
        self.stop_btn.Enable(False)
        self.SetStatusText("Playback finished.")

    def on_play_pause(self, _evt):
        state = self.media.GetState()
        if state == wx.media.MEDIASTATE_PLAYING:
            self.media.Pause()
            self.play_btn.SetLabel("&Play")
            self.announce("Paused.")
        elif state == wx.media.MEDIASTATE_PAUSED:
            self.media.Play()
            self.play_btn.SetLabel("&Pause")
            self.stop_btn.Enable(True)
            self.announce("Playing…")
        else:
            # Stopped: replay current audio if we have it.
            if self.temp_audio_path and os.path.exists(self.temp_audio_path):
                self.load_and_play(self.temp_audio_path)
            elif self.current_audio_bytes:
                self.play_bytes(self.current_audio_bytes)
            else:
                wx.Bell()

    def on_stop(self, _evt):
        self.media.Stop()
        self.play_btn.SetLabel("&Play")
        self.stop_btn.Enable(False)
        self.announce("Stopped.")

    # -- Saving -------------------------------------------------------------- #

    def on_save(self, _evt):
        if not self.current_audio_bytes:
            self.announce("Nothing to save yet. Generate speech first.")
            wx.Bell()
            return
        # Suggest a filename from the first words of the text.
        text = self.text_ctrl.GetValue().strip()
        words = "_".join(text.split()[:5]) or "speech"
        safe = "".join(c for c in words if c.isalnum() or c in "_-")[:40]
        stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
        default_name = f"{safe or 'speech'}-{stamp}.mp3"

        with wx.FileDialog(
                self, "Save audio as", wildcard="MP3 files (*.mp3)|*.mp3",
                defaultFile=default_name,
                style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dlg:
            if dlg.ShowModal() == wx.ID_CANCEL:
                return
            path = dlg.GetPath()
        try:
            with open(path, "wb") as fh:
                fh.write(self.current_audio_bytes)
            self.announce(f"Saved to {path}")
        except OSError as exc:
            self.on_error(f"Could not save file. {exc}")

    # -- History ------------------------------------------------------------- #

    def refresh_history_list(self):
        self.history_list.Clear()
        for e in self.history:
            ts = e.get("timestamp", "")[:16].replace("T", " ")
            snippet = (e.get("text", "") or "").replace("\n", " ")
            if len(snippet) > 50:
                snippet = snippet[:50] + "…"
            self.history_list.Append(f"{ts} · {e.get('voice_name', '?')} · {snippet}")

    def selected_history(self):
        idx = self.history_list.GetSelection()
        if idx == wx.NOT_FOUND or idx >= len(self.history):
            return None, None
        return idx, self.history[idx]

    def on_hist_play(self, _evt):
        idx, entry = self.selected_history()
        if not entry:
            self.announce("Select a history item first.")
            wx.Bell()
            return
        path = entry.get("audio_path")
        if path and os.path.exists(path):
            with open(path, "rb") as fh:
                self.current_audio_bytes = fh.read()
            self.play_btn.Enable(True)
            self.save_btn.Enable(True)
            self.announce(f"Playing history item from {entry.get('voice_name', '?')}.")
            self.load_and_play(path)
        else:
            self.announce("The audio file for this item is missing.")
            wx.Bell()

    def on_hist_load(self, _evt):
        idx, entry = self.selected_history()
        if not entry:
            self.announce("Select a history item first.")
            wx.Bell()
            return
        self.text_ctrl.SetValue(entry.get("text", ""))
        # Re-select the voice if we still have it.
        vid = entry.get("voice_id")
        voice = next((v for v in self.voices if v.get("voice_id") == vid), None)
        if voice:
            self.set_current_voice(voice)
        self.announce("History item loaded into the editor.", self.text_ctrl)

    def on_hist_delete(self, _evt):
        idx, entry = self.selected_history()
        if not entry:
            self.announce("Select a history item first.")
            wx.Bell()
            return
        # Remove the cached audio file too.
        path = entry.get("audio_path")
        if path and os.path.exists(path):
            try:
                os.remove(path)
            except OSError:
                pass
        del self.history[idx]
        save_history(self.history)
        self.refresh_history_list()
        self.announce("History item deleted.", self.history_list)

    # -- Misc events --------------------------------------------------------- #

    def on_text_changed(self, _evt):
        n = len(self.text_ctrl.GetValue())
        self.char_label.SetLabel(f"{n} characters")

    def set_busy(self, busy):
        self.busy = busy
        self.generate_btn.Enable(not busy)
        self.generate_btn.SetLabel("Generating…" if busy else "&Generate Speech")

    def on_error(self, message):
        self.set_busy(False)
        self.announce(message)
        wx.MessageBox(message, APP_NAME, wx.OK | wx.ICON_ERROR)

    def on_shortcuts(self, _evt):
        text = (
            "Keyboard shortcuts:\n\n"
            "Ctrl+K\tSet API key\n"
            "Ctrl+Shift+V\tChoose voice\n"
            "Ctrl+R\tRefresh voice list\n"
            "Ctrl+G\tGenerate speech\n"
            "Ctrl+P\tPlay / Pause\n"
            "Ctrl+.\tStop\n"
            "Ctrl+S\tSave audio as…\n"
            "F1\tThis help\n"
            "Tab / Shift+Tab\tMove between controls\n\n"
            "Every control also has an underlined access key (Alt+letter)."
        )
        wx.MessageBox(text, "Keyboard Shortcuts", wx.OK | wx.ICON_INFORMATION)

    def on_about(self, _evt):
        wx.MessageBox(
            f"{APP_NAME}\n\n"
            "An accessible ElevenLabs text-to-speech client built with wxPython.\n"
            "Keyboard-first and screen-reader friendly.\n\n"
            "Your API key is stored locally in:\n"
            f"{CONFIG_PATH}",
            "About " + APP_NAME, wx.OK | wx.ICON_INFORMATION)


# --------------------------------------------------------------------------- #
#  Entry point
# --------------------------------------------------------------------------- #

def main():
    app = wx.App(False)
    MainFrame()
    app.MainLoop()


if __name__ == "__main__":
    main()
