"""Other sound turned down during a take (duck.py), against a fake pactl."""
import json
import time

import pytest

import duck


class FakePulse:
    """Sink inputs as pactl shows them; set-* commands change them."""

    def __init__(self, streams):
        self.streams = streams          # index -> {"volume": [..], "mute": bool}
        self.set = {}                   # index -> each volume set, first channel

    def __call__(self, *args, out=False):
        if args[:3] == ("-f", "json", "list"):
            return json.dumps([{"index": i, "mute": s["mute"], "properties": {"node.name": s.get("node", "x")},
                                "volume": {f"ch{n}": {"value": v} for n, v in enumerate(s["volume"])}}
                               for i, s in self.streams.items()])
        cmd, index, *rest = args
        if cmd == "set-sink-input-volume":
            self.streams[int(index)]["volume"] = [int(v) for v in rest]
            self.set.setdefault(int(index), []).append(int(rest[0]))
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
    with_pc, room_only = echo.config(pc=True), echo.config(pc=False)
    assert echo.SOURCE in with_pc and echo.REFERENCE in with_pc
    assert "stream.capture.sink = true" in with_pc and "stream.capture.sink" not in room_only
    assert "@" not in with_pc                       # every placeholder filled


class FakeMA:
    """Music Assistant players behind players/all, players/get and the commands Murmel sends."""

    def __init__(self, players):
        self.players, self.sent, self.levels = players, [], {}

    def __call__(self, command, **args):
        self.sent.append(command)
        if command == "players/all":
            return [dict(p) for p in self.players.values()]
        if command == "players/cmd/set_members":
            self.players[args["target_player"]]["group_members"] = [args["target_player"], *args["player_ids_to_add"]]
            return None
        if command == "players/cmd/ungroup":
            for p in self.players.values():
                p["group_members"] = [m for m in p.get("group_members", []) if m != args["player_id"]]
            return None
        p = self.players[args["player_id"]]
        if command == "players/get":
            return dict(p)
        if command == "players/cmd/volume_set":
            p["volume_level"] = args["volume_level"]
            self.levels.setdefault(args["player_id"], []).append(args["volume_level"])
        elif command == "players/cmd/volume_mute":
            p["volume_muted"] = args["muted"]


def speaker(pid, name, state="playing", volume=25):
    return {"player_id": pid, "name": name, "available": True, "enabled": True, "playback_state": state,
            "type": "player", "volume_level": volume, "volume_muted": False, "group_members": [],
            "supported_features": ["volume_set", "volume_mute"]}


@pytest.fixture
def mass(monkeypatch, pulse):
    import ma
    import room
    fake = FakeMA({"spiel": speaker("spiel", "Spielzimmer"), "wohn": speaker("wohn", "Wohnzimmer", volume=40),
                   "me": speaker("me", room.NAME, state="idle", volume=25)})
    monkeypatch.setattr(ma, "call", fake)
    monkeypatch.setattr(room, "_my_id", None)
    monkeypatch.setattr(room, "_linked", None)
    monkeypatch.setattr(room, "player_running", lambda: True)
    monkeypatch.setattr(room, "local_addresses", lambda: {"04:e8:b9:67:e2:f1", "192.168.4.187"})
    yield fake
    duck.configure({})


def in_room(mode, where="spiel", to=12):
    duck.configure({"music_assistant_url": "http://ma:8095/", "music_assistant_token": "t",
                    "room": where, "rooms": {where: {"name": "x", "mode": mode, "to": to}}})


def take(mode="lower"):
    duck.duck(mode)
    duck.wait()


def done():
    duck.restore()
    duck.wait()


def test_only_the_room_you_are_in_is_turned_down_and_back(mass, pulse):
    mass.players["wohn"]["playback_state"] = "playing"          # another room plays too
    in_room("duck")
    take()
    assert mass.players["spiel"]["volume_level"] == 12 and mass.players["wohn"]["volume_level"] == 40
    assert pulse.streams[7]["volume"] == [10000, 10000]          # this computer's sound as well
    done()
    assert mass.players["spiel"]["volume_level"] == 25 and pulse.streams[7]["volume"] == [50000, 50000]


def test_a_room_set_to_nothing_or_no_room_is_left_alone(mass):
    for cfg in ({"mode": "off"}, {"mode": "duck", "where": ""}):
        in_room(cfg["mode"], cfg.get("where", "spiel"))
        take()
        assert mass.players["spiel"]["volume_level"] == 25
        done()


