import json
import os
import time

import pytest

import core


# --- vocabulary ------------------------------------------------------------

def test_parse_vocabulary_terms_replacements_and_comments():
    terms, repl = core.parse_vocabulary(
        "Parakeet\n# a comment\nPost Gres -> PostgreSQL   # trailing comment\n\n  ->  broken\n"
    )
    assert terms == ["Parakeet", "PostgreSQL"]
    assert repl == [("Post Gres", "PostgreSQL")]


def test_apply_replacements_whole_words_any_case_longest_first():
    repl = [("Gres", "X"), ("Post Gres", "PostgreSQL"), ("parakit", "Parakeet")]
    text = "Wir nutzen post gres und PARAKIT, aber nicht Postgresql."
    assert core.apply_replacements(text, repl) == "Wir nutzen PostgreSQL und Parakeet, aber nicht Postgresql."


def test_vocabulary_terms_from_config():
    cfg = {"vocabulary": "Anna Schmidt\nParakit -> Parakeet\nParakeet"}
    assert core.vocabulary_terms(cfg) == ["Anna Schmidt", "Parakeet"]


def test_fresh_config_starts_on_the_local_model(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "CONFIG_PATH", tmp_path / "config.json")
    cfg = core.load_config()
    assert cfg["provider"] == "parakeet_local"
    assert cfg["model"] == core.PROVIDERS["parakeet_local"]["default_model"]


def test_only_the_offline_model_is_offered():
    assert list(core.PROVIDERS) == ["parakeet_local"]
    assert core.DEFAULT_CONFIG["provider"] == "parakeet_local"
    assert "api_key" not in core.DEFAULT_CONFIG and "openai_api_key" not in core.DEFAULT_CONFIG


@pytest.mark.parametrize("saved", [
    {"api_key": "gsk_x", "key": "f9"},                                   # from before providers existed
    {"provider": "groq", "model": "whisper-large-v3-turbo", "api_key": "gsk_x"},
    {"provider": "openai", "model": "gpt-4o-mini-transcribe", "openai_api_key": "sk-x"},
])
def test_a_removed_cloud_provider_falls_back_to_the_local_model(tmp_path, monkeypatch, saved):
    monkeypatch.setattr(core, "CONFIG_PATH", tmp_path / "config.json")
    (tmp_path / "config.json").write_text(json.dumps(saved))
    cfg = core.load_config()
    assert (cfg["provider"], cfg["model"]) == ("parakeet_local", core.PROVIDERS["parakeet_local"]["default_model"])


def test_the_local_model_chosen_is_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "CONFIG_PATH", tmp_path / "config.json")
    (tmp_path / "config.json").write_text(json.dumps({"provider": "parakeet_local",
                                                      "model": "parakeet-tdt-0.6b-v3-int8"}))
    assert core.load_config()["model"] == "parakeet-tdt-0.6b-v3-int8"


# --- paste shortcut per window -----------------------------------------------

@pytest.mark.parametrize("wm_class, shortcut", [
    ("gnome-terminal-server Gnome-terminal", "ctrl+shift+v"),
    ("konsole konsole", "ctrl+shift+v"),
    ("Alacritty Alacritty", "ctrl+shift+v"),
    ("xterm XTerm", "shift+Insert"),
    ("urxvt URxvt", "shift+Insert"),
    ("firefox Navigator", "ctrl+v"),
    ("", "ctrl+v"),
    (None, "ctrl+v"),
])
def test_paste_shortcut(wm_class, shortcut):
    assert core.paste_shortcut(wm_class) == shortcut


def test_paste_x11_unavailable_on_wayland(monkeypatch):
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    with pytest.raises(core.PasteUnavailable):
        core.paste_x11("hallo")


def test_type_text_method_type_skips_paste(monkeypatch):
    calls = []
    monkeypatch.setattr(core, "_paste", lambda text, app: calls.append("paste") or True)
    monkeypatch.setattr(core, "_type_keys", lambda text: calls.append("type") or True)
    core.type_text("x", method="type")
    core.type_text("y", method="paste")
    assert calls == ["type", "paste"]


# --- download progress -------------------------------------------------------

def test_format_progress_lines():
    assert core.format_progress("Model", 212e6, 640e6, 14.2e6, 30) == "Model: 212 / 640 MB · 14.2 MB/s · about 30 s left"
    assert core.format_progress("", 5e6, 0) == "5 MB downloaded"
    assert core.format_progress("M", 1e6, 640e6) == "M: 1 / 640 MB · calculating time left ..."
    assert core.format_progress("M", 640e6, 640e6, 1e6, 0) == "M: 640 / 640 MB · 1.0 MB/s"
    assert core.format_duration(90) == "1 min 30 s"
    assert core.format_duration(3700) == "1 h 1 min"
    assert core.format_speed(512e3) == "512 kB/s"


