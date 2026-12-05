"""Other sound turned down while you dictate ("ducking").

When a take starts, every stream that plays on this computer (music, a video,
a call) is lowered or muted through PulseAudio/PipeWire (pactl), and so is
the Music Assistant speaker of the room you are in, as room.py says:
speakers elsewhere in the room are heard by the microphone too. When the take
ends, each gets its own volume back. One whose volume you changed meanwhile
keeps your change; one that starts during the take is left alone.

Volumes glide rather than jump: down over the fade time duck() is given, back
up over the one restore() is given (0: at once). A take that ends while the
sound is still going down comes back up from where it got to. Muting is never
faded.

What was changed is also written to a small file in the runtime directory, so
a Murmel that is killed or crashes mid-take still puts the sound back the
next time it starts.

All calls run on one worker thread, in order: pressing the key never waits for
them, and a restore always comes after its duck.
"""
import json
import math
import os
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import core
import ma
import room

MODES = ("off", "lower", "mute")
LOWER_TO = 0.2          # "lower": a fifth of each one's own volume, unless duck_to says otherwise
STATE = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp") / "murmel-ducked.json"

_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="duck")
_planner = ThreadPoolExecutor(max_workers=1, thread_name_prefix="duck-plan")   # Music Assistant's plan
# What was changed, to put back: "pa:<stream index>" -> {"volume": [raw per
# channel], "set": [...]} or {"mute": True}; "ma:<player id>" -> {"volume": 0..100,
# "set": 0..100} or {"mute": True}.
_saved = {}
_cfg = {}
FADE_STEP_S = 0.025     # a volume step this often while fading
# Counts the takes ended (stop_fade, restore): a fade down that began before
# the count moved stops where it is.
_ended = 0
_ended_lock = threading.Lock()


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


def lower_to(cfg) -> float:
    """"lower": the share of its own volume each stream keeps (duck_to, in %)."""
    try:
        pct = float(cfg.get("duck_to", LOWER_TO * 100))
    except (TypeError, ValueError):
        pct = LOWER_TO * 100
    if math.isnan(pct):
        pct = LOWER_TO * 100
    return min(max(pct, 0.0), 100.0) / 100.0


def _set_volume(index, raw):
    _pactl("set-sink-input-volume", str(index), *map(str, raw))


def _duck_local(mode):
    """Mutes at once; "lower": what to fade, [(key, from, to)]."""
    fades = []
    for index, (volume, muted) in _streams().items():
        if mode == "mute":
            if not muted:
                _pactl("set-sink-input-mute", str(index), "1")
                _saved[f"pa:{index}"] = {"mute": True}
        else:
            _saved[f"pa:{index}"] = {"volume": volume, "set": volume}
            fades.append((f"pa:{index}", volume, [int(v * lower_to(_cfg)) for v in volume]))
    return fades


def _restore_local(saved):
    """Unmutes at once; what to fade back up, [(key, from, to)]."""
    fades = []
    now = _streams()
    for index, was in saved.items():
        if index not in now:            # a stream that ended needs nothing
            continue
        volume, muted = now[index]
        if was.get("mute"):
            if muted:
                _pactl("set-sink-input-mute", str(index), "0")
        elif volume == was["set"]:      # not changed by hand meanwhile
            fades.append((f"pa:{index}", volume, was["volume"]))
    return fades


# -- Music Assistant ------------------------------------------------------------

def _duck_ma(plan):
    """What to fade for room.before_take's plan, [(key, from, to)]."""
    fades = []
    for pid, volume, to in plan:
        _saved[f"ma:{pid}"] = {"volume": volume, "set": volume}
        fades.append((f"ma:{pid}", [volume], [to]))
    return fades


def _restore_ma(saved):
    """Unmutes at once; what to fade back up, [(key, from, to)]."""
    fades = []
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
        # after the duck it may still show the old one, or a step of the fade.
        # Anything from the old volume to the one set last means untouched.
        elif _between(p.get("volume_level"), was["set"], was["volume"]):
            fades.append((f"ma:{pid}", [was["set"]], [was["volume"]]))
    return fades


def _between(v, a, b) -> bool:
    return isinstance(v, (int, float)) and min(a, b) <= v <= max(a, b)


# -- both ---------------------------------------------------------------------

def _write_state():
    try:
        if _saved:
            STATE.write_text(json.dumps(_saved))
        else:
            STATE.unlink(missing_ok=True)
    except OSError:
        pass


