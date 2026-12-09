"""Esc cancel, the last dictation and the history window, offscreen."""
import json
import time
import types

import numpy as np
import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402

import conftest  # noqa: E402
import core  # noqa: E402
import gui  # noqa: E402
import history  # noqa: E402
from pynput import keyboard  # noqa: E402

# The tests run on pynput's dummy backend, where every Key compares equal.
# Plain strings stand in for the configured keys; gui.ESC is the real one.
DISTINCT_KEYS = keyboard.Key.up != keyboard.Key.shift
F9 = {"f9"}


# --- which key does what ---------------------------------------------------------

# --- the main window, offscreen ----------------------------------------------------

class FakeRecorder(core.Recorder):
    def _open(self):
        pass   # no real microphone in the tests

    def start(self):
        with self.lock:
            if self._take is None:
                speech = (np.sin(np.linspace(0, 400 * np.pi, 16000)) * 8000).astype(np.int16).reshape(-1, 1)
                self._take = [speech]


class FakeListener:
    track_motion = False

    def stop(self):
        pass


@pytest.fixture
def app():
    return conftest.qt_app()


@pytest.fixture
def window(app, monkeypatch, tmp_path):
    monkeypatch.setattr(history, "HISTORY_PATH", tmp_path / "history.jsonl")
    # duck_delay_ms 0: a held key ducks at once, unless a test sets a delay.
    cfg = dict(core.DEFAULT_CONFIG, mode="toggle", threshold=0.0, duck_delay_ms=0)
    monkeypatch.setattr(core, "load_config", lambda: dict(cfg))
    # The speech model counts as there, but is never loaded: transcribe is faked below.
    monkeypatch.setattr(core, "provider_key", lambda c: "installed")
    import local_stt
    monkeypatch.setattr(local_stt, "preload", lambda *a, **kw: None)
    monkeypatch.setattr(core, "save_config", lambda c: None)
    monkeypatch.setattr(gui, "_make_listener", lambda *a, **kw: FakeListener())
    monkeypatch.setattr(core, "active_window", lambda: ("notepad", "Untitled"))
    ducks = []                                       # never the real sound of the machine
    fades = []
    monkeypatch.setattr(gui.duck, "duck", lambda mode, fade=0.0: (ducks.append(mode), fades.append(fade)))
    monkeypatch.setattr(gui.duck, "restore", lambda fade=0.0: (ducks.append("restore"), fades.append(fade)))
    monkeypatch.setattr(gui.duck, "stop_fade", lambda: ducks.append("stop"))
    monkeypatch.setattr(gui.duck, "recover", lambda: None)
    mutes = []                                       # nor the real microphones of other programs
    monkeypatch.setattr(gui.mute, "begin", lambda: mutes.append("mute") or len(mutes))
    monkeypatch.setattr(gui.mute, "end", lambda take: take is not None and mutes.append("unmute"))
    monkeypatch.setattr(gui.mute, "recover", lambda: None)
    monkeypatch.setattr(gui.echo, "start", lambda: False)        # never a real canceller
    typed = []
    monkeypatch.setattr(core, "type_text", lambda text, app="", method="paste": typed.append(text))
    transcribed = []

    def fake_transcribe(audio, c, live=None, rules=True):
        transcribed.append(len(audio))
        return "Hallo Welt, das ist ein Test."
    monkeypatch.setattr(core, "transcribe", fake_transcribe)
    monkeypatch.setattr(core, "Recorder", FakeRecorder)
    win = gui.MainWindow()
    win.typed, win.transcribed, win.ducks, win.fades, win.mutes = typed, transcribed, ducks, fades, mutes
    yield win
    win.hide()


