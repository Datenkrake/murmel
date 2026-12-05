"""Other sound turned down while you dictate ("ducking").

When a take starts, every stream that plays on this computer (music, a video,
a call) is lowered or muted through PulseAudio/PipeWire (pactl), and so is
the Music Assistant speaker of the room you are in, when room.py says so:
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

import core
import ma
import room

MODES = ("off", "lower", "mute")
LOWER_TO = 0.2          # "lower": a fifth of each one's own volume
STATE = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp") / "murmel-ducked.json"

_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="duck")
# What was changed, to put back: "pa:<stream index>" -> {"volume": [raw per
# channel], "set": [...]} or {"mute": True}; "ma:<player id>" -> {"volume": 0..100,
# "set": 0..100} or {"mute": True}.
_saved = {}
_cfg = {}


def configure(cfg):
    """The settings: Music Assistant, the room you are in and its mode."""
    global _cfg
    _cfg = cfg
    ma.configure(cfg)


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
        props = s.get("properties", {})
        if str(props.get("application.process.id")) == str(os.getpid()):
            continue                                    # not Murmel's own sounds
        if str(props.get("node.name", "")).startswith("murmel."):
            continue                                    # nor the copies the canceller takes out (echo.py, room.py)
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

def _duck_ma(mode):
    """The room's speaker, if room.py says it is to be ducked this take."""
    p = room.before_take(_cfg)
    if p is None:
        return
    pid, volume = p["player_id"], p.get("volume_level")
    if mode == "mute":
        if "volume_mute" in (p.get("supported_features") or []) and not p.get("volume_muted"):
            ma.call("players/cmd/volume_mute", player_id=pid, muted=True)
            _saved[f"ma:{pid}"] = {"mute": True}
    elif isinstance(volume, int) and volume > 0:
        low = max(1, round(volume * LOWER_TO))
        ma.call("players/cmd/volume_set", player_id=pid, volume_level=low)
        _saved[f"ma:{pid}"] = {"volume": volume, "set": low}


def _restore_ma(saved):
    for pid, was in saved.items():
        try:
            p = ma.call("players/get", player_id=pid)
        except Exception:   # noqa: BLE001 - gone or unreachable: nothing to put back
            core.log.warning("Music Assistant player %s not there to restore", pid)
            continue
        if was.get("mute"):
            if p.get("volume_muted"):
                ma.call("players/cmd/volume_mute", player_id=pid, muted=False)
        # Music Assistant reports a new volume a moment after the command: right
        # after the duck it may still show the old one. Either means untouched.
        elif p.get("volume_level") in (was["set"], was["volume"]):
            ma.call("players/cmd/volume_set", player_id=pid, volume_level=was["volume"])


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
    if mode in ("lower", "mute"):
        try:
            _duck_local(mode)       # first: it is the quick one
        except Exception:   # noqa: BLE001 - Music Assistant still gets its turn
            core.log.exception("ducking this computer's sound failed")
        _write_state()
    if ma.configured():
        try:
            _duck_ma("mute" if mode == "mute" else "lower")
        except Exception:   # noqa: BLE001
            core.log.exception("ducking Music Assistant failed")
    _write_state()
    if _saved:
        core.log.info("ducked %d stream(s)/player(s): %s", len(_saved), mode)


def _restore():
    if not _saved:
        return
    local = {int(k[3:]): v for k, v in _saved.items() if k.startswith("pa:")}
    speakers = {k[3:]: v for k, v in _saved.items() if k.startswith("ma:")}
    try:
        if local:
            _restore_local(local)
    except Exception:   # noqa: BLE001
        core.log.exception("restoring this computer's sound failed")
    try:
        if speakers and ma.configured():
            _restore_ma(speakers)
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
    """A take starts: this computer's sound down ("lower"), off ("mute") or
    left alone ("off"). The room you are in follows its own mode (room.py)
    either way; "off" turns it down rather than mute it when it is to duck."""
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


def tick():
    """Now and then (the main window's timer): leave a room's group after a while without a take."""
    _worker.submit(_safely, room.maybe_leave)


def leave_room():
    """Leave a room's group now (the room or its mode changed, Murmel quits)."""
    _worker.submit(_safely, room.maybe_leave, True)


def wait():
    """Until every call so far is done (for tests)."""
    _worker.submit(lambda: None).result()
