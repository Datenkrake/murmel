"""Who hears the assistant key: Krake's Addressee signal and the pill that
shows it (Krake's ADR 0058), offscreen as tests/test_gui.py."""
import json
import types

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtCore import QPoint  # noqa: E402
from PyQt6.QtGui import QColor  # noqa: E402

import addressee  # noqa: E402
import conftest  # noqa: E402
import gui  # noqa: E402
import overlay  # noqa: E402
from pynput import keyboard  # noqa: E402

SVG = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10" width="10" height="10">'
       '<circle cx="5" cy="5" r="4" fill="#f5d08a"/></svg>')
RING = [{"name": "the assistant", "figure": "assistant", "colour": "#8a5a8c", "assistant": True},
        {"name": "Cart Driver", "figure": "bench-electrical", "colour": "#f59e0b", "assistant": False},
        {"name": "Tinte Ideas", "figure": "workshop", "colour": "#5f8a7e", "assistant": False},
        {"name": "the keeper", "figure": "keeper", "colour": "#c8893b", "assistant": False},
        {"name": "the Engineer", "figure": "engineer", "colour": "#b0603a", "assistant": False}]


def told(index, step=0, bubble=False):
    """Krake's payload as it sends it (Krake's addressee.payload)."""
    look = dict(RING[index])
    return json.dumps({**look, "session": str(index), "bubble": bubble, "step": step, "index": index, "ring": RING,
                       "figures": {r["figure"]: SVG for r in RING}})


@pytest.fixture
def app():
    return conftest.qt_app()


@pytest.fixture
def pill(app):
    made = overlay.DictationPill(lambda: 0.0)
    made.show = lambda: None          # never on the screen during tests
    now = [100.0]
    made._clock = lambda: now[0]
    made.now = now
    made._state = "recording"
    yield made
    made.deleteLater()


# --- Krake's keys keep the take ----------------------------------------------------

class _Evdev:
    def __init__(self, code):
        self.code = code


class _PynputTab:
    """pynput's Key.tab on X (its value's vk is X's Tab, or ISO_Left_Tab with Shift)."""
    def __init__(self, vk):
        self.value = keyboard.KeyCode.from_vk(vk)


def test_tab_and_the_key_left_of_1_keep_the_take_from_pynput_and_evdev():
    route = gui.route_key
    assert route(_Evdev(15), set(), recording=True) == "skill"                  # KEY_TAB
    assert route(_Evdev(41), set(), recording=True) == "skill"                  # KEY_GRAVE: ^ on German, ` on US
    assert route(keyboard.KeyCode.from_dead("^"), set(), recording=True) == "skill"
    assert route(keyboard.KeyCode.from_char("`"), set(), recording=True) == "skill"
    assert route(keyboard.KeyCode.from_vk(0xfe52), set(), recording=True) == "skill"   # dead_circumflex
    assert route(_PynputTab(0xff09), set(), recording=True) == "skill"
    assert route(_PynputTab(0xfe20), set(), recording=True) == "skill"
    assert route(_Evdev(16), set(), recording=True) == "other"                  # Q
    assert route(keyboard.KeyCode.from_char("a"), set(), recording=True) == "other"


# --- the signal ---------------------------------------------------------------------

def test_krakes_payload_is_read_and_checked():
    payload = addressee.parse(told(1, step=1))
    assert (payload["name"], payload["figure"], payload["colour"], payload["step"], payload["index"]) == \
        ("Cart Driver", "bench-electrical", "#f59e0b", 1, 1)
    assert [r["name"] for r in payload["ring"]] == [r["name"] for r in RING]
    assert payload["figures"]["keeper"] == SVG
    assert addressee.parse("not json") is None
    assert addressee.parse("[1]") is None
    odd = addressee.parse(json.dumps({"name": "x", "colour": "red", "step": 7, "index": 9, "ring": [], "figures": {"a": 3}}))
    assert (odd["colour"], odd["step"], odd["index"], odd["figures"]) == ("", 0, 0, {})


