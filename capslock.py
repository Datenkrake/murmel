"""Caps Lock as the dictation hotkey, without the capitals (issue #10).

Dictate only listens to the key, it does not consume it, so the desktop still
toggles Caps Lock on every press. Instead of switching that function off,
Murmel uses it: Caps Lock starts and stops a dictation (always as a toggle),
and the Caps Lock state is kept equal to "a dictation is recording". The
light then shows the session, and the moment the text goes out Caps Lock is
off, so nothing comes out in capitals.

The user's own press changes the state already; Murmel only corrects it when
the two disagree: Caps Lock was on before the first press, or the recording
ended without a second press (Esc, a too short take, an error). The correction
is one Caps Lock press sent with xdotool (X11) or ydotool. It is an injected
key, which the evdev listener never sees, so it does not start a dictation.
"""
import glob
import os
import re
import shutil
import subprocess
import time

XSET_TIMEOUT_S = 3
PRESS_TIMEOUT_S = 3
SETTLE_S = 1.0           # how long to wait for the state to change after a key press
POLL_S = 0.05
LED_GLOB = "/sys/class/leds/*capslock*/brightness"
PRESS_COMMANDS = (["xdotool", "key", "Caps_Lock"], ["ydotool", "key", "58:1", "58:0"])


class CapsLockState:
    """Whether Caps Lock is on, and a way to change it. Tests replace it."""

    @staticmethod
    def _x_server_state():
        """True/False from the X server, None when it cannot be asked (not X11, no xset)."""
        if os.environ.get("XDG_SESSION_TYPE") != "x11" or not shutil.which("xset"):
            return None
        try:
            out = subprocess.run(["xset", "q"], capture_output=True, text=True,
                                 timeout=XSET_TIMEOUT_S).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        found = re.search(r"Caps Lock:\s+(on|off)", out)
        return None if found is None else found.group(1) == "on"

    @staticmethod
    def _led_state():
        """True/False from the keyboard LEDs, None when no LED could be read."""
        values = []
        for path in glob.glob(LED_GLOB):
            try:
                with open(path) as f:
                    values.append(int(f.read().strip() or 0))
            except (OSError, ValueError):
                continue
        return any(v > 0 for v in values) if values else None

    def is_on(self):
        """On X11 the server decides: that is the state the typed text depends
        on. The LEDs only answer where the server cannot be asked (Wayland)."""
        state = self._x_server_state()
        if state is None:
            state = self._led_state()
        return bool(state)

    def _press_and_check(self, cmd, on):
        try:
            subprocess.run(cmd, capture_output=True, timeout=PRESS_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError):
            return False
        deadline = time.monotonic() + SETTLE_S
        while self.is_on() != on:
            if time.monotonic() >= deadline:
                return False
            time.sleep(POLL_S)
        return True

    def set(self, on):
        """Press Caps Lock once if it is not `on` yet. True when it is as wanted now."""
        if self.is_on() == on:
            return True
        return any(self._press_and_check(cmd, on) for cmd in PRESS_COMMANDS if shutil.which(cmd[0]))


def sync(recording, caps=None):
    """Make Caps Lock match the session: on while recording, off otherwise.
    Returns True when it does (or did already)."""
    return (caps or CapsLockState()).set(bool(recording))