def wait_for(cond, app, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_esc_cancels_a_toggle_recording(window, app):
    window.on_press()                 # tap: recording starts
    window.on_release()
    assert window.recorder.recording and window.recording_active
    window._target_keys = F9
    assert gui.route_key(gui.ESC, window._target_keys, window.recorder.recording) == "cancel"
    window.bridge.cancel.emit()
    app.processEvents()
    assert not window.recorder.recording and not window.recording_active
    assert window.status_label.text() == "Cancelled (Esc)"
    time.sleep(0.4)
    app.processEvents()
    assert window.transcribed == [] and window.typed == []
    assert not history.HISTORY_PATH.exists()
    # Esc again does nothing; the next tap starts a fresh recording
    window.cancel_recording()
    window.on_press()
    window.on_release()
    assert window.recorder.recording


def test_caps_lock_toggles_even_in_push_to_talk_and_its_state_follows(window, app, monkeypatch):
    synced = []
    monkeypatch.setattr(gui, "CAPS_SETTLE_S", 0.0)
    monkeypatch.setattr(gui.capslock, "sync", lambda on: synced.append(on) or True)
    window.cfg = dict(window.cfg, mode="ptt", key="alt", extra_keys=["caps_lock"])
    window.on_press(True)                 # Caps Lock: a tap starts ...
    window.on_release(True)
    assert window.recorder.recording and window.recording_active
    assert wait_for(lambda: synced and synced[-1] is True, app)       # light on while recording
    window.on_press(True)                 # ... and the next tap stops
    window.on_release(True)
    assert not window.recording_active
    assert wait_for(lambda: synced[-1] is False, app)                 # off before the text goes out
    assert wait_for(lambda: window.typed == ["Hallo Welt, das ist ein Test. "], app)
    # Alt keeps push-to-talk; Esc during a Caps Lock take switches the light off again
    window.on_press(False)
    assert window.recording_active
    window.on_release(False)
    assert not window.recording_active
    assert wait_for(lambda: len(window.typed) == 2, app)
    window.on_press(True)
    window.on_release(True)
    assert wait_for(lambda: synced[-1] is True, app)
    window.cancel_recording()
    assert wait_for(lambda: synced[-1] is False, app)


def test_caps_lock_is_left_alone_when_it_is_no_hotkey(window, app, monkeypatch):
    synced = []
    monkeypatch.setattr(gui.capslock, "sync", lambda on: synced.append(on) or True)
    window.on_press()
    window.on_release()
    time.sleep(0.3)
    app.processEvents()
    assert synced == []


def test_dictation_lands_in_history_and_can_be_inserted_again(window, app):
    window.on_press()
    window.on_release()
    window.on_press()                 # second tap: stop and transcribe
    window.on_release()
    assert wait_for(lambda: window.typed and history.HISTORY_PATH.exists(), app)
    assert window.typed == ["Hallo Welt, das ist ein Test. "]   # a space for the next dictation
    (e,) = history.load(window.cfg)
    assert (e["text"], e["raw"], e["app"], e["title"], e["provider"], e["words"]) == \
        ("Hallo Welt, das ist ein Test.", "Hallo Welt, das ist ein Test.", "notepad", "Untitled", "parakeet_local", 6)
    assert abs(e["seconds"] - 1.0) < 0.01
    window.paste_last()
    assert wait_for(lambda: len(window.typed) == 2, app)
    assert window.typed[1] == "Hallo Welt, das ist ein Test. "
    window.cfg["trailing_space"] = False
    window.paste_last()
    assert wait_for(lambda: len(window.typed) == 3, app)
    assert window.typed[2] == "Hallo Welt, das ist ein Test."
    window.copy_last()
    assert QApplication.clipboard().text() == "Hallo Welt, das ist ein Test."


def test_history_window_lists_searches_and_counts(window, app):
    for text, raw, app_name in (("Erster Text.", "äh erster text", "word"),
                                ("Zweiter Text hier.", "zweiter text hier", "firefox")):
        history.add(window.cfg, history.make_entry(text, raw, 3.0, app=app_name))
    window.open_history()
    hw = window._history_win
    assert hw.table.rowCount() == 2 and hw.table.item(0, 3).text() == "Zweiter Text hier."
    hw.search.setText("ÄH")
    assert hw.table.rowCount() == 1 and hw.spoken.toPlainText() == "äh erster text"
    hw.copy_raw_btn.click()
    assert QApplication.clipboard().text() == "äh erster text"
    assert hw.stat_labels["words"].text() == "5" and hw.stat_labels["dictations"].text() == "2"
    assert hw.stat_labels["wpm"].text() == "50"          # 5 words in 6 s
    hw.close()


def test_settings_offer_only_the_offline_models(app):
    dlg = gui.SettingsDialog(dict(core.DEFAULT_CONFIG, model="parakeet-tdt-0.6b-v3-int8", api_key="gsk_x"))
    assert not hasattr(dlg, "provider_box") and not hasattr(dlg, "api_key_edit")
    models = [dlg.model_box.itemData(i) for i in range(dlg.model_box.count())]
    assert models == [m for _, m in core.PROVIDERS["parakeet_local"]["models"]]
    v = dlg.values()
    assert (v["provider"], v["model"]) == ("parakeet_local", "parakeet-tdt-0.6b-v3-int8")
    assert "api_key" not in v and "openai_api_key" not in v


def test_settings_offer_history_and_last_dictation_keys(app):
    dlg = gui.SettingsDialog(dict(core.DEFAULT_CONFIG, key="f9", paste_last_key="f10", history_days=7))
    v = dlg.values()
    assert (v["paste_last_key"], v["copy_last_key"], v["history_days"]) == ("f10", "", 7)
    keys = [dlg.paste_key_box.itemData(i) for i in range(dlg.paste_key_box.count())]
    assert keys[0] == "" and "f10" in keys and "ctrl" not in keys and "shift" not in keys
    dlg.paste_key_box.setCurrentIndex(dlg.paste_key_box.findData("f9"))     # same as the hotkey
    dlg.history_box.setCurrentIndex(dlg.history_box.findData(0))
    v = dlg.values()
    assert v["paste_last_key"] == "" and v["history_days"] == 0


def test_up_to_five_hotkeys_are_saved_without_repeats(app):
    dlg = gui.SettingsDialog(dict(core.DEFAULT_CONFIG, key="alt", extra_keys=["mic_key", "f9"]))
    boxes = dlg.extra_key_boxes
    assert len(boxes) == core.MAX_HOTKEYS - 1 and dlg.values()["extra_keys"] == ["mic_key", "f9"]
    # the filled fields and one empty one show, the rest wait
    assert [not r.isHidden() for r in dlg.extra_key_rows] == [True, True, True, False]
    boxes[2].setCurrentIndex(boxes[2].findData("alt"))          # the main hotkey again: left out
    boxes[3].setCurrentIndex(boxes[3].findData("f9"))           # twice: once
    assert dlg.values()["extra_keys"] == ["mic_key", "f9"]
    dlg.paste_key_box.setCurrentIndex(dlg.paste_key_box.findData("f9"))
    assert dlg.values()["paste_last_key"] == ""                  # a hotkey cannot paste too


def test_up_to_three_learn_keys_none_a_dictation_key(app):
    dlg = gui.SettingsDialog(dict(core.DEFAULT_CONFIG, key="alt", learn_keys=["mic_key"]))
    boxes = dlg.learn_key_boxes
    assert len(boxes) == core.MAX_LEARN_KEYS and dlg.values()["learn_keys"] == ["mic_key"]
    assert [not r.isHidden() for r in dlg.learn_key_rows] == [True, True, False]
    boxes[1].setCurrentIndex(boxes[1].findData("f8"))
    boxes[2].setCurrentIndex(boxes[2].findData("alt"))         # the dictation key: left out
    assert [not r.isHidden() for r in dlg.learn_key_rows] == [True, True, True]
    assert dlg.values()["learn_keys"] == ["mic_key", "f8"]
    dlg.mode_boxes[boxes[1]].setCurrentIndex(1)
    assert dlg.values()["key_modes"]["f8"] == "toggle"


def test_sound_settings_are_saved(app):
    dlg = gui.SettingsDialog(dict(core.DEFAULT_CONFIG))
    assert dlg.values()["duck"] == "lower" and dlg.values()["echo_cancel"] is False
    dlg.duck_box.setCurrentIndex(dlg.duck_box.findData("mute"))
    dlg.echo_box.setChecked(True)
    assert (dlg.values()["duck"], dlg.values()["echo_cancel"]) == ("mute", True)


def test_muting_other_microphones_is_on_for_both_by_default_and_saved(app):
    dlg = gui.SettingsDialog(dict(core.DEFAULT_CONFIG))
    assert dlg.values()["mute_mics"] == "both"
    assert dlg.tabs.widget(gui.SettingsDialog.TAB_SOUND).widget().isAncestorOf(dlg.mute_box)
    assert dlg._sound_cards[1].isAncestorOf(dlg.mute_box)                    # This computer
    for mode in ("dictation", "assistant", "off"):
        dlg.mute_box.setCurrentIndex(dlg.mute_box.findData(mode))
        assert dlg.values()["mute_mics"] == mode
    assert gui.SettingsDialog(dict(core.DEFAULT_CONFIG, mute_mics="off")).values()["mute_mics"] == "off"


def test_each_room_has_its_mode_and_one_is_where_you_are(app):
    cfg = dict(core.DEFAULT_CONFIG, room="spiel",
               rooms={"spiel": {"name": "Spielzimmer", "mode": "both", "to": 14},
                      "wohn": {"name": "Wohnzimmer", "mode": "off"}})
    dlg = gui.SettingsDialog(cfg)
    assert dlg.room_box.currentData() == "spiel"
    rows = dlg.room_mode_boxes
    assert {pid: (box.currentData(), to.value()) for pid, (_, box, to) in rows.items()} == \
        {"spiel": ("both", 14), "wohn": ("off", 12)}
    assert rows["spiel"][2].isEnabled() and not rows["wohn"][2].isEnabled()     # nothing to turn down to
    dlg._fill_rooms([("spiel", "Spielzimmer", False), ("bad", "Bad", False)])   # what Music Assistant has now
    rows["bad"][1].setCurrentIndex(rows["bad"][1].findData("duck"))
    rows["bad"][2].setValue(20)
    dlg.room_box.setCurrentIndex(dlg.room_box.findData("bad"))
    v = dlg.values()
    assert v["room"] == "bad" and v["rooms"]["bad"] == {"name": "Bad", "mode": "duck", "to": 20}
    assert v["rooms"]["spiel"] == {"name": "Spielzimmer", "mode": "both", "to": 14}


def test_the_sound_tab_has_this_computer_and_the_rooms_apart(app):
    dlg = gui.SettingsDialog(dict(core.DEFAULT_CONFIG))
    assert dlg.tabs.tabText(gui.SettingsDialog.TAB_SOUND) == "Sound"
    page = dlg.tabs.widget(gui.SettingsDialog.TAB_SOUND).widget()
    for w in (dlg.duck_delay_box, dlg.duck_fade_box, dlg.duck_box, dlg.duck_to_box, dlg.echo_box,
              dlg.ma_url_edit, dlg.room_box):
        assert page.isAncestorOf(w)
    titles = [c.findChild(gui.QLabel).text() for c in dlg._sound_cards]
    assert titles[:3] == ["While you dictate", "This computer", "Rooms (Music Assistant)"]


def test_turn_down_to_is_saved_and_only_for_turning_down(app):
    dlg = gui.SettingsDialog(dict(core.DEFAULT_CONFIG, duck="lower", duck_to=35))
    assert dlg.values()["duck_to"] == 35 and dlg.duck_to_box.isEnabled()
    dlg.duck_to_box.setValue(10)
    dlg.duck_box.setCurrentIndex(dlg.duck_box.findData("off"))
    assert not dlg.duck_to_box.isEnabled() and dlg.values()["duck_to"] == 10


def test_players_on_this_computer_are_listed_apart_from_the_rooms(app):
    cfg = dict(core.DEFAULT_CONFIG, room="web",
               rooms={"spiel": {"name": "Spielzimmer", "mode": "both", "to": 14},
                      "web": {"name": "seba's Linux (Chrome)", "mode": "off"}})
    dlg = gui.SettingsDialog(cfg)
    dlg._fill_rooms([("spiel", "Spielzimmer", False), ("web", "seba's Linux (Chrome)", False),
                     ("daemon", "Sendspin here", True)])          # found by its address
    rooms = [dlg.room_box.itemData(i) for i in range(dlg.room_box.count())]
    assert rooms == ["", "spiel", "web"] and dlg.room_box.currentData() == "web"
    assert dlg.room_rows["daemon"].isHidden() and not dlg.here_rows["daemon"].isHidden()
    dlg._move_player("web", True)                                   # by hand: a web player here
    assert dlg.room_rows["web"].isHidden() and not dlg.here_rows["web"].isHidden()
    assert [dlg.room_box.itemData(i) for i in range(dlg.room_box.count())] == ["", "spiel"]
    assert dlg.room_box.currentData() == ""                         # it was the room: none now
    v = dlg.values()
    assert set(v["rooms"]) == {"spiel"} and v["room"] == ""
    assert {pid: p["here"] for pid, p in v["players_here"].items()} == \
        {"spiel": False, "web": True, "daemon": True}
    # Opened again: the hand choices stay, whatever is found.
    again = gui.SettingsDialog(dict(cfg, **v))
    again._fill_rooms([("spiel", "Spielzimmer", True), ("web", "seba's Linux (Chrome)", False)])
    assert again._players["spiel"]["here"] is False and again._players["web"]["here"] is True
    again._move_player("daemon", False)                              # back to the rooms
    assert "daemon" in again.values()["rooms"]


def test_krake_picks_the_room(window):
    saved = []
    window.cfg.update(rooms={"spiel": {"name": "Spielzimmer", "mode": "duck"}})
    gui.core.save_config = lambda c: saved.append(dict(c))
    window.remote_command("room spiel")
    assert window.cfg["room"] == "spiel" and saved[-1]["room"] == "spiel"
    window.remote_command("room")                                    # none
    assert window.cfg["room"] == ""


def test_each_hotkey_holds_or_toggles_on_its_own(app):
    cfg = dict(core.DEFAULT_CONFIG, key="alt", extra_keys=["mic_key", "caps_lock"], mode="ptt",
               key_modes={"mic_key": "toggle"})
    assert [core.key_mode(cfg, k) for k in ("alt", "mic_key", "caps_lock")] == ["ptt", "toggle", "toggle"]
    dlg = gui.SettingsDialog(cfg)
    modes = [dlg.mode_boxes[b] for b in [dlg.key_box] + dlg.extra_key_boxes]
    assert [m.currentData() for m in modes[:3]] == ["ptt", "toggle", "toggle"]
    assert not modes[3].isEnabled()                              # no key there: nothing to choose
    modes[0].setCurrentIndex(modes[0].findData("toggle"))
    modes[2].setCurrentIndex(modes[2].findData("ptt"))           # Caps Lock held, if one wants
    v = dlg.values()
    assert v["key_modes"] == {"alt": "toggle", "mic_key": "toggle", "caps_lock": "ptt"}
    assert v["mode"] == "toggle"                                 # the main key's, for the rest
    box = dlg.extra_key_boxes[2]
    box.setCurrentIndex(box.findData("f9"))                      # a new key starts as "mode" says
    assert modes[3].isEnabled() and modes[3].currentData() == "ptt"


def test_the_pressed_hotkey_decides_hold_or_toggle(window):
    window.cfg = dict(window.cfg, key="alt", extra_keys=["f9"], mode="ptt", key_modes={"f9": "toggle"})
    window.start_listener()
    window._hotkey_name = lambda: "alt"         # the tests' dummy keys all look alike
    window.on_press()
    assert window.recording_active and not window._session_toggle    # held
    window._discard_take()
    window.recording_active = False
    window.key_held = False
    window._hotkey_name = lambda: "f9"
    window.on_press()
    assert window.recording_active and window._session_toggle        # toggles


def test_any_hotkey_starts_a_dictation(window):
    window.cfg = dict(window.cfg, key="f9", extra_keys=["mic_key", "f10"])
    window.start_listener()
    assert window._target_keys == core.KEY_MAP["f9"] | core.KEY_MAP["mic_key"] | core.KEY_MAP["f10"]
    assert gui.route_key(core.MIC_KEY, window._target_keys, False) == "hotkey"


def test_an_old_second_hotkey_becomes_the_list(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text('{"provider": "parakeet_local", "key": "alt", "key2": "mic_key"}')
    monkeypatch.setattr(core, "CONFIG_PATH", path)
    cfg = core.load_config()
    assert cfg["extra_keys"] == ["mic_key"] and "key2" not in cfg
    assert core.hotkeys(cfg) == ["alt", "mic_key"]




# --- closing hides into the tray, starting again shows the window ---------------------

class _Close:
    """A QCloseEvent as the window manager sends it (spontaneous) or as Quit,
    an update or the session end send it."""
    def __init__(self, spontaneous):
        self._spontaneous, self.ignored = spontaneous, False

    def spontaneous(self):
        return self._spontaneous

    def ignore(self):
        self.ignored = True


class _Tray:
    def __init__(self, visible=True):
        self.visible = visible

    def isVisible(self):
        return self.visible


def test_closing_by_hand_hides_into_the_tray_and_says_so_once(window, monkeypatch):
    quits, notes, saved = [], [], []
    monkeypatch.setattr(gui.QApplication, "quit", lambda: quits.append(True))
    monkeypatch.setattr(core, "notify", lambda msg, urgency="normal", timeout_ms=1500: notes.append(msg))
    monkeypatch.setattr(core, "save_config", lambda c: saved.append(dict(c)))
    window.tray = _Tray()
    window.show()
    first = _Close(spontaneous=True)
    window.closeEvent(first)
    assert first.ignored and not window.isVisible() and not quits
    assert len(notes) == 1 and "background" in notes[0]
    assert saved[-1]["tray_hint_shown"] is True
    window.show()
    window.closeEvent(_Close(spontaneous=True))
    assert len(notes) == 1 and not quits                      # the notice comes once


def test_starting_again_shows_the_running_window(window, app, monkeypatch):
    monkeypatch.setattr(gui, "SHOW_SERVER", f"brepper-test-{time.monotonic_ns()}")
    shown = []
    monkeypatch.setattr(window, "show_window", lambda: shown.append(True))
    assert gui.ask_running_to_show() is False                 # nobody listens yet
    server = gui.listen_for_show(window)
    assert server.isListening()
    assert gui.ask_running_to_show() is True
    assert wait_for(lambda: shown, app)
    server.close()


def test_a_socket_command_runs_after_the_socket_is_done_with(window, app, monkeypatch):
    """Krake's Settings item writes "settings\\n" and closes. The Settings
    dialog runs an event loop of its own; run inside the socket's readyRead,
    that loop deleted the socket under Qt's feet and Murmel crashed
    (SIGSEGV in QIODevice::channelReadyRead) once the dialog closed."""
    import socket
    import sys
    monkeypatch.setattr(gui, "SHOW_SERVER", f"brepper-test-{time.monotonic_ns()}")
    calls = []

    def remote_command(command):
        inside, frame = [], sys._getframe()
        while frame:
            if (frame.f_code.co_qualname.startswith("listen_for_show.")
                    and frame.f_code.co_name != "<lambda>"):    # not the deferred call itself
                inside.append(frame.f_code.co_name)
            frame = frame.f_back
        calls.append((command, inside))

    monkeypatch.setattr(window, "remote_command", remote_command)
    server = gui.listen_for_show(window)
    path = server.fullServerName()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:   # as Krake sends it
        sock.connect(path)
        sock.sendall(b"settings\n")
    assert wait_for(lambda: calls, app)
    assert calls == [("settings", [])]
    server.close()
    from PyQt6.QtCore import QEvent
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)   # the closed connection, now


def test_a_socket_closed_after_its_command_ran_survives_a_garbage_collection(window, app, monkeypatch):
    """Krake's Settings item writes "settings\\n" and closes a moment later.
    The Settings dialog, built in between, sets off Python's garbage
    collector, which took the connection's handlers (unreachable once the
    connection's own function had returned) for garbage and freed them; the
    disconnect then called freed code: SIGSEGV, and the dialog stayed a black
    window until the crashed Murmel was gone. A crash here ends the test run."""
    import gc
    import socket
    monkeypatch.setattr(gui, "SHOW_SERVER", f"brepper-test-{time.monotonic_ns()}")
    calls = []

    def remote_command(command):
        gc.collect()                       # what building the dialog sets off
        calls.append(command)

    monkeypatch.setattr(window, "remote_command", remote_command)
    server = gui.listen_for_show(window)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:   # as Krake sends it
        sock.connect(server.fullServerName())
        sock.sendall(b"settings\n")
        assert wait_for(lambda: calls, app)            # the command ran, the socket still open
    from PyQt6.QtCore import QEvent
    for _ in range(20):                                 # Qt sees the close; the connection goes
        app.processEvents()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        time.sleep(0.01)
    gc.collect()
    assert calls == ["settings"]
    server.close()


def test_tray_start_and_minimize_keep_the_window_off_the_taskbar(window, app, monkeypatch):
    monkeypatch.setattr(window, "tray", types.SimpleNamespace(isVisible=lambda: True))
    assert gui.starts_in_tray(["gui.py", "--tray"], window)
    assert not gui.starts_in_tray(["gui.py"], window)
    monkeypatch.setattr(core, "provider_key", lambda c: "")   # setup not done: the window shows
    assert not gui.starts_in_tray(["gui.py", "--tray"], window)
    window.show()
    window.showMinimized()
    assert wait_for(lambda: not window.isVisible(), app, timeout=2)


def test_route_key():
    route = gui.route_key
    assert route("f9", F9, recording=False) == "hotkey"
    assert route(gui.ESC, F9, recording=True) == "cancel"
    assert route("f9", F9, recording=True) == "hotkey"
    paste, copy = {"f10"}, {"pause"}
    assert route("f10", F9, False, paste_keys=paste, copy_keys=copy) == "paste_last"
    assert route("pause", F9, False, paste_keys=paste, copy_keys=copy) == "copy_last"
    assert route("f10", F9, True, paste_keys=paste) == "other"       # not while recording
    assert route("a", F9, recording=True) == "other"
    assert route(("mouse", "left"), F9, recording=True) == "click"   # a click is nothing to a take
    if DISTINCT_KEYS:
        assert route(gui.ESC, F9, recording=False) == "other"        # Esc is just Esc then
        assert route(keyboard.Key.shift, F9, recording=True) == "tolerated"


def test_every_ui_string_has_a_german_translation():
    import ast
    import i18n
    from pathlib import Path
    root = Path(gui.__file__).parent
    missing = []
    for name in ("gui.py", "core.py", "history.py", "local_stt.py", "welcome.py", "learn.py", "overlay.py"):
        for n in ast.walk(ast.parse((root / name).read_text(encoding="utf-8"))):
            if (isinstance(n, ast.Call) and getattr(n.func, "id", "") == "tr" and n.args
                    and isinstance(n.args[0], ast.Constant) and n.args[0].value not in i18n.DE):
                missing.append(f"{name}:{n.lineno}")
    assert missing == []


def test_main_window_welcomes_when_nothing_can_recognise_speech(window, monkeypatch):
    """First start: the three steps of welcome.py; "Set it up myself"
    opens the settings."""
    import welcome
    calls = []
    monkeypatch.setattr(window, "open_settings", lambda **kw: calls.append(kw))

    def chose(way):
        def run(dlg):
            dlg.choice = way
            return gui.QDialog.DialogCode.Accepted
        return run
    monkeypatch.setattr(welcome.WelcomeDialog, "exec", chose(welcome.USE_LOCAL))
    window.first_run()
    assert calls == []
    monkeypatch.setattr(welcome.WelcomeDialog, "exec", chose(welcome.USE_ADVANCED))
    window.first_run()
    assert calls == [{}]


def test_quit_from_the_menu_or_without_a_tray_quits(window, monkeypatch):
    quits = []
    monkeypatch.setattr(gui.QApplication, "quit", lambda: quits.append(True))
    monkeypatch.setattr(core, "notify", lambda *a, **kw: None)
    window.tray = _Tray()
    asked = _Close(spontaneous=False)                         # Quit, the session end
    window.closeEvent(asked)
    assert not asked.ignored and quits == [True]
    window.tray = None                                        # no tray: nothing would bring it back
    window.closeEvent(_Close(spontaneous=True))
    assert quits == [True, True]
    window.tray = _Tray(visible=False)
    window.closeEvent(_Close(spontaneous=True))
    assert quits == [True, True, True]


def test_tray_icon_is_light_on_a_dark_linux_panel(app, monkeypatch):
    def colour(icon):
        img = icon.pixmap(64, 64).toImage()
        return img.pixelColor(32, 20).lightness()
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "X-Cinnamon")
    assert colour(gui.make_tray_icon({})) > 200
    assert colour(gui.make_tray_icon({"tray_icon": "dark"})) < 80
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    assert colour(gui.make_tray_icon({})) < 80


