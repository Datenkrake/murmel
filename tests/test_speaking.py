"""Telling Krake when the held assistant key's take speaks (speaking.py), the
preview at a pause (local_stt.LiveTake.preview), and the pill's place."""
import threading
import time

import numpy as np
import pytest

import assistant
import core
import local_stt
import speaking

SR = 16000


def noise(seconds, rms, seed=0):
    rng = np.random.default_rng(seed + int(seconds * 1000) + int(rms))
    return (rng.standard_normal(int(seconds * SR)) * rms).clip(-32000, 32000).astype(np.int16)


def speech(seconds):
    """Syllables: four a second, each dipping far down between them."""
    t = np.arange(int(seconds * SR)) / SR
    envelope = 0.55 + 0.45 * np.sin(2 * np.pi * 4 * t)
    return (noise(seconds, 3000, seed=1) * envelope).astype(np.int16)


def room(seconds):
    return noise(seconds, 30, seed=2)


def feed_all(voice, audio, step=1600):
    """The changes, fed in pieces of 0.1 s as the recorder delivers them."""
    out = []
    for i in range(0, len(audio), step):
        out += voice.feed(audio[i:i + step])
    return out


# --- speech or silence ---------------------------------------------------------------------

def test_speech_starts_and_a_silence_begins():
    v = speaking.Voice(SR)
    assert feed_all(v, room(0.5)) == []
    assert feed_all(v, speech(1.0)) == [True] and v.speaking
    assert feed_all(v, room(0.2)) == []                 # a gap between words
    assert feed_all(v, speech(0.5)) == []
    assert feed_all(v, room(0.6)) == [False] and not v.speaking
    assert v.spoken == 1


def test_a_click_is_not_speech():
    v = speaking.Voice(SR)
    assert feed_all(v, np.concatenate([room(0.5), speech(0.06), room(0.5)])) == []


def test_steady_noise_is_the_room_and_speech_stands_out_of_it():
    v = speaking.Voice(SR)
    fan = lambda s: noise(s, 400, seed=3)      # louder than MIN_RMS, but steady
    assert feed_all(v, fan(2.0)) == []
    assert feed_all(v, np.concatenate([fan(0.3), speech(0.5)])) == [True]


def test_the_take_may_start_with_speech():
    v = speaking.Voice(SR)
    assert feed_all(v, np.concatenate([speech(0.8), room(0.6), speech(0.5)])) == [True, False, True]


def test_a_pause_is_due_once_after_speech():
    v = speaking.Voice(SR)
    feed_all(v, room(2.0))
    assert not v.pause_due                              # silent from the start: no pause
    feed_all(v, speech(1.0))
    feed_all(v, room(1.2))
    assert not v.pause_due
    feed_all(v, room(0.4))
    assert v.pause_due
    v.previewed()
    assert not v.pause_due
    feed_all(v, room(2.0))
    assert not v.pause_due                              # the same pause: once
    feed_all(v, np.concatenate([speech(0.5), room(1.6)]))
    assert v.pause_due


# --- the feed to Krake -----------------------------------------------------------------------

class Bus:
    def __init__(self, fail=None):
        self.calls, self.timeouts, self.fail = [], [], fail

    def __call__(self, method, *args, timeout=None):
        self.calls.append((method, *args))
        self.timeouts.append(timeout)
        if self.fail:
            raise self.fail(method)
        return "()"


class Take:
    """Audio handed to the feed by the test, a piece at a time."""

    def __init__(self):
        self.pending = []

    def add(self, *parts):
        self.pending.append(np.concatenate(parts))

    def read(self):
        out, self.pending = self.pending, []
        return np.concatenate(out) if out else None


class Live:
    """A LiveTake's preview, done when the test says so."""

    def __init__(self, busy=False):
        self.busy, self.asked = busy, []

    def preview(self, done):
        if self.busy:
            return False
        self.asked.append(done)
        return True


def drain(krake):
    done = threading.Event()
    krake.post(lambda k: done.set())
    assert done.wait(2)


@pytest.fixture
def feed():
    bus = Bus()
    krake = assistant.Krake(call=bus)
    take, live = Take(), Live()
    f = speaking.Feed(take.read, krake, live=live, clean=lambda t: t.replace("Daten Krake", "Datenkrake"))
    f.bus, f.take, f.live, f.krake = bus, take, live, krake
    return f


def step(f, *parts):
    f.take.add(*parts)
    f.step()
    drain(f.krake)


def test_krake_hears_of_speech_only_once_it_listens_and_only_of_changes(feed):
    step(feed, room(0.3), speech(0.5))
    assert feed.bus.calls == []                          # not listening yet (Super's delay)
    feed.tell()
    drain(feed.krake)
    assert feed.bus.calls == [("SetSpeaking", True)]     # speaking already: at once
    step(feed, speech(0.5))
    step(feed, room(0.6))
    step(feed, room(0.3))
    step(feed, speech(0.3))
    assert feed.bus.calls == [("SetSpeaking", True), ("SetSpeaking", False), ("SetSpeaking", True)]
    assert set(feed.bus.timeouts) == {assistant.NUDGE_TIMEOUT_S}


