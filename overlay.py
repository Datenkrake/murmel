"""The pill at the bottom of the screen while a dictation runs.

Milk glass with thin dark waves. Recording: the waves rise with the
microphone level and breathe when it is quiet. Transcribing: one pulse runs
across until the text is out. Then the pill fades away.

While the assistant key is held it shows who hears you (Krake's ADR 0058,
addressee.py): the assistant, a workshop, the keeper or the Engineer in
its colour (the glass tinted) and its figure, round on the night as Krake's
talk draws it, at the pill's left end and a little larger than the pill.
The assistant is the concierge with his raven, in plum (Krake build 23); a
bubble being answered, or the assistant from an older Krake that gives him
no colour, keeps the usual look. Each Super+Tab slides the figure out and the next one in
(STEP_MS) while the colour follows; while Tab is in use the targets either
side in the ring show faintly beside the pill, so you see what comes next,
and settle away once you stop stepping (RING_SETTLE_MS).

The target's name shows too (Krake's build 42), so two workshops that wear
the same figure are told apart: in a small tag of dark warm glass beside the
pill (above it, below when the pill sits at the top), from the first
Super+Tab until the key is let go, changing with each step in the same
movement as the figure; the neighbours' names small and faint by their
figures. When the key goes down on someone other than the assistant, the
name shows for the whole take too, so you know whom the words go to before
you speak. A long name is shortened at a word (shorten).

It never takes the focus (an X11 override-redirect window that lets every
click through), so the text still goes to the window you dictate into. It
draws only while it is shown; hidden, it costs nothing.
"""
import math
import time

from PyQt6.QtCore import QByteArray, QPoint, QPropertyAnimation, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget


WIDTH, HEIGHT = 124, 34
MARGIN = 28           # px above the bottom of the work area (the panel stays free)
GLASS = (246, 247, 250, 135)   # milk glass: whitish, see-through
EDGE = (255, 255, 255, 190)    # its bright rim
OUTLINE = (0, 0, 0, 38)        # a faint dark line around it, for light windows below
INK = (26, 28, 34)             # the waves
# Learning a word (learn.py): the same pill, tinted, so a take that will be
# learned and not typed is told apart at a glance.
LEARN_GLASS = (226, 245, 196, 150)
LEARN_EDGE = (246, 255, 230, 200)
LEARN_INK = (34, 72, 18)
GAP = 12                       # px between the pill and the learn window above it
POINTS = 56                    # per wave
# The waves: (cycles across the pill, speed, phase, opacity, line width)
WAVES = ((1.5, 5.2, 0.0, 235, 1.7), (2.2, -3.9, 1.3, 150, 1.2), (3.0, 6.6, 2.4, 95, 1.0))
FPS = 40
FADE_MS = 140
ATTACK, RELEASE = 0.55, 0.12   # how fast the bars follow a louder / a quieter sound
GAIN = 7.0                     # speech at a peak of ~0.15 fills the bars
# Who hears the assistant key (addressee.py): room round the pill for the
# ring and the figure, which grows a little past the pill's height.
# The name tag needs room on one side of the pill; the window keeps both
# sides alike, so the pill sits where it always sat.
PAD_X, PAD_Y = 48, 28
FIGURE = HEIGHT + 6            # the figure's circle, px
NIGHT = (18, 14, 25)           # behind a figure, as in Krake's talk (#120e19)
TINT = 0.30                    # how far the target's colour tints the glass
INK_TINT = 0.55                # and the waves
NEIGHBOUR = 22                 # a target beside the pill while Tab is in use
STEP_MS = 220                  # one step's slide and colour change
RING_SETTLE_MS = 1200          # the ring stays this long after the last step
RING_FADE_MS = 250
# The target's name (Krake's build 42): a tag of dark warm glass, light warm
# text, a thin rim in the target's colour (W8: warm, not bright).
NAME_MAX = 24                  # past this many characters a name is shortened at a word
NAME_FADE_MS = 250             # the key is let go: the name fades
NAME_PX = 11                   # its type, px
NAME_TAG_H = 18
NAME_GAP = 5                   # px between the tag and the pill (the figure pokes 3 px out)
NAME_GLASS = (30, 24, 34, 215)
NAME_TEXT = (240, 226, 204)
NEIGHBOUR_PX = 8               # a neighbour's name, under or over its figure