def test_super_hold_masks_the_desktop_menu_but_a_tap_does_not(window, app, monkeypatch):
    sent = []
    monkeypatch.setattr(core, "IS_LINUX", True)
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    real_run = gui.subprocess.run

    def run(cmd, **kw):
        if cmd[:2] == ["xdotool", "key"]:
            sent.append(cmd)
            return None
        return real_run(cmd, **kw)
    monkeypatch.setattr(gui.subprocess, "run", run)
    window.cfg.update(key="super", mode="ptt", threshold=0.2)
    window.on_press()                                   # held past the threshold
    assert wait_for(lambda: sent, app, timeout=2)
    assert sent == [["xdotool", "key", "F24"]]
    window.on_release()
    sent.clear()
    window.on_press()                                   # a quick tap
    window.on_release()
    end = time.monotonic() + 0.4
    while time.monotonic() < end:
        app.processEvents()
    assert sent == []


def test_the_pill_shows_while_dictating_and_fades_after(window, app):
    window.cfg["pill"] = "bottom"
    window._make_pill()
    pill = window.pill
    assert pill is not None and not pill.isVisible()
    assert pill.testAttribute(gui.Qt.WidgetAttribute.WA_ShowWithoutActivating)   # never takes the focus
    window.set_status("recording", "Recording...")
    assert pill.isVisible() and pill._state == "recording"
    window.set_status("transcribing", "Transcribing...")
    assert pill._state == "busy"
    window.set_status("ready", "Ready")
    assert wait_for(lambda: not pill.isVisible(), app, timeout=2)
    window.cfg["pill"] = "off"
    window._make_pill()
    assert window.pill is None
    window.set_status("recording", "Recording...")                                 # nothing to show