def test_run_watching_folder_reports_growth(tmp_path):
    seen = []
    meter = core.ProgressMeter("x", fraction_cb=seen.append)

    def download():
        (tmp_path / "a.part").write_bytes(b"x" * 50)
        time.sleep(0.4)                   # longer than the meter's report interval
        (tmp_path / "a.part").write_bytes(b"x" * 100)
        time.sleep(0.1)
        return "done"

    assert core.run_watching_folder(download, tmp_path, 100, meter, interval=0.02) == "done"
    assert seen[0] == 0.0 and seen[-1] == 1.0
    assert any(0 < f < 1 for f in seen)


def test_run_watching_folder_unknown_total(tmp_path):
    fractions = []
    meter = core.ProgressMeter("x", fraction_cb=fractions.append)
    core.run_watching_folder(lambda: None, tmp_path, 0, meter)
    assert fractions == [None, None]


# --- failed recordings -------------------------------------------------------

def test_letters_the_keyboard_lacks_are_pasted_instead_of_typed(monkeypatch):
    """Typing goes key by key: ł on a German keyboard would vanish."""
    did = []
    monkeypatch.setattr(core, "IS_LINUX", True)
    monkeypatch.setattr(core, "keyboard_layout", lambda: "de")
    monkeypatch.setattr(core, "_paste", lambda text, app: did.append(("paste", text)) or True)
    monkeypatch.setattr(core, "_type_keys", lambda text: did.append(("type", text)) or True)
    assert core.type_text("Grüße aus Köln", method="type")
    assert core.type_text("Mówię dość dobrze po polsku.", method="type")
    assert did == [("type", "Grüße aus Köln"), ("paste", "Mówię dość dobrze po polsku.")]
    assert not core.keys_lack("Mówię dość", "pl") and core.keys_lack("Señor", "de")
    assert core.keys_lack("é", "") and not core.keys_lack("plain text", "")


def test_a_key_the_platform_lacks_is_not_offered():
    # macOS has no Pause, Scroll Lock or Insert: the import must not fail there.
    assert core._keys("no_such_key_anywhere") == set()
    assert all(core.KEY_MAP.values())
    assert core.APP_NAME == "Murmel"


def test_the_hotkey_is_ctrl_unless_chosen():
    assert core.DEFAULT_CONFIG["key"] == "ctrl" and "ctrl" in core.KEY_MAP


# --- recorder --------------------------------------------------------------

class _QuietRecorder(core.Recorder):
    """A Recorder without PortAudio: the tests feed _callback themselves."""
    def _open(self):
        self._stream = object()
        self._last_cb = time.monotonic()


def _chunk(value, n=1600):
    import numpy as np
    return np.full((n, 1), value, np.int16)


def test_recorder_take_starts_with_the_preroll():
    r = _QuietRecorder()
    for v in range(1, 11):          # 1 s of audio before the press, 0.1 s per chunk
        r._callback(_chunk(v), 1600, None, None)
    r.start()
    r._callback(_chunk(99), 1600, None, None)
    audio = r.stop()
    # Only the last PREROLL_SECONDS of the idle audio come along, then the take.
    assert len(audio) == int(core.PREROLL_SECONDS * core.SAMPLE_RATE) + 1600
    assert audio[0, 0] == 6 and audio[-1, 0] == 99


def test_duck_delay_in_seconds_within_bounds():
    assert core.duck_delay({}) == core.DEFAULT_CONFIG["duck_delay_ms"] / 1000
    assert 0.15 <= core.duck_delay({}) <= 0.25
    assert core.duck_delay({"duck_delay_ms": 0}) == 0
    assert core.duck_delay({"duck_delay_ms": "120"}) == 0.12
    assert core.duck_delay({"duck_delay_ms": -5}) == 0
    assert core.duck_delay({"duck_delay_ms": 99999}) == core.DUCK_DELAY_MAX_MS / 1000
    assert core.duck_delay({"duck_delay_ms": "soon"}) == core.duck_delay({})
    assert core.duck_delay({"duck_delay_ms": None}) == core.duck_delay({})


