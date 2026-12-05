"""Evdev-based global keyboard listener.

pynput's X11 backend goes blind on Wayland (Mutter doesn't forward global
key events to XWayland's XRecord). Reading /dev/input/event* directly via
evdev works on both Wayland and Xorg regardless of window focus, so we
prefer it over pynput's Listener whenever the input group grants access.

The Microsoft Copilot key arrives in one of two ways and both are reported
to the callback as the single core.COPILOT_KEY sentinel:
  - as KEY_ASSISTANT (0x247) on standards-compliant keyboards (kernel >= 6.6);
  - as the firmware macro Super+Shift+F23 on HP laptops (verified on a ZBook
    Ultra G1a), which have no KEY_ASSISTANT at all. F23 lives on no physical
    key of a normal keyboard, so F23 while Super and Shift are down is the
    Copilot key. The Super and Shift events themselves pass through as usual;
    the GUI does not let them cancel a recording.

The microphone key of Keychron keyboards (verified on a K8 Pro) is the
firmware macro Super+C, held for as long as the key is: Super down, C down
... Super up, C up. C pressed while Super (and no Shift) is down is reported
as core.MIC_KEY, and so is the release of that C. A Super+C typed by hand
counts as the mic key as well.

Requires:
  - python3-evdev
  - membership in group `input` (sudo usermod -a -G input $USER; re-login)
"""
import errno
import glob
import grp
import os
import pwd
import select
import sys
import threading
import time
from types import SimpleNamespace

import evdev
from evdev import ecodes
from pynput import keyboard

from core import COPILOT_KEY, MIC_KEY, log

KEY_ASSISTANT = 0x247   # spelled out: python3-evdev may predate the symbol
KEY_F23 = getattr(ecodes, "KEY_F23", 0xC1)
_HP_COPILOT_MODS = {ecodes.KEY_LEFTMETA, ecodes.KEY_LEFTSHIFT}
_SUPER = {ecodes.KEY_LEFTMETA, ecodes.KEY_RIGHTMETA}
_SHIFT = {ecodes.KEY_LEFTSHIFT, ecodes.KEY_RIGHTSHIFT}
_MIC_DOWN = "mic"   # marker in `held` while a C pressed as the mic key is down

_KEY_MAP = {
    ecodes.KEY_LEFTCTRL:   keyboard.Key.ctrl_l,
    ecodes.KEY_RIGHTCTRL:  keyboard.Key.ctrl_r,
    ecodes.KEY_LEFTALT:    keyboard.Key.alt_l,
    ecodes.KEY_RIGHTALT:   keyboard.Key.alt_r,
    ecodes.KEY_LEFTSHIFT:  keyboard.Key.shift_l,
    ecodes.KEY_RIGHTSHIFT: keyboard.Key.shift_r,
    ecodes.KEY_LEFTMETA:   keyboard.Key.cmd_l,
    ecodes.KEY_RIGHTMETA:  keyboard.Key.cmd_r,
    ecodes.KEY_CAPSLOCK:   keyboard.Key.caps_lock,
    ecodes.KEY_PAUSE:      keyboard.Key.pause,
    ecodes.KEY_SCROLLLOCK: keyboard.Key.scroll_lock,
    ecodes.KEY_INSERT:     keyboard.Key.insert,
    ecodes.KEY_HOME:       keyboard.Key.home,
    ecodes.KEY_END:        keyboard.Key.end,
    ecodes.KEY_PAGEUP:     keyboard.Key.page_up,
    ecodes.KEY_PAGEDOWN:   keyboard.Key.page_down,
    # Esc cancels a running recording (gui.py); evdev only reads, so the
    # focused program gets the Esc as well.
    getattr(ecodes, "KEY_ESC", 1): keyboard.Key.esc,
    # Arrow keys pick a pie-menu mode while the hotkey is held (gui.py).
    ecodes.KEY_UP:         keyboard.Key.up,
    ecodes.KEY_DOWN:       keyboard.Key.down,
    ecodes.KEY_LEFT:       keyboard.Key.left,
    ecodes.KEY_RIGHT:      keyboard.Key.right,
}
for _i in range(1, 13):
    _KEY_MAP[getattr(ecodes, f"KEY_F{_i}")] = getattr(keyboard.Key, f"f{_i}")
_KEY_MAP[KEY_ASSISTANT] = COPILOT_KEY

# Mouse-side buttons (thumb rocker + gesture button on Logitech MX etc).
# Exposed as ("mouse", name) tuples so they slot into core.KEY_MAP as sentinels
# without needing a pynput.Key equivalent.
_KEY_MAP[ecodes.BTN_SIDE]    = ("mouse", "side")
_KEY_MAP[ecodes.BTN_EXTRA]   = ("mouse", "extra")
_KEY_MAP[ecodes.BTN_FORWARD] = ("mouse", "forward")
_KEY_MAP[ecodes.BTN_BACK]    = ("mouse", "back")
_KEY_MAP[ecodes.BTN_TASK]    = ("mouse", "task")