def test_the_learn_key_learns_from_the_last_dictation_and_tests_it_in_sentences(window, app, monkeypatch):
    import learn
    kept = []
    monkeypatch.setattr(learn, "save_sample", lambda right, audio: kept.append(right) or "x.wav")
    window.cfg.update(learn_keys=["f10"], vocabulary="", word_samples_days=30)
    key = ["f9"]
    window._hotkey_name = lambda: key[0]

    def press_release():
        window.on_press()                               # toggle: tap to start, tap to stop
        window.on_release()
        window.key_held = False

    press_release()                                     # a normal dictation...
    press_release()
    assert wait_for(lambda: window.typed, app, timeout=3)
    assert window.typed == ["Hallo Welt, das ist ein Test. "]
    n = len(window.transcribed)
    key[0] = "f10"
    press_release()                                     # ...then the learn key: no new recording
    win = window._learn_win
    assert win.isVisible() and not window.recording_active and len(window.transcribed) == n
    assert win.edit.text() == "Hallo Welt, das ist ein Test." and win.takes[0]["audio"] is not None
    win.edit.setText("Hallo Datenkrake, das ist ein Test.")      # the wrong word fixed in the sentence
    win.edit.returnPressed.emit()                       # Enter: confirmed
    assert win.practising and win.right == "Datenkrake" and win.variants() == ["Welt"]
    press_release()                                     # a test take, in the same sentence...
    press_release()
    assert wait_for(lambda: len(win.takes) == 2, app, timeout=3)
    assert win.takes[1]["variant"] == "Welt"            # ...heard wrong in the same place
    assert win.variants() == ["Welt"]                   # once, not twice
    assert window.typed == ["Hallo Welt, das ist ein Test. "]   # a test take is not typed
    win.edit.returnPressed.emit()                       # Enter: learn it
    assert "Welt -> Datenkrake" in window.cfg["vocabulary"]
    assert kept == ["Datenkrake", "Datenkrake"]         # both takes, as Privacy allows


