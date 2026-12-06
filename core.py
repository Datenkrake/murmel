"""Shared dictation core: config, recording, transcription, typing."""
import collections
import io
import json
import logging
import logging.handlers
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path

import numpy as np
import requests

IS_LINUX = sys.platform.startswith("linux")

# The name people see: window titles, the tray, notifications, the installers.
# Files, folders, the executable and the package keep "dictate", so updates
# and existing settings carry on.
APP_NAME = "Murmel"

# Headless use (the dictate server on a VPS, the tests): pynput's X backend
# refuses to import without a display, and PortAudio is not installed where
# nobody records. Neither is needed there.
if IS_LINUX and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
    os.environ.setdefault("PYNPUT_BACKEND", "dummy")
from pynput import keyboard
try:
    import sounddevice as sd
except (ImportError, OSError):   # not installed on a server, or "PortAudio library not found"
    sd = None

from i18n import tr

SAMPLE_RATE = 16000
CHANNELS = 1

PROVIDERS = {
    "groq": {
        "label":         "Groq",
        "url":           "https://api.groq.com/openai/v1/audio/transcriptions",
        "models_url":    "https://api.groq.com/openai/v1/models",
        "key_field":     "api_key",
        "key_prefix":    "gsk_",
        "default_model": "whisper-large-v3-turbo",
        "models": [
            ("whisper-large-v3-turbo (fastest)",   "whisper-large-v3-turbo"),
            ("whisper-large-v3 (most accurate)",    "whisper-large-v3"),
        ],
        "is_local":      False,
    },
    "openai": {
        "label":         "OpenAI",
        "url":           "https://api.openai.com/v1/audio/transcriptions",
        "models_url":    "https://api.openai.com/v1/models",
        "key_field":     "openai_api_key",
        "key_prefix":    "sk-",
        "default_model": "gpt-4o-mini-transcribe",
        "models": [
            ("gpt-4o-mini-transcribe (fast · cheap)", "gpt-4o-mini-transcribe"),
            ("gpt-4o-transcribe (best quality)",      "gpt-4o-transcribe"),
            ("whisper-1 (classic)",                   "whisper-1"),
        ],
        "is_local":      False,
    },
    "parakeet_local": {
        "label":         "Local (Parakeet, CPU offline)",
        "url":           None,
        "models_url":    None,
        "key_field":     None,
        "key_prefix":    None,
        "default_model": "parakeet-primeline-int8",
        "models": [("parakeet-primeline (German, int8)", "parakeet-primeline-int8"),
                   ("Parakeet v3 (25 languages: English, Polish, French … int8)", "parakeet-tdt-0.6b-v3-int8")],
        "is_local":      True,
    },
}

# A fresh install starts on the offline model: no key, no network, nothing
# leaves the machine. DEFAULT_PROVIDER stays Groq for the fallbacks and for
# configs from before providers existed, which were Groq-only (load_config).
FRESH_PROVIDER   = "parakeet_local"
DEFAULT_PROVIDER = "groq"
DEFAULT_MODEL    = PROVIDERS[DEFAULT_PROVIDER]["default_model"]
GROQ_URL         = PROVIDERS["groq"]["url"]
GROQ_MODELS_URL  = PROVIDERS["groq"]["models_url"]

CONFIG_DIR = Path.home() / ".config" / "dictate"
STATE_DIR = Path.home() / ".local" / "state" / "dictate"
DATA_DIR = Path.home() / ".local" / "share" / "dictate"
CONFIG_PATH = CONFIG_DIR / "config.json"
LOG_PATH = STATE_DIR / "dictate.log"

log = logging.getLogger("dictate")


def setup_logging():
    """Every recording leaves one line in LOG_PATH, so a dictation that went
    nowhere can be traced afterwards. Never logs transcribed text."""
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    h = logging.handlers.RotatingFileHandler(LOG_PATH, maxBytes=1_000_000, backupCount=2)
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(h)
    # DICTATE_DEBUG=1 adds debug lines, e.g. the window context read at each
    # hotkey press (program, title, length of the marked text).
    log.setLevel(logging.DEBUG if os.environ.get("DICTATE_DEBUG") == "1" else logging.INFO)

# Sentinel for the Copilot key, like the ("mouse", ...) tuples below: it has
# no pynput equivalent and only the evdev listener can deliver it.
COPILOT_KEY = ("key", "copilot")
# Sentinel for the microphone key of Keychron keyboards (K8 Pro and others),
# which the firmware sends as the macro Super+C; evdev only, like the Copilot key.
MIC_KEY = ("key", "mic")


def _keys(*names):
    """The pynput keys of these names that this platform has. macOS has no
    Pause, Scroll Lock or Insert key: there the set is empty instead of the
    import failing, and the key is not offered (KEY_MAP below)."""
    return {getattr(keyboard.Key, n) for n in names if hasattr(keyboard.Key, n)}


KEY_MAP = {f"f{i}": {getattr(keyboard.Key, f"f{i}")} for i in range(1, 13)}
KEY_MAP.update({
    "pause":       _keys("pause"),
    "scroll_lock": _keys("scroll_lock"),
    "insert":      _keys("insert"),
    "home":        {keyboard.Key.home},
    "end":         {keyboard.Key.end},
    "page_up":     {keyboard.Key.page_up},
    "page_down":   {keyboard.Key.page_down},
    "caps_lock":   {keyboard.Key.caps_lock},
    "ctrl":        {keyboard.Key.ctrl, keyboard.Key.ctrl_l, keyboard.Key.ctrl_r},
    "ctrl_l":      {keyboard.Key.ctrl_l},
    "ctrl_r":      {keyboard.Key.ctrl_r},
    "alt":         {keyboard.Key.alt, keyboard.Key.alt_l, keyboard.Key.alt_r},
    "alt_l":       {keyboard.Key.alt_l},
    "alt_r":       {keyboard.Key.alt_r, keyboard.Key.alt_gr},
    "shift":       {keyboard.Key.shift, keyboard.Key.shift_l, keyboard.Key.shift_r},
    "super":       {keyboard.Key.cmd, keyboard.Key.cmd_l, keyboard.Key.cmd_r},
    # Mouse-side buttons. Sentinels are tuples: evdev_listener emits the
    # Linux button names, the pynput mouse listener (Windows, macOS, X11)
    # emits ("mouse", "x1") / ("mouse", "x2") for the two thumb buttons
    # Windows calls XBUTTON1 (back) and XBUTTON2 (forward). Logitech's
    # BTN_SIDE/BTN_EXTRA are the same two physical buttons, so both names
    # accept them. mouse_task has no pynput equivalent.
    "mouse_back":    {("mouse", "back"),    ("mouse", "x1")},
    "mouse_forward": {("mouse", "forward"), ("mouse", "x2")},
    "mouse_side":    {("mouse", "side"),    ("mouse", "x1")},
    "mouse_extra":   {("mouse", "extra"),   ("mouse", "x2")},
    "mouse_task":    {("mouse", "task")},
    # The Microsoft Copilot key. Standards-compliant keyboards send
    # KEY_ASSISTANT; HP laptops send the firmware macro Super+Shift+F23. The
    # evdev listener reports both as this one sentinel (see evdev_listener).
    "copilot":       {COPILOT_KEY},
    # The microphone key of Keychron keyboards: the firmware macro Super+C.
    "mic_key":       {MIC_KEY},
})
# A key this platform does not have is not offered as a hotkey.
KEY_MAP = {name: keys for name, keys in KEY_MAP.items() if keys}

