from types import SimpleNamespace

import pytest

pytest.importorskip("grp", reason="the evdev listener is Linux only")

from evdev import ecodes  # noqa: E402
from pynput import keyboard

import core
import evdev_listener as el


def ev(code, value):
    return SimpleNamespace(code=code, value=value)


def test_plain_keys_translate_as_before():
    held = set()
    assert el.translate(ev(ecodes.KEY_F9, 1), held) == keyboard.Key.f9
    assert el.translate(ev(ecodes.KEY_F9, 0), held) == keyboard.Key.f9
    assert el.translate(ev(ecodes.KEY_LEFTSHIFT, 1), held) == keyboard.Key.shift_l
    assert el.translate(ev(ecodes.KEY_A, 1), held) == el._OtherKey(ecodes.KEY_A)
    assert held == {ecodes.KEY_LEFTSHIFT, ecodes.KEY_A}


def test_key_assistant_is_the_copilot_key():
    assert el.translate(ev(el.KEY_ASSISTANT, 1), set()) == core.COPILOT_KEY
    assert core.COPILOT_KEY in core.KEY_MAP["copilot"]


def test_hp_macro_folds_into_one_copilot_press_and_release():
    held = set()
    # HP: Meta down, Shift down, F23 down ... F23 up, Shift up, Meta up
    assert el.translate(ev(ecodes.KEY_LEFTMETA, 1), held) == keyboard.Key.cmd_l
    assert el.translate(ev(ecodes.KEY_LEFTSHIFT, 1), held) == keyboard.Key.shift_l
    assert el.translate(ev(el.KEY_F23, 1), held) == core.COPILOT_KEY
    assert el.translate(ev(el.KEY_F23, 0), held) == core.COPILOT_KEY
    assert el.translate(ev(ecodes.KEY_LEFTSHIFT, 0), held) == keyboard.Key.shift_l
    assert el.translate(ev(ecodes.KEY_LEFTMETA, 0), held) == keyboard.Key.cmd_l
    assert held == set()


def test_hp_macro_release_order_does_not_matter():
    held = set()
    for code in (ecodes.KEY_LEFTMETA, ecodes.KEY_LEFTSHIFT, el.KEY_F23):
        el.translate(ev(code, 1), held)
    # modifiers come up first, F23 last: the release must still be reported
    el.translate(ev(ecodes.KEY_LEFTMETA, 0), held)
    el.translate(ev(ecodes.KEY_LEFTSHIFT, 0), held)
    assert el.translate(ev(el.KEY_F23, 0), held) == core.COPILOT_KEY


def test_keychron_mic_macro_is_the_mic_key():
    held = set()
    # Keychron K8 Pro: Meta down, C down ... Meta up, C up
    assert el.translate(ev(ecodes.KEY_LEFTMETA, 1), held) == keyboard.Key.cmd_l
    assert el.translate(ev(ecodes.KEY_C, 1), held) == core.MIC_KEY
    assert el.translate(ev(ecodes.KEY_LEFTMETA, 0), held) == keyboard.Key.cmd_l
    assert el.translate(ev(ecodes.KEY_C, 0), held) == core.MIC_KEY
    assert held == set()
    assert core.MIC_KEY in core.KEY_MAP["mic_key"]


def test_plain_c_and_shift_super_c_are_not_the_mic_key():
    held = set()
    assert el.translate(ev(ecodes.KEY_C, 1), held) == el._OtherKey(ecodes.KEY_C)
    assert el.translate(ev(ecodes.KEY_C, 0), held) == el._OtherKey(ecodes.KEY_C)
    for code in (ecodes.KEY_LEFTMETA, ecodes.KEY_LEFTSHIFT):
        el.translate(ev(code, 1), held)
    assert el.translate(ev(ecodes.KEY_C, 1), held) == el._OtherKey(ecodes.KEY_C)


