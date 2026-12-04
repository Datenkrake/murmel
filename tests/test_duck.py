"""Other sound turned down during a take (duck.py), against a fake pactl."""
import json

import pytest

import duck


class FakePulse:
    """Sink inputs as pactl shows them; set-* commands change them."""

    def __init__(self, streams):
        self.streams = streams          # index -> {"volume": [..], "mute": bool}

    def __call__(self, *args, out=False):
        if args[:3] == ("-f", "json", "list"):
            return json.dumps([{"index": i, "mute": s["mute"], "properties": {},
                                "volume": {f"ch{n}": {"value": v} for n, v in enumerate(s["volume"])}}
                               for i, s in self.streams.items()])
        cmd, index, *rest = args
        if cmd == "set-sink-input-volume":
            self.streams[int(index)]["volume"] = [int(v) for v in rest]
        elif cmd == "set-sink-input-mute":
            self.streams[int(index)]["mute"] = rest[0] == "1"


@pytest.fixture
def pulse(monkeypatch, tmp_path):
    fake = FakePulse({7: {"volume": [50000, 50000], "mute": False},
                      9: {"volume": [30000], "mute": True}})
    monkeypatch.setattr(duck, "_pactl", fake)
    monkeypatch.setattr(duck, "STATE", tmp_path / "ducked.json")
    duck._saved.clear()
    yield fake
    duck._saved.clear()


def test_lower_then_restore(pulse):
    duck.duck("lower")
    duck.wait()
    assert pulse.streams[7]["volume"] == [10000, 10000] and duck.STATE.exists()
    duck.restore()
    duck.wait()
    assert pulse.streams[7]["volume"] == [50000, 50000] and pulse.streams[9]["volume"] == [30000]
    assert not duck.STATE.exists()


def test_mute_leaves_a_muted_stream_muted(pulse):
    duck.duck("mute")
    duck.wait()
    assert pulse.streams[7]["mute"] and pulse.streams[9]["mute"]
    duck.restore()
    duck.wait()
    assert not pulse.streams[7]["mute"] and pulse.streams[9]["mute"]


def test_a_volume_changed_during_the_take_is_kept(pulse):
    duck.duck("lower")
    duck.wait()
    pulse.streams[7]["volume"] = [40000, 40000]           # turned up by hand
    duck.restore()
    duck.wait()
    assert pulse.streams[7]["volume"] == [40000, 40000]


def test_off_changes_nothing(pulse):
    duck.duck("off")
    duck.restore()
    duck.wait()
    assert pulse.streams[7]["volume"] == [50000, 50000]


def test_a_second_duck_keeps_the_first_volumes(pulse):
    duck.duck("lower")
    duck.duck("lower")
    duck.restore()
    duck.wait()
    assert pulse.streams[7]["volume"] == [50000, 50000]


def test_after_a_crash_the_next_start_puts_the_sound_back(pulse):
    duck.duck("lower")
    duck.wait()
    duck._saved.clear()                                  # Murmel died mid-take
    duck.recover()
    duck.wait()
    assert pulse.streams[7]["volume"] == [50000, 50000] and not duck.STATE.exists()


def test_the_recorder_records_from_the_clean_source_and_back(monkeypatch):
    import core
    monkeypatch.setattr(core, "sd", None)
    monkeypatch.delenv("PIPEWIRE_NODE", raising=False)
    rec = core.Recorder()
    rec.use_source("murmel_clean_mic")
    assert core.os.environ["PIPEWIRE_NODE"] == "murmel_clean_mic"
    rec.use_source(None)
    assert "PIPEWIRE_NODE" not in core.os.environ


def test_the_echo_canceller_is_off_until_asked_for():
    import core
    import echo
    assert core.DEFAULT_CONFIG["echo_cancel"] is False
    assert "monitor.mode = true" in echo.CONFIG and echo.SOURCE in echo.CONFIG