# Hotkeys the pynput backend (everything but Linux-evdev) cannot deliver.
EVDEV_ONLY_KEYS = {"mouse_task", "copilot", "mic_key"}

DEFAULT_CONFIG = {
    "provider":              FRESH_PROVIDER,
    "api_key":               "",   # Groq key (kept name for backward compat)
    "openai_api_key":        "",   # OpenAI key
    "mode":                  "ptt",    # hold (ptt) or toggle, for every hotkey without its own in key_modes
    "key_modes":             {},       # hotkey name -> "ptt" | "toggle"; Caps Lock toggles unless set here
    "key":                   "ctrl",   # hold Ctrl (either one); shortcuts with it cancel
    "extra_keys":            [],       # more hotkeys that do the same (up to MAX_HOTKEYS in all), e.g.
                                       # the Keychron mic key next to a key every keyboard has
    "model":                 PROVIDERS[FRESH_PROVIDER]["default_model"],
    "threshold":             2.0,   # seconds; a shorter hold is discarded
    # A held (push-to-talk) hotkey records at once but ducks the other sound
    # only once it has been down this long alone: a shortcut with it (Alt+Tab)
    # never ducks. 0 = duck at once. Edits to config.json apply at the next press.
    "duck_delay_ms":         200,
    # Ducked sound glides down over duck_fade_ms and back up after the take
    # over duck_fade_up_ms, instead of jumping. 0 = at once.
    "duck_fade_ms":          300,
    "duck_fade_up_ms":       500,
    "output_method":         "paste",  # how the text reaches the window: paste | type (key presses)
    "trailing_space":        True,  # a space after each dictation, so the next one does not stick to it
    "pill":                  "bottom",  # the animated pill while dictating: bottom | top | off
    "duck":                  "lower",   # other sound while dictating: off | lower | mute (duck.py)
    "duck_to":               20,    # "lower": the % of its own volume each stream on this computer keeps
    "echo_cancel":           False,     # take the computer's own sound out of the mic (echo.py)
    # Other programs' microphones (a web meeting) muted while you record (mute.py):
    # both | dictation | assistant | off. Edits to config.json apply at the next press.
    "mute_mics":             "both",
    # Music Assistant: its players are ducked too (duck.py). Empty: not used.
    "music_assistant_url":   "",
    "music_assistant_token": "",
    # Per speaker (player id): {"name", "mode": off | duck | cancel}; "room"
    # is the one you are in, the only one Murmel acts on (room.py).
    "rooms":                 {},
    # Music Assistant players that play on this computer, not rooms:
    # {player id: {"name": ..., "here": bool}}, as found or set in Settings.
    "players_here":          {},
    "room":                  "",
    "local_stt_num_threads": 4,    # sherpa-onnx CPU thread count for parakeet_local
    "ui_language":           "auto",   # auto (system) | en | de
    # Names and terms, one per line. Cloud providers get them as the Whisper
    # prompt; "Wrong -> Right" lines are replaced in every transcript, also
    # offline (see parse_vocabulary).
    "vocabulary":            "",
    "tray_hint_shown":       False,    # the "keeps running in the background" notice came once
    # Local history of the dictations (history.py): days to keep them,
    # 0 = store nothing, -1 = keep everything.
    "history_days":          30,
    # Optional single keys from KEY_MAP that insert or copy the last
    # dictation again; "" = none.
    "paste_last_key":        "",
    "copy_last_key":         "",
    # Hotkeys that dictate like the others, but open a window to confirm or
    # correct what was heard; Enter learns it (learn_vocabulary). Up to
    # MAX_LEARN_KEYS, for keyboards with different keys.
    "learn_keys":            [],
    # Keys that talk to the assistant in Krake's conversation window instead
    # of typing (assistant.py): held, they record like a hotkey and the text
    # goes into the window's message field. Up to MAX_ASSISTANT_KEYS, for
    # keyboards with different keys. None by default: they need Krake.
    "assistant_keys":        [],
    "assistant_send":        False,    # send the text at once instead of leaving it to check
    # A modifier as the assistant key (Super) let go alone sooner than this
    # is a tap: it opens or closes Krake's search bar (Alt+Space), and no take
    # starts before it (the preroll keeps the first words). 0 = no tap.
    "assistant_tap_ms":      300,
    "hotword_bonus":         {},       # learned phrase -> the bonus its samples needed (local_stt)
    # Days to keep the takes of learned words (WORDS_DIR): 0 none, -1 forever.
    "word_samples_days":     0,
}


def provider_url(cfg, p):
    """Endpoint URL for an HTTP provider; the Dictate server's comes from the config."""
    if p.get("url_field"):
        base = (cfg.get(p["url_field"]) or "").strip().rstrip("/")
        if base:
            return base + "/v1/audio/transcriptions"
    return p["url"]


def provider_key(cfg):
    """Return a truthy value iff the selected provider is ready to use.

    HTTP providers need an API key. The local provider is 'ready' when the
    ONNX model files have been downloaded — no key, no network.
    """
    provider = cfg.get("provider", DEFAULT_PROVIDER)
    p = PROVIDERS.get(provider, PROVIDERS[DEFAULT_PROVIDER])
    if p.get("is_local"):
        try:
            import local_stt
            return "installed" if local_stt.model_installed(cfg.get("model") or p["default_model"]) else ""
        except ImportError:
            return ""
    return cfg.get(p["key_field"], "")


MAX_HOTKEYS = 5   # the main hotkey and up to four more


