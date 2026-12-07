"""The assistant key: Krake's D-Bus calls, the Agent's socket, and the key
in the main window, offscreen, with a Krake that is not real."""
import json
import socket
import subprocess
import threading
import time

import numpy as np
import pytest

import assistant
import core

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402

import gui  # noqa: E402
import history  # noqa: E402
from test_gui import app, settle, wait_for, window  # noqa: E402,F401 - fixtures and helpers

TEXT = "Hallo Welt, das ist ein Test."


# --- talking to Krake -----------------------------------------------------------------

def test_text_is_quoted_for_gdbus():
    assert assistant.variant(True) == "true" and assistant.variant(False) == "false"
    assert assistant.variant("it's a \\ test") == "'it\\'s a \\\\ test'"


def _run(returncode, stdout="", stderr=""):
    seen = []

    def run(cmd, **kw):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, returncode, stdout, stderr)
    return run, seen


def test_a_call_names_krakes_method_and_says_why_it_failed():
    run, seen = _run(0, "()\n")
    assert assistant.call("SetListening", True, run=run) == "()"
    assert seen[0][:3] == ["gdbus", "call", "--session"]
    assert "de.datenkrake.Krake.SetListening" in seen[0] and seen[0][-1] == "true"
    run, seen = _run(0)
    assistant.call("InsertText", "Hallo", False, run=run)
    assert seen[0][-2:] == ["'Hallo'", "false"]
    with pytest.raises(assistant.NotRunning):
        assistant.call("SetListening", True, run=_run(1, stderr="Error: GDBus.Error:org.freedesktop."
                                                          "DBus.Error.ServiceUnknown: no")[0])
    with pytest.raises(assistant.Missing):
        assistant.call("InsertText", "x", True, run=_run(1, stderr="GDBus.Error:org.freedesktop."
                                                              "DBus.Error.UnknownMethod: No such method")[0])
    with pytest.raises(assistant.KrakeError):
        assistant.call("SetListening", True, run=_run(1, stderr="something else")[0])


def test_the_text_goes_to_the_message_field_or_is_sent():
    calls, sent = [], []
    k = assistant.Krake(call=lambda *a: calls.append(a) or "()", send=lambda t: sent.append(t) or True)
    assert k.deliver("Hallo", False) == "field"
    assert k.deliver("Hallo", True) == "sent"
    assert calls == [("InsertText", "Hallo", False), ("InsertText", "Hallo", True)] and sent == []


def test_a_krake_without_insert_text_sends_on_the_agents_socket_or_leaves_it_to_the_clipboard():
    def call(method, *args):
        raise assistant.Missing(method)
    sent = []
    k = assistant.Krake(call=call, send=lambda t: sent.append(t) or True)
    assert k.deliver("Hallo", True) == "sent" and sent == ["Hallo"]
    assert k.deliver("Hallo", False) == "clipboard" and sent == ["Hallo"]   # never sent unasked
    k = assistant.Krake(call=call, send=lambda t: False)                    # no Agent either
    assert k.deliver("Hallo", True) == "clipboard"


def test_krake_not_running_is_said_and_not_hidden():
    def call(method, *args):
        raise assistant.NotRunning(method)
    with pytest.raises(assistant.NotRunning):
        assistant.Krake(call=call).deliver("Hallo", True)


def test_the_agent_gets_one_line_for_the_assistant(tmp_path):
    path = tmp_path / "agent.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    server.listen(1)
    got = []

    def serve():
        conn, _ = server.accept()
        with conn:
            got.append(conn.makefile().readline())
    t = threading.Thread(target=serve)
    t.start()
    assert assistant.send_to_agent("Hallo Krake", path=path)
    t.join(2)
    server.close()
    assert json.loads(got[0]) == {"op": "send", "session": "assistant", "text": "Hallo Krake"}
    assert not assistant.send_to_agent("x", path=tmp_path / "none.sock")