def test_duck_fade_down_and_up_in_seconds_within_bounds():
    down, up = core.duck_fade({})
    assert 0.2 <= down <= 0.5 and 0.2 <= up <= 0.6
    assert core.duck_fade({"duck_fade_ms": 0, "duck_fade_up_ms": "750"}) == (0, 0.75)
    assert core.duck_fade({"duck_fade_ms": 99999, "duck_fade_up_ms": -1}) == (core.DUCK_FADE_MAX_MS / 1000, 0)
    assert core.duck_fade({"duck_fade_ms": "slow", "duck_fade_up_ms": None}) == core.duck_fade({})


def test_load_config_takes_hold_delay_over_as_duck_delay(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "CONFIG_PATH", tmp_path / "config.json")
    core.CONFIG_PATH.write_text(json.dumps({"provider": "local", "hold_delay_ms": 350}))
    cfg = core.load_config()
    assert cfg["duck_delay_ms"] == 350 and "hold_delay_ms" not in cfg
    core.CONFIG_PATH.write_text(json.dumps({"provider": "local", "hold_delay_ms": 350, "duck_delay_ms": 50}))
    cfg = core.load_config()
    assert cfg["duck_delay_ms"] == 50 and "hold_delay_ms" not in cfg      # the new name wins


def test_reread_settings_takes_only_the_named_keys_and_only_when_the_file_changed(tmp_path):
    path = tmp_path / "config.json"
    cfg = {"duck_delay_ms": 200, "key": "alt"}
    assert not core.reread_settings(cfg, ("duck_delay_ms",), path)        # no file: as it is
    path.write_text(json.dumps({"duck_delay_ms": 300, "key": "f9"}))
    assert core.reread_settings(cfg, ("duck_delay_ms",), path)
    assert cfg == {"duck_delay_ms": 300, "key": "alt"}
    cfg["duck_delay_ms"] = 50                                               # Settings changed it
    assert not core.reread_settings(cfg, ("duck_delay_ms",), path)        # file unchanged
    assert cfg["duck_delay_ms"] == 50
    path.write_text("{broken")
    os.utime(path, ns=(1, 1))
    assert not core.reread_settings(cfg, ("duck_delay_ms",), path)
    assert cfg["duck_delay_ms"] == 50


def test_reread_settings_takes_a_hand_edited_hold_delay_as_duck_delay(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"hold_delay_ms": 400}))
    cfg = {"duck_delay_ms": 200}
    assert core.reread_settings(cfg, core.LIVE_SETTINGS, path)
    assert cfg == {"duck_delay_ms": 400}


def test_recorder_detached_take_keeps_collecting_until_finish():
    r = _QuietRecorder()
    r.start()
    r._callback(_chunk(1), 1600, None, None)
    first = r.detach()
    r.start()                                   # a new take right away
    r._callback(_chunk(2), 1600, None, None)    # the trailing buffer of the first
    a = r.finish(first)
    r._callback(_chunk(3), 1600, None, None)
    b = r.stop()
    assert list(a[::1600, 0]) == [1, 2]
    assert list(b[::1600, 0])[-2:] == [2, 3]


def test_recorder_reopens_a_stalled_stream():
    r = _QuietRecorder()
    opened = r._stream
    r._last_cb = time.monotonic() - core.STALE_SECONDS - 1
    r._stream = type("Dead", (), {"close": lambda self: None})()
    r.start()
    assert r._stream is not opened and r.recording


def test_notify_never_sends_a_critical_notification_that_stays(monkeypatch):
    calls = []
    monkeypatch.setattr(core.subprocess, "run", lambda cmd, **kw: calls.append(cmd))
    core.notify("Nothing transcribed", urgency="critical", timeout_ms=5000)
    cmd = calls[0]
    assert cmd[cmd.index("-u") + 1] == "normal" and cmd[cmd.index("-t") + 1] == "5000"
    assert cmd[cmd.index("-i") + 1] == "dialog-error"


def test_with_trailing_space():
    assert core.with_trailing_space("Hallo Welt.") == "Hallo Welt. "
    assert core.with_trailing_space("Hallo ") == "Hallo "
    assert core.with_trailing_space("Liste:\n") == "Liste:\n"
    assert core.with_trailing_space("") == ""


def test_load_config_migrates_polish_vocabulary(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "CONFIG_PATH", tmp_path / "config.json")
    (tmp_path / "config.json").write_text(json.dumps({"polish_vocabulary": "Alt", "key": "f8"}))
    cfg = core.load_config()
    assert cfg["vocabulary"] == "Alt"
    assert "polish_vocabulary" not in cfg
    assert cfg["key"] == "f8"
    assert cfg["output_method"] == "paste"


