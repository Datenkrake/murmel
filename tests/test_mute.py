"""Other programs' microphones muted during a take (mute.py), against a fake pactl."""
import json
import os

import pytest

import mute

MIC, MONITOR, CLEAN = 50, 51, 52


class FakePulse:
    """Recording streams (source-outputs), sources and clients as pactl shows
    them; set-source-output-mute changes them."""

    def __init__(self):
        self.streams = {}               # index -> {"mute", "source", "client", "props"}
        self.clients = {1: "4242", 2: str(os.getpid())}   # client index -> process id
        self.calls = []

    def add(self, index, app="Brave input", mute=False, source=MIC, client=1, **props):
        self.streams[index] = {"mute": mute, "source": source, "client": client,
                               "props": {"application.name": app, **props} if app else props}

    def __call__(self, *args, out=False):
        if args[:3] == ("-f", "json", "list"):
            what = args[3]
            if what == "source-outputs":
                return json.dumps([{"index": i, "mute": s["mute"], "source": s["source"],
                                    "client": None if s["client"] is None else str(s["client"]),
                                    "properties": s["props"]} for i, s in list(self.streams.items())])
            if what == "sources":
                return json.dumps([{"index": MIC, "name": "alsa_input.usb-mic", "monitor_source": ""},
                                   {"index": MONITOR, "name": "alsa_output.speaker.monitor",
                                    "monitor_source": "alsa_output.speaker"},
                                   {"index": CLEAN, "name": "murmel_clean_mic", "monitor_source": ""}])
            if what == "clients":
                return json.dumps([{"index": i, "properties": {"application.process.id": pid}}
                                   for i, pid in self.clients.items()])
        self.calls.append(args)
        cmd, index, on = args
        assert cmd == "set-source-output-mute"
        if int(index) not in self.streams:
            raise RuntimeError("No such entity")
        self.streams[int(index)]["mute"] = on == "1"
        return None

    def muted(self, index):
        return self.streams[index]["mute"]


@pytest.fixture
def pulse(monkeypatch, tmp_path):
    fake = FakePulse()
    watching = []
    monkeypatch.setattr(mute, "_pactl", fake)
    monkeypatch.setattr(mute, "STATE", tmp_path / "muted-mics.json")
    monkeypatch.setattr(mute, "_watching", lambda on: watching.append(on))
    fake.watching = watching
    for s in (mute._muted, mute._pending, mute._recovered):
        s.clear()
    mute._active = False
    yield fake
    mute.stop()
    mute.wait()
    for s in (mute._muted, mute._pending, mute._recovered):
        s.clear()


def take():
    t = mute.begin()
    mute.wait()
    return t


def done(t):
    mute.end(t)
    mute.wait()


def new_stream():
    mute._new_stream()
    mute.wait()


def test_a_meeting_is_muted_for_the_take_and_back_after(pulse):
    pulse.add(7)
    t = take()
    assert pulse.muted(7) and mute.STATE.exists()
    done(t)
    assert not pulse.muted(7) and not mute.STATE.exists()


def test_a_stream_you_muted_yourself_stays_muted(pulse):
    pulse.add(7)
    pulse.add(8, app="Zoom", mute=True)
    t = take()
    done(t)
    assert pulse.muted(8) and not pulse.muted(7)
    assert ("set-source-output-mute", "8", "0") not in pulse.calls


def test_murmels_own_recording_the_canceller_and_monitors_are_left_alone(pulse):
    pulse.add(1, app="PipeWire ALSA [python3.12]", source=CLEAN, client=2)       # Murmel's own
    pulse.add(2, app="", source=MIC, client=None, **{"node.name": "murmel.echo-cancel.capture"})
    pulse.add(3, app="", source=MONITOR, client=None, **{"node.name": "murmel.pc-copy"})
    pulse.add(4, app="OBS", source=MONITOR)                                       # a speaker's sound
    pulse.add(5, app="Discord", client=1, **{"application.process.id": str(os.getpid())})
    pulse.add(7)
    t = take()
    assert pulse.muted(7)
    assert not any(pulse.muted(i) for i in (1, 2, 3, 4, 5))
    done(t)