class FakeBus:
    def __init__(self, connected=True):
        self.connected, self.calls = connected, []

    def isConnected(self):
        return self.connected

    def connect(self, service, path, interface, name, slot):
        self.calls.append((service, path, interface, name))
        self.slot = slot
        return True


def test_the_listener_hears_krakes_signal(app):
    heard = []
    bus = FakeBus()
    listener = addressee.Listener(heard.append, bus=bus)
    assert listener.connected
    assert bus.calls == [("", "/de/datenkrake/Krake", "de.datenkrake.Krake", "Addressee")]
    bus.slot(told(3, step=-1))
    bus.slot("garbage")
    assert [p["name"] for p in heard] == ["the keeper"]


def test_without_a_bus_nothing_breaks(app):
    assert not addressee.Listener(lambda p: None, bus=FakeBus(connected=False)).connected
    broken = types.SimpleNamespace(isConnected=lambda: (_ for _ in ()).throw(RuntimeError("no bus")))
    assert not addressee.Listener(lambda p: None, bus=broken).connected


# --- the pill ---------------------------------------------------------------------------

def centre_colour(pill, x=overlay.WIDTH * 0.75):
    image = pill.grab().toImage()
    return QColor(image.pixel(QPoint(round(overlay.PAD_X + x), overlay.PAD_Y + 3)))


