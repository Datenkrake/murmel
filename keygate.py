"""The key gate: in front of the listener, it holds Murmel's keys still while
Krake records a key, and records one for Krake itself.

Krake's Keys window asks on the show socket (gui.listen_for_show):

  pause-keys    Murmel stops acting on keys: no take, no assistant key, no
                SetListening to Krake. Krake grabs the keyboard to record a
                shortcut of its own (Alt+Space, F18), and pressing Super or
                Alt for it must start nothing. Ends with resume-keys, or by
                itself after PAUSE_MAX_S.
  record-key    the next key or button the listener sees, by its name in
                core.KEY_MAP (Murmel's name for it); "cancel" for Esc,
                "timeout" after RECORD_MAX_S. Murmel acts on no key meanwhile.
  peek-start    Krake's peek overlay is up (Super+1 while the assistant key
                is held): the user clicks or drags on it, and may press Esc
                to close it. Those are Krake's, so the gate takes Esc and the
                clicks and the running take goes on; every other key passes,
                and letting go of the assistant key still ends the take.
                Ends with peek-end, or by itself after PEEK_MAX_S.

The listener asks press(k) and release(k) first: True means the gate took
the key and Murmel does nothing with it. A key whose press the gate took has
its release taken too, so a key let go after the pause starts nothing either;
a key pressed before the pause is let go as usual, which ends its take.

A single modifier (Super, Ctrl, Alt, Shift) is recorded when it is let go
alone: the Mic key of Keychron keyboards is Super, then C (core.MIC_KEY),
and HP's Copilot key Super+Shift+F23 (core.COPILOT_KEY), so the Super that
comes first must not be taken for the answer.

press and release come from the listener's thread, the commands from Qt's;
the answer is handed to on_answer on whichever thread decided it.
"""
import threading
import time

from pynput import keyboard

import core

PAUSE_MAX_S = 15.0
RECORD_MAX_S = 10.0
PEEK_MAX_S = 30.0
CANCEL = "cancel"
TIMEOUT = "timeout"
UNKNOWN = "unknown"      # a key Murmel cannot use (a letter, an arrow)
MODIFIER_NAMES = ("ctrl", "alt", "alt_r", "shift", "super")
# Clicks are how the user gets about in Krake's window: never an answer.
CLICKS = frozenset({("mouse", "left"), ("mouse", "right"), ("mouse", "middle")})
CLICK_CODES = frozenset({272, 273, 274})   # evdev's BTN_LEFT, BTN_RIGHT, BTN_MIDDLE


def is_click(k) -> bool:
    """A left, right or middle click, from pynput or from evdev."""
    return k in CLICKS or getattr(k, "code", None) in CLICK_CODES

# Labels for Krake's list of Murmel's keys (key-names), in KEY_MAP's order.
LABELS = {
    **{f"f{n}": f"F{n}" for n in range(1, 13)},
    "pause": "Pause", "scroll_lock": "Scroll Lock", "insert": "Insert", "home": "Home", "end": "End",
    "page_up": "Page Up", "page_down": "Page Down", "caps_lock": "Caps Lock",
    "ctrl": "Ctrl (either)", "ctrl_l": "Left Ctrl", "ctrl_r": "Right Ctrl",
    "alt": "Alt (either)", "alt_l": "Left Alt", "alt_r": "Right Alt / AltGr",
    "shift": "Shift", "super": "Super",
    "mouse_back": "Mouse: back", "mouse_forward": "Mouse: forward", "mouse_side": "Mouse: side",
    "mouse_extra": "Mouse: extra", "mouse_task": "Mouse: task",
    "copilot": "Copilot key", "mic_key": "Mic key (Keychron)",
}


def key_names(key_map=None) -> list:
    """The key names this platform has, each with its label: [{"name", "label"}]."""
    key_map = core.KEY_MAP if key_map is None else key_map
    return [{"name": n, "label": LABELS.get(n, n.upper().replace("_", " "))} for n in key_map]