def hotkeys(cfg) -> list:
    """The names of every hotkey that starts a dictation: "key" first, then
    "extra_keys"; unknown, empty and repeated names left out, at most MAX_HOTKEYS."""
    out = []
    for name in [cfg.get("key")] + list(cfg.get("extra_keys") or []):
        if name and name in KEY_MAP and name not in out:
            out.append(name)
    return out[:MAX_HOTKEYS]


MAX_LEARN_KEYS = 3


def learn_keys(cfg) -> list:
    """The names of the learn keys: known, not a dictation hotkey, no repeats,
    at most MAX_LEARN_KEYS."""
    taken = hotkeys(cfg)
    out = []
    for name in cfg.get("learn_keys") or []:
        if name and name in KEY_MAP and name not in out and name not in taken:
            out.append(name)
    return out[:MAX_LEARN_KEYS]


MAX_ASSISTANT_KEYS = 3


def assistant_keys(cfg) -> list:
    """The names of the assistant keys: known, no repeats, at most
    MAX_ASSISTANT_KEYS, and none that shares a key with a dictation hotkey
    or a learn key ("alt_r" next to "alt"): those win."""
    taken = set().union(*(KEY_MAP[n] for n in hotkeys(cfg) + learn_keys(cfg)))
    out = []
    for name in cfg.get("assistant_keys") or []:
        if name and name in KEY_MAP and name not in out and not KEY_MAP[name] & taken:
            out.append(name)
    return out[:MAX_ASSISTANT_KEYS]


# At most the preroll (PREROLL_SECONDS): a take that starts once the tap is
# over still has the words from the press on.
ASSISTANT_TAP_MAX_MS = 500


def assistant_tap(cfg) -> float:
    """Seconds within which a modifier assistant key let go alone is a tap
    (assistant_tap_ms); 0: no tap."""
    return _seconds(cfg, "assistant_tap_ms", ASSISTANT_TAP_MAX_MS)


KEY_MODES = ("ptt", "toggle")


def key_mode(cfg, name) -> str:
    """How a hotkey works: "ptt" (hold while speaking) or "toggle" (tap to
    start, tap to stop). Its own choice in "key_modes"; without one Caps Lock
    toggles (its light stays on, so it shows the recording) and every other
    key follows "mode"."""
    m = (cfg.get("key_modes") or {}).get(name)
    if m in KEY_MODES:
        return m
    if name == "caps_lock":
        return "toggle"
    return "toggle" if cfg.get("mode") == "toggle" else "ptt"


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            saved = json.loads(CONFIG_PATH.read_text())
            if "provider" not in saved:
                # A config from before providers existed was Groq-only. Keep it
                # there instead of switching to a model that was never downloaded.
                saved["provider"] = DEFAULT_PROVIDER
                saved.setdefault("model", DEFAULT_MODEL)
            # A provider that no longer exists (the Dictate server was removed)
            # falls back to the offline model.
            if saved["provider"] not in PROVIDERS:
                saved["provider"] = FRESH_PROVIDER
                saved["model"] = PROVIDERS[FRESH_PROVIDER]["default_model"]
            # One second hotkey ("key2") became a list of them.
            if "key2" in saved:
                k2 = saved.pop("key2")
                if k2 and "extra_keys" not in saved:
                    saved["extra_keys"] = [k2]
            # One learn key became a list of them.
            if "learn_key" in saved:
                lk = saved.pop("learn_key")
                if lk and "learn_keys" not in saved:
                    saved["learn_keys"] = [lk]
            # The word list used to belong to the polish only; it now serves
            # every provider, so it moved out of the polish_ namespace.
            if "vocabulary" not in saved and saved.get("polish_vocabulary"):
                saved["vocabulary"] = saved["polish_vocabulary"]
            saved.pop("polish_vocabulary", None)
            _migrate(saved)
            cfg.update(saved)
        except Exception:
            pass
    return cfg


DUCK_DELAY_MAX_MS = 1000
DUCK_FADE_MAX_MS = 3000
# Settings a hand edit of config.json changes while Murmel runs (reread_settings).
LIVE_SETTINGS = ("duck_delay_ms", "duck_fade_ms", "duck_fade_up_ms", "assistant_send", "assistant_tap_ms",
                 "mute_mics")


def _migrate(saved):
    """Settings renamed since: hold_delay_ms (which held back the whole take)
    became duck_delay_ms (which holds back only the ducking)."""
    if "hold_delay_ms" in saved:
        saved.setdefault("duck_delay_ms", saved.pop("hold_delay_ms"))


def _seconds(cfg, name, max_ms) -> float:
    """A setting in ms, as seconds within 0..max_ms; no number gives the default."""
    try:
        ms = float(cfg.get(name, DEFAULT_CONFIG[name]))
    except (TypeError, ValueError):
        ms = DEFAULT_CONFIG[name]
    if ms != ms:   # NaN
        ms = DEFAULT_CONFIG[name]
    return min(max(ms, 0.0), max_ms) / 1000.0


def duck_delay(cfg) -> float:
    """Seconds a held hotkey must be down alone before the other sound is
    ducked (duck_delay_ms)."""
    return _seconds(cfg, "duck_delay_ms", DUCK_DELAY_MAX_MS)


def duck_fade(cfg) -> tuple:
    """Seconds the ducked sound takes to go down and to come back up
    (duck_fade_ms, duck_fade_up_ms)."""
    return (_seconds(cfg, "duck_fade_ms", DUCK_FADE_MAX_MS),
            _seconds(cfg, "duck_fade_up_ms", DUCK_FADE_MAX_MS))


_config_seen = {}   # path -> mtime of config.json when reread_settings last looked


def reread_settings(cfg, names, path=None) -> bool:
    """Take `names` from config.json into `cfg` if the file changed since the
    last look, so a hand edit applies without a restart. Only these keys: the
    others need what Settings does when it saves. True if a value changed."""
    path = path or CONFIG_PATH
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return False
    if _config_seen.get(str(path)) == mtime:
        return False
    _config_seen[str(path)] = mtime
    try:
        saved = json.loads(path.read_text())
    except (OSError, ValueError):
        return False
    if not isinstance(saved, dict):
        return False
    _migrate(saved)
    changed = False
    for name in names:
        if name in saved and saved[name] != cfg.get(name):
            log.info("setting %s: %r -> %r (config.json)", name, cfg.get(name), saved[name])
            cfg[name] = saved[name]
            changed = True
    return changed


# The fields that hold Murmel's keys. Krake's Keys window writes them into
# config.json while Murmel runs (and sends reload-keys); a save for anything
# else takes them from the file, so it never puts back keys Murmel did not set.
KEY_FIELDS = ("key", "extra_keys", "assistant_keys", "learn_keys", "paste_last_key", "copy_last_key")