def test_a_room_that_plays_nothing_is_left_alone(mass):
    mass.players["spiel"]["playback_state"] = "idle"
    in_room("cancel")
    take()
    assert "players/cmd/set_members" not in mass.sent and mass.players["spiel"]["volume_level"] == 25


def test_a_room_quieter_than_its_turn_down_volume_is_left_as_it_is(mass):
    in_room("duck", to=30)
    take()
    assert mass.players["spiel"]["volume_level"] == 25 and "players/cmd/volume_set" not in mass.sent
    done()


def test_cancel_joins_the_room_ducks_while_settling_then_leaves_it_alone(mass, monkeypatch):
    import room
    in_room("cancel")
    take()                                                       # first take: join, and duck meanwhile
    assert mass.players["spiel"]["group_members"] == ["spiel", "me"]
    assert mass.players["spiel"]["volume_level"] == 12
    done()
    monkeypatch.setattr(room, "_linked", ("spiel", room._linked[1] - room.SETTLE_S - 1))
    take()                                                       # settled: cancelled, not ducked
    assert mass.players["spiel"]["volume_level"] == 25 and mass.sent.count("players/cmd/set_members") == 1
    done()


def test_cancel_without_murmels_player_ducks_instead(mass, monkeypatch):
    import room
    monkeypatch.setattr(room, "player_running", lambda: False)
    in_room("cancel")
    take()
    assert mass.players["spiel"]["volume_level"] == 12 and "players/cmd/set_members" not in mass.sent
    done()


def test_the_group_is_left_after_a_while_without_a_take(mass, monkeypatch):
    import room
    in_room("cancel")
    take()
    done()
    room.maybe_leave()
    assert "me" in mass.players["spiel"]["group_members"]        # not yet
    monkeypatch.setattr(room, "_last_take", room._last_take - room.IDLE_S - 1)
    room.maybe_leave()
    assert mass.players["spiel"]["group_members"] == ["spiel"] and room._linked is None


def test_the_rooms_list_leaves_out_murmels_own_player(mass):
    import room
    in_room("off")
    assert room.rooms() == [("spiel", "Spielzimmer", False), ("wohn", "Wohnzimmer", False)]


def test_music_assistant_away_still_ducks_this_computer(monkeypatch, pulse):
    import ma

    def down(command, **args):
        raise OSError("unreachable")
    monkeypatch.setattr(ma, "call", down)
    in_room("duck")
    try:
        take()
        done()
        assert pulse.streams[7]["volume"] == [50000, 50000] and not duck._saved
    finally:
        duck.configure({})


def test_without_a_token_music_assistant_is_not_used():
    import ma
    duck.configure({"music_assistant_url": "http://ma:8095", "music_assistant_token": ""})
    assert not ma.configured()


def test_a_quick_take_restores_even_before_music_assistant_reports_the_duck(mass, monkeypatch):
    import ma
    real = mass.__call__

    def stale(command, **args):                  # players/get still shows the volume from before
        if command == "players/get" and duck._saved:
            return dict(real(command, **args), volume_level=25)
        return real(command, **args)
    monkeypatch.setattr(ma, "call", stale)
    in_room("duck")
    take()
    done()
    assert mass.players["spiel"]["volume_level"] == 25 and not duck._saved


def test_a_volume_changed_by_hand_on_the_speaker_is_kept(mass):
    in_room("duck")
    take()
    mass.players["spiel"]["volume_level"] = 40
    done()
    assert mass.players["spiel"]["volume_level"] == 40


def test_the_cancellers_copies_are_never_turned_down(pulse):
    pulse.streams[11] = {"volume": [65536, 65536], "mute": False, "node": "murmel.room-copy"}
    pulse.streams[12] = {"volume": [65536, 65536], "mute": False, "node": "murmel.pc-copy.out"}
    duck.duck("lower")
    duck.wait()
    assert pulse.streams[11]["volume"] == [65536, 65536] and pulse.streams[12]["volume"] == [65536, 65536]
    assert pulse.streams[7]["volume"] == [10000, 10000]
    duck.restore()
    duck.wait()


def test_leaving_this_computers_sound_alone_still_cancels_the_room(mass, pulse):
    in_room("cancel")
    take("off")
    assert pulse.streams[7]["volume"] == [50000, 50000]            # this computer: left alone
    assert mass.players["spiel"]["group_members"] == ["spiel", "me"]  # the room: joined
    assert mass.players["spiel"]["volume_level"] == 12              # and turned down while settling
    done()
    assert mass.players["spiel"]["volume_level"] == 25


