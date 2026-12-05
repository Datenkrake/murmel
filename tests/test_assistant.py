"""The assistant key: Krake's D-Bus calls, the Agent's socket, and the key
in the main window, offscreen, with a Krake that is not real."""
import json
import socket
import subprocess
import threading
import time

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
    run, seen = _run(0, "(true,)\n")
    assert assistant.call("ToggleConversation", run=run) == "(true,)"
    assert seen[0][:3] == ["gdbus", "call", "--session"]
    assert "de.datenkrake.Krake.ToggleConversation" in seen[0]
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
        if method == "ToggleConversation":
            raise assistant.NotRunning("gone")
        return "()"
    k = assistant.Krake(call=call)
    k.post(lambda k: k.listening(True))
    k.post(lambda k: k.listening(False))
    k.post(lambda k: k.toggle(), lambda r, e: results.append(e))
    end = time.monotonic() + 2
    while not results and time.monotonic() < end:
        time.sleep(0.01)
    assert order == [("SetListening", True), ("SetListening", False), ("ToggleConversation",)]
    assert isinstance(results[0], assistant.NotRunning)


# --- which keys --------------------------------------------------------------------------

def test_the_mic_key_is_the_assistant_key_unless_it_dictates():
    assert core.DEFAULT_CONFIG["assistant_keys"] == ["mic_key"]
    assert core.DEFAULT_CONFIG["assistant_send"] is False
    cfg = dict(core.DEFAULT_CONFIG, key="alt", extra_keys=["mic_key"],
               assistant_keys=["mic_key", "copilot", "copilot", "nonsense", "mouse_task", "mouse_back"])
    assert core.assistant_keys(cfg) == ["copilot", "mouse_task", "mouse_back"]
    cfg["learn_keys"] = ["mouse_side"]                   # shares the thumb button with mouse_back
    assert core.assistant_keys(cfg) == ["copilot", "mouse_task"]
    assert core.assistant_tap(dict(cfg, assistant_tap_ms=250)) == 0.25
    assert core.assistant_tap(dict(cfg, assistant_tap_ms="x")) == 0.4


def test_settings_offer_three_assistant_keys_and_send_right_away(app):
    dlg = gui.SettingsDialog(dict(core.DEFAULT_CONFIG, key="alt"))
    boxes = dlg.assistant_key_boxes
    assert len(boxes) == core.MAX_ASSISTANT_KEYS
    v = dlg.values()
    assert v["assistant_keys"] == ["mic_key"] and v["assistant_send"] is False and v["assistant_tap_ms"] == 400
    assert [not r.isHidden() for r in dlg.assistant_key_rows] == [True, True, False]
    boxes[1].setCurrentIndex(boxes[1].findData("copilot"))
    boxes[2].setCurrentIndex(boxes[2].findData("alt"))          # the dictation key: left out
    dlg.assistant_send_box.setChecked(True)
    dlg.assistant_tap_box.setValue(300)
    v = dlg.values()
    assert v["assistant_keys"] == ["mic_key", "copilot"]
    assert v["assistant_send"] is True and v["assistant_tap_ms"] == 300


# --- the key in the main window ----------------------------------------------------------

class FakeBus:
    """Krake on D-Bus as the tests want it: which calls came, and what fails."""

    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail or {}

    def __call__(self, method, *args):
        self.calls.append((method, *args))
        if method in self.fail:
            raise self.fail[method](method)
        return "(true,)" if method == "ToggleConversation" else "()"


@pytest.fixture
def held(window, monkeypatch):
    """The window with its assistant key (MIC KEY) pressed by name, a 0.1 s tap."""
    notes = []
    monkeypatch.setattr(core, "notify", lambda msg, urgency="normal", timeout_ms=0: notes.append(msg))
    window.cfg.update(assistant_tap_ms=100, assistant_send=False)
    window._hotkey_name = lambda: "mic_key"
    bus = FakeBus()
    window.sent = []
    window.krake_link = assistant.Krake(call=bus, send=lambda t: window.sent.append(t) or True)
    window.bus, window.notes = bus, notes
    return window


def test_holding_it_shows_krake_listening_and_the_text_goes_to_the_message_field(held, app):
    held.on_press()
    assert held.recording_active and held.recorder.recording      # records at once
    assert held.bus.calls == []                                     # Krake waits for the tap time
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app, timeout=2)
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


def test_a_tap_opens_or_closes_the_window_and_records_nothing(held, app):
    held.on_press()
    held.on_release()
    assert not held.recording_active and not held.recorder.recording
    assert wait_for(lambda: held.bus.calls == [("ToggleConversation",)], app)
    settle(app, 0.2)
    assert held.transcribed == [] and held.bus.calls == [("ToggleConversation",)]


def test_no_tap_time_opens_the_window_at_once(held, app):
    held.cfg["assistant_tap_ms"] = 0
    held.on_press()
    assert wait_for(lambda: held.bus.calls == [("SetListening", True)], app)
    held.on_release()
    assert wait_for(lambda: held.transcribed, app)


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
    assert held.transcribed == [] and ("ToggleConversation",) not in held.bus.calls


def test_a_shortcut_within_the_tap_time_never_shows_krake(held, app):
    held.on_press()
    held._last_other = "c"
    held.bridge.other_press.emit()
    app.processEvents()
    settle(app, 0.2)
    held.on_release()
    settle(app, 0.1)
    assert held.bus.calls == [] and held.transcribed == []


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


def test_without_krake_a_notice_and_nothing_is_typed(held, app):
    held.bus.fail = {"SetListening": assistant.NotRunning}
    held.on_press()
    assert wait_for(lambda: held.notes, app, timeout=2)
    assert "Krake is not running" in held.notes[0]
    assert not held.recording_active                                # the take is thrown away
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