class _OtherKey:
    __slots__ = ("code",)
    def __init__(self, code): self.code = code
    def __hash__(self):       return hash(("_OtherKey", self.code))
    def __eq__(self, other):  return isinstance(other, _OtherKey) and other.code == self.code
    def __repr__(self):       return f"<OtherKey {self.code}>"


RESCAN_SECONDS = 2.0   # how often /dev/input is checked for keyboards plugged in


def _open_if_useful(path):
    """Open `path` if it emits keys, mouse-side buttons or pointer motion.

    Returns the open evdev device, or None for a device not worth reading.
    Raises OSError (PermissionError included) when it cannot be opened: a
    node udev has only just created may not be readable yet, so the caller
    tries it again on its next scan.

    Includes real keyboards AND mice, so mouse-side buttons can be used as
    hotkeys. Left/right/middle mouse aren't in _KEY_MAP, so normal clicks
    still pass through to the OS untouched — evdev is passive-read only.
    """
    d = evdev.InputDevice(path)
    try:
        useful = _is_useful(d)
    except Exception:
        d.close()   # gone between the open and the question: no leaked descriptor
        raise
    if useful:
        return d
    d.close()
    return None


def _is_useful(d):
    interesting_side_btns = {ecodes.BTN_SIDE, ecodes.BTN_EXTRA,
                             ecodes.BTN_FORWARD, ecodes.BTN_BACK, ecodes.BTN_TASK,
                             KEY_ASSISTANT}   # a device that only carries the Copilot key
    # Skip only ydotool's own transient virtual keyboard to avoid a
    # typing feedback loop. Do NOT skip other uinput devices — Solaar's
    # "solaar-keyboard" is a virtual re-emitter for Logitech hardware
    # and is often the ONLY device that delivers modifier release
    # events on this setup.
    name = (d.name or "").lower()
    if "ydotool" in name:
        return False
    all_caps = d.capabilities()
    caps = set(all_caps.get(ecodes.EV_KEY, []))
    is_keyboard = ecodes.KEY_A in caps and ecodes.KEY_Z in caps and ecodes.KEY_LEFTCTRL in caps
    is_useful_mouse = bool(caps & interesting_side_btns)
    # Any relative pointer (a mouse, not a touchpad) is read as well: its
    # motion drives the pie menu while the hotkey is held. Motion events
    # are only forwarded while track_motion is set, so the cost is a
    # dict lookup per event the rest of the time.
    is_pointer = ecodes.REL_X in set(all_caps.get(ecodes.EV_REL, []))
    return is_keyboard or is_useful_mouse or is_pointer


def _list_nodes():
    """{path: inode} of every /dev/input/event* node. udev makes a new node
    (a new inode) for a device plugged in again, even under the same name."""
    nodes = {}
    for path in glob.glob("/dev/input/event*"):
        try:
            nodes[path] = os.stat(path).st_ino
        except OSError:
            pass   # unplugged between the glob and the stat
    return nodes


class _Dev:
    """One device being read, and the key codes that are down on it. `fd` is
    the descriptor it was opened with: evdev sets device.fd to -1 on close."""
    __slots__ = ("path", "node", "device", "fd", "file", "down")

    def __init__(self, path, node, device):
        self.path, self.node, self.device = path, node, device
        self.fd = device.fd
        self.file = self._file()
        self.down = set()

    def _file(self):
        """What the descriptor refers to, or None when it is not open."""
        try:
            st = os.fstat(self.fd)
        except (OSError, ValueError):
            return None
        return st.st_dev, st.st_ino

    def is_open(self):
        """False once the descriptor is closed, by evdev or behind its back
        (and its number perhaps reused for another file)."""
        return getattr(self.device, "fd", -1) == self.fd and self._file() == self.file