def test_silent_when_it_starts_to_listen_says_nothing(feed):
    step(feed, room(0.5))
    feed.tell()
    step(feed, room(1.0))
    assert feed.bus.calls == []                          # Krake's opening nudges' timer runs on


def test_at_a_pause_all_heard_so_far_goes_to_krake(feed):
    feed.tell()
    step(feed, speech(1.0), room(1.0))
    assert feed.live.asked == []
    step(feed, room(0.6))
    assert len(feed.live.asked) == 1
    step(feed, room(1.0))
    assert len(feed.live.asked) == 1                     # one per pause, not one per poll
    feed.live.asked[0]("Hallo  Daten Krake,\nwie")
    drain(feed.krake)
    assert feed.bus.calls[-1] == ("Preview", "Hallo Datenkrake, wie")


def test_a_busy_recognizer_is_asked_again_while_the_pause_lasts(feed):
    feed.tell()
    feed.live.busy = True
    step(feed, speech(1.0), room(1.6))
    assert feed.live.asked == []
    feed.live.busy = False
    step(feed, room(0.1))
    assert len(feed.live.asked) == 1


def test_a_preview_that_comes_after_speech_went_on_is_dropped(feed):
    feed.tell()
    step(feed, speech(1.0), room(1.6))
    step(feed, speech(0.5))
    feed.live.asked[0]("Hallo")
    drain(feed.krake)
    assert ("Preview", "Hallo") not in feed.bus.calls


def test_nothing_after_the_hold_and_what_is_queued_is_dropped(feed):
    feed.tell()
    release = threading.Event()
    feed.krake.post(lambda k: release.wait(2))           # Krake slow to answer
    feed.take.add(speech(1.0))
    feed.step()                                          # SetSpeaking(true) queued behind it
    feed.stop()
    release.set()
    drain(feed.krake)
    assert feed.bus.calls == []


def test_without_a_live_take_no_preview(feed):
    f = speaking.Feed(feed.take.read, feed.krake, live=None)
    f.tell()
    feed.take.add(speech(1.0), room(1.6))
    f.step()
    drain(feed.krake)
    assert feed.bus.calls == [("SetSpeaking", True), ("SetSpeaking", False)]


def test_a_krake_without_nudges_is_left_alone():
    for fail in (assistant.NotRunning, assistant.Missing, assistant.KrakeError):
        bus = Bus(fail=fail)
        k = assistant.Krake(call=bus)
        k.nudge("SetSpeaking", True)                     # no exception, nothing said
        assert bus.calls == [("SetSpeaking", True)]


def test_the_feed_runs_on_its_own(feed):
    f = speaking.Feed(feed.take.read, feed.krake, poll_s=0.02).start()
    f.tell()
    feed.take.add(speech(0.5))
    end = time.monotonic() + 2
    while not feed.bus.calls and time.monotonic() < end:
        time.sleep(0.02)
    f.stop()
    assert feed.bus.calls == [("SetSpeaking", True)]


# --- the preview in the LiveTake ---------------------------------------------------------------

from test_live_stt import FakeRecognizer, GrowingTake, fast, take, wait_for  # noqa: E402
from test_live_stt import silence, speech as live_speech  # noqa: E402


def test_the_preview_is_the_pieces_and_the_rest_and_leaves_the_text_alone(monkeypatch):
    fast(monkeypatch)
    audio = take(live_speech(11), silence(0.6), live_speech(5), silence(1.5))
    g = GrowingTake(audio)
    rec = FakeRecognizer()
    live = local_stt.LiveTake(g.read, rec)
    g.upto = len(audio)
    assert wait_for(lambda: live.pieces == 1)
    got = []
    assert live.preview(got.append)
    assert wait_for(lambda: got)
    assert got[0].startswith("[11.") and got[0].count("[") == 2
    assert live.pieces == 1                              # the pieces stay as they are
    text = live.finish(audio, FakeRecognizer())
    assert text.count("[") == 2


def test_the_final_text_never_waits_for_a_preview(monkeypatch):
    fast(monkeypatch)
    audio = take(live_speech(3), silence(1.5))
    g = GrowingTake(audio)
    g.upto = len(audio)
    live = local_stt.LiveTake(g.read, FakeRecognizer(delay=1.0))
    got = []
    assert live.preview(got.append)
    assert not live.preview(got.append)                  # one at a time
    t = time.monotonic()
    assert live.finish(audio, FakeRecognizer()) == "[4.5]"
    assert time.monotonic() - t < 0.5
    time.sleep(1.1)
    assert got == []                                     # the take ended first: no preview


# --- the pill's place ------------------------------------------------------------------------

def test_the_pill_is_centred_and_28_px_above_the_bottom():
    pytest.importorskip("PyQt6")
    from PyQt6.QtCore import QRect
    import overlay
    r = overlay.place(QRect(0, 0, 5120, 1400))
    assert r.x() + r.width() / 2 == 2560
    assert 1400 - (r.y() + r.height()) == overlay.MARGIN
    r = overlay.place(QRect(1920, 30, 2560, 1410), "top")
    assert r.x() + r.width() / 2 == 1920 + 1280 and r.y() == 30 + overlay.MARGIN
