"""A click never ends a dictation take (Krake build 55): left, right and
middle clicks, from evdev or pynput, go through the listener's callbacks as
the listeners send them, and leave a held or toggled take running."""
import pytest

import core
import evdev_listener

pytest.importorskip("PyQt6")

import gui  # noqa: E402
from test_assistant import TEXT, held, listened, super_held  # noqa: E402,F401 - fixtures
from test_gui import app, keyed, settle, wait_for, window  # noqa: E402,F401 - fixtures and helpers

# The clicks as pynput's mouse hook (gui.PynputListener) and evdev
# (BTN_LEFT, BTN_RIGHT, BTN_MIDDLE: codes 272-274) report them.
PYNPUT_CLICKS = [("mouse", "left"), ("mouse", "right"), ("mouse", "middle")]
EVDEV_CLICKS = [evdev_listener._OtherKey(c) for c in (272, 273, 274)]
CLICKS = PYNPUT_CLICKS + EVDEV_CLICKS
TASK = ("mouse", "task")             # the dictation hotkey: a thumb button (mouse_task)
SUPER = next(iter(core.KEY_MAP["super"]))


def hold(window):
    """The dictation hotkey is held (push-to-talk), not tapped."""
    window.cfg["key_modes"] = {"mouse_task": "ptt"}
    window.restart_listener()


def click(keys, k):
    keys.on_press(k)
    keys.on_release(k)


def test_the_evdev_listener_reports_clicks_as_codes_272_to_274():
    held = set()
    for code, k in zip((272, 273, 274), EVDEV_CLICKS):
        ev = type("Ev", (), {"type": evdev_listener.ecodes.EV_KEY, "code": code, "value": 1})()
        assert evdev_listener.translate(ev, held) == k


def test_route_key_calls_a_click_a_click():
    for k in CLICKS:
        assert gui.route_key(k, {TASK}, recording=True) == "click"
        assert gui.route_key(k, {TASK}, recording=False) == "click"
    assert gui.route_key(TASK, {TASK}, recording=True) == "hotkey"
    assert gui.route_key("a", {TASK}, recording=True) == "other"


# --- the dictation hotkey --------------------------------------------------------

@pytest.mark.parametrize("k", CLICKS, ids=repr)
def test_a_click_leaves_a_held_take_running(keyed, app, k):
    hold(keyed)
    keys = keyed.listener_now()
    keys.on_press(TASK)
    assert keyed.recording_active and not keyed._press_toggle
    click(keys, k)
    app.processEvents()
    assert keyed.recording_active and keyed.recorder.recording and not keyed.combo
    keys.on_release(TASK)                                    # letting go ends it as usual
    assert wait_for(lambda: keyed.typed == [TEXT + " "], app)


def test_clicks_leave_a_toggled_take_running(keyed, app):
    keys = keyed.listener_now()
    keys.on_press(TASK)                                      # tap: the take starts
    keys.on_release(TASK)
    for k in CLICKS:
        click(keys, k)
    app.processEvents()
    assert keyed.recording_active and keyed.recorder.recording
    keys.on_press(TASK)                                      # tap again: it ends
    keys.on_release(TASK)
    assert wait_for(lambda: keyed.typed == [TEXT + " "], app)


def test_clicks_while_the_toggle_key_is_down_again_still_end_it(keyed, app):
    keys = keyed.listener_now()
    keys.on_press(TASK)
    keys.on_release(TASK)
    keys.on_press(TASK)                                      # the second tap, a click on the way
    click(keys, ("mouse", "left"))
    keys.on_release(TASK)
    assert wait_for(lambda: keyed.typed == [TEXT + " "], app)


def test_a_letter_during_a_held_take_still_cancels(keyed, app):
    hold(keyed)
    keys = keyed.listener_now()
    keys.on_press(TASK)
    click(keys, ("mouse", "left"))
    keys.on_press("a")                                       # a shortcut
    app.processEvents()
    assert not keyed.recording_active and keyed.status_label.text() == "Cancelled (combo)"
    keys.on_release(TASK)
    settle(app, 0.2)
    assert keyed.transcribed == [] and keyed.typed == []


def test_esc_still_cancels_after_a_click(keyed, app):
    keys = keyed.listener_now()
    keys.on_press(TASK)
    keys.on_release(TASK)
    click(keys, ("mouse", "left"))
    keys.on_press(gui.ESC)
    app.processEvents()
    assert not keyed.recording_active and keyed.status_label.text() == "Cancelled (Esc)"


