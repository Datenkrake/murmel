"""Other programs' microphones muted while you record.

While a take runs, every other program's recording stream (a web meeting in
Brave, Zoom, Teams, Discord ...) is muted through PulseAudio/PipeWire
(pactl), so the people in a meeting do not hear you dictate or talk to the
assistant. It happens at the press itself, before the duck delay, so no word
slips through. A stream that starts during the take is muted too. When the
take ends, exactly the streams Murmel muted get their sound back; one you had
muted yourself stays muted.

Left alone: Murmel's own recording and its children's (the echo canceller,
echo.py), and streams that record a speaker's monitor (the sound of a screen
share) rather than a microphone.

WirePlumber remembers a program's mute and gives it to that program's next
stream. A stream that ends while muted (you leave the meeting mid-take, or
Murmel is killed) would start the next meeting muted. So Murmel keeps such
programs ("pending") in a small file in its state folder, which outlives a
crash and a reboot, and unmutes their next stream when it starts, whenever
that is. The same file holds the streams muted right now, which the next
start unmutes after a crash.

All of it runs on one worker thread of its own, in order: the press never
waits, and the muting never queues behind the ducking's fades (duck.py).
"""
import json
import os
import re
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor

import core

MODES = ("both", "dictation", "assistant", "off")
STATE = core.STATE_DIR / "muted-mics.json"
# A stream's program, as WirePlumber's restore-stream tells one from another:
# the first of these the stream has.
_PROGRAM_KEYS = ("media.role", "application.id", "application.name", "media.name", "node.name")
_NEW = re.compile(r"'new' on source-output #(\d+)")

_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mute")
_lists = ThreadPoolExecutor(max_workers=3, thread_name_prefix="mute-list")
_lock = threading.Lock()
_take = 0               # counts the takes begun
_active = False         # a take runs (set at once by begin/end; the worker acts on it)
_muted = {}             # source-output index -> its program, muted by Murmel
_recovered = set()      # indexes of _muted read from the file: their program must match too
_pending = set()        # programs whose stream ended muted: their next stream is unmuted
_watch = None           # `pactl subscribe` while a take runs or a program is pending


def wanted(cfg, kind) -> bool:
    """Whether a take of this kind ("dictation" or "assistant") mutes the others (mute_mics)."""
    mode = cfg.get("mute_mics", "both")
    if mode not in MODES:
        mode = "both"
    return mode in ("both", kind)


# -- PulseAudio/PipeWire -------------------------------------------------------

def _pactl(*args, out=False):
    r = subprocess.run(["pactl", *args], check=False, capture_output=True, text=True, timeout=3)
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or f"pactl {args[0]} failed")
    return r.stdout if out else None


def _list(what):
    return json.loads(_pactl("-f", "json", "list", what, out=True) or "[]")


def _program(props) -> str:
    return next((f"{k}={props[k]}" for k in _PROGRAM_KEYS if props.get(k)), "")


def _ours(pid) -> bool:
    """Murmel, or a child of it (the echo canceller, the Sendspin player)."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid == os.getpid():
        return True
    try:
        with open(f"/proc/{pid}/stat") as f:
            return int(f.read().rsplit(")", 1)[1].split()[1]) == os.getpid()
    except (OSError, ValueError, IndexError):
        return False


def _streams():
    """Other programs' microphone streams: index -> (program, muted)."""
    outs, sources, clients = (f.result() for f in [_lists.submit(_list, w)
                                                   for w in ("source-outputs", "sources", "clients")])
    monitors = {s["index"] for s in sources
                if s.get("monitor_source") or str(s.get("name", "")).endswith(".monitor")}
    ours = {str(c["index"]) for c in clients
            if _ours(c.get("properties", {}).get("application.process.id"))}
    found = {}
    for s in outs:
        props = s.get("properties", {})
        if str(props.get("node.name", "")).startswith("murmel."):
            continue                    # the echo canceller's own streams (echo.py)
        if s.get("source") in monitors:
            continue                    # a speaker's sound, not a microphone
        if str(s.get("client")) in ours or _ours(props.get("application.process.id")):
            continue                    # Murmel's own recording
        found[s["index"]] = (_program(props), bool(s.get("mute")))
    return found


def _set_mute(index, on) -> bool:
    try:
        _pactl("set-source-output-mute", str(index), "1" if on else "0")
        return True
    except Exception:   # noqa: BLE001 - the stream ended meanwhile
        core.log.warning("could not %s microphone stream %s", "mute" if on else "unmute", index)
        return False


# -- the file ------------------------------------------------------------------

def _write_state():
    try:
        if _muted or _pending:
            STATE.parent.mkdir(parents=True, exist_ok=True)
            STATE.write_text(json.dumps({"muted": {str(i): p for i, p in _muted.items()},
                                         "pending": sorted(_pending)}))
        else:
            STATE.unlink(missing_ok=True)
    except OSError:
        core.log.warning("could not write %s", STATE)


def _read_state():
    try:
        saved = json.loads(STATE.read_text())
        muted = {int(i): str(p) for i, p in saved.get("muted", {}).items()}
        pending = {str(p) for p in saved.get("pending", [])}
    except (OSError, ValueError, TypeError, AttributeError):
        return
    _muted.update(muted)
    _recovered.update(muted)
    _pending.update(pending)