def test_calls_go_in_order_and_failures_come_back():
    order, results = [], []

    def call(method, *args):
        order.append((method, *args))
        if method == "InsertText":
            raise assistant.NotRunning("gone")
        return "()"
    k = assistant.Krake(call=call)
    k.post(lambda k: k.listening(True))
    k.post(lambda k: k.listening(False))
    k.post(lambda k: k.deliver("Hallo", False), lambda r, e: results.append(e))
    end = time.monotonic() + 2
    while not results and time.monotonic() < end:
        time.sleep(0.01)
    assert order == [("SetListening", True), ("SetListening", False), ("InsertText", "Hallo", False)]
    assert isinstance(results[0], assistant.NotRunning)


# --- which keys --------------------------------------------------------------------------

def test_no_assistant_key_unless_chosen_and_none_that_dictates():
    assert core.DEFAULT_CONFIG["assistant_keys"] == []           # the installer sets the user's own
    assert core.DEFAULT_CONFIG["assistant_send"] is False
    cfg = dict(core.DEFAULT_CONFIG, key="alt", extra_keys=["mic_key"],
               assistant_keys=["mic_key", "copilot", "copilot", "nonsense", "mouse_task", "mouse_back"])
    assert core.assistant_keys(cfg) == ["copilot", "mouse_task", "mouse_back"]
    cfg["learn_keys"] = ["mouse_side"]                   # shares the thumb button with mouse_back
    assert core.assistant_keys(cfg) == ["copilot", "mouse_task"]


def test_settings_offer_three_assistant_keys_and_send_right_away(app):
    assert gui.SettingsDialog(dict(core.DEFAULT_CONFIG)).values()["assistant_keys"] == []
    dlg = gui.SettingsDialog(dict(core.DEFAULT_CONFIG, key="alt", assistant_keys=["mic_key"]))
    boxes = dlg.assistant_key_boxes
    assert len(boxes) == core.MAX_ASSISTANT_KEYS
    v = dlg.values()
    assert v["assistant_keys"] == ["mic_key"] and v["assistant_send"] is False
    assert [not r.isHidden() for r in dlg.assistant_key_rows] == [True, True, False]
    boxes[1].setCurrentIndex(boxes[1].findData("copilot"))
    boxes[2].setCurrentIndex(boxes[2].findData("alt"))          # the dictation key: left out
    dlg.assistant_send_box.setChecked(True)
    v = dlg.values()
    assert v["assistant_keys"] == ["mic_key", "copilot"]
    assert v["assistant_send"] is True
    assert v["assistant_tap_ms"] == core.DEFAULT_CONFIG["assistant_tap_ms"]
    dlg.assistant_tap_box.setValue(200)
    assert dlg.values()["assistant_tap_ms"] == 200


def test_a_tap_is_a_setting_within_the_preroll():
    assert core.assistant_tap({}) == 0.3
    assert core.assistant_tap({"assistant_tap_ms": 0}) == 0
    assert core.assistant_tap({"assistant_tap_ms": "nonsense"}) == 0.3
    assert core.assistant_tap({"assistant_tap_ms": 5000}) == core.ASSISTANT_TAP_MAX_MS / 1000
    assert core.ASSISTANT_TAP_MAX_MS <= core.PREROLL_SECONDS * 1000   # no word lost to the wait
    assert "assistant_tap_ms" in core.LIVE_SETTINGS


def test_toggle_opens_or_closes_krakes_conversation_window():
    calls = []
    k = assistant.Krake(call=lambda *a: calls.append(a) or "(true,)")
    assert k.toggle() is True and calls == [("ToggleConversation",)]
    assert assistant.Krake(call=lambda *a: "(false,)").toggle() is False