def test_bare_f23_is_dropped():
    assert el.translate(ev(el.KEY_F23, 1), set()) is None
    assert el.translate(ev(el.KEY_F23, 1), {ecodes.KEY_LEFTSHIFT}) is None


def test_no_access_reason_mentions_the_group():
    assert "input" in el.no_access_reason()


# --- Keyboards coming and going --------------------------------------------

class FakeDevice:
    _next_fd = 100

    def __init__(self, path):
        self.path, self.name, self.closed = path, f"dev {path}", False
        FakeDevice._next_fd += 1
        self.fd = FakeDevice._next_fd

    def close(self):
        self.closed = True


def devices_on(nodes, useless=(), unreadable=()):
    """A _Devices over a fake /dev/input: `nodes` is the live {path: inode}."""
    opened = []

    def open_device(path):
        if path in unreadable:
            raise PermissionError(path)
        opened.append(path)
        return None if path in useless else FakeDevice(path)

    return el._Devices(open_device=open_device, list_nodes=lambda: dict(nodes)), opened


def paths(devs):
    return sorted(d.path for d in devs)


def test_rescan_opens_a_keyboard_plugged_in_later():
    nodes = {"/dev/input/event1": 1}
    devices, _ = devices_on(nodes)
    assert paths(devices.rescan()[0]) == ["/dev/input/event1"]
    nodes["/dev/input/event7"] = 7
    added, removed = devices.rescan()
    assert paths(added) == ["/dev/input/event7"] and removed == []
    assert paths(devices.by_fd.values()) == ["/dev/input/event1", "/dev/input/event7"]


def test_rescan_drops_and_closes_an_unplugged_keyboard():
    nodes = {"/dev/input/event1": 1, "/dev/input/event7": 7}
    devices, _ = devices_on(nodes)
    devices.rescan()
    del nodes["/dev/input/event7"]
    added, removed = devices.rescan()
    assert added == [] and paths(removed) == ["/dev/input/event7"]
    assert removed[0].device.closed
    assert paths(devices.by_fd.values()) == ["/dev/input/event1"]


def test_a_replug_under_the_same_name_is_reopened():
    nodes = {"/dev/input/event7": 7}
    devices, _ = devices_on(nodes)
    devices.rescan()
    nodes["/dev/input/event7"] = 70   # gone and back within one scan: new inode
    added, removed = devices.rescan()
    assert paths(added) == paths(removed) == ["/dev/input/event7"]
    assert added[0] is not removed[0]


def test_useless_nodes_are_not_reopened_on_every_scan():
    nodes = {"/dev/input/event3": 3}
    devices, opened = devices_on(nodes, useless={"/dev/input/event3"})
    devices.rescan()
    devices.rescan()
    assert opened == ["/dev/input/event3"] and devices.by_fd == {}


def test_unreadable_nodes_are_tried_again():
    nodes = {"/dev/input/event9": 9}
    unreadable = {"/dev/input/event9"}
    devices, _ = devices_on(nodes, unreadable=unreadable)
    assert devices.rescan() == ([], [])
    unreadable.clear()   # udev has set the permissions by now
    assert paths(devices.rescan()[0]) == ["/dev/input/event9"]


def key(code, value):
    return SimpleNamespace(type=ecodes.EV_KEY, code=code, value=value)


def test_keys_held_on_an_unplugged_keyboard_are_released():
    pressed, released = [], []
    listener = el.Listener(on_press=pressed.append, on_release=released.append)
    dev, held = el._Dev("/dev/input/event7", 7, FakeDevice("/dev/input/event7")), set()
    # The Keychron mic key is held (Super+C) when the keyboard goes away.
    listener._handle(dev, key(ecodes.KEY_LEFTMETA, 1), held)
    listener._handle(dev, key(ecodes.KEY_C, 1), held)
    assert pressed == [keyboard.Key.cmd_l, core.MIC_KEY]
    listener._gone(dev, held)
    assert core.MIC_KEY in released and keyboard.Key.cmd_l in released
    assert held == set() and dev.down == set()