def settled(monkeypatch):
    import room
    monkeypatch.setattr(room, "_linked", ("spiel", room._linked[1] - room.SETTLE_S - 1))


def test_turn_down_and_cancel_takes_the_copy_down_by_the_same_share(mass, monkeypatch):
    mass.players["spiel"]["volume_level"] = 34
    mass.players["me"]["volume_level"] = 34
    in_room("both", to=12)
    take()                                                       # joins
    done()
    settled(monkeypatch)
    take()
    assert mass.players["spiel"]["volume_level"] == 12 and mass.players["me"]["volume_level"] == 12
    done()
    assert mass.players["spiel"]["volume_level"] == 34 and mass.players["me"]["volume_level"] == 34


def test_turn_down_and_cancel_leaves_a_quiet_room_to_the_canceller(mass, monkeypatch):
    in_room("both", to=30)                                       # the room plays at 25
    take()
    done()
    settled(monkeypatch)
    take()
    assert mass.players["spiel"]["volume_level"] == 25 and "players/cmd/volume_set" not in mass.sent
    assert mass.players["spiel"]["group_members"] == ["spiel", "me"]
    done()


def test_cancel_out_alone_never_turns_a_settled_room_down(mass, monkeypatch):
    mass.players["spiel"]["volume_level"] = 60
    in_room("cancel", to=12)
    take()
    done()
    settled(monkeypatch)
    take()
    assert mass.players["spiel"]["volume_level"] == 60
    done()


# --- fading ----------------------------------------------------------------------

def test_lower_fades_down_and_back_up_in_steps(pulse):
    duck.duck("lower", fade=0.1)
    duck.wait()
    down = pulse.set[7]
    assert len(down) >= 3 and down == sorted(down, reverse=True) and down[-1] == 10000
    assert pulse.streams[7]["volume"] == [10000, 10000]
    pulse.set.clear()
    duck.restore(fade=0.1)
    duck.wait()
    up = pulse.set[7]
    assert len(up) >= 3 and up == sorted(up) and up[-1] == 50000
    assert pulse.streams[7]["volume"] == [50000, 50000] and not duck.STATE.exists()


def test_no_fade_sets_each_volume_once(pulse):
    duck.duck("lower", fade=0)
    duck.wait()
    duck.restore(fade=0)
    duck.wait()
    assert pulse.set[7] == [10000, 50000]


def test_a_take_that_ends_mid_fade_comes_back_up_from_where_it_got(pulse):
    duck.duck("lower", fade=0.4)
    time.sleep(0.1)                                     # part way down
    duck.restore(fade=0.05)
    duck.wait()
    lowest = min(pulse.set[7])
    assert 10000 < lowest < 50000                       # never all the way down
    turn = pulse.set[7].index(lowest)
    assert pulse.set[7][turn:] == sorted(pulse.set[7][turn:]) and pulse.set[7][-1] == 50000
    assert pulse.streams[7]["volume"] == [50000, 50000] and not duck._saved


def test_stop_fade_holds_the_volume_where_it_is_until_the_restore(pulse):
    duck.duck("lower", fade=0.4)
    time.sleep(0.1)
    duck.stop_fade()
    duck.wait()
    held = pulse.streams[7]["volume"][0]
    assert 10000 < held < 50000
    duck.restore(fade=0)
    duck.wait()
    assert pulse.streams[7]["volume"] == [50000, 50000]


def test_a_take_ended_before_its_duck_ran_changes_nothing(pulse):
    duck.duck("lower", fade=0.1)
    duck.stop_fade()
    duck.wait()
    assert 7 not in pulse.set
    duck.restore(fade=0.1)
    duck.wait()
    assert pulse.streams[7]["volume"] == [50000, 50000]


def test_a_volume_changed_by_hand_mid_take_is_kept_after_a_fade(pulse):
    duck.duck("lower", fade=0.05)
    duck.wait()
    pulse.streams[7]["volume"] = [40000, 40000]
    duck.restore(fade=0.05)
    duck.wait()
    assert pulse.streams[7]["volume"] == [40000, 40000]


def test_the_room_fades_down_and_up_too(mass, pulse):
    mass.players["spiel"]["volume_level"] = 40
    in_room("duck", to=12)
    duck.duck("off", fade=0.1)                              # this computer: left alone
    duck.wait()
    down = mass.levels["spiel"]
    assert len(down) >= 3 and down == sorted(down, reverse=True) and down[-1] == 12
    assert 7 not in pulse.set
    mass.levels.clear()
    duck.restore(fade=0.1)
    duck.wait()
    up = mass.levels["spiel"]
    assert len(up) >= 3 and up == sorted(up) and up[-1] == 40


