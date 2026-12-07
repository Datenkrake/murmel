"""The key gate (keygate.py): holding still while Krake records a key, and
recording one for it. Strings and sentinels stand in for pynput's keys,
which all compare equal on the tests' dummy backend."""
import core
import keygate

MIC_C = core.MIC_KEY
KEY_MAP = {
    "f9": {"f9"},
    "ctrl": {"ctrl", "ctrl_l", "ctrl_r"},
    "ctrl_l": {"ctrl_l"},
    "shift": {"shift", "shift_l"},
    "super": {"cmd", "cmd_l"},
    "mouse_back": {("mouse", "back"), ("mouse", "x1")},
    "mouse_side": {("mouse", "side"), ("mouse", "x1")},
    "copilot": {core.COPILOT_KEY},
    "mic_key": {core.MIC_KEY},
}
ESC = "esc"


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def gate(clock=None):
    return keygate.KeyGate(key_map=KEY_MAP, esc=ESC, clock=clock or Clock())


def recorded(g):
    answers = []
    g.record(answers.append)
    return answers


def test_an_open_gate_takes_nothing():
    g = gate()
    assert not g.press("f9") and not g.release("f9")


def test_paused_it_takes_presses_and_their_releases_until_resumed():
    g = gate()
    g.press("cmd")                      # down before the pause: Murmel's
    g.pause()
    assert g.press("f9") and g.release("f9")
    assert not g.release("cmd")         # its release ends its take as usual
    g.press("ctrl_l")
    g.resume()
    assert g.release("ctrl_l")          # pressed in the pause: let go in it too
    assert not g.press("f9")


def test_a_pause_ends_by_itself_after_15_seconds():
    clock = Clock()
    g = gate(clock)
    g.pause(60)                         # at most 15 s, whatever Krake asks
    clock.t += 14.9
    assert g.paused()
    clock.t += 0.2
    assert not g.paused() and not g.press("f9")


def test_recording_answers_the_next_key_by_its_name():
    g = gate()
    answers = recorded(g)
    assert g.press("f9") and answers == ["f9"]
    assert g.release("f9")              # its release is the gate's too
    assert not g.recording() and not g.press("f9")


def test_the_narrowest_name_and_mouse_buttons():
    g = gate()
    answers = recorded(g)
    g.press(("mouse", "x1"))            # pynput's thumb button: back and side both, the first
    g.record(answers.append)
    g.press(("mouse", "side"))          # evdev's: side only
    assert answers == ["mouse_back", "mouse_side"]


def test_a_modifier_counts_when_let_go_alone():
    g = gate()
    answers = recorded(g)
    g.press("ctrl_l")
    assert answers == []
    g.release("ctrl_l")
    assert answers == ["ctrl_l"]        # the left Ctrl, not Ctrl (either)


def test_the_mic_key_is_not_its_super():
    """Keychron's Mic key: Super down, C down (MIC_KEY), Super up, C up."""
    g = gate()
    answers = recorded(g)
    for step in (g.press("cmd"), g.press(MIC_C), g.release("cmd"), g.release(MIC_C)):
        assert step
    assert answers == ["mic_key"]
    assert not g.press("f9")


def test_hp_s_copilot_key_is_not_its_super_or_shift():
    g = gate()
    answers = recorded(g)
    g.press("cmd")
    g.press("shift_l")
    g.release("shift_l")                # not the modifier that came first
    g.press(core.COPILOT_KEY)
    assert answers == ["copilot"]


def test_esc_cancels_clicks_wait_and_a_letter_is_unknown():
    g = gate()
    answers = recorded(g)
    g.press(("mouse", "left"))          # a click in Krake's window
    assert answers == []
    g.press(ESC)
    g.record(answers.append)
    g.press("a")
    assert answers == ["cancel", "unknown"]


def test_a_stopped_recording_answers_once_and_a_new_one_cancels_the_old():
    g = gate()
    first = recorded(g)
    second = recorded(g)
    assert first == ["cancel"]
    assert g.stop_record(keygate.TIMEOUT) and second == ["timeout"]
    assert not g.stop_record(keygate.TIMEOUT) and second == ["timeout"]
    third = recorded(g)
    assert g.stop_record() and third == []          # Krake hung up: nobody told


def test_key_names_have_labels_in_key_map_order():
    names = keygate.key_names()
    assert [n["name"] for n in names] == list(core.KEY_MAP)
    assert {"name": "mic_key", "label": "Mic key (Keychron)"} in names
    assert all(n["label"] for n in names)


class EvdevButton:
    """A mouse button as evdev reports it: BTN_LEFT, BTN_RIGHT, BTN_MIDDLE."""
    def __init__(self, code):
        self.code = code

    def __eq__(self, other):
        return isinstance(other, EvdevButton) and other.code == self.code

    def __hash__(self):
        return hash(("btn", self.code))


def test_a_peek_takes_esc_and_clicks_and_lets_every_other_key_pass():
    g = gate()
    g.peek()
    assert g.peeking()
    assert g.press(ESC) and g.release(ESC)
    assert g.press(("mouse", "left")) and g.release(("mouse", "left"))
    assert g.press(EvdevButton(272)) and g.release(EvdevButton(272))
    assert not g.press("cmd") and not g.release("cmd")     # the assistant key: its release ends the take
    assert not g.press("f9") and not g.press(MIC_C)
    assert not g.press(("mouse", "side"))                   # a thumb button stays a hotkey
    g.end_peek()
    assert not g.peeking() and not g.press(ESC)


def test_a_peek_ends_by_itself_after_30_seconds():
    clock = Clock()
    g = gate(clock)
    g.peek(120)                                             # at most 30 s, whatever Krake asks
    clock.t += 29.9
    assert g.press(ESC)
    clock.t += 0.2
    assert not g.peeking() and not g.press(("mouse", "left"))


def test_an_evdev_click_is_no_recorded_key():
    g = gate()
    answers = recorded(g)
    g.press(EvdevButton(272))
    assert answers == [] and g.recording()