def read_fields(names, path=None) -> dict:
    """The fields of `names` that config.json has, as it has them; {} when
    the file is missing or no JSON object."""
    path = path or CONFIG_PATH
    try:
        saved = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(saved, dict):
        return {}
    return {name: saved[name] for name in names if name in saved}


def save_config(cfg):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2))
    try:
        CONFIG_PATH.chmod(0o600)
    except Exception:
        pass


def notify(msg, urgency="normal", timeout_ms=1500):
    # Desktops (Cinnamon, GNOME, KDE) keep a "critical" notification on
    # screen until it is clicked away and ignore the timeout. Every message
    # here is meant to vanish on its own, so an error goes out as a normal
    # notification that only looks like one, by its icon.
    cmd = ["notify-send", "-u", "low" if urgency == "low" else "normal", "-t", str(timeout_ms)]
    if urgency == "critical":
        cmd += ["-i", "dialog-error"]
    try:
        subprocess.run(cmd + [APP_NAME, msg], check=False)
    except FileNotFoundError:
        pass


# ---------------------------------------------------------------------------
# Getting the text into the focused window.
#
# Two ways, chosen in the main window (config "output_method"):
#   paste  — the text goes onto the clipboard, one paste shortcut is sent, the
#            previous clipboard content is restored. One key press instead of
#            one per character, so long dictations arrive at once, also in
#            terminals that handle each fake key press on its own (issue #14).
#   type   — one key press per character (xdotool / ydotool / pynput).
# Pasting is possible on X11; elsewhere (Wayland) the text is typed and the
# user is told once.

OUTPUT_METHODS = ("paste", "type")

# X11: the paste shortcut depends on the window. Terminals take Ctrl+Shift+V,
# xterm and its relatives Shift+Insert, everything else Ctrl+V. Matched
# against the WM_CLASS names (lower case).
X11_TERMINALS = ("gnome-terminal", "kgx", "konsole", "xfce4-terminal", "lxterminal", "mate-terminal",
                 "terminator", "tilix", "alacritty", "kitty", "wezterm", "foot", "guake", "yakuake",
                 "terminology", "sakura", "qterminal", "tabby", "cool-retro-term", "ptyxis",
                 "deepin-terminal", "xterm")
X11_SHIFT_INSERT = ("xterm", "uxterm", "urxvt", "rxvt", "st", "st-256color")
PASTE_SETTLE_S = 0.5    # time the focused program gets to read the clipboard before it is restored
sent_at = 0.0           # monotonic time the last text reached the window (the paste key, the last typed key)


def _mark_sent():
    global sent_at
    sent_at = time.monotonic()

_output_lock = threading.Lock()     # one dictation at a time, so two results never interleave
_paste_fallback_told = False


class PasteUnavailable(Exception):
    """Pasting cannot work here (no X11, no clipboard tool); typing is the fallback."""


def paste_shortcut(window_class):
    """xdotool key name for the shortcut that pastes into a window with this
    WM_CLASS (its names separated by spaces)."""
    names = (window_class or "").lower().split()
    if any(n in X11_SHIFT_INSERT for n in names):
        return "shift+Insert"
    if any(t in n for n in names for t in X11_TERMINALS):
        return "ctrl+shift+v"
    return "ctrl+v"