class _Devices:
    """The input devices being read, kept in step with /dev/input as
    keyboards and mice come and go (USB replugs, Bluetooth reconnects,
    docking)."""

    def __init__(self, open_device=_open_if_useful, list_nodes=_list_nodes):
        self._open = open_device
        self._list = list_nodes
        self.by_fd = {}      # fd -> _Dev
        self._skipped = {}   # path -> inode of a node that is not worth reading

    def rescan(self):
        """Open new devices and drop vanished ones. Returns (added, removed)
        as lists of _Dev; the removed ones are already closed."""
        nodes = self._list()
        removed = [dev for dev in list(self.by_fd.values())
                   if nodes.get(dev.path) != dev.node]
        for dev in removed:
            self.drop(dev)
        self._skipped = {p: n for p, n in self._skipped.items() if nodes.get(p) == n}
        known = {dev.path for dev in self.by_fd.values()}
        added = []
        for path in sorted(nodes):
            node = nodes[path]
            if path in known or self._skipped.get(path) == node:
                continue
            try:
                device = self._open(path)
            except OSError:
                continue   # not readable (yet): try again on the next scan
            except Exception as e:
                # Gone halfway through the open, or a device evdev cannot
                # describe: this node only, and again on the next scan.
                log.debug("input device %s not opened: %s", path, e)
                continue
            if device is None:
                self._skipped[path] = node
                continue
            dev = _Dev(path, node, device)
            stale = self.by_fd.get(dev.fd)
            if stale is not None:
                # The number of a descriptor closed behind our back, reused
                # for this one: the old device is gone.
                self.by_fd.pop(dev.fd)
                removed.append(stale)
            self.by_fd[dev.fd] = dev
            added.append(dev)
        return added, removed

    def drop(self, dev):
        if self.by_fd.get(dev.fd) is dev:
            del self.by_fd[dev.fd]
        if dev.is_open():
            try:
                dev.device.close()
            except Exception:
                pass

    def drop_closed(self):
        """Drop the devices whose descriptor is no longer open. Returns them."""
        closed = [dev for dev in list(self.by_fd.values()) if not dev.is_open()]
        for dev in closed:
            self.drop(dev)
        return closed

    def close(self):
        for dev in list(self.by_fd.values()):
            self.drop(dev)


def no_access_reason():
    """Why no input device could be read: the cause first, the remedy second.

    A group change reaches only sessions started afterwards, so being in
    group `input` in the group database is not the same as this session
    having it."""
    generic = "no readable keyboard devices in /dev/input"
    try:
        group = grp.getgrnam("input")
        user = pwd.getpwuid(os.getuid())
    except KeyError:
        return generic
    if group.gr_gid in os.getgroups():
        return generic
    if user.pw_name in group.gr_mem or user.pw_gid == group.gr_gid:
        return (f"{user.pw_name} is in group `input`, but this login session started before "
                "that, so /dev/input cannot be read yet. Log out and log in again (or reboot)")
    return (f"{user.pw_name} is not in group `input`, which is needed to read /dev/input. "
            f"Run: sudo usermod -a -G input {user.pw_name}, then log out and log in again")


def translate(ev, held):
    """The key a pressed or released EV_KEY event stands for, or None when the
    event is to be dropped. `held` is the set of codes currently down; it is
    updated here and exists to recognise HP's Copilot macro (Super+Shift+F23)
    and Keychron's mic macro (Super+C)."""
    if ev.value == 1:
        held.add(ev.code)
    else:
        held.discard(ev.code)
    if ev.code == ecodes.KEY_C:
        if ev.value == 1 and held & _SUPER and not held & _SHIFT:
            held.add(_MIC_DOWN)
            return MIC_KEY
        if ev.value == 0 and _MIC_DOWN in held:
            # Keychron lets Super up before C: the C decides.
            held.discard(_MIC_DOWN)
            return MIC_KEY
    if ev.code == KEY_F23:
        if ev.value == 1:
            # The press counts only as the Copilot key; a bare F23 does not exist
            # on a normal keyboard and must never be mistaken for the hotkey.
            return COPILOT_KEY if _HP_COPILOT_MODS <= held else None
        # HP does not promise that F23 comes up before Super/Shift, so the
        # release is always the Copilot release.
        return COPILOT_KEY
    return _KEY_MAP.get(ev.code) or _OtherKey(ev.code)