def _apply(key, level):
    """One volume, as a list (per channel; Music Assistant: one value 0..100)."""
    if key.startswith("pa:"):
        _set_volume(int(key[3:]), level)
        _saved[key]["set"] = level
    else:
        ma.call("players/cmd/volume_set", player_id=key[3:], volume_level=level[0])
        _saved[key]["set"] = level[0]


def _fade(fades, seconds, stopped=lambda: False, later=None):
    """Move each (key, from, to) in `fades` to its end over `seconds`,
    FADE_STEP_S a step (0: one step). `later`, a future of Music Assistant's
    plan (room.before_take), joins when it is there, with a full fade of its
    own. Stops where it is once stopped() says so; what was set last is in
    _saved, so a restore starts from there. A volume that cannot be set (a
    stream that ended) drops out."""
    running = []                    # [key, from, to, start time, level set last]

    def add(more):
        t = time.monotonic()
        running.extend([key, list(a), list(b), t, list(a)] for key, a, b in more)

    add(fades)
    while True:
        if later is not None and later.done():
            plan, later = later.result(), None
            if not stopped():
                add(_duck_ma(plan))
        if stopped():
            break
        busy = False
        changed = False
        for item in list(running):
            key, a, b, t0, last = item
            f = 1.0 if seconds <= 0 else min(1.0, (time.monotonic() - t0) / seconds)
            level = [round(x + (y - x) * f) for x, y in zip(a, b)]
            if level != last:
                try:
                    _apply(key, level)
                except Exception:   # noqa: BLE001 - gone: the others go on
                    core.log.warning("ducking: could not set %s", key)
                    running.remove(item)
                    continue
                item[4] = level
                changed = True
            busy = busy or f < 1.0
        if changed:
            _write_state()          # a Murmel killed mid-fade still finds the volume it set
        if not busy and later is None:
            break
        time.sleep(FADE_STEP_S)
    if later is not None:
        later.result()              # the room's plan, not to be used now: wait, so calls stay in order


def _plan_ma():
    try:
        return room.before_take(_cfg)
    except Exception:   # noqa: BLE001
        core.log.exception("ducking Music Assistant failed")
        return []


def _duck(mode, fade=0.0, ended=None):
    if _saved:                      # still ducked from a take before: keep the first volumes
        return

    def stopped():
        return ended is not None and _ended != ended

    later = None
    if ma.configured():
        # Asking Music Assistant takes a moment (or seconds, when it is away):
        # this computer's sound does not wait for it.
        later = _planner.submit(_plan_ma)
    fades = []
    if mode in ("lower", "mute"):
        try:
            fades = _duck_local(mode)
        except Exception:   # noqa: BLE001 - Music Assistant still gets its turn
            core.log.exception("ducking this computer's sound failed")
        _write_state()
    _fade(fades, fade, stopped, later)
    _write_state()
    if _saved:
        core.log.info("ducked %d stream(s)/player(s): %s%s", len(_saved), mode,
                      ", stopped part way" if stopped() else "")


def _restore(fade=0.0):
    if not _saved:
        return
    local = {int(k[3:]): v for k, v in _saved.items() if k.startswith("pa:")}
    speakers = {k[3:]: v for k, v in _saved.items() if k.startswith("ma:")}
    fades = []
    try:
        if local:
            fades += _restore_local(local)
    except Exception:   # noqa: BLE001
        core.log.exception("restoring this computer's sound failed")
    try:
        if speakers and ma.configured():
            fades += _restore_ma(speakers)
    except Exception:   # noqa: BLE001
        core.log.exception("restoring Music Assistant failed")
    _fade(fades, fade)
    _saved.clear()
    _write_state()


def _safely(fn, *args):
    try:
        fn(*args)
    except Exception:   # noqa: BLE001 - the worker thread must outlive any failure
        core.log.exception("ducking: %s failed", fn.__name__)


def duck(mode, fade=0.0):
    """A take starts: this computer's sound down ("lower"), off ("mute") or
    left alone ("off"). The room you are in follows its own mode and volume
    (room.py) either way. Volumes glide down over `fade` seconds."""
    _worker.submit(_safely, _duck, mode, fade, _ended)


def stop_fade():
    """The take ends: a fade down still going stops where it is. A restore follows."""
    global _ended
    with _ended_lock:
        _ended += 1


def restore(fade=0.0):
    """Give everything ducked its volume back, gliding up over `fade` seconds,
    from wherever a fade down got to. Safe to call when nothing is ducked."""
    stop_fade()
    _worker.submit(_safely, _restore, fade)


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