def name_of(k, key_map=None):
    """Murmel's name for the key k, or None. Of the names that cover it the
    narrowest: the left Ctrl is ctrl_l, not ctrl (either); a tie goes to the
    first in KEY_MAP (the pynput thumb button x1 is mouse_back)."""
    key_map = core.KEY_MAP if key_map is None else key_map
    best = None
    for name, keys in key_map.items():
        if k in keys and (best is None or len(keys) < len(key_map[best])):
            best = name
    return best


class KeyGate:
    def __init__(self, key_map=None, esc=keyboard.Key.esc, clock=time.monotonic):
        self._map = core.KEY_MAP if key_map is None else key_map
        self._esc = esc
        self._clock = clock
        self._modifiers = set().union(*(self._map.get(n, set()) for n in MODIFIER_NAMES))
        self._lock = threading.Lock()
        self._pause_until = 0.0
        self._peek_until = 0.0
        self._on_answer = None       # set while recording
        self._modifier = None        # a modifier down while recording, the answer if let go alone
        self._taken = set()          # keys whose press the gate took: their release too

    # --- the commands (Qt's thread) ----------------------------------------------
    def pause(self, seconds=PAUSE_MAX_S):
        with self._lock:
            self._pause_until = self._clock() + min(max(seconds, 0.0), PAUSE_MAX_S)

    def resume(self):
        with self._lock:
            self._pause_until = 0.0

    def paused(self) -> bool:
        with self._lock:
            return self._held()

    def peek(self, seconds=PEEK_MAX_S):
        with self._lock:
            self._peek_until = self._clock() + min(max(seconds, 0.0), PEEK_MAX_S)

    def end_peek(self):
        with self._lock:
            self._peek_until = 0.0

    def peeking(self) -> bool:
        with self._lock:
            return self._clock() < self._peek_until

    def recording(self) -> bool:
        with self._lock:
            return self._on_answer is not None

    def record(self, on_answer):
        """Record the next key: on_answer(name | "cancel" | "unknown") once.
        A recording still running is cancelled first."""
        self.stop_record(CANCEL)
        with self._lock:
            self._on_answer = on_answer
            self._modifier = None

    def stop_record(self, answer=None) -> bool:
        """End a recording: with answer (TIMEOUT), on_answer gets it; without,
        nobody is told (Krake hung up). Whether one was running."""
        with self._lock:
            on_answer = self._end()
        if on_answer is None:
            return False
        if answer is not None:
            on_answer(answer)
        return True

    # --- the listener (its thread) -------------------------------------------------
    def press(self, k) -> bool:
        """True: the gate takes this press; Murmel does nothing with it."""
        with self._lock:
            if self._on_answer is not None:
                self._taken.add(k)
                answer = self._recorded_press(k)
            elif self._held():
                self._taken.add(k)
                return True
            elif self._clock() < self._peek_until and (k == self._esc or is_click(k)):
                self._taken.add(k)       # Krake's overlay: the take goes on
                return True
            else:
                return False
            on_answer = self._end() if answer else None
        if on_answer is not None:
            on_answer(answer)
        return True

    def release(self, k) -> bool:
        with self._lock:
            answer = None
            if self._on_answer is not None and self._modifier is not None and k == self._modifier:
                answer = name_of(k, self._map) or UNKNOWN
            on_answer = self._end() if answer else None
            taken = k in self._taken
            self._taken.discard(k)
        if on_answer is not None:
            on_answer(answer)
        return taken

    # --- inside the lock ------------------------------------------------------------
    def _held(self) -> bool:
        return self._on_answer is not None or self._clock() < self._pause_until

    def _recorded_press(self, k):
        """The answer this press gives, or None to wait on."""
        if k == self._esc:
            return CANCEL
        if is_click(k):
            return None
        if k in self._modifiers:
            if self._modifier is None:
                self._modifier = k            # the answer if let go alone
            return None
        return name_of(k, self._map) or UNKNOWN

    def _end(self):
        on_answer, self._on_answer, self._modifier = self._on_answer, None, None
        return on_answer