def test_a_tap_toggles_krakes_launcher_and_the_applet_brings_it_forward():
    calls = []

    def call(method, *args, to=assistant.KRAKE):
        calls.append((to[0], method, *args))
        return "(true,)" if method == "ToggleLauncher" else "()"
    assert assistant.Krake(call=call).toggle_launcher() is True
    assert calls == [("de.datenkrake.Krake", "ToggleLauncher"),
                     ("de.datenkrake.KrakeApplet", "Raise", "krake-launcher", True)]


def test_a_hidden_launcher_is_not_raised_and_a_missing_applet_is_no_failure():
    calls = []
    k = assistant.Krake(call=lambda m, *a, to=assistant.KRAKE: calls.append(m) or "(false,)")
    assert k.toggle_launcher() is False and calls == ["ToggleLauncher"]

    def no_applet(method, *args, to=assistant.KRAKE):
        if to == assistant.APPLET:
            raise assistant.NotRunning("no applet")
        return "(true,)"
    assert assistant.Krake(call=no_applet).toggle_launcher() is True


def test_the_applet_is_called_at_its_own_name():
    run, seen = _run(0, "()\n")
    assistant.call("Raise", "krake-launcher", True, to=assistant.APPLET, run=run)
    assert seen[0][3:7] == ["--dest", "de.datenkrake.KrakeApplet", "--object-path", "/de/datenkrake/KrakeApplet"]
    assert seen[0][7:] == ["--method", "de.datenkrake.KrakeApplet.Raise", "'krake-launcher'", "true"]


# --- the key in the main window ----------------------------------------------------------

class FakeBus:
    """Krake on D-Bus as the tests want it: which calls came, and what fails."""

    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail or {}

    def __call__(self, method, *args, timeout=None, to=assistant.KRAKE):
        self.calls.append((method, *args))
        if method in self.fail:
            raise self.fail[method](method)
        return "()"


@pytest.fixture
def held(window, monkeypatch):
    """The window with its assistant key (MIC KEY) pressed by name."""
    notes = []
    monkeypatch.setattr(core, "notify", lambda msg, urgency="normal", timeout_ms=0: notes.append(msg))
    window.cfg.update(assistant_keys=["mic_key"], assistant_send=False)
    window._hotkey_name = lambda: "mic_key"
    bus = FakeBus()
    window.sent = []
    window.krake_link = assistant.Krake(call=bus, send=lambda t: window.sent.append(t) or True)
    window.bus, window.notes = bus, notes
    return window


def test_holding_it_shows_krake_listening_and_the_text_goes_to_the_message_field(held, app):
    held.on_press()
    assert held.recording_active and held.recorder.recording      # records at once
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app, timeout=2)   # the window opens
    held.on_release()
    assert wait_for(lambda: ("InsertText", TEXT, False) in held.bus.calls, app)
    assert held.bus.calls == [("SetListening", True), ("SetListening", False), ("InsertText", TEXT, False)]
    settle(app, 0.1)
    assert held.typed == [] and held.notes == []                    # never into the focused program
    assert history.load(held.cfg)[-1]["app"] == "krake"


def test_it_always_holds_even_where_the_hotkeys_toggle(held, app):
    assert held.cfg["mode"] == "toggle"
    held.on_press()
    assert wait_for(lambda: held.bus.calls, app, timeout=2)
    held.on_release()                                               # let go: the take ends
    assert not held.recording_active
    assert wait_for(lambda: held.transcribed, app)


def test_send_right_away(held, app):
    held.cfg["assistant_send"] = True
    held.on_press()
    settle(app, 0.15)
    held.on_release()
    assert wait_for(lambda: ("InsertText", TEXT, True) in held.bus.calls, app)


def test_a_short_press_is_discarded_like_a_short_dictation(held, app):
    held.cfg["threshold"] = 0.5
    held.on_press()
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app)   # open at once
    held.on_release()
    assert not held.recording_active and not held.recorder.recording
    assert wait_for(lambda: held.bus.calls == [("SetListening", True), ("SetListening", False)], app)
    settle(app, 0.2)
    assert held.transcribed == [] and held.typed == [] and len(held.bus.calls) == 2