# -- watching for new streams ----------------------------------------------------

def _subscribe():
    return subprocess.Popen(["pactl", "subscribe"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, bufsize=1)


def _read(proc):
    for line in proc.stdout:
        if _NEW.search(line):
            _new_stream()


def _watching(on):
    """`pactl subscribe` runs (on) or not; started again if it ended."""
    global _watch
    if on:
        if _watch is not None and _watch.poll() is None:
            return
        try:
            _watch = _subscribe()
        except OSError:
            core.log.exception("could not watch for new microphone streams")
            _watch = None
            return
        threading.Thread(target=_read, args=(_watch,), daemon=True, name="mute-watch").start()
    elif _watch is not None:
        proc, _watch = _watch, None
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()


# -- on the worker -------------------------------------------------------------------

def _mute_all(first):
    """In a take: mute every other microphone stream not muted. A stream that
    starts muted during the take, of a program Murmel muted (WirePlumber gave
    it the mute), is Murmel's to unmute too; at the first look only one of a
    pending program is, as one muted then may be muted by you."""
    if not _active:
        return
    mine = (set(_pending) if first else set(_pending) | set(_muted.values())) - {""}
    added = []
    for index, (program, muted) in _streams().items():
        if index in _muted:
            continue
        if not muted:
            if _set_mute(index, True):
                _muted[index] = program
                added.append(program or str(index))
        elif program in mine:
            _muted[index] = program
            added.append(program or str(index))
    if added:
        _write_state()
        core.log.info("muted other microphones: %s", ", ".join(added))


def _unmute_all():
    """The take ended: what Murmel muted gets its sound back. A stream gone
    meanwhile leaves its program pending."""
    if _active or not _muted:
        return              # a new take began meanwhile: its end unmutes them
    now = _streams()
    back, gone, settled = [], set(), set()
    for index, program in _muted.items():
        there = now.get(index)
        if there is None or (index in _recovered and there[0] != program):
            gone.add(program)
        elif not there[1] or _set_mute(index, False):
            settled.add(program)        # WirePlumber now keeps it unmuted
            back.append(program or str(index))
        else:
            gone.add(program)
    gone -= settled | {""}               # a stream with no name: nothing to know it by again
    _pending.update(gone)
    _pending.difference_update(settled)
    _muted.clear()
    _recovered.clear()
    _write_state()
    if back:
        core.log.info("unmuted other microphones: %s", ", ".join(back))
    if gone:
        core.log.info("ended while muted, to unmute when they start again: %s", ", ".join(sorted(gone)))


def _settle_pending():
    """No take: a stream of a pending program started (WirePlumber gave it
    Murmel's mute): it gets its sound, and the program is settled."""
    if _active or not _pending:
        return
    done = []
    for index, (program, muted) in _streams().items():
        if program in _pending:
            if muted and _set_mute(index, False):
                core.log.info("unmuted %s: it ended while Murmel had it muted", program)
            done.append(program)
    if done:
        _pending.difference_update(done)
        _write_state()


def _watch_as_needed():
    _watching(_active or bool(_pending))


def _begin():
    if not _active:
        return
    _watching(True)             # first, so a stream that starts while looking is not missed
    _mute_all(first=True)


def _end():
    _unmute_all()
    _settle_pending()
    _watch_as_needed()


def _on_new():
    if _active:
        _mute_all(first=False)
    else:
        _settle_pending()
    _watch_as_needed()


def _recover():
    _read_state()
    if not (_muted or _pending):
        return
    core.log.info("unmuting what a Murmel that ended mid-take left muted")
    _end()


def _safely(fn, *args):
    try:
        fn(*args)
    except Exception:   # noqa: BLE001 - the worker thread must outlive any failure
        core.log.exception("muting microphones: %s failed", fn.__name__)


# -- the calls -------------------------------------------------------------------------

def begin() -> int:
    """A take starts: other programs' microphones are muted now. Returns the
    take, for end()."""
    global _take, _active
    with _lock:
        _take += 1
        _active = True
        take = _take
    _worker.submit(_safely, _begin)
    return take


def end(take):
    """The take `take` ended: what was muted for it gets its sound back. A
    later take's begin() since makes this do nothing (that one's end does
    it); None does nothing."""
    global _active
    with _lock:
        if take is None or take != _take or not _active:
            return
        _active = False
    _worker.submit(_safely, _end)


def _new_stream():
    """A new recording stream (from the watcher's thread)."""
    _worker.submit(_safely, _on_new)


def recover():
    """At startup: unmute what a Murmel that ended mid-take left muted."""
    _worker.submit(_safely, _recover)


def stop():
    """Murmel quits: a take still running gets its microphones back, and the watching stops."""
    global _active
    with _lock:
        _active = False
    _worker.submit(_safely, _end)
    _worker.submit(_safely, _watching, False)


def wait():
    """Until every call so far is done (Murmel quitting, and tests)."""
    _worker.submit(lambda: None).result()
