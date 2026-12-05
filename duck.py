"""Other sound turned down while you dictate ("ducking").

When a take starts, every stream that plays on this computer (music, a video,
a call) is lowered or muted through PulseAudio/PipeWire (pactl), and so is
every Music Assistant player that plays, when one is set up (configure()):
speakers elsewhere in the room are heard by the microphone too. When the take
ends, each gets its own volume back. One whose volume you changed meanwhile
keeps your change; one that starts during the take is left alone.

What was changed is also written to a small file in the runtime directory, so
a Murmel that is killed or crashes mid-take still puts the sound back the
next time it starts.

All calls run on one worker thread, in order: pressing the key never waits for
them, and a restore always comes after its duck.
"""
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

import core

MODES = ("off", "lower", "mute")
LOWER_TO = 0.2          # "lower": a fifth of each one's own volume
STATE = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp") / "murmel-ducked.json"
MA_TIMEOUT_S = 3

_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="duck")
# What was changed, to put back: "pa:<stream index>" -> {"volume": [raw per
# channel], "set": [...]} or {"mute": True}; "ma:<player id>" -> {"volume": 0..100,
# "set": 0..100} or {"mute": True}.
_saved = {}
_ma = None              # (url, token) of Music Assistant, or None


def configure(cfg):
    """Music Assistant from the settings: its address and an API token."""
    global _ma
    url = (cfg.get("music_assistant_url") or "").strip().rstrip("/")
    token = (cfg.get("music_assistant_token") or "").strip()
    _ma = (url, token) if url and token else None


# -- this computer (PulseAudio/PipeWire) ---------------------------------------

def _pactl(*args, out=False):
    r = subprocess.run(["pactl", *args], check=False, capture_output=True, text=True, timeout=3)
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or f"pactl {args[0]} failed")
    return r.stdout if out else None


def _streams():
    """The playing streams: index -> (raw volume per channel, muted)."""
    out = {}
    for s in json.loads(_pactl("-f", "json", "list", "sink-inputs", out=True) or "[]"):
        if str(s.get("properties", {}).get("application.process.id")) == str(os.getpid()):
            continue                                    # not Murmel's own sounds
        out[s["index"]] = ([int(c["value"]) for c in s["volume"].values()], bool(s["mute"]))
    return out


def _set_volume(index, raw):
    _pactl("set-sink-input-volume", str(index), *map(str, raw))


def _duck_local(mode):
    for index, (volume, muted) in _streams().items():
        if mode == "mute":
            if not muted:
                _pactl("set-sink-input-mute", str(index), "1")
                _saved[f"pa:{index}"] = {"mute": True}
        else:
            low = [int(v * LOWER_TO) for v in volume]
            _set_volume(index, low)
            _saved[f"pa:{index}"] = {"volume": volume, "set": low}


def _restore_local(saved):
    now = _streams()
    for index, was in saved.items():
        if index not in now:            # a stream that ended needs nothing
            continue
        volume, muted = now[index]
        if was.get("mute"):
            if muted:
                _pactl("set-sink-input-mute", str(index), "0")
        elif volume == was["set"]:      # not changed by hand meanwhile
            _set_volume(index, was["volume"])


# -- Music Assistant ------------------------------------------------------------

def _ma_call(command, **args):
    url, token = _ma
    r = requests.post(f"{url}/api", json={"command": command, "args": args, "message_id": command},
                      headers={"Authorization": f"Bearer {token}"}, timeout=MA_TIMEOUT_S)
    r.raise_for_status()
    data = r.json()
    if isinstance(data, dict) and "error_code" in data:
        raise RuntimeError(f"Music Assistant: {data.get('details') or data['error_code']}")
    return data.get("result", data) if isinstance(data, dict) else data


def _playing(p):
    return p.get("available") and (p.get("playback_state") or p.get("state")) == "playing"


def _duck_ma(mode):
    for p in _ma_call("players/all"):
        if not _playing(p) or p.get("type") == "group":    # a group's members are players themselves
            continue
        pid, volume = p["player_id"], p.get("volume_level")
        if mode == "mute":
            if "volume_mute" in (p.get("supported_features") or []) and not p.get("volume_muted"):
                _ma_call("players/cmd/volume_mute", player_id=pid, muted=True)
                _saved[f"ma:{pid}"] = {"mute": True}
        elif isinstance(volume, int) and volume > 0:
            low = max(1, round(volume * LOWER_TO))
            _ma_call("players/cmd/volume_set", player_id=pid, volume_level=low)
            _saved[f"ma:{pid}"] = {"volume": volume, "set": low}


def _restore_ma(saved):
    for pid, was in saved.items():
        try:
            p = _ma_call("players/get", player_id=pid)
        except Exception:   # noqa: BLE001 - gone or unreachable: nothing to put back
            core.log.warning("Music Assistant player %s not there to restore", pid)
            continue
        if was.get("mute"):
            if p.get("volume_muted"):
                _ma_call("players/cmd/volume_mute", player_id=pid, muted=False)
        # Music Assistant reports a new volume a moment after the command: right
        # after the duck it may still show the old one. Either means untouched.
        elif p.get("volume_level") in (was["set"], was["volume"]):
            _ma_call("players/cmd/volume_set", player_id=pid, volume_level=was["volume"])


# -- both ---------------------------------------------------------------------

def _write_state():
    try:
        if _saved:
            STATE.write_text(json.dumps(_saved))
        else:
            STATE.unlink(missing_ok=True)
    except OSError:
        pass


def _duck(mode):
    if _saved:                      # still ducked from a take before: keep the first volumes
        return
    try:
        _duck_local(mode)           # first: it is the quick one
    except Exception:   # noqa: BLE001 - Music Assistant still gets its turn
        core.log.exception("ducking this computer's sound failed")
    _write_state()
    if _ma:
        try:
            _duck_ma(mode)
        except Exception:   # noqa: BLE001
            core.log.exception("ducking Music Assistant failed")
    _write_state()
    if _saved:
        core.log.info("ducked %d stream(s)/player(s): %s", len(_saved), mode)


def _restore():
    if not _saved:
        return
    local = {int(k[3:]): v for k, v in _saved.items() if k.startswith("pa:")}
    ma = {k[3:]: v for k, v in _saved.items() if k.startswith("ma:")}
    try:
        if local:
            _restore_local(local)
    except Exception:   # noqa: BLE001
        core.log.exception("restoring this computer's sound failed")
    try:
        if ma and _ma:
            _restore_ma(ma)
    except Exception:   # noqa: BLE001
        core.log.exception("restoring Music Assistant failed")
    _saved.clear()
    _write_state()


def _safely(fn, *args):
    try:
        fn(*args)
    except Exception:   # noqa: BLE001 - the worker thread must outlive any failure
        core.log.exception("ducking: %s failed", fn.__name__)


def duck(mode):
    """Turn the other sound down ("lower") or off ("mute"); "off" does nothing."""
    if mode in ("lower", "mute"):
        _worker.submit(_safely, _duck, mode)


def restore():
    """Give everything ducked its volume back. Safe to call when nothing is ducked."""
    _worker.submit(_safely, _restore)


def recover():
    """At startup: put back what a Murmel that ended mid-take left ducked."""
    def load():
        try:
            _saved.update(json.loads(STATE.read_text()))
        except (OSError, ValueError):
            return
        _restore()
    _worker.submit(_safely, load)


def wait():
    """Until every call so far is done (for tests)."""
    _worker.submit(lambda: None).result()
