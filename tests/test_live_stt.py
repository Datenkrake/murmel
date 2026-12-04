"""Decoding a take while it is spoken (local_stt.LiveTake), without a model."""
import threading
import time

import numpy as np

import core
import local_stt

SR = local_stt.TARGET_SR


def speech(seconds):
    rng = np.random.default_rng(int(seconds * 1000))
    return (rng.standard_normal(int(seconds * SR)) * 8000).clip(-32000, 32000).astype(np.int16)


def silence(seconds):
    return np.zeros(int(seconds * SR), dtype=np.int16)


def take(*parts):
    return np.concatenate(parts).reshape(-1, 1)


class FakeRecognizer:
    """Says how many seconds it was given, e.g. "[12.0]"."""

    def __init__(self, fail=False, delay=0.0):
        self.fail, self.delay, self.calls, self.contexts = fail, delay, [], []

    def is_ready(self):
        return True

    def transcribe(self, audio):
        return self.transcribe_part(audio.reshape(-1), 0, len(audio.reshape(-1)))

    def transcribe_part(self, audio, keep_from, keep_to):
        if self.fail:
            raise RuntimeError("boom")
        time.sleep(self.delay)
        assert 0 <= keep_from < keep_to <= len(audio)
        self.contexts.append((keep_from / SR, (len(audio) - keep_to) / SR))
        secs = (keep_to - keep_from) / SR
        self.calls.append(secs)
        return f"[{secs:.1f}]"


class GrowingTake:
    """A recording that has heard `upto` samples of audio so far."""

    def __init__(self, audio):
        self.audio, self.upto = audio, 0

    def read(self):
        return self.audio[:self.upto] if self.upto else None


def wait_for(cond, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def fast(monkeypatch):
    monkeypatch.setattr(local_stt, "LIVE_POLL_S", 0.02)


def test_next_cut_waits_for_a_pause_after_enough_speech():
    s = lambda a: a.astype(np.float32) / 32768.0
    assert local_stt.next_cut(s(speech(12))) is None                       # no pause at all
    assert local_stt.next_cut(s(take(speech(3), silence(0.5), speech(4)).reshape(-1))) is None  # too early
    audio = take(speech(11), silence(0.6), speech(4.5)).reshape(-1)
    cut = local_stt.next_cut(s(audio))
    assert cut is not None and 11 * SR < cut < 11.6 * SR                  # in the pause


def test_next_cut_waits_until_the_context_after_the_pause_is_heard():
    audio = take(speech(11), silence(0.6), speech(3)).reshape(-1).astype(np.float32) / 32768.0
    assert local_stt.next_cut(audio) is None                              # 3.3 s after the pause: not yet


def test_a_long_take_is_decoded_while_spoken_and_only_the_rest_after(monkeypatch):
    fast(monkeypatch)
    audio = take(speech(11), silence(0.6), speech(11), silence(0.6), speech(5))
    grow, live_rec, final_rec = GrowingTake(audio), FakeRecognizer(), FakeRecognizer()
    live = local_stt.LiveTake(grow.read, live_rec)
    for t in np.arange(0.5, 27.5, 0.5):          # the person speaks: 0.5 s more per poll
        grow.upto, seen = int(t * SR), live._polls
        assert wait_for(lambda: live._polls >= seen + 2)     # it has looked at least once since
    assert len(live_rec.calls) == 2
    grow.upto = len(audio)
    text = live.finish(audio, final_rec)
    assert len(live_rec.calls) == 2 and all(10 < c < 12.5 for c in live_rec.calls)
    assert len(final_rec.calls) == 1 and final_rec.calls[0] < 6      # only the rest
    assert text.count("[") == 3
    assert abs(sum(live_rec.calls) + final_rec.calls[0] - len(audio) / SR) < 0.01   # nothing lost, nothing twice
    assert live_rec.contexts[0] == (0.0, 4.0)                       # the first piece: what came after it
    assert live_rec.contexts[1] == (4.0, 4.0)                       # then what came before as well
    assert final_rec.contexts == [(4.0, 0.0)]


def test_a_short_take_is_decoded_in_one_piece_at_the_end(monkeypatch):
    fast(monkeypatch)
    audio = take(speech(4), silence(0.5), speech(2))
    grow, live_rec, final_rec = GrowingTake(audio), FakeRecognizer(), FakeRecognizer()
    grow.upto = len(audio)
    live = local_stt.LiveTake(grow.read, live_rec)
    time.sleep(0.1)
    assert live.finish(audio, final_rec) == "[6.5]"
    assert live_rec.calls == []


def test_a_piece_that_fails_hands_the_take_back(monkeypatch):
    fast(monkeypatch)
    audio = take(speech(11), silence(0.6), speech(4.5))
    grow = GrowingTake(audio)
    grow.upto = len(audio)
    live = local_stt.LiveTake(grow.read, FakeRecognizer(fail=True))
    assert wait_for(lambda: not live._thread.is_alive())
    assert live.finish(audio, FakeRecognizer()) is None


def test_the_rest_decodes_while_the_last_piece_still_runs(monkeypatch):
    fast(monkeypatch)
    audio = take(speech(11), silence(0.6), speech(4.5))
    grow = GrowingTake(audio)
    grow.upto = len(audio)
    live_rec = FakeRecognizer(delay=0.5)
    live = local_stt.LiveTake(grow.read, live_rec)
    assert wait_for(lambda: live._claimed > 0)
    t0 = time.monotonic()
    final_rec = FakeRecognizer(delay=0.5)
    text = live.finish(audio, final_rec)
    assert time.monotonic() - t0 < 0.9          # side by side, not 0.5 + 0.5 one after the other
    assert text.count("[") == 2


def test_recorder_reads_a_take_without_ending_it():
    rec = core.Recorder.__new__(core.Recorder)
    rec.lock = threading.Lock()
    rec._take = [np.ones((4, 1), np.int16), np.ones((2, 1), np.int16)]
    t = rec.current()
    assert rec.audio_of(t).shape == (6, 1)
    t.append(np.ones((3, 1), np.int16))
    assert rec.audio_of(t).shape == (9, 1) and rec.current() is t