def test_released_keys_are_not_released_again_on_unplug():
    released = []
    listener = el.Listener(on_release=released.append)
    dev, held = el._Dev("/dev/input/event7", 7, FakeDevice("/dev/input/event7")), set()
    listener._handle(dev, key(ecodes.KEY_LEFTALT, 1), held)
    listener._handle(dev, key(ecodes.KEY_LEFTALT, 0), held)
    listener._gone(dev, held)
    assert released == [keyboard.Key.alt_l]


# --- The listener thread, with devices vanishing under it -------------------

import errno  # noqa: E402
import os  # noqa: E402
import threading  # noqa: E402
import time  # noqa: E402


class PipeDevice:
    """A fake input device on a pipe, so the listener's thread really waits
    on it: events are queued and a byte on the pipe wakes the listener.
    close() is evdev's: the descriptor is closed and fd becomes -1."""

    def __init__(self, path):
        self.path, self.name = path, f"dev {path}"
        self.fd, self._w = os.pipe()
        self.events, self.gone = [], False

    def send(self, *events):
        self.events.extend(events)
        os.write(self._w, b".")

    def unplug(self):
        """The kernel's view of an unplugged device: readable, and every
        read fails with ENODEV."""
        self.gone = True
        os.write(self._w, b".")

    def read(self):
        os.read(self.fd, 4096)
        if self.gone:
            raise OSError(errno.ENODEV, "No such device")
        events, self.events = self.events, []
        return iter(events)

    def close(self):
        if self.fd > -1:
            os.close(self.fd)
            os.close(self._w)
            self.fd = -1


class Bench:
    """A Listener over a fake /dev/input whose devices can be plugged in and
    out while its thread runs."""

    def __init__(self, monkeypatch, nodes):
        monkeypatch.setattr(el, "RESCAN_SECONDS", 0.05)
        self.nodes = dict(nodes)
        self.opened = {}                   # path -> the PipeDevice opened last
        self.crashes = []
        self.pressed, self.released = [], []
        self.fail_scan = False
        monkeypatch.setattr(threading, "excepthook", self.crashes.append)

        def list_nodes():
            if self.fail_scan:
                raise RuntimeError("udev had a bad day")
            return dict(self.nodes)

        def open_device(path):
            self.opened[path] = PipeDevice(path)
            return self.opened[path]

        self.listener = el.Listener(
            on_press=self.pressed.append, on_release=self.released.append,
            make_devices=lambda: el._Devices(open_device=open_device, list_nodes=list_nodes))

    def until(self, cond, timeout=3.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.01)
        return False

    def alive(self):
        return self.listener._thread.is_alive()


@pytest.fixture
def bench(monkeypatch):
    b = Bench(monkeypatch, {"/dev/input/event1": 1, "/dev/input/event7": 7})
    b.listener.start()
    yield b
    b.listener.stop()


def test_stop_ends_the_thread_without_an_error(bench):
    bench.listener.stop()
    assert not bench.listener._thread.is_alive()
    assert bench.crashes == []
    assert all(d.fd == -1 for d in bench.opened.values())   # every device let go


def test_stop_twice_and_restart_are_harmless(bench):
    bench.listener.stop()
    bench.listener.stop()
    bench.listener.start()
    bench.opened["/dev/input/event1"].send(key(ecodes.KEY_F9, 1))
    assert bench.until(lambda: bench.pressed == [keyboard.Key.f9])
    assert bench.crashes == []


