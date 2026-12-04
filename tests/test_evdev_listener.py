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
