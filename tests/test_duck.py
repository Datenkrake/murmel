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


class FakeMA:
    """Music Assistant players behind players/all, players/get and the volume commands."""

    def __init__(self, players):
        self.players = players

    def __call__(self, command, **args):
        if command == "players/all":
            return [dict(p) for p in self.players.values()]
        p = self.players[args["player_id"]]
        if command == "players/get":
            return dict(p)
        if command == "players/cmd/volume_set":
            p["volume_level"] = args["volume_level"]
        elif command == "players/cmd/volume_mute":
            p["volume_muted"] = args["muted"]


@pytest.fixture
def ma(monkeypatch, pulse):
    fake = FakeMA({
        "spiel": {"player_id": "spiel", "available": True, "playback_state": "playing", "type": "player",
                  "volume_level": 25, "volume_muted": False, "supported_features": ["volume_set", "volume_mute"]},
        "wohn": {"player_id": "wohn", "available": True, "playback_state": "idle", "type": "player",
                 "volume_level": 40, "volume_muted": False, "supported_features": ["volume_set"]},
    })
    monkeypatch.setattr(duck, "_ma_call", fake)
    duck.configure({"music_assistant_url": "http://ma:8095/", "music_assistant_token": "t"})
    yield fake
    duck.configure({})


def test_a_playing_music_assistant_speaker_is_turned_down_and_back(ma, pulse):
    duck.duck("lower")
    duck.wait()
    assert ma.players["spiel"]["volume_level"] == 5 and ma.players["wohn"]["volume_level"] == 40
    assert pulse.streams[7]["volume"] == [10000, 10000]              # this computer's sound as well
    duck.restore()
    duck.wait()
    assert ma.players["spiel"]["volume_level"] == 25 and pulse.streams[7]["volume"] == [50000, 50000]


def test_a_music_assistant_speaker_is_muted_and_unmuted(ma):
    duck.duck("mute")
    duck.wait()
    assert ma.players["spiel"]["volume_muted"] and not ma.players["wohn"]["volume_muted"]
    duck.restore()
    duck.wait()
    assert not ma.players["spiel"]["volume_muted"]


def test_music_assistant_away_still_ducks_this_computer(monkeypatch, pulse):
    def down(command, **args):
        raise OSError("unreachable")
    monkeypatch.setattr(duck, "_ma_call", down)
    duck.configure({"music_assistant_url": "http://ma:8095", "music_assistant_token": "t"})
    try:
        duck.duck("lower")
        duck.restore()
        duck.wait()
        assert pulse.streams[7]["volume"] == [50000, 50000] and not duck._saved
    finally:
        duck.configure({})


def test_without_a_token_music_assistant_is_not_used():
    duck.configure({"music_assistant_url": "http://ma:8095", "music_assistant_token": ""})
    assert duck._ma is None


def test_a_quick_take_restores_even_before_music_assistant_reports_the_duck(ma, monkeypatch):
    real = ma.__call__

    def stale(command, **args):                  # players/get still shows the volume from before
        if command == "players/get":
            return dict(real(command, **args), volume_level=25)
        return real(command, **args)
    monkeypatch.setattr(duck, "_ma_call", stale)
    duck.duck("lower")
    duck.restore()
    duck.wait()
    assert ma.players["spiel"]["volume_level"] == 25 and not duck._saved


def test_a_volume_changed_by_hand_on_the_speaker_is_kept(ma):
    duck.duck("lower")
    duck.wait()
    ma.players["spiel"]["volume_level"] = 40
    duck.restore()
    duck.wait()
    assert ma.players["spiel"]["volume_level"] == 40
