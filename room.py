"""The room you dictate in: one Music Assistant speaker, and what Murmel does about it.

Each speaker has its own mode and volume N in the settings ("rooms"); one of
them is the room you are in ("room", picked in Settings or in Krake's Murmel
menu). Murmel acts on that room only, and only while it plays. A player that
plays on this computer (a web player in the browser, a Sendspin daemon here)
is no room: its sound is this computer's, which "Other sound" turns down
("players_here", rooms() finds most of them):

- "off": nothing.
- "duck": if the room is louder than N, it is turned down to N during a take.
- "cancel": its sound is taken out of the microphone; the volume stays.
- "both": cancelled, and turned down to N during a take when it is louder.
  In tests the canceller removed a quiet room well and a talking podcast in
  the pauses, but clipped the voice speaking over a loud room: turned down
  first, it never has to.

Cancelling: Murmel runs a Sendspin player of its own that nobody hears (it
plays into echo.REFERENCE). On the first take while the room plays, Murmel
joins it into the room's group, so it gets the same sound at the same moment
as the speaker; the canceller then has an exact copy to subtract. Joining
takes about two seconds and the canceller a few more to settle, so that first
take turns the room down to N instead. After IDLE_S without a take, Murmel
leaves the group again. When a grouped room is turned down, Murmel's copy
goes down by the same share: the canceller then sees no change to adjust to.

Everything here that talks to Music Assistant runs on duck.py's threads, one
call at a time: before_take on its planner while the worker waits for it.
"""
import json
import os
import socket
import subprocess
import time

import core
import echo
import ma

MODES = ("off", "duck", "cancel", "both")
DEFAULT_TO = 12         # "turn down to", when a room has none set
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
    """The room you are in and its mode: (player id, mode); ("", "off") for none.
    A player on this computer is no room: its sound is this computer's."""
    pid = cfg.get("room") or ""
    if plays_here(cfg, pid):
        return "", "off"
    mode = ((cfg.get("rooms") or {}).get(pid) or {}).get("mode", "off") if pid else "off"
    return pid, (mode if mode in MODES else "off")


def turn_down_to(cfg) -> int:
    """The volume the room you are in is turned down to (0..100)."""
    r = (cfg.get("rooms") or {}).get(cfg.get("room") or "") or {}
    try:
        return max(0, min(100, int(r.get("to", DEFAULT_TO))))
    except (TypeError, ValueError):
        return DEFAULT_TO


def cancels(mode) -> bool:
    return mode in ("cancel", "both")


def wants_player(cfg) -> bool:
    return ma.configured() and cancels(selected(cfg)[1])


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
    """At the start of a take: what to turn down this time, as
    [(player id, its volume now, the volume to set)]; empty for nothing.
    Joins the room's group when its sound is to be cancelled."""
    global _linked, _last_take
    pid, mode = selected(cfg)
    if mode == "off" or not ma.configured():
        return []
    p = ma.call("players/get", player_id=pid)
    if not ma.playing(p):
        return []
    to = turn_down_to(cfg)
    volume = p.get("volume_level")
    loud = isinstance(volume, int) and volume > to
    if mode == "duck":
        return [(pid, volume, to)] if loud else []
    _last_take = time.monotonic()
    leader = p.get("synced_to") or pid
    me = _me() if player_running() else None
    if me is None:                                  # no copy to be had: turn it down instead
        return [(pid, volume, to)] if loud else []
    members = (p if leader == pid else ma.call("players/get", player_id=leader)).get("group_members") or []
    if not (_linked and _linked[0] == leader and me in members):
        ma.call("players/cmd/set_members", target_player=leader, player_ids_to_add=[me])
        _linked = (leader, time.monotonic())
        core.log.info("joined %s's group for its copy", p.get("name"))
        return [(pid, volume, to)] if loud else []  # this take: the copy is not there yet
    settling = time.monotonic() - _linked[1] < SETTLE_S
    if not loud or (mode == "cancel" and not settling):
        return []
    plan = [(pid, volume, to)]
    mine = ma.call("players/get", player_id=me).get("volume_level")
    if isinstance(mine, int) and mine > 0:          # the copy down by the same share
        plan.append((me, mine, max(0, round(mine * to / volume))))
    return plan


def maybe_leave(force=False):
    """Leave the room's group after IDLE_S without a take (or now)."""
    global _linked
    if _linked is None or not (force or time.monotonic() - _last_take > IDLE_S):
        return
    me, _linked = _my_id, None
    if me and ma.configured():
        ma.call("players/cmd/ungroup", player_id=me)
        core.log.info("left the room's group")


def plays_here(cfg, pid) -> bool:
    """Whether a player was put under "This computer" in the settings."""
    return bool(((cfg.get("players_here") or {}).get(pid) or {}).get("here"))


def local_addresses():
    """This computer's MAC and IP addresses, lower case; empty when `ip` fails."""
    try:
        out = subprocess.run(["ip", "-j", "addr"], check=False, capture_output=True, text=True, timeout=3).stdout
        links = json.loads(out or "[]")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return set()
    found = set()
    for link in links:
        mac = (link.get("address") or "").lower()
        if mac and mac != "00:00:00:00:00:00":
            found.add(mac)
        for a in link.get("addr_info") or []:
            if a.get("local") and a["local"] not in ("127.0.0.1", "::1"):
                found.add(a["local"].lower())
    return found


def on_this_computer(p, addresses, host=None) -> bool:
    """A player that plays on this computer: its MAC or IP address is one of
    ours, or its name holds this computer's name. Web players in a browser
    show none of these: they are put under "This computer" by hand."""
    ids = (p.get("device_info") or {}).get("identifiers") or {}
    for key in ("mac_address", "ip_address"):
        if str(ids.get(key) or "").lower() in addresses:
            return True
    host = (host or socket.gethostname()).lower()
    names = f'{p.get("name") or ""} {p.get("display_name") or ""}'.lower()
    return bool(host) and host in names


def rooms():
    """The speakers Music Assistant knows, without Murmel's own:
    [(player id, name, whether it plays on this computer)]."""
    addresses = local_addresses()
    out = []
    for p in ma.call("players/all"):
        if p.get("name") == NAME or p.get("type") == "group" or not p.get("enabled", True):
            continue
        out.append((p["player_id"], p.get("display_name") or p.get("name") or p["player_id"],
                    on_this_computer(p, addresses)))
    return sorted(out, key=lambda r: r[1].lower())