def _x11_window_class():
    """WM_CLASS names of the focused X11 window, or '' when unknown."""
    try:
        win = subprocess.run(["xdotool", "getactivewindow"], capture_output=True,
                             text=True, timeout=3).stdout.strip()
        if not win:
            return ""
        out = subprocess.run(["xprop", "-id", win, "WM_CLASS"], capture_output=True,
                             text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    return " ".join(re.findall(r'"([^"]*)"', out))


def active_window():
    """(program, window title) of the focused X11 window, or ("", "")."""
    try:
        out = subprocess.run(["xdotool", "getactivewindow", "getwindowclassname", "getwindowname"],
                             capture_output=True, text=True, timeout=3).stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        return "", ""
    return (out[0].lower() if out else ""), (out[1] if len(out) > 1 else "")


def _x11_clipboard_commands():
    """(read, write) commands for the X11 clipboard, or None without xclip and xsel."""
    if shutil.which("xclip"):
        return (["xclip", "-selection", "clipboard", "-o"], ["xclip", "-selection", "clipboard", "-i"])
    if shutil.which("xsel"):
        return (["xsel", "--clipboard", "--output"], ["xsel", "--clipboard", "--input"])
    return None


def _x11_write_clipboard(cmd, data):
    # The tool forks to keep owning the clipboard, so its output must not be piped back to us.
    subprocess.run(cmd, input=data, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   check=True, timeout=5)


def _x11_read_clipboard(cmd):
    """Current clipboard text as bytes, or None when it is empty or not text."""
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def paste_x11(text):
    """Put text on the clipboard, send the paste shortcut of the focused window,
    then restore the previous clipboard text. True when the shortcut was sent.
    Raises PasteUnavailable when pasting cannot work here (nothing was sent)."""
    if os.environ.get("XDG_SESSION_TYPE") == "wayland" or not os.environ.get("DISPLAY"):
        raise PasteUnavailable("pasting needs an X11 session")
    if not shutil.which("xdotool"):
        raise PasteUnavailable("xdotool is not installed")
    tools = _x11_clipboard_commands()
    if tools is None:
        raise PasteUnavailable("no clipboard tool, install xclip or xsel")
    read_cmd, write_cmd = tools
    previous = _x11_read_clipboard(read_cmd)
    shortcut = paste_shortcut(_x11_window_class())
    try:
        _x11_write_clipboard(write_cmd, text.encode())
    except (OSError, subprocess.SubprocessError) as e:
        raise PasteUnavailable(f"could not write the clipboard: {e}") from e
    try:
        r = subprocess.run(["xdotool", "key", "--clearmodifiers", shortcut], check=False, timeout=5)
        if r.returncode != 0:
            log.error("xdotool exited with %s — paste shortcut %s not sent", r.returncode, shortcut)
            notify(tr("Pasting failed ({err})", err=f"xdotool exit {r.returncode}"), urgency="critical", timeout_ms=5000)
            return False
        _mark_sent()
        time.sleep(PASTE_SETTLE_S)   # the program reads the clipboard after the key press
        return True
    except (OSError, subprocess.SubprocessError) as e:
        log.error("paste key press failed: %s", e)
        notify(tr("Pasting failed ({err})", err=e), urgency="critical", timeout_ms=5000)
        return False
    finally:
        # Only text can be put back; if the clipboard held something else, the dictation stays on it.
        if previous is not None:
            try:
                _x11_write_clipboard(write_cmd, previous)
            except (OSError, subprocess.SubprocessError):
                log.warning("could not restore the previous clipboard text")


_MAC_UTF8 = {"LANG": "en_US.UTF-8", "LC_ALL": "en_US.UTF-8"}   # pbcopy reads bytes by the locale


def _paste(text, app):
    """Paste on the platforms that can. True when the text was pasted, False
    when the paste was tried and failed; raises PasteUnavailable otherwise."""
    if IS_LINUX:
        return paste_x11(text)
    raise PasteUnavailable("no clipboard paste on this platform")


def _type_keys(text):
    """One key press per character. True when the tool reported success."""
    # xdotool respects the active XKB layout (correct German umlauts, no y/z
    # swap on QWERTZ). Prefer it on X11 where it actually works. On Wayland,
    # native windows ignore XTEST. wtype speaks the virtual-keyboard protocol
    # and sends keysyms, so the layout comes out right (KDE, wlroots); GNOME
    # does not implement that protocol, so wtype fails there and ydotool takes
    # over, which writes raw US-QWERTY scancodes via /dev/uinput — layout-
    # agnostic and therefore wrong for non-US keyboards, but the only option
    # for typing into native GNOME Wayland windows today.
    on_x11 = os.environ.get("XDG_SESSION_TYPE") == "x11"
    tools = ["xdotool", "ydotool"] if on_x11 else ["wtype", "ydotool", "xdotool"]
    commands = {
        "xdotool": ["xdotool", "type", "--delay", "0", "--", text],
        "wtype":   ["wtype", "--", text],
        "ydotool": ["ydotool", "type", "--key-delay", "0", "--", text],
    }
    for tool in tools:
        try:
            r = subprocess.run(commands[tool], check=False,
                               stderr=None if tool == "xdotool" else subprocess.DEVNULL)
        except FileNotFoundError:
            continue
        if r.returncode != 0 and tool == "wtype":
            # Compositor without the virtual-keyboard protocol (GNOME): nothing
            # was typed, the next tool gets its turn.
            log.info("wtype exited with %s, trying ydotool", r.returncode)
            continue
        if r.returncode != 0:
            log.error("%s exited with %s — text not typed", tool, r.returncode)
            notify(tr("Typing failed ({tool} exit {code})", tool=tool, code=r.returncode), urgency="critical", timeout_ms=5000)
            return False
        return True
    log.error("no typing tool found (xdotool, ydotool, wtype) — text not typed")
    notify(tr("Typing failed: neither xdotool nor ydotool is installed"), urgency="critical", timeout_ms=5000)
    return False


# Typing goes key by key: a letter that no key of the keyboard layout makes
# (ł, ę, ñ on a German keyboard) gets lost on Linux (xdotool, ydotool). The
# letters beyond ASCII that the usual layouts have; anything else is pasted.
LAYOUT_LETTERS = {
    "de": "äöüÄÖÜß€§°µ²³", "at": "äöüÄÖÜß€§°µ²³", "ch": "äöüÄÖÜàéèçÀÉÈÇ€§°",
    "pl": "ąćęłńóśźżĄĆĘŁŃÓŚŹŻ€", "fr": "éèàùçâêîôûëïüÉÈÀÙÇ€²°µ§", "be": "éèàùçâêîôûëïüÉÈÀÙÇ€²°µ§",
    "es": "ñÑáéíóúüÁÉÍÓÚÜ¿¡çÇ€ºª", "it": "àèéìòùÀÈÉÌÒÙ€°§", "pt": "ãõáéíóúâêôàçÃÕÁÉÍÓÚÂÊÔÀÇ€ºª",
    "tr": "çğıöşüÇĞİÖŞÜ€", "gb": "£€", "us": "",
}
_layout_cache = None


def keyboard_layout() -> str:
    """The first keyboard layout of this session on Linux ("de"), "" unknown."""
    global _layout_cache
    if _layout_cache is None:
        _layout_cache = ""
        for cmd in (["setxkbmap", "-query"], ["gsettings", "get", "org.gnome.desktop.input-sources", "sources"]):
            try:
                out = subprocess.run(cmd, capture_output=True, text=True, timeout=2).stdout
            except (OSError, subprocess.SubprocessError):
                continue
            m = re.search(r"layout:\s*([a-z]+)", out) or re.search(r"\('xkb', '([a-z]+)", out)
            if m:
                _layout_cache = m.group(1)
                break
    return _layout_cache


def keys_lack(text: str, layout: str) -> bool:
    """Whether some letter of text is on no key of the layout."""
    have = LAYOUT_LETTERS.get(layout, "")
    return any(ord(c) > 127 and c not in have for c in text if not c.isspace())


def with_trailing_space(text: str) -> str:
    """The dictation with one space after it, so the next dictation does not
    start right after its full stop. Text that already ends in white space
    (a line break, a space) is left as it is."""
    if not text or text[-1].isspace():
        return text
    return text + " "


def type_text(text, app="", method="paste"):
    """Put text into the focused window. app is its program name, if known;
    method is "paste" or "type" (see OUTPUT_METHODS). A paste that cannot work
    here falls back to typing, with one notice per run. Returns True when the
    text arrived as far as we can tell. Calls are served one at a time."""
    global _paste_fallback_told
    if not text:
        return True
    with _output_lock:
        t0 = time.monotonic()
        used, ok = "type", None
        if method == "type" and IS_LINUX and keys_lack(text, keyboard_layout()):
            method = "paste"        # letters the keyboard lacks: typed, they would vanish
            log.info("letters the keyboard lacks: pasting this text instead of typing it")
        if method != "type":
            try:
                ok = _paste(text, app)
                used = "paste"
            except PasteUnavailable as e:
                log.info("paste not possible, typing instead: %s", e)
                if not _paste_fallback_told:
                    _paste_fallback_told = True
                    notify(tr("Pasting is not possible here ({err}); typing the text instead", err=e),
                           urgency="normal", timeout_ms=6000)
            except Exception:
                log.exception("paste failed, typing instead")
        if ok is None:
            ok = _type_keys(text)
            _mark_sent()
        log.info("output via %s: %d chars in %.2fs, %s%s", used, len(text), time.monotonic() - t0,
                 "ok" if ok else "failed", f" ({app})" if app else "")
        return ok


PREROLL_SECONDS = 0.5   # audio from just before the hotkey press that starts a take
STALE_SECONDS = 3.0     # no callback for this long means the stream has died (waking
                        # a suspended mic alone can take over 1 s)


class Recorder:
    """The input stream stays open for the app's lifetime. Opening it on each
    hotkey press woke a suspended mic (USB speakerphones especially), and the
    first ~1 s of speech was lost. Between recordings the last PREROLL_SECONDS
    are kept in memory only, so a take starts slightly *before* the press.

    Each recording is a "take" (a list of frames). detach() ends the current
    take; a detached take keeps collecting audio until finish(), so the
    caller's trailing buffer still captures the last syllable, and a new
    start() can begin right away."""

    def __init__(self):
        self.lock = threading.Lock()
        self._stream = None
        self._last_cb = 0.0
        self._ring = collections.deque()
        self._ring_len = 0
        self._take = None
        self._draining = []
        self.level = 0.0          # peak of the last chunk while a take runs, 0..1 (the pill's bars)
        if sd is None:
            return   # no PortAudio here (server, tests): start() reports it
        try:
            self._open()
        except Exception:
            log.exception("could not open the microphone; will retry on first recording")

    def _callback(self, indata, n, time_info, status):
        chunk = indata.copy()
        with self.lock:
            self._last_cb = time.monotonic()
            if self._take is not None:
                self._take.append(chunk)
                self.level = float(np.abs(chunk).max()) / 32768.0
            for take in self._draining:
                take.append(chunk)
            self._ring.append(chunk)
            self._ring_len += len(chunk)
            preroll = int(PREROLL_SECONDS * SAMPLE_RATE)
            while self._ring_len - len(self._ring[0]) >= preroll:
                self._ring_len -= len(self._ring.popleft())

    def use_source(self, name):
        """Record from this PipeWire source from now on; None: the default one.
        The ALSA plugin reads PIPEWIRE_NODE when the stream opens, so it reopens."""
        if (name or None) == os.environ.get("PIPEWIRE_NODE"):
            return
        if name:
            os.environ["PIPEWIRE_NODE"] = name
        else:
            os.environ.pop("PIPEWIRE_NODE", None)
        if sd is None:
            return
        old, self._stream = self._stream, None
        if old is not None:
            try:
                old.close()
            except Exception:
                log.exception("closing the input stream failed")
        with self.lock:
            self._ring.clear()
            self._ring_len = 0
        self._open()
        log.info("recording from %s", name or "the default microphone")

    def _open(self):
        stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype="int16",
            callback=self._callback,
        )
        stream.start()
        self._stream = stream
        self._last_cb = time.monotonic()

    def _ensure_stream(self):
        """Reopen the stream if it never opened or stopped delivering audio
        (mic unplugged, PipeWire restarted). Never called with self.lock held:
        closing waits for a running callback, which takes the lock."""
        if self._stream is not None and time.monotonic() - self._last_cb < STALE_SECONDS:
            return
        old, self._stream = self._stream, None
        if old is not None:
            log.warning("microphone stream stalled; reopening")
            try:
                old.close()
            except Exception:
                log.exception("closing stalled input stream failed")
        with self.lock:
            self._ring.clear()
            self._ring_len = 0
        self._open()

    @property
    def recording(self):
        return self._take is not None

    def start(self):
        if self._take is not None:
            return
        self._ensure_stream()
        with self.lock:
            if self._take is None:
                self._take = list(self._ring)

    def detach(self):
        """Non-blocking: end the current take and return it (or None)."""
        with self.lock:
            take, self._take = self._take, None
            if take is not None:
                self._draining.append(take)
            return take

    def finish(self, take):
        """Stop collecting into a detached take and return its audio, or None."""
        if take is None:
            return None
        with self.lock:
            self._draining = [t for t in self._draining if t is not take]
        if not take:
            return None
        return np.concatenate(take, axis=0)

    def stop(self):
        return self.finish(self.detach())

    def current(self):
        """The running take (it keeps growing), or None."""
        return self._take

    def audio_since(self, take, start):
        """What a take gained after its first start chunks, and how many it
        has now: (audio or None, count)."""
        with self.lock:
            chunks, count = take[start:], len(take)
        return (np.concatenate(chunks, axis=0) if chunks else None), count

    def audio_of(self, take):
        """A take's audio so far, without ending it, or None."""
        with self.lock:
            chunks = list(take)
        return np.concatenate(chunks, axis=0) if chunks else None


