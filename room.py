"""The room you dictate in: one Music Assistant speaker, and what Murmel does about it.

Each speaker has its own mode in the settings ("rooms"); one of them is the
room you are in ("room", picked in Settings or in Krake's Murmel menu). Murmel
acts on that room only, and only while it plays:

- "off": nothing.
- "duck": turned down (or muted) during a take, like this computer's sound.
- "cancel": its sound is taken out of the microphone. Murmel runs a Sendspin
  player of its own that nobody hears (it plays into echo.REFERENCE). On the
  first take while the room plays, Murmel joins it into the room's group, so
  it gets the same music at the same moment as the speaker; the canceller
  then has an exact copy to subtract. Joining takes about two seconds and the
  canceller a few more to settle, so that first take ducks the room instead.
  After IDLE_S without a take, Murmel leaves the group again.

Everything here that talks to Music Assistant runs on duck.py's worker thread.
"""
import os
import socket
import subprocess
import time

import core
import echo
import ma

MODES = ("off", "duck", "cancel")
NAME = f"Murmel ({socket.gethostname()})"
SETTINGS_DIR = core.CONFIG_DIR / "sendspin"     # its own identity, not the one of `sendspin daemon`
PORT = 8932
SETTLE_S = 4.0          # a fresh copy: the join, then the canceller finding the delay
IDLE_S = 10 * 60        # leave the room's group after this long without a take

_player = None          # the Sendspin player (a child process)
_my_id = None           # its id in Music Assistant
_linked = None          # (leader id, monotonic time joined) while in a room's group
_last_take = 0.0


def selected(cfg):
    """The room you are in and its mode: (player id, mode); ("", "off") for none."""
    pid = cfg.get("room") or ""
    mode = ((cfg.get("rooms") or {}).get(pid) or {}).get("mode", "off") if pid else "off"
    return pid, (mode if mode in MODES else "off")


def wants_player(cfg) -> bool:
    return ma.configured() and selected(cfg)[1] == "cancel"


# -- Murmel's own Sendspin player ---------------------------------------------------

def player_running() -> bool:
    return _player is not None and _player.poll() is None


def start_player():
    """From the main thread (the child ends with the thread that started it)."""
    global _player
    if player_running():
        return
    SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k != "PIPEWIRE_NODE"}
    # Its own name, so PipeWire remembers no route of another program for it,
    # and straight into the canceller's copy: never to a speaker.
    env["PIPEWIRE_PROPS"] = (f'{{ application.name = "Murmel room copy" node.name = "murmel.room-copy" '
                             f'target.object = "{echo.REFERENCE}" node.dont-reconnect = true }}')
    try:
        # setpriv: it ends when Murmel ends; KILL, as it shrugs off TERM.
        _player = subprocess.Popen(
            ["setpriv", "--pdeathsig", "KILL", "sendspin", "daemon", "--name", NAME, "--port", str(PORT),
             "--settings-dir", str(SETTINGS_DIR), "--audio-device", "pipewire",
             "--hardware-volume", "false", "--disable-mpris"],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        core.log.exception("could not start Murmel's Sendspin player (is `sendspin` installed?)")
        _player = None
        return
    core.log.info("Sendspin player %r started (pid %d)", NAME, _player.pid)


def stop_player():
    global _player, _linked
    proc, _player, _linked = _player, None, None
    if proc is not None and proc.poll() is None:
        proc.kill()
        proc.wait(timeout=2)
        core.log.info("Sendspin player stopped")


def _me():
    """Murmel's player in Music Assistant, once it has shown up there."""
    global _my_id
    if _my_id is None:
        _my_id = next((p["player_id"] for p in ma.call("players/all") if p.get("name") == NAME), None)
    return _my_id


# -- a take ------------------------------------------------------------------------

def before_take(cfg):
    """At the start of a take: the room's player to duck this time (its
    Music Assistant record), or None. Joins the room's group when its sound
    is to be cancelled."""
    global _linked, _last_take
    pid, mode = selected(cfg)
    if mode == "off" or not ma.configured():
        return None
    p = ma.call("players/get", player_id=pid)
    if not ma.playing(p):
        return None
    if mode == "duck":
        return p
    _last_take = time.monotonic()
    leader = p.get("synced_to") or pid
    me = _me() if player_running() else None
    if me is None:
        return p                                    # no copy to be had: duck instead
    members = (p if leader == pid else ma.call("players/get", player_id=leader)).get("group_members") or []
    if _linked and _linked[0] == leader and me in members:
        return p if time.monotonic() - _linked[1] < SETTLE_S else None
    ma.call("players/cmd/set_members", target_player=leader, player_ids_to_add=[me])
    _linked = (leader, time.monotonic())
    core.log.info("joined %s's group for its copy", p.get("name"))
    return p                                        # this take: still settling


def maybe_leave(force=False):
    """Leave the room's group after IDLE_S without a take (or now)."""
    global _linked
    if _linked is None or not (force or time.monotonic() - _last_take > IDLE_S):
        return
    me, _linked = _my_id, None
    if me and ma.configured():
        ma.call("players/cmd/ungroup", player_id=me)
        core.log.info("left the room's group")


def rooms():
    """The speakers Music Assistant knows: [(player id, name)], without Murmel's own."""
    out = []
    for p in ma.call("players/all"):
        if p.get("name") == NAME or p.get("type") == "group" or not p.get("enabled", True):
            continue
        out.append((p["player_id"], p.get("display_name") or p.get("name") or p["player_id"]))
    return sorted(out, key=lambda r: r[1].lower())