def test_a_keyboard_unplugged_while_waiting_is_let_go_and_read_again_on_replug(bench):
    dock = bench.opened["/dev/input/event7"]
    dock.send(key(ecodes.KEY_LEFTALT, 1))                 # the hotkey is held ...
    assert bench.until(lambda: bench.pressed == [keyboard.Key.alt_l])
    del bench.nodes["/dev/input/event7"]
    dock.unplug()                                         # ... when the dock goes
    assert bench.until(lambda: bench.released == [keyboard.Key.alt_l])
    assert bench.until(lambda: dock.fd == -1)
    bench.nodes["/dev/input/event7"] = 70                 # back, as a new node
    assert bench.until(lambda: bench.opened["/dev/input/event7"] is not dock)
    bench.opened["/dev/input/event7"].send(key(ecodes.KEY_F9, 1))
    assert bench.until(lambda: keyboard.Key.f9 in bench.pressed)
    assert bench.alive() and bench.crashes == []


def test_a_device_closed_under_the_listener_does_not_stop_it(bench):
    """A descriptor that is no longer open (closed behind the listener's back,
    or gone with a suspend) must not end the thread: the device is dropped
    and opened again, and the others are read on."""
    dock = bench.opened["/dev/input/event7"]
    dock.send(key(ecodes.KEY_LEFTALT, 1))
    assert bench.until(lambda: bench.pressed == [keyboard.Key.alt_l])
    dock.close()
    assert bench.until(lambda: bench.released == [keyboard.Key.alt_l])
    assert bench.until(lambda: bench.opened["/dev/input/event7"] is not dock)
    bench.opened["/dev/input/event1"].send(key(ecodes.KEY_F9, 1))
    bench.opened["/dev/input/event7"].send(key(ecodes.KEY_F10, 1))
    assert bench.until(lambda: {keyboard.Key.f9, keyboard.Key.f10} <= set(bench.pressed))
    assert bench.alive() and bench.crashes == []


def test_every_device_gone_at_once_and_back(bench):
    """Suspend and resume, or the laptop's own keyboard with the dock: every
    node goes and comes back renumbered."""
    old = dict(bench.opened)
    bench.nodes.clear()
    for d in old.values():
        d.unplug()
    assert bench.until(lambda: all(d.fd == -1 for d in old.values()))
    bench.nodes.update({"/dev/input/event2": 2, "/dev/input/event8": 8})
    assert bench.until(lambda: {"/dev/input/event2", "/dev/input/event8"} <= set(bench.opened))
    bench.opened["/dev/input/event8"].send(key(ecodes.KEY_F9, 1))
    assert bench.until(lambda: bench.pressed == [keyboard.Key.f9])
    assert bench.alive() and bench.crashes == []


def test_a_failing_scan_does_not_stop_the_listener(bench):
    bench.fail_scan = True
    time.sleep(0.2)                                        # a few scans fail
    bench.fail_scan = False
    bench.opened["/dev/input/event1"].send(key(ecodes.KEY_F9, 1))
    assert bench.until(lambda: bench.pressed == [keyboard.Key.f9])
    assert bench.alive() and bench.crashes == []


def test_a_closed_descriptor_is_not_open_even_when_its_number_is_reused():
    device = PipeDevice("/dev/input/event7")
    dev = el._Dev("/dev/input/event7", 7, device)
    assert dev.is_open()
    os.close(device.fd)                       # closed behind evdev's back ...
    r, w = os.pipe()                          # ... and the number taken again
    try:
        assert not dev.is_open()
        devices = el._Devices(open_device=None, list_nodes=dict)
        devices.by_fd[dev.fd] = dev
        devices.drop(dev)
        assert devices.by_fd == {}
        os.fstat(r)                           # the new file was not closed by the drop
    finally:
        os.close(r), os.close(w), os.close(device._w)


def test_a_node_that_fails_oddly_is_skipped_and_tried_again():
    nodes = {"/dev/input/event1": 1, "/dev/input/event5": 5}
    calls = []

    def open_device(path):
        calls.append(path)
        if path.endswith("5"):
            raise RuntimeError("evdev could not describe it")
        return FakeDevice(path)

    devices = el._Devices(open_device=open_device, list_nodes=lambda: dict(nodes))
    assert paths(devices.rescan()[0]) == ["/dev/input/event1"]
    devices.rescan()
    assert calls.count("/dev/input/event5") == 2