def test_type_text_falls_back_to_typing_once_told(monkeypatch):
    told = []
    typed = []
    monkeypatch.setattr(core, "IS_LINUX", True)
    monkeypatch.setattr(core, "_paste_fallback_told", False)
    monkeypatch.setattr(core, "notify", lambda msg, **kw: told.append(msg))
    monkeypatch.setattr(core, "_type_keys", lambda text: typed.append(text) or True)

    def no_paste(text):
        raise core.PasteUnavailable("no clipboard tool")
    monkeypatch.setattr(core, "paste_x11", no_paste)
    assert core.type_text("eins", method="paste") is True
    assert core.type_text("zwei", method="paste") is True
    assert typed == ["eins", "zwei"]
    assert len(told) == 1                 # the notice comes once per run
    assert core.type_text("", method="paste") is True


def test_progress_meter_speed_eta_and_throttle():
    clock = [100.0]
    lines, fractions = [], []
    m = core.ProgressMeter("f", lines.append, fractions.append, clock=lambda: clock[0])
    m.update(0, 1000)                     # first report: no speed yet
    clock[0] += 0.1
    assert m.update(10, 1000) is None     # too soon
    clock[0] += 2.0
    text = m.update(210, 1000)            # 210 bytes in 2.1 s -> 100 B/s, 790 left -> ~8 s
    assert "about 8 s left" in text
    assert fractions[-1] == pytest.approx(0.21)
    clock[0] += 0.05
    assert m.update(1000, 1000) is not None   # finished reports even when it is soon
    assert fractions[-1] == 1.0
    assert lines[0] == "f: 0 / 1000 MB · calculating time left ...".replace("0 / 1000 MB", "0 / 0 MB")


def test_learning_adds_a_rule_for_a_mishearing_and_a_term_otherwise():
    v = core.learn_vocabulary("", "Datenkrake", "Daten Krake.")
    assert v == "Daten Krake -> Datenkrake"
    v = core.learn_vocabulary(v, "Murmel", "Murmel")
    assert v == "Daten Krake -> Datenkrake\nMurmel"
    assert core.learn_vocabulary(v, "Datenkrake", "daten krake") == v      # known already
    assert core.learn_vocabulary(v, "Murmel", "") == v
    assert core.learn_vocabulary("# mine\nParakeet", "  ", "x") == "# mine\nParakeet"
    terms, repl = core.parse_vocabulary(v)
    assert terms == ["Datenkrake", "Murmel"] and repl == [("Daten Krake", "Datenkrake")]


def test_only_learned_words_that_need_it_are_preferred():
    import local_stt
    cfg = dict(core.DEFAULT_CONFIG, vocabulary="Daten Krake -> Datenkrake\nMurmel\nZebra",
               hotword_bonus={"Murmel": 3.0, "Gone": 2.0})
    assert core.hotwords(cfg) == [("Murmel", 3.0)]                 # Gone is no longer a term
    assert local_stt.hotwords_text([("Agent  Deck", 4.5), ("Murmel", 3.0), (" ", 1)]) == "Agent Deck :4.5\nMurmel :3"


def test_the_check_finds_the_preference_each_take_needs_and_picks_the_weakest_that_helps():
    import learn

    class Rec:
        def __init__(self, needs):
            self.needs, self.asked = needs, []

        def transcribe_with(self, audio, hotwords):
            self.asked.append(hotwords)
            bonus = float(hotwords.rsplit(":", 1)[1]) if hotwords else 0.0
            return "Datenkrake ist da" if bonus >= self.needs else "Daten Krake ist da"
    assert learn.needed_bonus(Rec(0.0), None, "Datenkrake") == 0.0
    r = Rec(3.0)
    assert learn.needed_bonus(r, None, "Datenkrake") == 3.0               # the smallest that works
    assert r.asked == ["", "Datenkrake :1.5", "Datenkrake :3"]
    assert learn.needed_bonus(Rec(99), None, "Datenkrake") == learn.NEVER
    # Ten takes: 4 right anyway, 3 need 3.0, 1 needs 6.0, 2 never.
    needs = [0.0] * 4 + [3.0] * 3 + [6.0] + [learn.NEVER] * 2
    assert learn.choose_bonus(needs) == 6.0                                # 8 of 10, the most
    assert learn.choose_bonus([0.0, 0.0, learn.NEVER]) is None             # nothing beats none
    assert learn.choose_bonus([]) is None


def test_learning_several_misheard_spellings_adds_a_rule_for_each_once():
    v = core.learn_vocabulary("", "Datenkrake", ["Daten Krake", "daten krake", "Datenkrage", "Datenkrake", ""])
    assert v == "Daten Krake -> Datenkrake\nDatenkrage -> Datenkrake"