def test_the_assistant_wears_his_figure_and_plum(pill):
    usual = centre_colour(pill)
    pill.addressee(addressee.parse(told(0)))
    assert pill.target() == {"name": "the assistant", "figure": "assistant", "colour": "#8a5a8c"}
    assert "assistant" in pill._figures
    plum = centre_colour(pill)
    assert plum != usual
    assert plum.blue() - plum.green() > usual.blue() - usual.green(), "tinted towards plum"
    assert plum.red() - plum.green() > usual.red() - usual.green(), "plum, not blue"
    image = pill.grab().toImage()
    figure = QColor(image.pixel(QPoint(overlay.PAD_X + overlay.HEIGHT // 2, overlay.PAD_Y + overlay.HEIGHT // 2)))
    assert figure == QColor("#f5d08a"), "his figure drawn on the night at the left end"


def test_a_bubble_being_answered_keeps_the_pills_usual_look(pill):
    usual = centre_colour(pill)
    pill.addressee(addressee.parse(told(0, bubble=True)))
    assert pill.target() is None
    assert centre_colour(pill) == usual
    pill.addressee(addressee.parse(told(2, bubble=True)))
    assert pill.target() is None


def test_the_assistant_from_an_older_krake_keeps_the_usual_look(pill):
    usual = centre_colour(pill)
    older = json.loads(told(0))
    older["colour"] = ""
    pill.addressee(addressee.parse(json.dumps(older)))
    assert pill.target() is None
    assert centre_colour(pill) == usual


def test_stepping_from_the_assistant_slides_his_figure_out(pill):
    pill.addressee(addressee.parse(told(0)))
    pill.addressee(addressee.parse(told(1, step=1)))
    assert pill._before["figure"] == "assistant"
    pill.now[0] += overlay.STEP_MS / 1000 / 2
    colour, amount = pill._tint()
    assert colour not in (overlay._rgb("#8a5a8c"), overlay._rgb("#f59e0b")), "plum turning amber"
    assert amount == pytest.approx(overlay.TINT)


def test_a_workshop_wears_its_colour_and_figure(pill):
    usual = centre_colour(pill)
    pill.addressee(addressee.parse(told(1)))
    assert pill.target() == {"name": "Cart Driver", "figure": "bench-electrical", "colour": "#f59e0b"}
    assert "bench-electrical" in pill._figures
    tinted = centre_colour(pill)
    assert tinted != usual
    assert tinted.red() - tinted.blue() > usual.red() - usual.blue(), "tinted towards amber"
    # The figure sits at the left end, on the night, a little larger than the pill.
    image = pill.grab().toImage()
    night = QColor(image.pixel(QPoint(overlay.PAD_X + 3, overlay.PAD_Y + overlay.HEIGHT // 2)))
    assert night.lightness() < 80
    assert overlay.FIGURE > overlay.HEIGHT


def test_each_step_animates_and_the_ring_shows_then_settles(pill):
    pill.addressee(addressee.parse(told(0)))
    assert pill.ring_shown() == 0, "no ring before Tab is used"
    pill.addressee(addressee.parse(told(1, step=1)))
    assert pill._progress() == 0.0, "the step starts"
    assert pill.ring_shown() > 0
    pill.now[0] += overlay.STEP_MS / 1000 / 2
    assert 0 < pill._progress() < 1
    pill.grab()                                                   # mid-slide it paints
    pill.now[0] += overlay.STEP_MS / 1000
    assert pill._progress() == 1.0
    assert pill.ring_shown() == 1.0
    pill.now[0] += overlay.RING_SETTLE_MS / 1000 + overlay.RING_FADE_MS / 1000
    assert pill.ring_shown() == 0, "settled once he stops stepping"
    pill.addressee(addressee.parse(told(4, step=-1)))           # round the other way
    assert pill.ring_shown() > 0 and pill.target()["name"] == "the Engineer"


def test_the_ring_beside_the_pill_shows_who_comes_next(pill):
    pill.addressee(addressee.parse(told(2, step=1)))
    pill.now[0] += 1.0
    image = pill.grab().toImage()
    right = QColor(image.pixel(QPoint(round(overlay.PAD_X + overlay.WIDTH + overlay.PAD_X / 2),
                                      overlay.PAD_Y + overlay.HEIGHT // 2)))
    assert right.alpha() > 0, "the keeper, next, shows beside it"


def test_the_take_over_the_pill_forgets_the_target(pill):
    pill.addressee(addressee.parse(told(3)))
    pill._state = ""
    pill._faded()
    assert pill.target() is None and pill.ring_shown() == 0


def test_the_pill_stays_where_it_was(pill):
    spot = pill.spot()[0]
    pill._place()
    assert pill.pos() == spot.topLeft() - QPoint(overlay.PAD_X, overlay.PAD_Y)
    assert (pill.width(), pill.height()) == (overlay.WIDTH + 2 * overlay.PAD_X, overlay.HEIGHT + 2 * overlay.PAD_Y)


def test_murmel_hands_krakes_word_to_its_pill():
    shown = []
    window = types.SimpleNamespace(pill=types.SimpleNamespace(addressee=shown.append))
    gui.MainWindow.on_addressee(window, addressee.parse(told(1, step=1)))
    assert [p["name"] for p in shown] == ["Cart Driver"]
    gui.MainWindow.on_addressee(types.SimpleNamespace(pill=None), addressee.parse(told(1)))   # no pill: nothing


# --- the name (Krake's build 42) -------------------------------------------------------

THREE = [{"name": "the assistant", "figure": "assistant", "colour": "#8a5a8c", "assistant": True},
         {"name": "Hash Dryer", "figure": "workshop", "colour": "#a8754f", "assistant": False},
         {"name": "Scratch Pad for the Garden Irrigation Valve", "figure": "workshop", "colour": "#8f6a5a",
          "assistant": False}]


def said(index, step=0, ring=THREE, bubble=False):
    look = dict(ring[index])
    return addressee.parse(json.dumps({**look, "bubble": bubble, "step": step, "index": index, "ring": ring,
                                       "figures": {}}))


def test_while_the_ring_is_in_use_the_pill_holds_the_current_name_and_a_step_changes_it(pill):
    pill.addressee(said(0))
    assert pill.shown_name() == "", "the assistant on key-down: no name"
    pill.addressee(said(1, step=1))
    assert pill.shown_name() == "Hash Dryer"
    pill.now[0] += 10                                             # the ring settles, the name stays
    assert pill.ring_shown() == 0 and pill.shown_name() == "Hash Dryer"
    pill.addressee(said(2, step=1))
    assert pill.shown_name() == "Scratch Pad for the…"
    assert pill._name_before == "Hash Dryer", "the old name slides out with the figure"
    pill.now[0] += overlay.STEP_MS / 2000
    pill.grab()                                                   # mid-slide it paints
    pill.busy()                                                   # the key is let go
    pill.now[0] += overlay.NAME_FADE_MS / 1000 + 0.01
    assert pill.shown_name() == ""


def test_a_long_name_is_shortened_at_a_word():
    forty = "Scratch Pad for the Garden Irrigation Va"
    assert len(forty) == 40
    short = overlay.shorten(forty)
    assert short == "Scratch Pad for the…" and len(short) <= overlay.NAME_MAX
    assert overlay.shorten("Hash Dryer") == "Hash Dryer"
    assert overlay.shorten("x" * 24) == "x" * 24
    assert overlay.shorten("Donaudampfschifffahrtsgesellschaft") == "Donaudampfschifffahrtsg…"
    assert overlay.shorten("Ring Names, Murmel Side, and more") == "Ring Names, Murmel…", "no comma before …"


def test_the_key_going_down_on_a_workshop_shows_its_name_the_whole_take(pill):
    pill.addressee(said(1))
    assert pill.shown_name() == "Hash Dryer"
    pill.now[0] += 30
    assert pill.shown_name() == "Hash Dryer", "still there while the key is held"
    pill.busy()                                                   # the key is let go
    pill.now[0] += overlay.NAME_FADE_MS / 2000
    assert 0 < pill.name_shown() < 1, "fading"
    pill.now[0] += overlay.NAME_FADE_MS / 1000
    assert pill.shown_name() == ""
    pill._state = "recording"
    pill.addressee(said(0, bubble=True))
    assert pill.shown_name() == "", "a bubble being answered: no name"
    pill.addressee(said(0))
    assert pill.shown_name() == "", "the assistant: no name"


def tag_row(made, y):
    """The pixels of one row across the window, as QColors."""
    image = made.grab().toImage()
    return [QColor(image.pixel(QPoint(x, y))) for x in range(image.width())]


def test_the_name_tag_is_drawn_above_the_pill_in_dark_warm_glass(pill):
    y = overlay.PAD_Y - overlay.NAME_GAP - overlay.NAME_TAG_H // 2
    clean = tag_row(pill, y)
    pill.addressee(said(1))
    row = tag_row(pill, y)
    tag = [c for c, was in zip(row, clean) if c != was]
    assert len(tag) > 40, "a tag where there was none"
    glass = [c for c in tag if c.lightness() < 60]
    assert glass and all(c.red() >= c.blue() - 12 for c in glass), "dark warm glass"
    assert max(c.lightness() for c in tag) > 150, "light text on it"


def test_the_neighbours_names_show_faintly_while_tab_is_in_use(pill):
    pill.addressee(said(1, step=1))
    pill.now[0] += 1.0
    image = pill.grab().toImage()
    x = round(overlay.PAD_X + overlay.WIDTH + overlay.PAD_X / 2)
    below = range(overlay.PAD_Y + overlay.HEIGHT // 2 + overlay.NEIGHBOUR // 2 + 2, overlay.PAD_Y + overlay.HEIGHT + 10)
    assert max(QColor(image.pixel(QPoint(xx, y))).lightness() for xx in range(x - 15, x + 15) for y in below) > 100


def test_a_pill_at_the_top_shows_its_tag_below(app):
    made = overlay.DictationPill(lambda: 0.0, position="top")
    made._clock = lambda: 100.0
    made._state = "recording"
    made.addressee(said(1))
    below = overlay.PAD_Y + overlay.HEIGHT + overlay.NAME_GAP + overlay.NAME_TAG_H // 2
    above = overlay.PAD_Y - overlay.NAME_GAP - overlay.NAME_TAG_H // 2
    assert max(c.lightness() for c in tag_row(made, below)) > 150, "the name below the pill"
    assert max(c.lightness() for c in tag_row(made, above)) == 0, "nothing above it"
    made.deleteLater()


def test_the_take_over_forgets_the_name(pill):
    pill.addressee(said(1, step=1))
    pill._state = ""
    pill._faded()
    assert pill.shown_name() == "" and not pill._name_held