def test_a_room_that_ends_mid_fade_comes_back_up_from_where_it_got(mass):
    mass.players["spiel"]["volume_level"] = 60
    in_room("duck", to=10)
    duck.duck("off", fade=0.4)
    time.sleep(0.12)
    duck.restore(fade=0.05)
    duck.wait()
    levels = mass.levels["spiel"]
    assert min(levels) > 10 and levels[-1] == 60 and mass.players["spiel"]["volume_level"] == 60


def test_a_slow_music_assistant_does_not_hold_up_this_computers_sound(mass, pulse, monkeypatch):
    import ma
    real = mass.__call__

    def slow(command, **args):
        if command == "players/get":
            time.sleep(0.3)
        return real(command, **args)
    monkeypatch.setattr(ma, "call", slow)
    in_room("duck")
    duck.duck("lower", fade=0)
    time.sleep(0.1)
    assert pulse.streams[7]["volume"] == [10000, 10000]     # already down ...
    assert mass.players["spiel"]["volume_level"] == 25       # ... the room still being asked
    duck.wait()
    assert mass.players["spiel"]["volume_level"] == 12
    duck.restore()
    duck.wait()


# --- this computer: how far down, and players that play here ------------------------

def test_turn_down_to_is_the_share_each_stream_keeps(pulse):
    duck.configure({"duck_to": 50})
    try:
        duck.duck("lower")
        duck.wait()
        assert pulse.streams[7]["volume"] == [25000, 25000]
        duck.restore()
        duck.wait()
        assert pulse.streams[7]["volume"] == [50000, 50000]
    finally:
        duck.configure({})


def test_turn_down_to_within_bounds():
    assert duck.lower_to({}) == duck.LOWER_TO
    assert duck.lower_to({"duck_to": 0}) == 0 and duck.lower_to({"duck_to": 250}) == 1
    assert duck.lower_to({"duck_to": "35"}) == 0.35 and duck.lower_to({"duck_to": "half"}) == duck.LOWER_TO


def test_players_on_this_computer_are_found_by_address_or_name(mass):
    import room
    mass.players["web"] = dict(speaker("web", "seba's Linux (Chrome)"))
    mass.players["daemon"] = dict(speaker("daemon", "Sendspin"),
                                  device_info={"identifiers": {"mac_address": "04:E8:B9:67:E2:F1"}})
    mass.players["tv"] = dict(speaker("tv", "TV"), device_info={"identifiers": {"ip_address": "192.168.4.187"}})
    mass.players["box"] = dict(speaker("box", "Box"), device_info={"identifiers": {"ip_address": "192.168.1.9"}})
    mass.players["named"] = dict(speaker("named", "Musik auf myhost"))
    in_room("off")
    found = {pid: here for pid, _, here in room.rooms()}
    assert found["daemon"] and found["tv"] and not found["box"] and not found["spiel"]
    assert not found["web"]                     # a browser shows nothing of this computer: by hand
    assert room.on_this_computer(mass.players["named"], set(), host="MyHost")


def test_local_addresses_from_ip(monkeypatch):
    import room
    out = json.dumps([
        {"ifname": "lo", "address": "00:00:00:00:00:00", "addr_info": [{"local": "127.0.0.1"}]},
        {"ifname": "wlan0", "address": "04:E8:B9:67:E2:F1",
         "addr_info": [{"local": "192.168.4.187"}, {"local": "fe80::1"}]}])
    monkeypatch.setattr(room.subprocess, "run", lambda *a, **kw: type("R", (), {"stdout": out})())
    assert room.local_addresses() == {"04:e8:b9:67:e2:f1", "192.168.4.187", "fe80::1"}

    def fails(*a, **kw):
        raise FileNotFoundError("ip")
    monkeypatch.setattr(room.subprocess, "run", fails)
    assert room.local_addresses() == set()


def test_a_player_on_this_computer_is_never_the_room(mass):
    import room
    cfg = {"room": "spiel", "rooms": {"spiel": {"mode": "duck"}},
           "players_here": {"spiel": {"name": "Spielzimmer", "here": True}}}
    assert room.selected(cfg) == ("", "off")
    cfg["players_here"]["spiel"]["here"] = False
    assert room.selected(cfg) == ("spiel", "duck")