def test_a_shortcut_throws_the_take_away_and_krake_stops_listening(held, app):
    held.on_press()
    assert wait_for(lambda: held.bus.calls, app, timeout=2)
    held._last_other = "tab"
    held.bridge.other_press.emit()
    app.processEvents()
    assert not held.recording_active
    held.on_release()
    assert wait_for(lambda: held.bus.calls == [("SetListening", True), ("SetListening", False)], app)
    settle(app, 0.2)
    assert held.transcribed == [] and len(held.bus.calls) == 2


def test_esc_stops_it_too(held, app):
    held.on_press()
    assert wait_for(lambda: held.bus.calls, app, timeout=2)
    held.bridge.cancel.emit()
    app.processEvents()
    assert wait_for(lambda: held.bus.calls[-1:] == [("SetListening", False)], app)
    held.on_release()
    settle(app, 0.2)
    assert held.transcribed == [] and len(held.bus.calls) == 2


def test_the_duck_delay_holds_for_it_as_for_a_hotkey(held, app):
    held.cfg["duck_delay_ms"] = 100
    held.on_press()
    assert held.ducks == []
    assert wait_for(lambda: held.ducks == ["lower"], app, timeout=2)
    held.on_release()
    assert wait_for(lambda: held.ducks[-1:] == ["restore"], app)


def test_it_mutes_other_microphones_at_the_press_as_a_dictation_does(held, app):
    held.on_press()
    assert held.mutes == ["mute"]
    held.on_release()
    assert wait_for(lambda: held.mutes == ["mute", "unmute"], app)


def test_muting_only_while_dictating_leaves_the_assistant_alone(held, app):
    held.cfg["mute_mics"] = "dictation"
    held.on_press()
    held.on_release()
    assert wait_for(lambda: held.transcribed, app)
    assert held.mutes == []


def test_without_krake_a_notice_and_nothing_is_typed(held, app):
    held.bus.fail = {"SetListening": assistant.NotRunning}
    held.on_press()
    assert wait_for(lambda: held.notes, app, timeout=2)
    assert "Krake is not running" in held.notes[0]
    assert not held.recording_active                                # the take is thrown away
    assert held.mutes == ["mute", "unmute"]                         # and the microphones back at once
    held.on_release()
    settle(app, 0.2)
    assert held.transcribed == [] and held.typed == []


def test_krake_gone_by_the_end_leaves_the_text_on_the_clipboard(held, app):
    held.bus.fail = {"InsertText": assistant.NotRunning}
    held.on_press()
    settle(app, 0.15)
    held.on_release()
    assert wait_for(lambda: held.notes, app)
    assert QApplication.clipboard().text() == TEXT
    assert "clipboard" in held.notes[0] and held.typed == []


def test_an_older_krake_gets_no_unasked_send(held, app):
    held.bus.fail = {"InsertText": assistant.Missing}
    held.on_press()
    settle(app, 0.15)
    held.on_release()
    assert wait_for(lambda: held.notes, app)
    assert held.sent == [] and QApplication.clipboard().text() == TEXT
    held.notes.clear()
    held.cfg["assistant_send"] = True                              # asked: the Agent's socket
    held.on_press()
    settle(app, 0.15)
    held.on_release()
    assert wait_for(lambda: held.sent == [TEXT], app)
    settle(app, 0.1)
    assert held.notes == []


# --- a modifier as the assistant key (Super) ---------------------------------------------

@pytest.fixture
def super_held(held):
    """Super and MIC KEY are both assistant keys; `press(name)` presses one."""
    # The dictation key on a mouse button: with the tests' dummy pynput every
    # keyboard key is the same Key, and the dictation key would take Super.
    held.cfg.update(key="mouse_side", assistant_keys=["super", "mic_key"], duck_delay_ms=150, threshold=0.0,
                    assistant_tap_ms=0)
    assert core.assistant_keys(held.cfg) == ["super", "mic_key"]
    names = ["super"]
    held._hotkey_name = lambda: names[-1]

    def press(name):
        names.append(name)
        held.on_press()
    held.press = press
    held._mask_super_menu = lambda press: None          # no xdotool in the tests
    return held


