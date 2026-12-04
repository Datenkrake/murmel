import capslock


class FakeState(capslock.CapsLockState):
    """Caps Lock in memory; a press flips it unless the press does not work."""

    def __init__(self, on=False, press_works=True):
        self.on = on
        self.press_works = press_works
        self.presses = 0

    def is_on(self):
        return self.on

    def _press_and_check(self, cmd, on):
        self.presses += 1
        if self.press_works:
            self.on = not self.on
        return self.on == on


def test_sync_leaves_a_matching_state_alone(monkeypatch):
    monkeypatch.setattr(capslock.shutil, "which", lambda name: "/usr/bin/" + name)
    for on in (True, False):
        s = FakeState(on=on)
        assert capslock.sync(on, caps=s) and s.presses == 0


def test_sync_presses_once_to_match_the_recording(monkeypatch):
    monkeypatch.setattr(capslock.shutil, "which", lambda name: "/usr/bin/" + name)
    s = FakeState(on=True)                 # Esc ended the take: Caps Lock is still on
    assert capslock.sync(False, caps=s) and (s.on, s.presses) == (False, 1)
    s = FakeState(on=False)                # Caps Lock was on before the first press
    assert capslock.sync(True, caps=s) and (s.on, s.presses) == (True, 1)


def test_sync_reports_a_press_that_does_not_work(monkeypatch):
    monkeypatch.setattr(capslock.shutil, "which", lambda name: None)      # no xdotool, no ydotool
    assert capslock.sync(False, caps=FakeState(on=True)) is False
    monkeypatch.setattr(capslock.shutil, "which", lambda name: "/usr/bin/" + name)
    assert capslock.sync(False, caps=FakeState(on=True, press_works=False)) is False