class Listener:
    """Drop-in replacement for pynput.keyboard.Listener."""

    def __init__(self, on_press=None, on_release=None, on_move=None, make_devices=None):
        self._on_press = on_press
        self._on_release = on_release
        self._on_move = on_move          # on_move("rel", dx, dy) from mouse motion
        self.track_motion = False        # gui.py sets this while the hotkey is held
        self._make_devices = make_devices or _Devices
        self._devices = None
        self._thread = None
        self._stop_w = None
        self.daemon = True

    def start(self):
        devices = self._make_devices()
        devices.rescan()
        if not devices.by_fd:
            devices.close()
            raise RuntimeError(no_access_reason())
        self._devices = devices
        # The thread owns the read end and closes it; stop() owns the write end.
        stop_r, self._stop_w = os.pipe()
        self._thread = threading.Thread(target=self._run, args=(stop_r, devices), daemon=True)
        self._thread.start()

    def _run(self, stop_r, devices):
        """Read the devices until stop(). Nothing that happens to a device, and
        no surprise in a scan, ends this thread: a listener that died would
        leave Murmel running but deaf to its hotkey."""
        held = set()   # codes currently down, across all keyboards (for the Copilot macro)
        next_scan = time.monotonic() + RESCAN_SECONDS
        try:
            while True:
                try:
                    timeout = max(0.0, next_scan - time.monotonic())
                    ready = self._wait(stop_r, devices, timeout)
                    if ready is None:
                        return
                    for dev, mask in ready:
                        self._read(devices, dev, mask, held)
                    if time.monotonic() >= next_scan:
                        next_scan = time.monotonic() + RESCAN_SECONDS
                        self._rescan(devices, held)
                except Exception:
                    log.exception("keyboard listener: unexpected error; going on")
                    time.sleep(0.5)   # no busy loop should the error repeat
        finally:
            devices.close()
            try:
                os.close(stop_r)
            except OSError:
                pass

    def _wait(self, stop_r, devices, timeout):
        """Wait for input. Returns [(dev, poll mask)], or None once stop()
        was called. poll(), unlike select(), reports a descriptor that is no
        longer open (POLLNVAL) instead of failing on the whole set, and has
        no limit on descriptor numbers."""
        poller = select.poll()
        poller.register(stop_r, select.POLLIN)
        for fd in devices.by_fd:
            poller.register(fd, select.POLLIN)
        try:
            events = poller.poll(timeout * 1000)
        except InterruptedError:
            return []
        if any(fd == stop_r for fd, _ in events):
            return None
        return [(devices.by_fd[fd], mask) for fd, mask in events if fd in devices.by_fd]

    def _read(self, devices, dev, mask, held):
        if mask & select.POLLNVAL or not dev.is_open():
            # Closed under us: forget it; the next scan opens the node again.
            self._lose(devices, dev, held)
            return
        try:
            for ev in dev.device.read():
                self._handle(dev, ev, held)
        except BlockingIOError:
            pass
        except OSError as e:
            # Unplugged (ENODEV) or the like: let go of it right away, or
            # poll() reports the dead descriptor forever.
            if e.errno != errno.EINTR:
                self._lose(devices, dev, held)
            return
        if mask & (select.POLLERR | select.POLLHUP):
            self._lose(devices, dev, held)   # hung up with nothing to read

    def _rescan(self, devices, held):
        for dev in devices.drop_closed():
            self._gone(dev, held)
        added, removed = devices.rescan()
        for dev in removed:
            self._gone(dev, held)
        for dev in added:
            log.info("input device added: %s (%s)", getattr(dev.device, "name", "?"), dev.path)

    def _lose(self, devices, dev, held):
        devices.drop(dev)
        self._gone(dev, held)

    def _gone(self, dev, held):
        """A device went away: release what was still down on it, so neither
        a hotkey nor a modifier of the mic/Copilot macros stays stuck."""
        log.info("input device removed: %s (%s)", getattr(dev.device, "name", "?"), dev.path)
        for code in sorted(dev.down):
            self._handle(dev, SimpleNamespace(type=ecodes.EV_KEY, code=code, value=0), held)

    def _handle(self, dev, ev, held):
        if ev.type == ecodes.EV_REL:
            if self.track_motion and self._on_move and ev.code in (ecodes.REL_X, ecodes.REL_Y):
                try:
                    if ev.code == ecodes.REL_X:
                        self._on_move("rel", ev.value, 0)
                    else:
                        self._on_move("rel", 0, ev.value)
                except Exception as e:
                    print(f"evdev move callback error: {e}", file=sys.stderr)
            return
        if ev.type != ecodes.EV_KEY:
            return
        if ev.value == 2:
            return  # auto-repeat; pynput hides this too
        if ev.value == 1:
            dev.down.add(ev.code)
        else:
            dev.down.discard(ev.code)
        key = translate(ev, held)
        if key is None:
            return
        cb = self._on_press if ev.value == 1 else self._on_release
        if cb:
            try:
                cb(key)
            except Exception as e:
                print(f"evdev callback error: {e}", file=sys.stderr)

    def stop(self):
        """End the thread and let go of every device. The thread closes its
        own end of the pipe, so nothing it may still wait on is closed or
        cleared under it (that was the TypeError in select() on every
        restart of the listener)."""
        stop_w, self._stop_w = self._stop_w, None
        if stop_w is None:
            return
        try:
            os.write(stop_w, b"x")
        except OSError:
            pass
        if self._thread:
            self._thread.join(timeout=2)
        try:
            os.close(stop_w)
        except OSError:
            pass

    def join(self):
        if self._thread:
            self._thread.join()