@pytest.mark.parametrize("name", ["mouse_back", "mouse_forward", "mouse_side", "mouse_extra", "mouse_task"])
def test_thumb_buttons_still_start_and_end_takes(keyed, app, name):
    keyed.cfg.update(key=name, key_modes={name: "ptt"})
    keyed.restart_listener()
    keys = keyed.listener_now()
    for button in sorted(core.KEY_MAP[name]):                # pynput's and evdev's names
        keyed.typed.clear()
        keys.on_press(button)
        assert keyed.recording_active
        click(keys, ("mouse", "left"))
        keys.on_release(button)
        assert wait_for(lambda: keyed.typed == [TEXT + " "], app)


def test_with_no_take_a_click_means_nothing(keyed, app):
    status = keyed.status_label.text()
    for k in CLICKS:
        click(keyed.listener_now(), k)
    app.processEvents()
    assert not keyed.recording_active and not keyed.combo
    assert keyed.status_label.text() == status


# --- the assistant key -------------------------------------------------------------

@pytest.mark.parametrize("k", [("mouse", "left"), EVDEV_CLICKS[0], EVDEV_CLICKS[1], ("mouse", "middle")],
                         ids=repr)
def test_a_click_leaves_the_assistant_key_s_take_running_and_the_text_goes_to_krake(listened, app, k):
    held = listened
    held.keys.on_press(core.MIC_KEY)
    click(held.keys, k)
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app, timeout=2)
    click(held.keys, k)
    assert held.recording_active and held.recorder.recording
    held.keys.on_release(core.MIC_KEY)
    assert wait_for(lambda: ("InsertText", TEXT, False) in held.bus.calls, app)


@pytest.fixture
def super_listened(super_held, monkeypatch):
    """Super as the assistant key with a tap, keys through the listener."""
    from test_gui import CapturingListener
    listeners = []
    monkeypatch.setattr(gui, "_make_listener",
                        lambda p, r: listeners.append(CapturingListener(p, r)) or listeners[-1])
    super_held.cfg["assistant_tap_ms"] = 100            # the duck delay 150 ms
    super_held.masked = []
    super_held._mask_super_menu = lambda press: super_held.masked.append(press)
    super_held.restart_listener()
    super_held.keys = listeners[-1]
    super_held._hotkey_name = lambda: "super"
    return super_held


def test_a_click_within_super_s_tap_is_no_shortcut(super_listened, app):
    held = super_listened
    held.keys.on_press(SUPER)
    click(held.keys, ("mouse", "left"))                    # within the tap
    assert held.masked                                     # the desktop's menu stays shut (F24)
    assert wait_for(lambda: held.recording_active, app, timeout=1)    # held past the tap: the take
    click(held.keys, EVDEV_CLICKS[0])                      # within the duck delay
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app, timeout=2)
    held.keys.on_release(SUPER)
    assert wait_for(lambda: ("InsertText", TEXT, False) in held.bus.calls, app)
    assert ("ToggleLauncher",) not in held.bus.calls


def test_a_tap_of_super_with_a_click_is_still_a_tap(super_listened, app):
    held = super_listened
    held.keys.on_press(SUPER)
    click(held.keys, ("mouse", "left"))
    held.keys.on_release(SUPER)
    assert wait_for(lambda: held.bus.calls == [("ToggleLauncher",)], app)


def test_without_a_tap_a_click_within_the_duck_delay_still_masks_super_s_menu(super_listened, app):
    """No tap: Super's menu is kept shut (F24) once the hold was alone for the
    duck delay; a click on the way no longer makes it a shortcut."""
    held = super_listened
    held.cfg["assistant_tap_ms"] = 0
    held.keys.on_press(SUPER)
    assert held.recording_active and held.masked == []
    click(held.keys, ("mouse", "left"))
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app, timeout=2)
    assert len(held.masked) == 1
    held.keys.on_release(SUPER)
    assert wait_for(lambda: ("InsertText", TEXT, False) in held.bus.calls, app)


def test_during_a_peek_the_key_gate_still_takes_the_clicks(listened, app, monkeypatch):
    held = listened
    routed = []
    real = gui.route_key
    monkeypatch.setattr(gui, "route_key", lambda k, *a, **kw: routed.append(k) or real(k, *a, **kw))
    held.keys.on_press(core.MIC_KEY)
    held.remote_command("peek-start", gui.Reply())
    for k in CLICKS:
        click(held.keys, k)
    assert routed == [core.MIC_KEY]                        # the gate took every click
    held.remote_command("peek-end", gui.Reply())
    click(held.keys, ("mouse", "left"))
    assert routed == [core.MIC_KEY, ("mouse", "left")]     # after it, a click is a click again
    assert held.recording_active
    held.keys.on_release(core.MIC_KEY)
    assert wait_for(lambda: ("InsertText", TEXT, False) in held.bus.calls, app)