def test_super_held_alone_tells_krake_after_the_duck_delay(super_held, app):
    held = super_held
    held.press("super")
    assert held.recording_active and held.recorder.recording      # records at once ...
    settle(app, 0.05)
    assert held.bus.calls == []                                     # ... but Krake waits
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app, timeout=2)
    held.on_release()
    assert wait_for(lambda: ("InsertText", TEXT, False) in held.bus.calls, app)
    assert held.bus.calls == [("SetListening", True), ("SetListening", False), ("InsertText", TEXT, False)]


def test_super_e_is_a_shortcut_and_krake_never_hears_of_it(super_held, app):
    held = super_held
    held.press("super")
    held._last_other = "e"
    held.bridge.other_press.emit()                                  # Super+E
    app.processEvents()
    assert not held.recording_active and not held.recorder.recording
    settle(app, 0.3)                                                # past the duck delay
    held.on_release()
    settle(app, 0.2)
    assert held.bus.calls == [] and held.transcribed == [] and held.typed == []


def test_super_shift_within_the_delay_is_a_shortcut_too(super_held, app):
    held = super_held
    held.press("super")
    held.bridge.tolerated_press.emit()                              # Super+Shift+S
    app.processEvents()
    settle(app, 0.3)
    held.on_release()
    settle(app, 0.2)
    assert held.bus.calls == [] and held.transcribed == []


def test_the_keychron_mic_key_super_c_keeps_its_take(super_held, app):
    """The Mic key is the macro Super+C: Super comes first (an assistant key
    that waits), then C as MIC KEY, the assistant key the take is for."""
    held = super_held
    held.press("super")
    held.press("mic_key")
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app, timeout=0.1)   # at once
    assert held.recording_active
    settle(app, 0.3)
    assert held.bus.calls == [("SetListening", True)]               # told once
    held.on_release()                                               # Super up, then C up
    held.on_release()
    assert wait_for(lambda: ("InsertText", TEXT, False) in held.bus.calls, app)
    assert held.bus.calls == [("SetListening", True), ("SetListening", False), ("InsertText", TEXT, False)]


def test_the_mic_key_alone_still_tells_krake_at_once(super_held, app):
    held = super_held
    held.press("mic_key")
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app, timeout=0.1)
    held.on_release()
    assert wait_for(lambda: ("InsertText", TEXT, False) in held.bus.calls, app)


def test_without_a_tap_a_tap_of_super_is_its_menu_not_a_take_for_krake(super_held, app):
    held = super_held
    held.press("super")
    held.on_release()                                               # before the duck delay
    assert not held.recording_active and not held.recorder.recording
    settle(app, 0.3)
    assert held.bus.calls == [] and held.transcribed == [] and held.typed == []


# --- a tap of Super opens Krake's window (assistant_tap_ms) -------------------------------

@pytest.fixture
def super_tap(super_held):
    super_held.cfg["assistant_tap_ms"] = 100            # the duck delay 150 ms
    masked = super_held.masked = []
    super_held._mask_super_menu = lambda press: masked.append(press)
    return super_held


def test_a_tap_of_super_opens_krakes_launcher_and_starts_nothing(super_tap, app):
    held = super_tap
    held.press("super")
    assert not held.recording_active and not held.recorder.recording    # no take yet
    assert held.masked                                                   # nor the desktop's menu
    held.on_release()
    assert wait_for(lambda: held.bus.calls == [("ToggleLauncher",)], app)
    settle(app, 0.3)                                                     # past the tap and the duck delay
    assert held.bus.calls == [("ToggleLauncher",)]                   # nothing listens, nothing sent
    assert held.mutes == [] and held.ducks == [] and not held.recorder.recording
    assert held.transcribed == [] and held.typed == [] and held.notes == []
    held.press("super")                                                  # tapped again: it closes
    held.on_release()
    assert wait_for(lambda: held.bus.calls == [("ToggleLauncher",)] * 2, app)


