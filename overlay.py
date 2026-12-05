"""The pill at the bottom of the screen while a dictation runs.

Milk glass with thin dark waves. Recording: the waves rise with the
microphone level and breathe when it is quiet. Transcribing: one pulse runs
across until the text is out. Then the pill fades away.

It never takes the focus (an X11 override-redirect window that lets every
click through), so the text still goes to the window you dictate into. It
draws only while it is shown; hidden, it costs nothing.
"""
import math
import time

from PyQt6.QtCore import QPropertyAnimation, QRect, QRectF, Qt, QTimer
from PyQt6.QtGui import QBrush, QColor, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen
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
        self.setFixedSize(WIDTH, HEIGHT)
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

    # -- what the app calls ---------------------------------------------------

    def recording(self, learn=False):
        self._learn = learn
        self._set("recording")

    def busy(self):
        if self.isVisible() and self._state:
            self._set("busy")

    def done(self):
        if not self._state:
            return
        self._state = ""
        self._fade.stop()
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(0.0)
        self._fade.start()
        QTimer.singleShot(FADE_MS + 20, self._faded)    # the fade is only for the eye

    # -- inside -----------------------------------------------------------------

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

    def spot(self):
        """Where the pill shows (or would show) on the screen with the pointer,
        and whether that is "top" or "bottom": the learn window sits next to it."""
        screen = QGuiApplication.screenAt(self.cursor().pos()) or QGuiApplication.primaryScreen()
        return place(screen.availableGeometry(), self._position), self._position

    def _place(self):
        self.move(self.spot()[0].topLeft())

    def _tick(self):
        if self._state == "recording":
            target = min(1.0, max(0.0, float(self._level_of())) * GAIN)
            k = ATTACK if target > self._level else RELEASE
            self._level += (target - self._level) * k
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = HEIGHT / 2
        glass, edge, ink = (LEARN_GLASS, LEARN_EDGE, LEARN_INK) if self._learn else (GLASS, EDGE, INK)
        p.setPen(QPen(QColor(*OUTLINE), 1.0))
        p.setBrush(QColor(*glass))
        p.drawRoundedRect(QRectF(0.5, 0.5, WIDTH - 1, HEIGHT - 1), r, r)
        p.setPen(QPen(QColor(*edge), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(1.5, 1.5, WIDTH - 3, HEIGHT - 3), r - 1, r - 1)

        t = time.monotonic() - self._since
        left, right = r * 0.8, WIDTH - r * 0.8      # the waves stay clear of the round ends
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
        p.end()