def test_old_leftovers_go_and_word_samples_follow_their_setting(tmp_path, monkeypatch):
    failed, star = tmp_path / "failed", tmp_path / "star_ask.json"
    failed.mkdir()
    (failed / "x.wav").write_bytes(b"RIFF")
    star.write_text("{}")
    monkeypatch.setattr(core, "LEFTOVERS", (failed, star, tmp_path / "never-there"))
    core.forget_leftovers()
    assert not failed.exists() and not star.exists()

    words = tmp_path / "words"
    words.mkdir()
    monkeypatch.setattr(core, "WORDS_DIR", words)
    old, new = words / "a-old.wav", words / "b-new.wav"
    for f in (old, new):
        f.write_bytes(b"RIFF")
    os.utime(old, (time.time() - 10 * 86400,) * 2)
    core.prune_word_samples({"word_samples_days": -1})            # forever: both stay
    assert old.exists() and new.exists()
    core.prune_word_samples({"word_samples_days": 7})
    assert not old.exists() and new.exists()
    core.prune_word_samples({})                                    # default: none kept
    assert not new.exists()


def test_the_word_list_reads_and_edits_the_vocabulary_text():
    text = "# mine\nDaten Krake -> Datenkrake\nMurmel\nDatenkrage -> Datenkrake\ndaten krake -> Datenkrake"
    assert core.vocabulary_words(text) == [("Datenkrake", ["Daten Krake", "Datenkrage"]), ("Murmel", [])]
    assert core.forget_word(text, "Datenkrake", "Datenkrage") == \
        "# mine\nDaten Krake -> Datenkrake\nMurmel\ndaten krake -> Datenkrake"
    assert core.forget_word(text, "Datenkrake") == "# mine\nMurmel"           # the comment stays


def test_one_learn_key_becomes_a_list(tmp_path, monkeypatch):
    monkeypatch.setattr(core, "CONFIG_PATH", tmp_path / "config.json")
    (tmp_path / "config.json").write_text(json.dumps({"provider": "parakeet_local", "learn_key": "mic_key"}))
    cfg = core.load_config()
    assert cfg["learn_keys"] == ["mic_key"] and "learn_key" not in cfg
    assert core.learn_keys(dict(cfg, key="mic_key")) == []        # a dictation key cannot learn too


def test_a_correction_counts_only_the_words_it_changed():
    assert core.changed_words("Das liegt im Daten Krake Repository.", "Das liegt im Datenkrake Repository.") == \
        ("Daten Krake", "Datenkrake")
    assert core.changed_words("Hallo Welt, wie geht's", "Hallo Datenkrake, wie geht's") == ("Welt", "Datenkrake")
    assert core.changed_words("Gleich", "Gleich") == ("", "")


def test_a_test_take_shows_how_the_word_was_heard_in_its_place():
    ref = "Das liegt im Datenkrake Repository."
    assert core.misheard_as(ref, "Datenkrake", "Das liegt im Daten Krake Repository") == "Daten Krake"
    assert core.misheard_as(ref, "Datenkrake", "Das liegt im datenkrake repository.") == ""   # right
    assert core.misheard_as(ref, "Datenkrake", "Wir gehen morgen ins Kino") == ""            # can't tell
    assert core.says("Schick es an Datenkrake.", "datenkrake") and not core.says("Daten Krake", "Datenkrake")


def test_corrections_offer_taught_words_joined_forms_and_frequent_words_first(monkeypatch):
    import suggest
    monkeypatch.setattr(suggest.spell, "language_of", lambda sentence: None)     # no dictionary here
    assert suggest.suggestions("Daten Krake", "Das liegt im Daten Krake Repository",
                               terms=["Datenkrake", "PostgreSQL"]) == ["Datenkrake", "Daten-Krake"]
    assert suggest.suggestions("Postgress", "Die Datenbank ist Postgress", history=["PostgreSQL", "Postgres"]) \
        == ["Postgres", "PostgreSQL"]
    assert suggest.history_words([{"text": "Murmel und Murmel"}, {"text": "Krake"}]) == ["Murmel"]


def test_only_two_words_are_joined_and_the_main_country_wins_a_tie():
    import spell
    import suggest
    assert suggest.joined("Liste der offnen") == [] and suggest.joined("Daten Krake") == ["Datenkrake", "Daten-Krake"]
    assert sorted(["de_BE", "de_DE", "en_AU", "en_US"], key=spell._rank)[:1][0] in ("de_DE", "en_US")