def to_wav_bytes(audio):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(audio.tobytes())
    buf.seek(0)
    return buf


# Recordings are never kept, except the takes of learned words while
# "word_samples_days" says so (Settings > Privacy). Files that Brepper or an
# older Murmel left behind go at the start (forget_leftovers).
WORDS_DIR = DATA_DIR / "words"
LEFTOVERS = (STATE_DIR / "failed", STATE_DIR / "shots", STATE_DIR / "star_ask.json", STATE_DIR / "krake.json")


def forget_leftovers():
    """Delete what older versions kept: failed recordings, window pictures,
    the star request's note."""
    for path in LEFTOVERS:
        try:
            if path.is_dir():
                shutil.rmtree(path)
                log.info("deleted %s, left by an older version", path)
            elif path.exists():
                path.unlink()
        except OSError:
            log.exception("could not delete %s", path)


def prune_word_samples(cfg, now=None):
    """Delete the takes of learned words older than "word_samples_days"
    (0: all of them; -1: none)."""
    days = int(cfg.get("word_samples_days", 0))
    if days < 0 or not WORDS_DIR.is_dir():
        return
    cutoff = (now or time.time()) - days * 86400
    for f in WORDS_DIR.glob("*.wav"):
        try:
            if days == 0 or f.stat().st_mtime < cutoff:
                f.unlink()
        except OSError:
            log.exception("could not delete a word sample")


# ---------------------------------------------------------------------------
# Vocabulary: names and terms the recognizer spells by sound.
#
# One entry per line in cfg["vocabulary"], "#" starts a comment:
#   Parakeet                 a term: sent to Groq / OpenAI as the Whisper prompt,
#                            and given to the polish model as its word list
#   Parakit -> Parakeet      a replacement: applied to every transcript, whole
#                            words, case does not matter, also offline. The
#                            right side counts as a term as well.

PROMPT_MAX_CHARS = 800   # Whisper reads about 224 tokens of prompt


def parse_vocabulary(text):
    """(terms, replacements) from the vocabulary text; replacements are (wrong, right)."""
    terms, repl = [], []
    for line in (text or "").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        if "->" in line:
            wrong, right = (x.strip() for x in line.split("->", 1))
            if wrong and right:
                repl.append((wrong, right))
                terms.append(right)
        else:
            terms.append(line)
    return terms, repl