def test_a_word_said_right_can_be_learned_as_it_is(app):
    import learn
    win = learn.LearnWindow("Ruf Datenkrake an.", None, "F10")
    win.open()
    win.edit.returnPressed.emit()                       # nothing changed, nothing selected
    assert not win.practising
    win.edit.setSelection(4, 10)                        # "Datenkrake"
    win.edit.returnPressed.emit()
    assert win.right == "Datenkrake" and win.variants() == []


def test_a_selected_word_gets_corrections_to_click(app):
    import learn
    win = learn.LearnWindow("Das liegt im Daten Krake Repository.", None, "F10",
                            suggest=lambda sel, sent: ["Datenkrake", "Daten-Krake"] if sel == "Daten Krake" else [])
    win.open()
    win.edit.setSelection(13, 11)                       # "Daten Krake"
    win._show_suggestions()
    assert win.suggestions == ["Datenkrake", "Daten-Krake"] and not win.chips.isHidden()
    win._take_suggestion(0)                             # a click on the first, or Ctrl+1
    assert win.edit.text() == "Das liegt im Datenkrake Repository." and win.edit.selectedText() == "Datenkrake"
    win.edit.returnPressed.emit()
    assert win.right == "Datenkrake" and win.variants() == ["Daten Krake"]
    assert win.chips.isHidden()                         # no corrections once confirmed