def test_a_stream_that_starts_during_the_take_is_muted_too(pulse):
    t = take()
    assert pulse.watching[-1] is True
    pulse.add(9, app="Teams")
    new_stream()
    assert pulse.muted(9)
    done(t)
    assert not pulse.muted(9) and pulse.watching[-1] is False


def test_a_stream_wireplumber_starts_muted_for_murmels_mute_is_unmuted_too(pulse):
    pulse.add(7)
    t = take()
    del pulse.streams[7]                                # Brave opens its microphone anew ...
    pulse.add(10, mute=True)                            # ... and WirePlumber gives it the mute
    new_stream()
    assert 10 in mute._muted                            # Murmel's, though it came muted
    done(t)
    assert not pulse.muted(10) and not mute._pending


def test_a_stream_that_ends_muted_is_unmuted_when_its_program_starts_again(pulse):
    pulse.add(7)
    t = take()
    del pulse.streams[7]                                # you left the meeting mid-take
    done(t)
    assert mute._pending == {"application.name=Brave input"}
    assert pulse.watching[-1] is True and mute.STATE.exists()
    pulse.add(8, app="Zoom", mute=True)                 # another program: not Murmel's business
    pulse.add(11, mute=True)                            # the next meeting, muted by WirePlumber
    new_stream()
    assert not pulse.muted(11) and pulse.muted(8)
    assert not mute._pending and not mute.STATE.exists() and pulse.watching[-1] is False


def test_a_take_ended_before_its_mute_ran_changes_nothing(pulse):
    pulse.add(7)
    mute._worker.submit(lambda: __import__("time").sleep(0.05))
    t = mute.begin()
    mute.end(t)
    mute.wait()
    assert not pulse.muted(7) and pulse.calls == []


def test_the_end_of_an_older_take_leaves_the_newer_one_muted(pulse):
    pulse.add(7)
    first = take()
    second = take()                                     # pressed again before the first one's end
    done(first)
    assert pulse.muted(7)
    done(second)
    assert not pulse.muted(7)
    done(None)                                          # no take: nothing


def test_after_a_crash_the_next_start_unmutes(pulse):
    pulse.add(7)
    pulse.add(8, app="Zoom")
    take()
    mute._muted.clear()                                 # Murmel died mid-take
    mute._active = False
    pulse.streams[8]["props"]["application.name"] = "Something else"   # a reboot: the index is another's now
    mute.recover()
    mute.wait()
    assert not pulse.muted(7) and pulse.muted(8)
    assert mute._pending == {"application.name=Zoom"}  # Zoom's own stream: unmuted when it comes back


def test_after_a_crash_a_pending_program_is_still_known(pulse):
    pulse.add(7)
    t = take()
    del pulse.streams[7]
    done(t)
    mute._pending.clear()                               # Murmel restarts
    pulse.add(12, mute=True)
    mute.recover()
    mute.wait()
    assert not pulse.muted(12) and not mute.STATE.exists()


def test_quitting_mid_take_unmutes(pulse):
    pulse.add(7)
    mute.begin()
    mute.stop()
    mute.wait()
    assert not pulse.muted(7) and pulse.watching[-1] is False


def test_which_takes_mute():
    assert mute.wanted({}, "dictation") and mute.wanted({}, "assistant")
    assert mute.wanted({"mute_mics": "dictation"}, "dictation")
    assert not mute.wanted({"mute_mics": "dictation"}, "assistant")
    assert mute.wanted({"mute_mics": "assistant"}, "assistant")
    assert not mute.wanted({"mute_mics": "off"}, "dictation")
    assert mute.wanted({"mute_mics": "nonsense"}, "assistant")


def test_mute_is_on_for_both_by_default():
    import core
    assert core.DEFAULT_CONFIG["mute_mics"] == "both" and "mute_mics" in core.LIVE_SETTINGS
