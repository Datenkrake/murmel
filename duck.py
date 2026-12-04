"""Other sound turned down while you dictate ("ducking").

When a take starts, every stream that plays (music, a video, a call) is
lowered or muted through PulseAudio/PipeWire (pactl); when it ends, each one
gets its own volume back. A stream whose volume you changed meanwhile keeps
your change. Streams that start during the take are left alone.

What was changed is also written to a small file in the runtime directory, so
a Murmel that is killed or crashes mid-take still puts the sound back the
next time it starts.

All pactl calls run on one worker thread, in order: pressing the key never
waits for them, and a restore always comes after its duck.
"""
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import core

MODES = ("off", "lower", "mute")
LOWER_TO = 0.2          # "lower": a fifth of each stream's own volume
STATE = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp") / "murmel-ducked.json"

_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="duck")
_saved = {}             # stream index -> {"volume": [raw per channel], "set": [...], "mute": bool}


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
    for index, (volume, muted) in _streams().items():
        if mode == "mute":
            if muted:
                continue
            _pactl("set-sink-input-mute", str(index), "1")
            _saved[index] = {"mute": True}
        else:
            low = [int(v * LOWER_TO) for v in volume]
            _set_volume(index, low)
            _saved[index] = {"volume": volume, "set": low}
    _write_state()
    if _saved:
        core.log.info("ducked %d stream(s): %s", len(_saved), mode)


def _restore():
    if not _saved:
        return
    now = _streams()
    for index, was in list(_saved.items()):
        index = int(index)
        if index in now:            # a stream that ended needs nothing
            volume, muted = now[index]
            try:
                if was.get("mute"):
                    if muted:
                        _pactl("set-sink-input-mute", str(index), "0")
                elif volume == was["set"]:      # not changed by hand meanwhile
                    _set_volume(index, was["volume"])
            except RuntimeError:
                core.log.exception("could not restore stream %s", index)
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
    """Give every ducked stream its volume back. Safe to call when nothing is ducked."""
    _worker.submit(_safely, _restore)


def recover():
    """At startup: put back what a Murmel that ended mid-take left ducked."""
    def load():
        try:
            _saved.update({int(k): v for k, v in json.loads(STATE.read_text()).items()})
        except (OSError, ValueError):
            return
        _restore()
    _worker.submit(_safely, load)


def wait():
    """Until every call so far is done (for tests)."""
    _worker.submit(lambda: None).result()