def test_esc_in_the_learn_window_learns_nothing(app):
    import learn
    got = []
    win = learn.LearnWindow("Murmel.", None, "F10")
    win.learned.connect(lambda r, h: got.append((r, h)))
    win.open()
    assert win.edit.text() == "Murmel."
    win.keyPressEvent(type("E", (), {"key": lambda self: gui.Qt.Key.Key_Escape})())
    assert got == [] and not win.isVisible()


def test_privacy_has_its_own_page_with_history_and_word_recordings(app):
    dlg = gui.SettingsDialog(dict(core.DEFAULT_CONFIG, history_days=7, word_samples_days=0))
    assert dlg.tabs.tabText(gui.SettingsDialog.TAB_PRIVACY) == "Privacy"
    assert dlg.history_box.currentData() == 7 and dlg.samples_box.currentData() == 0
    dlg.history_box.setCurrentIndex(dlg.history_box.findData(0))           # off
    dlg.samples_box.setCurrentIndex(dlg.samples_box.findData(30))
    v = dlg.values()
    assert v["history_days"] == 0 and v["word_samples_days"] == 30


def test_a_learned_word_keeps_its_take_only_when_allowed(window, monkeypatch):
    import learn
    kept = []
    monkeypatch.setattr(learn, "save_sample", lambda right, audio: kept.append(right))
    window.cfg.update(word_samples_days=0, vocabulary="")
    window.learn_word("Murmel", [], None, [object()])
    assert kept == [] and window.cfg["vocabulary"] == "Murmel"
    window.cfg["word_samples_days"] = 30
    window.learn_word("Krake", ["Kracke"], 3.0, [object()])
    assert kept == ["Krake"] and window.cfg["hotword_bonus"]["Krake"] == 3.0
    assert window.cfg["vocabulary"] == "Murmel\nKracke -> Krake"


def test_names_and_terms_is_a_list_that_edits_the_text(app):
    cfg = dict(core.DEFAULT_CONFIG, vocabulary="Daten Krake -> Datenkrake\nMurmel",
               hotword_bonus={"Datenkrake": 3.0, "Murmel": 1.5})
    dlg = gui.SettingsDialog(cfg)
    wl = dlg.word_list
    assert [w for w, _ in core.vocabulary_words(dlg.vocab_edit.toPlainText())] == ["Datenkrake", "Murmel"]
    wl.add_edit.setText("Agent Deck")
    wl.add_edit.returnPressed.emit()
    assert dlg.vocab_edit.toPlainText().endswith("Agent Deck")
    wl._change(core.forget_word(dlg.vocab_edit.toPlainText(), "Murmel"), forget="Murmel")
    v = dlg.values()
    assert v["vocabulary"] == "Daten Krake -> Datenkrake\nAgent Deck"
    assert v["hotword_bonus"] == {"Datenkrake": 3.0}                 # a forgotten word loses its preference
    wl.as_text.setChecked(True)                                       # the raw text, for anything unusual
    assert not dlg.vocab_edit.isHidden() and wl.scroll.isHidden()


def test_under_krake_there_is_no_main_window_only_settings(window, monkeypatch):
    opened = []
    monkeypatch.setattr(window, "open_settings", lambda tab=0: opened.append(tab))
    window.krake = True
    window.show_window()                                 # a second start, or an old Krake menu
    window.remote_command("settings")                    # Krake's Settings item
    assert opened == [0, 0] and not window.isVisible()


def test_how_the_text_is_inserted_is_in_settings_too(app):
    dlg = gui.SettingsDialog(dict(core.DEFAULT_CONFIG, output_method="type", trailing_space=False))
    assert dlg.output_box.currentData() == "type" and not dlg.space_box.isChecked()
    dlg.output_box.setCurrentIndex(dlg.output_box.findData("paste"))
    dlg.space_box.setChecked(True)
    v = dlg.values()
    assert v["output_method"] == "paste" and v["trailing_space"] is True


# --- the duck delay: a held hotkey records at once, ducks after duck_delay_ms alone --

def held_alt(window, ms=100):
    window.cfg.update(key="alt", mode="ptt", key_modes={}, duck_delay_ms=ms)
    window.start_listener()
    window._hotkey_name = lambda: "alt"         # the tests' dummy keys all look alike