def vocabulary_terms(cfg):
    """The terms alone, unique, in order — what the polish model gets."""
    return list(dict.fromkeys(parse_vocabulary(cfg.get("vocabulary"))[0]))


def _vocab_line(line):
    """("term", right, None) or ("rule", right, wrong) for a vocabulary line, or None."""
    line = line.split("#", 1)[0].strip()
    if not line:
        return None
    if "->" in line:
        wrong, right = (x.strip() for x in line.split("->", 1))
        return ("rule", right, wrong) if wrong and right else None
    return ("term", line, None)


def vocabulary_words(text):
    """[(word, [misheard spellings])] in the order the words first appear:
    the vocabulary as the list in Settings shows it."""
    out = {}
    for line in (text or "").splitlines():
        entry = _vocab_line(line)
        if entry is None:
            continue
        kind, right, wrong = entry
        spellings = out.setdefault(right, [])
        if kind == "rule" and wrong.lower() not in (s.lower() for s in spellings):
            spellings.append(wrong)
    return list(out.items())


def forget_word(text, word, spelling=None):
    """The vocabulary text without word (its term and its rules), or with
    only the rule for one misheard spelling of it gone. Other lines and
    comments stay as they are."""
    keep = []
    for line in (text or "").splitlines():
        entry = _vocab_line(line)
        if entry is not None and entry[1] == word:
            if spelling is None or (entry[0] == "rule" and entry[2].lower() == spelling.lower()):
                continue
        keep.append(line)
    return "\n".join(keep)


def whisper_prompt(terms):
    """Comma-joined unique terms, cut to PROMPT_MAX_CHARS at a term boundary."""
    out, size = [], 0
    for t in dict.fromkeys(terms):
        size += len(t) + 2
        if size > PROMPT_MAX_CHARS:
            break
        out.append(t)
    return ", ".join(out)


def apply_replacements(text, repl):
    """Replace whole words, case-insensitive. Longer patterns go first, so
    "Post Gres" wins over "Gres"."""
    for wrong, right in sorted(repl, key=lambda r: -len(r[0])):
        text = re.sub(r"(?<!\w)" + re.escape(wrong) + r"(?!\w)", lambda m: right,
                      text, flags=re.IGNORECASE)
    return text


def hotwords(cfg):
    """(phrase, bonus) for the learned words whose own take came out right
    only when preferred (learn.find_bonus); the recognizer prefers those."""
    terms = set(vocabulary_terms(cfg))
    return [(t, float(b)) for t, b in (cfg.get("hotword_bonus") or {}).items() if t in terms]


def use_local_model(cfg):
    """The local model and the learned words in use from now on; the number
    of CPU threads to load it with."""
    import local_stt
    provider = PROVIDERS.get(cfg.get("provider", DEFAULT_PROVIDER), {})
    local_stt.select(cfg.get("model") or provider.get("default_model", ""))
    local_stt.set_hotwords(hotwords(cfg))
    return int(cfg.get("local_stt_num_threads", local_stt.DEFAULT_THREADS))


def clean_heard(text):
    """A take as a word or phrase to learn: no end punctuation, single spaces."""
    return " ".join((text or "").split()).strip(" .,;:!?…")


def _bare(word):
    return word.strip(" .,;:!?…\"'„“”‚‘’()").lower()


def changed_words(before, after):
    """The words a correction changed: (as they were, as they are now), the
    words both sentences share at the start and the end left out.
    ("Das ist Daten Krake.", "Das ist Datenkrake.") -> ("Daten Krake", "Datenkrake")."""
    a, b = (before or "").split(), (after or "").split()
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    j = 0
    while j < min(len(a), len(b)) - i and a[-1 - j] == b[-1 - j]:
        j += 1
    return clean_heard(" ".join(a[i:len(a) - j])), clean_heard(" ".join(b[i:len(b) - j]))


def says(text, word):
    """Whether a transcript has the word or phrase in it (case and spacing aside)."""
    return bool(word) and f" {_bare(word)} " in f" {' '.join(_bare(w) for w in (text or '').split())} "


def misheard_as(sentence, right, said):
    """How a new take heard the word: the words of said that stand where right
    stands in sentence (the corrected one). "" when said has the word, or
    is too unlike sentence to tell (another sentence altogether)."""
    import difflib
    if says(said, right):
        return ""
    ref, got = [_bare(w) for w in sentence.split()], said.split()
    want = [_bare(w) for w in right.split()]
    start = next((k for k in range(len(ref) - len(want) + 1) if ref[k:k + len(want)] == want), None)
    if start is None or not got:
        return ""
    m = difflib.SequenceMatcher(None, ref, [_bare(w) for w in got], autojunk=False)
    if m.ratio() < 0.5:
        return ""
    end, picked = start + len(want), []
    for tag, i1, i2, j1, j2 in m.get_opcodes():
        if i1 < end and i2 > start and tag != "equal":
            picked.extend(range(j1, j2))
    return clean_heard(" ".join(got[k] for k in sorted(set(picked))))


def learn_vocabulary(vocabulary, right, heard=()):
    """The vocabulary text with right learned: a "heard -> right" line for
    every way the recognizer heard it differently (heard: one or a list),
    and right as a term when there is no such line. Lines already there
    stay as they are."""
    right = clean_heard(right)
    if not right:
        return vocabulary or ""
    heards = [heard] if isinstance(heard, str) else list(heard)
    lines = (vocabulary or "").splitlines()
    terms, repl = parse_vocabulary(vocabulary)
    known = {w.lower() for w, r in repl if r == right}
    for h in map(clean_heard, heards):
        if h and h != right and h.lower() not in known:
            lines.append(f"{h} -> {right}")
            known.add(h.lower())
            terms.append(right)
    if right not in terms:
        lines.append(right)
    return "\n".join(lines).strip("\n")


def live_take(recorder, cfg):
    """Start decoding the recorder's running take while it is spoken (local
    models only), or None."""
    if not PROVIDERS.get(cfg.get("provider", DEFAULT_PROVIDER), {}).get("is_local"):
        return None
    take = recorder.current()
    if take is None:
        return None
    import local_stt
    threads = use_local_model(cfg)
    return local_stt.LiveTake(lambda: recorder.audio_of(take), local_stt.get_live_recognizer(threads))