def test_super_held_past_the_tap_records_and_tells_krake_after_the_duck_delay(super_tap, app):
    held = super_tap
    held.press("super")
    assert wait_for(lambda: held.recording_active, app, timeout=1)       # after the tap
    assert held.mutes == ["mute"] and held.bus.calls == []
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app, timeout=2)
    held.on_release()
    assert wait_for(lambda: ("InsertText", TEXT, False) in held.bus.calls, app)
    assert ("ToggleLauncher",) not in held.bus.calls


def test_let_go_after_the_tap_but_before_krake_heard_is_nothing(super_tap, app):
    held = super_tap
    held.cfg["duck_delay_ms"] = 400
    held.press("super")
    assert wait_for(lambda: held.recording_active, app, timeout=1)
    held.on_release()
    assert not held.recording_active and not held.recorder.recording
    settle(app, 0.5)
    assert held.bus.calls == [] and held.transcribed == [] and held.mutes == ["mute", "unmute"]


def test_super_l_is_a_shortcut_not_a_tap(super_tap, app):
    held = super_tap
    held.press("super")
    held._last_other = "l"
    held.bridge.other_press.emit()                                       # Super+L
    app.processEvents()
    held.on_release()
    settle(app, 0.3)
    assert held.bus.calls == [] and held.mutes == [] and not held.recorder.recording


def test_super_shift_is_a_shortcut_not_a_tap(super_tap, app):
    held = super_tap
    held.press("super")
    held.bridge.tolerated_press.emit()                                   # Super+Shift+S
    app.processEvents()
    settle(app, 0.3)                                                     # the take never starts
    assert not held.recorder.recording
    held.on_release()
    settle(app, 0.2)
    assert held.bus.calls == [] and held.mutes == []


def test_the_mic_key_during_the_tap_starts_its_take_at_once(super_tap, app):
    held = super_tap
    held.press("super")
    held.press("mic_key")                                                # Super+C, the Mic key's macro
    assert held.recording_active
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app, timeout=0.1)
    settle(app, 0.3)
    assert held.bus.calls == [("SetListening", True)]
    held.on_release()
    held.on_release()
    assert wait_for(lambda: ("InsertText", TEXT, False) in held.bus.calls, app)
    assert ("ToggleLauncher",) not in held.bus.calls


def test_a_tap_without_krake_says_so(super_tap, app):
    held = super_tap
    held.bus.fail = {"ToggleLauncher": assistant.NotRunning}
    held.press("super")
    held.on_release()
    assert wait_for(lambda: held.notes, app)
    assert "Krake is not running" in held.notes[0]


def test_the_mic_key_has_no_tap(held, app):
    held.cfg["assistant_tap_ms"] = 300                                   # only for a modifier
    held.on_press()
    assert held.recording_active
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app, timeout=0.1)
    held.on_release()
    assert wait_for(lambda: ("InsertText", TEXT, False) in held.bus.calls, app)


# --- Krake's skill keys (Super+1 is peek) and its peek overlay ------------------------------

class _Digit:
    """1 on the digit row as evdev reports it (KEY_1)."""
    code = 2


class _Click:
    """The left button as evdev reports it (BTN_LEFT)."""
    code = 272


def test_digits_are_skill_keys_from_pynput_and_evdev():
    from pynput import keyboard
    assert gui.route_key(keyboard.KeyCode.from_char("1"), set(), recording=True) == "skill"
    assert gui.route_key(keyboard.KeyCode.from_char("9"), set(), recording=True) == "skill"
    assert gui.route_key(_Digit(), set(), recording=True) == "skill"
    assert gui.route_key(keyboard.KeyCode.from_char("0"), set(), recording=True) == "other"
    assert gui.route_key(keyboard.KeyCode.from_char("a"), set(), recording=True) == "other"