def settle(app, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def test_a_held_hotkey_records_at_once_and_ducks_only_after_the_delay(window, app):
    held_alt(window, 100)
    window.on_press()
    assert window.recording_active and window.recorder.recording     # no word lost
    assert window.status_label.text() == "Recording..."
    assert window.ducks == []                                        # the sound waits
    assert wait_for(lambda: window.ducks == ["lower"], app, timeout=2)
    window.on_release()
    assert wait_for(lambda: window.typed == ["Hallo Welt, das ist ein Test. "], app)
    assert window.ducks == ["lower", "stop", "restore"]                # a fade down stops, then up


def test_other_microphones_are_muted_at_the_press_and_back_after_the_trailing_audio(window, app):
    held_alt(window, 100)
    window.on_press()
    assert window.mutes == ["mute"] and window.ducks == []             # before the duck delay
    assert wait_for(lambda: window.ducks == ["lower"], app, timeout=2)
    window.on_release()
    assert window.mutes == ["mute"]                                    # the trailing audio still comes
    assert wait_for(lambda: window.mutes == ["mute", "unmute"], app)


def test_a_shortcut_gives_the_other_microphones_back_at_once(window, app):
    held_alt(window, 100)
    window.on_press()
    window._last_other = "tab"
    window.bridge.other_press.emit()
    app.processEvents()
    assert window.mutes == ["mute", "unmute"]
    window.on_release()
    settle(app, 0.2)
    assert window.mutes == ["mute", "unmute"]


def test_a_toggle_take_keeps_them_muted_until_it_ends(window, app):
    window.on_press()
    window.on_release()                                                # tap: recording
    settle(app, 0.1)
    assert window.mutes == ["mute"]
    window.on_press()                                                  # tap: done
    window.on_release()
    assert wait_for(lambda: window.mutes == ["mute", "unmute"], app)


def test_muting_only_for_the_assistant_leaves_a_dictation_alone(window, app):
    window.cfg["mute_mics"] = "assistant"
    window.on_press()
    window.on_release()
    window.on_press()
    window.on_release()
    assert wait_for(lambda: window.transcribed, app)
    assert window.mutes == []


def test_a_hand_edit_of_the_setting_applies_at_the_next_press(window, app, monkeypatch, tmp_path):
    path = tmp_path / "config.json"
    monkeypatch.setattr(core, "CONFIG_PATH", path)
    path.write_text(json.dumps({"mute_mics": "off"}))
    window.on_press()
    window.on_release()
    assert window.mutes == []
    window.cancel_recording()


def test_a_shortcut_within_the_delay_never_ducks_and_is_thrown_away(window, app):
    held_alt(window, 100)
    window.on_press()                                   # Alt down: recording ...
    window._last_other = "tab"
    window.bridge.other_press.emit()                    # ... Tab: a shortcut
    app.processEvents()
    assert not window.recording_active and not window.recorder.recording
    settle(app, 0.25)                                   # well past the delay, Alt still down
    assert "lower" not in window.ducks
    window.on_release()
    settle(app, 0.05)
    assert window.transcribed == [] and window.typed == []


def test_shift_within_the_delay_is_a_shortcut_too_but_not_after_it(window, app):
    held_alt(window, 100)
    window.on_press()
    window.bridge.tolerated_press.emit()                # Alt+Shift: switch the layout
    app.processEvents()
    assert not window.recording_active
    settle(app, 0.25)
    assert "lower" not in window.ducks
    window.on_release()
    assert window.transcribed == []
    window.on_press()                                   # held alone: ducks ...
    assert wait_for(lambda: "lower" in window.ducks, app, timeout=2)
    window.bridge.tolerated_press.emit()                # ... and Shift then changes nothing
    app.processEvents()
    assert window.recording_active


def test_let_go_before_the_delay_never_ducks_and_the_min_hold_decides(window, app):
    held_alt(window, 100)
    window.cfg["threshold"] = 0.5                       # a short tap is discarded, as ever
    window.on_press()
    window.on_release()
    settle(app, 0.25)
    assert not window.recording_active and "lower" not in window.ducks
    assert window.transcribed == [] and window.typed == []
    window.on_press()                                   # the next hold works as usual
    assert wait_for(lambda: window.ducks[-1:] == ["lower"], app, timeout=2)


def test_a_new_press_is_not_ducked_by_the_timer_of_the_one_before(window, app):
    held_alt(window, 150)
    window.cfg["threshold"] = 0.5
    window.on_press()
    window.on_release()                                 # a tap, discarded
    settle(app, 0.1)
    window.cfg["duck_delay_ms"] = 400
    window.on_press()                                   # the first timer runs out in this hold
    settle(app, 0.15)
    assert "lower" not in window.ducks
    assert wait_for(lambda: "lower" in window.ducks, app, timeout=2)


def test_no_delay_ducks_at_once(window, app):
    held_alt(window, 0)
    window.on_press()
    assert window.recording_active and window.ducks == ["lower"]


def test_a_toggling_key_ducks_at_once_whatever_the_delay(window, app):
    window.cfg.update(key="alt", mode="toggle", duck_delay_ms=500)
    window.start_listener()
    window.on_press()
    assert window.recording_active and window.ducks == ["lower"]


def test_a_hand_edit_of_the_delay_applies_at_the_next_press(window, app, monkeypatch, tmp_path):
    path = tmp_path / "config.json"
    monkeypatch.setattr(core, "CONFIG_PATH", path)
    held_alt(window, 500)
    path.write_text(json.dumps({"duck_delay_ms": 0, "key": "f9"}))
    window.on_press()
    assert window.ducks == ["lower"]                    # no wait any more
    assert window.cfg["duck_delay_ms"] == 0 and window.cfg["key"] == "alt"   # only this setting


def test_the_fade_times_go_to_the_duck_and_the_restore(window, app):
    held_alt(window, 0)
    window.cfg.update(duck_fade_ms=120, duck_fade_up_ms=640)
    window.on_press()
    window.on_release()
    assert wait_for(lambda: "restore" in window.ducks, app)
    assert window.ducks == ["lower", "stop", "restore"] and window.fades == [0.12, 0.64]


def test_a_shortcut_after_the_duck_fades_straight_back_up(window, app):
    held_alt(window, 0)
    window.cfg.update(duck_fade_ms=400, duck_fade_up_ms=300)
    window.on_press()
    window._last_other = "tab"
    window.bridge.other_press.emit()
    app.processEvents()
    assert window.ducks == ["lower", "restore"] and window.fades == [0.4, 0.3]
    assert window.transcribed == []


def test_a_hand_edit_of_the_fade_applies_at_the_next_press(window, app, monkeypatch, tmp_path):
    path = tmp_path / "config.json"
    monkeypatch.setattr(core, "CONFIG_PATH", path)
    held_alt(window, 0)
    path.write_text(json.dumps({"duck_fade_ms": 0, "duck_fade_up_ms": 900}))
    window.on_press()
    window.on_release()
    assert wait_for(lambda: "restore" in window.ducks, app)
    assert window.fades == [0, 0.9]


def test_settings_save_the_duck_delay(app):
    dlg = gui.SettingsDialog(dict(core.DEFAULT_CONFIG, duck_delay_ms=250))
    assert dlg.values()["duck_delay_ms"] == 250
    dlg.duck_delay_box.setValue(175)
    assert dlg.values()["duck_delay_ms"] == 175
    assert "hold_delay_ms" not in dlg.values()
    assert (dlg.values()["duck_fade_ms"], dlg.values()["duck_fade_up_ms"]) == (300, 500)
    dlg.duck_fade_box.setValue(0)
    dlg.duck_fade_up_box.setValue(800)
    assert (dlg.values()["duck_fade_ms"], dlg.values()["duck_fade_up_ms"]) == (0, 800)


def test_a_hand_edit_survives_murmel_saving_for_something_else(window, monkeypatch, tmp_path):
    path = tmp_path / "config.json"
    monkeypatch.setattr(core, "CONFIG_PATH", path)
    saved = []
    monkeypatch.setattr(core, "save_config", lambda c: saved.append(dict(c)))
    path.write_text(json.dumps({"duck_delay_ms": 350}))
    window.on_trailing_space_changed(not window.cfg.get("trailing_space", True))
    assert saved[-1]["duck_delay_ms"] == 350


# --- Krake's Keys window: Murmel's keys changed, paused and recorded from outside ---------

MOUSE_TASK = ("mouse", "task")


class CapturingListener(FakeListener):
    def __init__(self, on_press, on_release):
        self.on_press, self.on_release = on_press, on_release


@pytest.fixture
def keyed(window, monkeypatch, tmp_path):
    """The window with its listener's callbacks at hand, its key the mouse's
    task button (a sentinel, unlike pynput's dummy keys) and its config.json in tmp_path."""
    path = tmp_path / "config.json"
    monkeypatch.setattr(core, "CONFIG_PATH", path)
    listeners = []
    monkeypatch.setattr(gui, "_make_listener",
                        lambda p, r: listeners.append(CapturingListener(p, r)) or listeners[-1])
    window.cfg["key"] = "mouse_task"
    window.restart_listener()
    window.listener_now = lambda: listeners[-1]
    window.config_path = path
    return window


def krake_writes(path, **keys):
    """Krake's Keys window: only the key fields change in config.json."""
    cfg = json.loads(path.read_text()) if path.exists() else {}
    cfg.update(keys)
    path.write_text(json.dumps(cfg, indent=2))


def test_reload_keys_after_a_hand_edit_changes_what_starts_a_take(keyed):
    krake_writes(keyed.config_path, key="mic_key")
    reply = gui.Reply()
    keyed.remote_command("reload-keys", reply)
    assert reply.answer == "ok" and keyed.cfg["key"] == "mic_key"
    keyed.listener_now().on_press(MOUSE_TASK)
    assert not keyed.recording_active                    # the old key does nothing now
    keyed.listener_now().on_press(core.MIC_KEY)
    assert keyed.recording_active                        # the new one starts a take
    keyed.cancel_recording()


def test_reload_keys_waits_for_a_running_take(keyed, app):
    keyed.listener_now().on_press(MOUSE_TASK)            # a toggle take runs
    keyed.listener_now().on_release(MOUSE_TASK)
    krake_writes(keyed.config_path, key="mic_key")
    assert keyed.reload_keys(retry_ms=10) is False and keyed.cfg["key"] == "mouse_task"
    keyed.cancel_recording()
    assert wait_for(lambda: keyed.cfg["key"] == "mic_key", app)


def test_a_save_after_a_hand_edit_keeps_the_edited_keys(keyed, monkeypatch):
    saved = []
    monkeypatch.setattr(core, "save_config", lambda c: saved.append(dict(c)))
    krake_writes(keyed.config_path, key="mic_key", assistant_keys=["super"])
    keyed.select_room("")                                # no change: nothing saved
    keyed.on_trailing_space_changed(not keyed.cfg.get("trailing_space", True))
    assert saved[-1]["key"] == "mic_key" and saved[-1]["assistant_keys"] == ["super"]
    assert keyed.cfg["key"] == "mouse_task"              # until reload-keys, Murmel's own


def test_the_welcome_s_key_is_saved(keyed, monkeypatch):
    saved = []
    monkeypatch.setattr(core, "save_config", lambda c: saved.append(dict(c)))
    krake_writes(keyed.config_path, key="mic_key")
    keyed._welcome_save({"key": "f9"})
    assert saved[-1]["key"] == "f9"


def test_settings_show_the_file_s_keys_and_keep_those_left_alone(keyed, monkeypatch):
    saved, seen = [], []
    monkeypatch.setattr(core, "save_config", lambda c: saved.append(dict(c)))
    for name in ("_apply_sound_setup", "_select_local_model", "_preload_local_if_needed", "_make_pill"):
        monkeypatch.setattr(keyed, name, lambda: None)
    monkeypatch.setattr(gui.duck, "configure", lambda cfg: None)
    krake_writes(keyed.config_path, key="mic_key")

    def exec_(dlg):
        seen.append(dlg.key_box.currentData())
        dlg.learn_key_boxes[0].setCurrentIndex(dlg.learn_key_boxes[0].findData("f9"))   # the user's change
        krake_writes(keyed.config_path, key="copilot")  # Krake's, while Settings is open
        return gui.QDialog.DialogCode.Accepted

    monkeypatch.setattr(gui.SettingsDialog, "exec", exec_)
    keyed.open_settings()
    assert seen == ["mic_key"]
    assert saved[-1]["key"] == "copilot" and saved[-1]["learn_keys"] == ["f9"]
    assert keyed.cfg["key"] == "copilot"


def test_paused_keys_start_nothing_until_resumed(keyed):
    keyed.remote_command("pause-keys", gui.Reply())
    keyed.listener_now().on_press(MOUSE_TASK)
    keyed.listener_now().on_release(MOUSE_TASK)
    assert not keyed.recording_active
    reply = gui.Reply()
    keyed.remote_command("resume-keys", reply)
    assert reply.answer == "ok"
    keyed.listener_now().on_press(MOUSE_TASK)
    assert keyed.recording_active
    keyed.cancel_recording()


def test_record_key_answers_the_key_and_starts_no_take(keyed, app):
    reply = gui.Reply()
    keyed.remote_command("record-key", reply)
    keyed.listener_now().on_press(MOUSE_TASK)            # Murmel's own hotkey
    assert wait_for(lambda: reply.answer, app)
    assert reply.answer == "mouse_task" and not keyed.recording_active
    keyed.listener_now().on_release(MOUSE_TASK)
    assert not keyed.recording_active


def test_record_key_gives_up_when_krake_hangs_up(keyed, app):
    reply = gui.Reply()
    keyed.remote_command("record-key", reply)
    reply.closed()
    assert not keyed._gate.recording() and reply.answer is None


def test_the_keys_commands_answer_on_the_socket(keyed, app, monkeypatch):
    import socket
    monkeypatch.setattr(gui, "SHOW_SERVER", f"brepper-test-{time.monotonic_ns()}")
    server = gui.listen_for_show(keyed)

    def ask(command, then=None):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:   # as Krake asks
            sock.connect(server.fullServerName())
            sock.sendall(command + b"\n")
            sock.setblocking(False)
            got = []

            def answered():
                try:
                    chunk = sock.recv(65536)
                except BlockingIOError:
                    if then and keyed._gate.recording():
                        then()
                    return False
                got.append(chunk)
                return chunk == b""                     # Murmel closed it
            assert wait_for(answered, app)
            return b"".join(got).decode()

    names = json.loads(ask(b"key-names"))
    assert {"name": "mouse_task", "label": "Mouse: task"} in names
    assert ask(b"record-key", then=lambda: keyed.listener_now().on_press(core.MIC_KEY)) == "mic_key\n"
    assert ask(b"pause-keys") == "ok\n" and keyed._gate.paused()
    assert ask(b"resume-keys") == "ok\n" and not keyed._gate.paused()
    assert ask(b"peek-start") == "ok\n" and keyed._gate.peeking()
    assert ask(b"peek-end") == "ok\n" and not keyed._gate.peeking()
    server.close()


def test_under_krake_settings_lead_to_krake_s_keys_window(app, monkeypatch):
    calls = []
    monkeypatch.setattr(gui.assistant, "call", lambda method, *a, **kw: calls.append(method))
    assert not hasattr(gui.SettingsDialog(dict(core.DEFAULT_CONFIG)), "krake_keys_btn")
    dlg = gui.SettingsDialog(dict(core.DEFAULT_CONFIG), krake=True)
    dlg.krake_keys_btn.click()
    assert wait_for(lambda: calls, app) and calls == ["ShowKeys"]
    assert dlg.key_box.isEnabled()                        # Murmel's own fields stay
