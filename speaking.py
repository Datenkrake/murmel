"""While the assistant key is held, Krake is told when the user speaks, for
its nudges (Krake's ADR 0010): short prompts above the pill while nothing
is said, gone as soon as a word comes.

  SetSpeaking(b on)  speech started (true), or a silence began (false); on
                     changes only. Krake does the timing itself.
  Preview(s text)    at each pause of PAUSE_S: all heard so far, decoded in
                     the background (local_stt.LiveTake.preview), for
                     nudges that carry the thought on.

Voice tells speech from silence by the level of the take's audio, measured
against the room's own noise. Feed reads the running take, tells Krake on
the Krake thread (assistant.Krake.post), fire and forget, and stops with
the hold: what is still queued then is dropped. Ordinary dictation has no
Feed; none of its words leave Murmel.
"""
import collections
import threading

import numpy as np

FRAME_S = 0.03      # the level is measured per frame
ONSET_S = 0.12      # this much loud in a row is speech (a click or a knock is shorter)
HANG_S = 0.4        # this much quiet after it is a silence (the gaps between words are shorter)
PAUSE_S = 1.5       # this much quiet after speech: a preview of all heard so far
MIN_RMS = 150       # out of 32768: never speech below this (a quiet microphone speaks at ~180)
OVER_FLOOR = 4.0    # speech is this much louder than the room's noise
FLOOR_S = 3.0       # the room's noise: the quietest frame of the last FLOOR_S (speech dips
                    # between syllables far below this; a fan does not)
POLL_S = 0.1


class Voice:
    """Speech or silence in a stream of samples (int16, mono, 16 kHz).
    feed() returns the changes: True when speech starts, False when a
    silence begins."""

    def __init__(self, rate=16000):
        self.frame = max(1, int(FRAME_S * rate))
        self._onset = max(1, round(ONSET_S / FRAME_S))
        self._hang = max(1, round(HANG_S / FRAME_S))
        self._pause = max(1, round(PAUSE_S / FRAME_S))
        self._rest = np.zeros(0, dtype=np.float32)
        self._levels = collections.deque(maxlen=max(1, round(FLOOR_S / FRAME_S)))
        self.floor = 0.0            # the room's noise: the quietest frame of the last FLOOR_S
        self.speaking = False
        self.spoken = 0             # bits of speech so far (each start counts one)
        self._loud = 0              # loud frames in a row
        self._quiet = 0             # quiet frames since the last loud one
        self._previewed = 0         # self.spoken at the last pause that had its preview

    def feed(self, samples) -> list:
        samples = np.concatenate([self._rest, np.asarray(samples, dtype=np.float32).reshape(-1)])
        n = len(samples) // self.frame
        self._rest = samples[n * self.frame:]
        if not n:
            return []
        rms = np.sqrt((samples[:n * self.frame].reshape(n, self.frame) ** 2).mean(axis=1))
        changes = []
        for level in rms:
            level = float(level)
            self._levels.append(level)
            self.floor = min(self._levels)
            if level > max(MIN_RMS, self.floor * OVER_FLOOR):
                self._loud, self._quiet = self._loud + 1, 0
            else:
                self._loud, self._quiet = 0, self._quiet + 1
            if not self.speaking and self._loud >= self._onset:
                self.speaking = True
                self.spoken += 1
                changes.append(True)
            elif self.speaking and self._quiet >= self._hang:
                self.speaking = False
                changes.append(False)
        return changes

    @property
    def pause_due(self) -> bool:
        """Quiet for PAUSE_S after speech that has not had its preview yet."""
        return not self.speaking and self.spoken > self._previewed and self._quiet >= self._pause

    def previewed(self):
        self._previewed = self.spoken


class Feed:
    """One assistant take: tells Krake (assistant.Krake) when speech starts
    and stops and, at pauses, what was heard. read() -> the audio the take
    gained since the last read, or None. live: the take's
    local_stt.LiveTake, or None (no previews). clean(text): the text as it
    would be typed (the vocabulary's rules)."""

    def __init__(self, read, krake, live=None, clean=lambda text: text, rate=16000, poll_s=POLL_S):
        self.voice = Voice(rate)
        self._read = read
        self._krake = krake
        self._live = live
        self._clean = clean
        self._poll_s = poll_s
        self._lock = threading.Lock()
        self._told = False          # Krake listens: from now on it hears of speech
        self._said = False          # what Krake was told last (it starts at "not speaking")
        self._stopped = threading.Event()
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._run, daemon=True, name="speaking")
        self._thread.start()
        return self

    def tell(self):
        """Krake was told it listens (SetListening): from now on it hears
        when speech starts and stops; already speaking: at once."""
        with self._lock:
            self._told = True
            self._sync(self.voice.speaking)

    def stop(self):
        """The hold is over: no more calls, and those still queued are dropped."""
        self._stopped.set()

    @property
    def stopped(self) -> bool:
        return self._stopped.is_set()

    def _run(self):
        while not self._stopped.wait(self._poll_s):
            try:
                self.step()
            except Exception:   # noqa: BLE001 - the take must go on without nudges
                import core
                core.log.exception("telling Krake about speech failed")
                return

    def step(self):
        """One look at the take (the thread does it every poll_s)."""
        audio = self._read()
        for on in self.voice.feed(audio) if audio is not None else ():
            with self._lock:
                self._sync(on)
        if not self.voice.pause_due:
            return
        with self._lock:
            told = self._told
        if not told:
            return
        if self._live is None:
            self.voice.previewed()
            return
        bit = self.voice.spoken
        if self._live.preview(lambda text: self._previewed(bit, text)):
            self.voice.previewed()
        # else: the recognizer is busy; the next poll tries again while the pause lasts

    def _sync(self, on):
        """Krake hears of a change (self._lock held)."""
        if self._told and self._said != on:
            self._said = on
            self._send("SetSpeaking", on)

    def _previewed(self, bit, text):
        """A preview is out (on its own thread): for Krake, unless speech went
        on in the meantime or the hold is over."""
        if self.stopped or self.voice.spoken != bit or self.voice.speaking:
            return
        text = self._clean(" ".join(text.split()))
        if text:
            self._send("Preview", text)

    def _send(self, method, *args):
        self._krake.post(lambda k: None if self.stopped else k.nudge(method, *args))