def place(area, position="bottom"):
    """The pill's rectangle in a work area: centred, MARGIN from its top or
    bottom edge. From x/y and width/height, not QRect's center() and
    bottom(): those count the last pixel inside (left + width - 1), which
    put the pill 1 px left of the centre and 1 px too high (29 px up)."""
    x = area.x() + (area.width() - WIDTH) // 2
    y = area.y() + MARGIN if position == "top" else area.y() + area.height() - MARGIN - HEIGHT
    return QRect(x, y, WIDTH, HEIGHT)


class DictationPill(QWidget):
    def __init__(self, level=lambda: 0.0, position="bottom"):
        """level() -> the microphone level now, 0..1. position: "bottom" or "top"."""
        super().__init__(None, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.WindowDoesNotAcceptFocus
                         | Qt.WindowType.X11BypassWindowManagerHint)
        for a in (Qt.WidgetAttribute.WA_TranslucentBackground, Qt.WidgetAttribute.WA_ShowWithoutActivating,
                  Qt.WidgetAttribute.WA_TransparentForMouseEvents):
            self.setAttribute(a)
        self.setFixedSize(WIDTH + 2 * PAD_X, HEIGHT + 2 * PAD_Y)   # the pill, and room round it
        self._level_of = level
        self._position = position
        self._state = ""            # "recording" | "busy" | ""
        self._level = 0.0
        self._learn = False         # tinted: a take for learning a word
        self._since = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(1000 // FPS)
        self._timer.timeout.connect(self._tick)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(FADE_MS)
        self._clock = time.monotonic
        self._target = None         # who hears, when it has a look: {"name", "figure", "colour"}
        self._before = None         # who heard before the last step (its figure slides out)
        self._step = 0              # the last step: +1, -1, or 0 (the key went down)
        self._step_at = 0.0
        self._ring = []             # the ring as Krake took it, and where it stands
        self._index = 0
        self._ring_until = 0.0      # the ring shows until then (monotonic s)
        self._figures = {}          # figure name -> QSvgRenderer
        self._name = ""             # whom Krake names as hearing now, whole
        self._name_before = ""      # and before the last step (it slides out)
        self._name_held = False     # Tab was used, or the key went down on a workshop: the name stays until the key is let go
        self._name_until = 0.0      # the key was let go: the name fades from then

    # -- what the app calls ---------------------------------------------------

    def recording(self, learn=False):
        self._learn = learn
        self._set("recording")

    def addressee(self, payload):
        """Krake says who hears the assistant key (addressee.parse): the
        target's look, the ring and the step that led there. A bubble being
        answered keeps the usual look (Krake's ADR 0054), and so does the
        assistant from an older Krake, which gives him no colour."""
        now = self._clock()
        target = None
        if not payload.get("bubble") and (payload.get("colour") or not payload.get("assistant")):
            target = {k: payload.get(k, "") for k in ("name", "figure", "colour")}
        self._before = self._target if payload.get("step") else None
        self._target, self._step, self._step_at = target, payload.get("step", 0), now
        self._ring, self._index = list(payload.get("ring") or []), payload.get("index", 0)
        self._name_before = self._name if self._step else ""
        self._name = str(payload.get("name") or "")
        if self._step:
            self._ring_until = now + RING_SETTLE_MS / 1000
        if self._step or (not payload.get("assistant") and not payload.get("bubble")):
            self._name_held, self._name_until = True, 0.0     # Tab, or a workshop, the keeper, the Engineer
        for figure, svg in (payload.get("figures") or {}).items():
            if figure not in self._figures and svg:
                from PyQt6.QtSvg import QSvgRenderer
                renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
                if renderer.isValid():
                    self._figures[figure] = renderer
        self.update()

    def target(self):
        """Who the pill shows as hearing: None for the usual look."""
        return self._target

    def ring_shown(self):
        """How strongly the ring shows beside the pill now, 0..1."""
        now = self._clock()
        if not self._ring or len(self._ring) < 2 or not self._ring_until:
            return 0.0
        if now < self._ring_until:
            return min(1.0, (now - self._step_at) * 1000 / RING_FADE_MS + 0.35)
        return max(0.0, 1.0 - (now - self._ring_until) * 1000 / RING_FADE_MS)

    def name_shown(self):
        """How strongly the target's name shows now, 0..1: while the ring is
        in use, and when the key went down on someone other than the
        assistant: the whole take, until the key is let go (then it fades)."""
        if not self._name:
            return 0.0
        if self._name_held and self._state == "recording":
            return 1.0
        if not self._name_until:
            return 0.0
        now = self._clock()
        if now < self._name_until:
            return 1.0
        return max(0.0, 1.0 - (now - self._name_until) * 1000 / NAME_FADE_MS)

    def shown_name(self):
        """The name the tag shows now, shortened: "" while it shows none."""
        return shorten(self._name) if self.name_shown() > 0 else ""

    def busy(self):
        self._let_go()
        if self.isVisible() and self._state:
            self._set("busy")

    def done(self):
        self._let_go()
        if not self._state:
            return
        self._state = ""
        self._fade.stop()
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(0.0)
        self._fade.start()
        QTimer.singleShot(FADE_MS + 20, self._faded)    # the fade is only for the eye

    # -- inside -----------------------------------------------------------------

    def _let_go(self):
        """The key is let go: the name that showed fades."""
        if self._name_held:
            self._name_held, self._name_until = False, self._clock()

    def _set(self, state):
        first = not self._state
        self._state, self._since = state, time.monotonic()
        if first:
            self._place()
            self._level = 0.0
            self._fade.stop()
            self.setWindowOpacity(0.0)
            self.show()
            self._fade.setStartValue(0.0)
            self._fade.setEndValue(1.0)
            self._fade.start()
            self._timer.start()
        self.update()

    def _faded(self):
        if not self._state:
            self._fade.stop()
            self._timer.stop()
            self.hide()
            self._target, self._before, self._ring, self._ring_until = None, None, [], 0.0   # the take is over
            self._name, self._name_before, self._name_held, self._name_until = "", "", False, 0.0

    def spot(self):
        """Where the pill shows (or would show) on the screen with the pointer,
        and whether that is "top" or "bottom": the learn window sits next to it."""
        screen = QGuiApplication.screenAt(self.cursor().pos()) or QGuiApplication.primaryScreen()
        return place(screen.availableGeometry(), self._position), self._position

    def _place(self):
        self.move(self.spot()[0].topLeft() - QPoint(PAD_X, PAD_Y))

    def _tick(self):
        if self._state == "recording":
            target = min(1.0, max(0.0, float(self._level_of())) * GAIN)
            k = ATTACK if target > self._level else RELEASE
            self._level += (target - self._level) * k
        self.update()

    # -- who hears -------------------------------------------------------------

    def _progress(self):
        """How far the last step's change has gone, 0..1, eased."""
        if not self._step:
            return 1.0
        t = min(1.0, max(0.0, (self._clock() - self._step_at) * 1000 / STEP_MS))
        return 1 - (1 - t) ** 3

    def _tint(self):
        """The target's colour and how far it tints now, following the step."""
        t = self._progress()
        after = _rgb(self._target["colour"]) if self._target else None
        before = _rgb(self._before["colour"]) if self._before else None
        colour = after or before
        if colour is None:
            return None, 0.0
        if after and before:
            colour = tuple(round(b + (a - b) * t) for a, b in zip(after, before))
        amount = (TINT if after else 0.0) * t + (TINT if before else 0.0) * (1 - t)
        return colour, amount

    def _figure(self, p, figure, cx, cy, size, alpha):
        """A figure round on the night, as Krake's talk draws it."""
        if alpha <= 0.01:
            return
        p.save()
        p.setOpacity(p.opacity() * alpha)
        circle = QRectF(cx - size / 2, cy - size / 2, size, size)
        p.setPen(QPen(QColor(255, 255, 255, 170), 1.2))
        p.setBrush(QColor(*NIGHT))
        p.drawEllipse(circle)
        renderer = self._figures.get(figure)
        if renderer is not None:
            clip = QPainterPath()
            clip.addEllipse(circle)
            p.setClipPath(clip)
            box = renderer.viewBoxF()
            side = size * 0.78
            k = side / max(box.width(), box.height(), 1e-6)
            w, h = box.width() * k, box.height() * k
            renderer.render(p, QRectF(cx - w / 2, cy - h / 2, w, h))
        p.restore()

    def _draw_target(self, p):
        """The figure at the pill's left end, the old one sliding out."""
        t = self._progress()
        cy, cx = HEIGHT / 2, HEIGHT / 2
        slide = FIGURE * 0.9
        if self._before and t < 1:
            self._figure(p, self._before["figure"], cx - self._step * slide * t, cy, FIGURE, 1 - t)
        if self._target:
            self._figure(p, self._target["figure"], cx + self._step * slide * (1 - t), cy, FIGURE,
                         t if self._before or self._step else 1.0)

    def _draw_ring(self, p):
        """The targets either side in the ring, faint, while Tab is in use."""
        shown = self.ring_shown()
        if shown <= 0:
            return
        n = len(self._ring)
        for side, x in ((-1, -PAD_X / 2), (1, WIDTH + PAD_X / 2)):
            other = self._ring[(self._index + side) % n]
            figure = other.get("figure", "")
            if figure in self._figures:
                self._figure(p, figure, x, HEIGHT / 2, NEIGHBOUR, 0.75 * shown)
            else:   # no figure Krake drew: a small glass dot
                p.save()
                p.setOpacity(0.75 * shown)
                p.setPen(QPen(QColor(*OUTLINE), 1.0))
                p.setBrush(QColor(*GLASS))
                p.drawEllipse(QRectF(x - NEIGHBOUR / 2, HEIGHT / 2 - NEIGHBOUR / 2, NEIGHBOUR, NEIGHBOUR))
                p.restore()
            self._neighbour_name(p, other.get("name", ""), x, shown)

    def _font(self, px, weight=QFont.Weight.Medium):
        from theme import heading_family
        font = QFont(heading_family() or self.font().family())
        font.setPixelSize(px)
        font.setWeight(weight)
        return font

    def _tag_side(self):
        """-1: the name tag sits above the pill; +1: below it (the pill at the top)."""
        return 1 if self._position == "top" else -1

    def _neighbour_name(self, p, name, x, shown):
        """A neighbour's name, small and faint, on the side away from the tag."""
        if not name:
            return
        font = self._font(NEIGHBOUR_PX, QFont.Weight.Normal)
        room = PAD_X - 4
        text = QFontMetricsF(font).elidedText(name, Qt.TextElideMode.ElideRight, room)
        below = self._tag_side() < 0
        y = HEIGHT / 2 + NEIGHBOUR / 2 + 1 if below else HEIGHT / 2 - NEIGHBOUR / 2 - 1 - NEIGHBOUR_PX - 3
        p.save()
        p.setOpacity(0.7 * shown)
        p.setFont(font)
        p.setPen(QColor(*NAME_TEXT))
        _outlined(p, QRectF(x - room / 2, y, room, NEIGHBOUR_PX + 3), text)
        p.restore()

    def _draw_name(self, p):
        """The target's name in a tag beside the pill, the old one sliding out."""
        shown = self.name_shown()
        if shown <= 0:
            return
        t = self._progress()
        font = self._font(NAME_PX)
        metrics = QFontMetricsF(font)
        room = WIDTH + 2 * PAD_X - 8
        before, after = shorten(self._name_before), shorten(self._name)
        widths = [metrics.horizontalAdvance(n) for n in (before, after) if n]
        w = min(room, (max(widths) if t < 1 else widths[-1]) + 18)
        y = -NAME_GAP - NAME_TAG_H if self._tag_side() < 0 else HEIGHT + NAME_GAP
        tag = QRectF(WIDTH / 2 - w / 2, y, w, NAME_TAG_H)
        colour = _rgb(self._target["colour"]) if self._target else None
        p.save()
        p.setOpacity(shown)
        p.setPen(QPen(QColor(*(colour or EDGE[:3]), 150), 1.0))
        p.setBrush(QColor(*NAME_GLASS))
        p.drawRoundedRect(tag, NAME_TAG_H / 2, NAME_TAG_H / 2)
        clip = QPainterPath()
        clip.addRoundedRect(tag, NAME_TAG_H / 2, NAME_TAG_H / 2)
        p.setClipPath(clip)
        p.setFont(font)
        slide = w * 0.6
        for text, dx, alpha in ((before, -self._step * slide * t, 1 - t), (after, self._step * slide * (1 - t), t)):
            if not text or alpha <= 0.01:
                continue
            if not before:          # no step: the name stands still
                dx, alpha = 0.0, 1.0
            c = QColor(*NAME_TEXT)
            c.setAlphaF(alpha)
            p.setPen(c)
            p.drawText(tag.translated(dx, 0), Qt.AlignmentFlag.AlignCenter,
                       metrics.elidedText(text, Qt.TextElideMode.ElideRight, room - 18))
        p.restore()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.translate(PAD_X, PAD_Y)     # the pill's own frame; the room round it is for the ring
        r = HEIGHT / 2
        glass, edge, ink = (LEARN_GLASS, LEARN_EDGE, LEARN_INK) if self._learn else (GLASS, EDGE, INK)
        colour, amount = self._tint()
        if colour is not None and amount > 0:
            glass = _mix(glass[:3], colour, amount) + (min(255, glass[3] + round(60 * amount / TINT)),)
            ink = _mix(ink, _darker(colour), INK_TINT * amount / TINT)
        p.setPen(QPen(QColor(*OUTLINE), 1.0))
        p.setBrush(QColor(*glass))
        p.drawRoundedRect(QRectF(0.5, 0.5, WIDTH - 1, HEIGHT - 1), r, r)
        p.setPen(QPen(QColor(*edge), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(1.5, 1.5, WIDTH - 3, HEIGHT - 3), r - 1, r - 1)

        t = time.monotonic() - self._since
        left, right = r * 0.8, WIDTH - r * 0.8      # the waves stay clear of the round ends
        had = (1.0 if self._target else 0.0) * self._progress() + (1.0 if self._before else 0.0) * (1 - self._progress())
        left += (FIGURE - r * 0.8 + 2) * had        # and of the figure
        mid, room = HEIGHT / 2, HEIGHT / 2 - 6
        busy = self._state == "busy"
        if busy:
            run = (t * 0.9) % 1.4 - 0.2              # where the pulse is, 0..1 across
            amp = 0.35
        else:
            breath = 0.05 + 0.03 * math.sin(t * 2.2)
            amp = max(self._level, breath)
        for cycles, speed, phase, alpha, width in WAVES:
            path = QPainterPath()
            for j in range(POINTS + 1):
                u = j / POINTS
                if busy:
                    env = math.exp(-((u - run) / 0.13) ** 2)
                else:
                    env = math.sin(math.pi * u) ** 2       # tapers to a point at both ends
                y = mid + room * amp * env * math.sin(2 * math.pi * cycles * u + speed * t + phase)
                x = left + (right - left) * u
                path.lineTo(x, y) if j else path.moveTo(x, y)
            # The line fades out towards the ends: a wave coming out of the glass.
            fade = QLinearGradient(left, 0, right, 0)
            for at, a in ((0.0, 0), (0.22, alpha), (0.78, alpha), (1.0, 0)):
                c = QColor(*ink)
                c.setAlpha(a)
                fade.setColorAt(at, c)
            p.setPen(QPen(QBrush(fade), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawPath(path)
        self._draw_target(p)
        self._draw_ring(p)
        self._draw_name(p)
        p.end()


def shorten(name, limit=NAME_MAX):
    """A name as the tag shows it: whole up to about limit characters,
    else cut at a word with an ellipsis ("Hash Dryer Housing for…")."""
    name = " ".join(str(name or "").split())
    if len(name) <= limit:
        return name
    kept = ""
    for word in name.split(" "):
        if len(kept) + len(word) + (1 if kept else 0) > limit - 1:
            break
        kept = f"{kept} {word}" if kept else word
    kept = (kept or name[:limit - 1]).rstrip(" ,.;:-–—/")
    return kept + "…"


def _outlined(p, rect, text):
    """Small light text with a dark halo, readable on any window below."""
    pen = p.pen()
    halo = QColor(*NAME_GLASS[:3], 200)
    p.setPen(halo)
    for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        p.drawText(rect.translated(dx, dy), Qt.AlignmentFlag.AlignCenter, text)
    p.setPen(pen)
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


def _rgb(hex_colour):
    """"#rrggbb" as (r, g, b), None for anything else."""
    if not isinstance(hex_colour, str) or len(hex_colour) != 7 or not hex_colour.startswith("#"):
        return None
    try:
        return tuple(int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))
    except ValueError:
        return None


def _mix(a, b, amount):
    return tuple(round(x + (y - x) * amount) for x, y in zip(a, b))


def _darker(rgb, k=0.45):
    return tuple(round(c * k) for c in rgb)