def _skill(held, key="1"):
    held._last_other = key
    held.bridge.skill_press.emit()
    QApplication.processEvents()


def test_super_1_keeps_the_take_and_it_goes_to_krake(super_held, app):
    held = super_held
    held.press("super")
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app, timeout=2)
    _skill(held, "1")                                                    # Super+1: peek
    _skill(held, "2")                                                    # Super+2: a skill
    assert held.recording_active and held.recorder.recording
    held.on_release()
    assert wait_for(lambda: ("InsertText", TEXT, False) in held.bus.calls, app)
    assert held.notes == [] and held.typed == []


def test_super_1_within_the_duck_delay_tells_krake_at_once(super_held, app):
    held = super_held
    held.cfg["duck_delay_ms"] = 400
    held.press("super")
    _skill(held)
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app, timeout=0.1)
    settle(app, 0.5)
    assert held.bus.calls == [("SetListening", True)]                    # told once
    held.on_release()
    assert wait_for(lambda: ("InsertText", TEXT, False) in held.bus.calls, app)


def test_super_1_within_the_tap_starts_the_take_at_once(super_tap, app):
    held = super_tap
    held.press("super")
    assert not held.recording_active                                     # within the tap
    _skill(held)
    assert held.recording_active and held.recorder.recording            # started now
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app, timeout=0.1)
    held.on_release()
    assert wait_for(lambda: ("InsertText", TEXT, False) in held.bus.calls, app)
    assert ("ToggleLauncher",) not in held.bus.calls                     # no tap


def test_a_digit_with_a_dictation_key_held_still_cancels(super_held, app):
    held = super_held
    held.cfg["mode"] = "hold"
    held.press("mouse_side")                                             # the dictation key
    assert held.recording_active and held._assistant is None
    _skill(held)
    assert not held.recording_active


@pytest.fixture
def listened(held, monkeypatch):
    """held, with the key gate and the listener's callbacks in front of it:
    keys go through on_press / on_release as evdev or pynput sends them."""
    from test_gui import CapturingListener
    listeners = []
    monkeypatch.setattr(gui, "_make_listener",
                        lambda p, r: listeners.append(CapturingListener(p, r)) or listeners[-1])
    held.cfg["key"] = "mouse_side"
    held.restart_listener()
    held.keys = listeners[-1]
    return held


def test_esc_clicks_and_drags_on_the_peek_overlay_keep_the_take(listened, app):
    held = listened
    held.keys.on_press(core.MIC_KEY)
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app, timeout=2)
    reply = gui.Reply()
    held.remote_command("peek-start", reply)
    assert reply.answer == "ok"
    held.keys.on_press(gui.ESC)                                          # closes the overlay
    held.keys.on_release(gui.ESC)
    held.keys.on_press(("mouse", "left"))                                # a drag, pynput
    held.keys.on_release(("mouse", "left"))
    held.keys.on_press(_Click())                           # a click, evdev
    held.keys.on_release(_Click())
    held.keys.on_press(("mouse", "right"))
    settle(app, 0.1)
    assert held.recording_active and held.recorder.recording
    reply = gui.Reply()
    held.remote_command("peek-end", reply)
    assert reply.answer == "ok" and not held._gate.peeking()
    held.keys.on_release(core.MIC_KEY)                                   # letting go ends the take
    assert wait_for(lambda: ("InsertText", TEXT, False) in held.bus.calls, app)