def transcribe(audio, cfg, live=None, rules=True):
    """The words in audio. live: the LiveTake that decoded it while it was
    spoken; only the rest is decoded then. rules=False: as heard, without the
    "Wrong -> Right" lines (learning a word)."""
    provider = cfg.get("provider", DEFAULT_PROVIDER)
    p = PROVIDERS.get(provider, PROVIDERS[DEFAULT_PROVIDER])
    terms, repl = parse_vocabulary(cfg.get("vocabulary"))
    if p.get("is_local"):
        import local_stt
        threads = use_local_model(cfg)
        rec = local_stt.get_recognizer(num_threads=threads)
        text = live.finish(audio, rec) if live is not None else None
        if text is None:
            text = rec.transcribe(audio)
        return apply_replacements(text, repl) if rules else text
    # HTTP providers
    key = cfg.get(p["key_field"], "")
    model = cfg.get("model") or p["default_model"]
    wav = to_wav_bytes(audio)
    files = {"file": ("audio.wav", wav, "audio/wav")}
    data = {"model": model, "response_format": "text"}
    prompt = whisper_prompt(terms)
    if prompt:
        data["prompt"] = prompt
    headers = {"Authorization": f"Bearer {key}"}
    r = requests.post(provider_url(cfg, p), files=files, data=data, headers=headers, timeout=30)
    r.raise_for_status()
    return apply_replacements(r.text.strip(), repl) if rules else r.text.strip()


# ---------------------------------------------------------------------------
# Text that goes in at a cursor, after text that is already there.

def ends_sentence(before: str) -> bool:
    """True when the text before the cursor is empty or ends a sentence."""
    b = (before or "").rstrip(" \t")
    return not b or b.endswith(("\n", ".", "!", "?", "…", ":"))


def fit_to_context(text: str, before: str) -> str:
    """At the start of a sentence the first letter is a capital. In the
    middle of one it stays as it is: German nouns keep their capital. A
    first word with a capital inside (iPhone) is left alone."""
    first = text.split(maxsplit=1)[0] if text and text.strip() else ""
    if first.islower() and text[0].islower() and ends_sentence(before):
        return text[0].upper() + text[1:]
    return text


# ---------------------------------------------------------------------------
# Download progress: one status line with speed and time left, plus a
# fraction for a progress bar. Shared by the model downloads in local_stt and
# polish, which otherwise only said "Starting download..." for minutes (#7).

def format_duration(seconds):
    s = max(0, int(round(seconds)))
    if s < 60:
        return tr("{n} s", n=s)
    if s < 3600:
        return tr("{m} min {s} s", m=s // 60, s=s % 60)
    return tr("{h} h {m} min", h=s // 3600, m=s % 3600 // 60)


def format_speed(bytes_per_s):
    if bytes_per_s >= 1e6:
        return f"{bytes_per_s / 1e6:.1f} MB/s"
    return f"{bytes_per_s / 1e3:.0f} kB/s"


def format_progress(label, done, total, speed=0.0, eta=None):
    """E.g. "encoder.int8.onnx.data: 212 / 640 MB · 14.2 MB/s · about 30 s left"."""
    head = f"{label}: " if label else ""
    if total <= 0:
        return head + tr("{done} MB downloaded", done=f"{done / 1e6:.0f}")
    text = head + f"{done / 1e6:.0f} / {total / 1e6:.0f} MB"
    if speed > 0:
        text += " · " + format_speed(speed)
    if eta is None and done < total:
        text += " · " + tr("calculating time left ...")
    elif eta is not None and eta > 0:
        text += " · " + tr("about {t} left", t=format_duration(eta))
    return text


class ProgressMeter:
    """Turns byte counts of one download into status lines and a fraction.

    update(done, total) is cheap to call often: it reports at most every
    EMIT_S (and once more when finished). The speed is averaged over the last
    WINDOW_S, so a stalled connection shows a falling speed and a growing ETA.
    status_cb(text) and fraction_cb(fraction in 0..1, or None while the total
    is unknown) are optional and may hop onto a GUI thread themselves."""

    WINDOW_S = 5.0
    EMIT_S = 0.25
    MIN_SPAN_S = 1.0     # no speed or ETA before this much has been measured

    def __init__(self, label="", status_cb=None, fraction_cb=None, clock=time.monotonic):
        self.label = label
        self.status_cb = status_cb
        self.fraction_cb = fraction_cb
        self._clock = clock
        self._samples = []           # (time, done), oldest first
        self._last_emit = None

    def update(self, done, total, force=False):
        now = self._clock()
        self._samples.append((now, done))
        while len(self._samples) > 2 and now - self._samples[1][0] >= self.WINDOW_S:
            self._samples.pop(0)
        finished = total > 0 and done >= total
        if (self._last_emit is not None and not finished and not force
                and now - self._last_emit < self.EMIT_S):
            return None
        self._last_emit = now
        t0, d0 = self._samples[0]
        span = now - t0
        speed = (done - d0) / span if span >= self.MIN_SPAN_S and done > d0 else 0.0
        if finished:
            eta = 0.0
        elif speed > 0 and total > done:
            eta = (total - done) / speed
        else:
            eta = None
        text = format_progress(self.label, done, total, speed, eta)
        if self.status_cb:
            self.status_cb(text)
        if self.fraction_cb:
            self.fraction_cb(min(1.0, done / total) if total > 0 else None)
        return text


def folder_size(folder):
    """Bytes in folder, half-written files included (the hub keeps those in a
    .cache subfolder until a file is complete)."""
    try:
        return sum(p.stat().st_size for p in Path(folder).rglob("*") if p.is_file())
    except OSError:
        return 0


def run_watching_folder(fn, folder, total_bytes, meter, interval=0.5):
    """Run fn(), a blocking download into folder, while a thread feeds the
    folder's size to meter. huggingface_hub reports progress only through
    its own tqdm bars, whose shape changes between versions and which have
    nothing to write to under pythonw.exe (issue #20), so the folder is the
    one source that is always there. Returns fn()'s result."""
    stop = threading.Event()
    start = folder_size(folder)

    def watch():
        while not stop.wait(interval):
            meter.update(min(folder_size(folder), total_bytes) if total_bytes else folder_size(folder), total_bytes)

    meter.update(start, total_bytes)
    t = threading.Thread(target=watch, daemon=True)
    t.start()
    try:
        return fn()
    finally:
        stop.set()
        t.join(timeout=2)
        meter.update(total_bytes if total_bytes else folder_size(folder), total_bytes, force=True)


def test_api_key(api_key, provider=DEFAULT_PROVIDER, cfg=None):
    p = PROVIDERS.get(provider, PROVIDERS[DEFAULT_PROVIDER])
    if p.get("is_local") or not p.get("models_url"):
        return False  # no key to test — caller should not have called this
    try:
        r = requests.get(
            p["models_url"],
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=5,
        )
        return r.status_code == 200
    except Exception:
        return False