def test_after_the_peek_esc_cancels_again(listened, app):
    held = listened
    held.remote_command("peek-start", gui.Reply())
    held.remote_command("peek-end", gui.Reply())
    held.keys.on_press(core.MIC_KEY)
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app, timeout=2)
    held.keys.on_press(gui.ESC)
    assert wait_for(lambda: not held.recording_active, app, timeout=1)
    held.keys.on_release(core.MIC_KEY)
    settle(app, 0.2)
    assert held.transcribed == []


# --- telling Krake when the take speaks (speaking.py) ---------------------------------------

def _sound(seconds, rms):
    rng = np.random.default_rng(int(seconds * 1000 + rms))
    t = np.arange(int(seconds * 16000)) / 16000
    wobble = 0.55 + 0.45 * np.sin(2 * np.pi * 4 * t) if rms > 1000 else 1.0     # syllables
    return (rng.standard_normal(len(t)) * rms * wobble).astype(np.int16).reshape(-1, 1)


def speak(window, seconds):
    _grow(window, _sound(seconds, 3000))


def hush(window, seconds):
    _grow(window, _sound(seconds, 30))


def _grow(window, audio):
    with window.recorder.lock:
        window.recorder.current().append(audio)


def nudges(bus):
    return [c for c in bus.calls if c[0] in ("SetSpeaking", "Preview")]


class FakeLive:
    """A LiveTake whose preview has heard "Daten Krake ist da"."""

    pieces = 0

    def __init__(self):
        self.previews = 0

    def preview(self, done):
        self.previews += 1
        threading.Thread(target=done, args=("Daten Krake  ist da",), daemon=True).start()
        return True

    def cancel(self):
        pass


def test_krake_hears_when_the_held_take_speaks_and_stops(held, app):
    held.on_press()
    hush(held, 0.5)
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app, timeout=2)
    speak(held, 1.0)
    assert wait_for(lambda: nudges(held.bus) == [("SetSpeaking", True)], app, timeout=2)
    hush(held, 0.6)
    assert wait_for(lambda: nudges(held.bus) == [("SetSpeaking", True), ("SetSpeaking", False)], app, timeout=2)
    held.on_release()
    assert wait_for(lambda: ("InsertText", TEXT, False) in held.bus.calls, app)
    assert held.bus.calls == [("SetListening", True), ("SetSpeaking", True), ("SetSpeaking", False),
                              ("SetListening", False), ("InsertText", TEXT, False)]
    assert held._feed is None


def test_at_a_pause_krake_gets_what_was_heard_with_the_vocabulary(held, app, monkeypatch):
    live = FakeLive()
    monkeypatch.setattr(core, "live_take", lambda recorder, cfg: live)
    held.cfg["vocabulary"] = "Daten Krake -> Datenkrake"
    held.on_press()
    hush(held, 0.5)
    speak(held, 1.0)
    hush(held, 1.0)
    settle(app, 0.3)
    assert live.previews == 0                                       # not 1.5 s yet
    hush(held, 0.6)
    assert wait_for(lambda: ("Preview", "Datenkrake ist da") in held.bus.calls, app, timeout=2)
    assert live.previews == 1
    held.on_release()
    assert wait_for(lambda: ("InsertText", TEXT, False) in held.bus.calls, app)   # the text as ever


def test_ordinary_dictation_tells_krake_nothing(window, app):
    bus = FakeBus()
    window.krake_link = assistant.Krake(call=bus)
    window.on_press()                                               # the dictation key, toggle
    window.on_release()
    assert window.recording_active and window._feed is None
    hush(window, 0.5)
    speak(window, 1.0)
    hush(window, 2.0)
    settle(app, 0.4)
    window.on_press()
    window.on_release()
    assert wait_for(lambda: window.typed, app)
    assert bus.calls == []


def test_a_shortcut_ends_the_feed_too(held, app):
    held.on_press()
    assert wait_for(lambda: held.bus.calls, app, timeout=2)
    feed = held._feed
    held._last_other = "tab"
    held.bridge.other_press.emit()
    app.processEvents()
    assert feed.stopped and held._feed is None
