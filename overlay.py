"""The pill at the bottom of the screen while a dictation runs.

Recording: bars that move with the microphone level. Transcribing: a light
that runs along the bars until the text is out. Then it fades away.

It never takes the focus (an X11 override-redirect window that lets every
click through), so the text still goes to the window you dictate into. It
draws only while it is shown; hidden, it costs nothing.
"""
import math
import time

from PyQt6.QtCore import QPropertyAnimation, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QGuiApplication, QPainter
from PyQt6.QtWidgets import QWidget

import theme

WIDTH, HEIGHT = 112, 34
MARGIN = 28           # px above the bottom of the work area (the panel stays free)
BARS = 9
BAR_W, BAR_GAP = 4, 4
FPS = 40
FADE_MS = 140
ATTACK, RELEASE = 0.55, 0.12   # how fast the bars follow a louder / a quieter sound
GAIN = 7.0                     # speech at a peak of ~0.15 fills the bars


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
        self._since = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(1000 // FPS)
        self._timer.timeout.connect(self._tick)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(FADE_MS)

    # -- what the app calls ---------------------------------------------------

    def recording(self):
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

    def _place(self):
        screen = QGuiApplication.screenAt(self.cursor().pos()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        y = area.top() + MARGIN if self._position == "top" else area.bottom() - MARGIN - HEIGHT
        self.move(area.center().x() - WIDTH // 2, y)

    def _tick(self):
        if self._state == "recording":
            target = min(1.0, max(0.0, float(self._level_of())) * GAIN)
            k = ATTACK if target > self._level else RELEASE
            self._level += (target - self._level) * k
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        bg = QColor(theme.INK)
        bg.setAlpha(200)
        p.setBrush(bg)
        p.drawRoundedRect(QRectF(0.5, 0.5, WIDTH - 1, HEIGHT - 1), HEIGHT / 2, HEIGHT / 2)

        t = time.monotonic() - self._since
        total = BARS * BAR_W + (BARS - 1) * BAR_GAP
        x0 = (WIDTH - total) / 2
        mid = HEIGHT / 2
        top = HEIGHT - 14                    # the tallest a bar gets
        accent = QColor(theme.SIGNAL)
        for i in range(BARS):
            # A bell over the bars, each with its own wobble: speech looks alive,
            # silence settles into a row of dots.
            centre = 1.0 - abs(i - (BARS - 1) / 2) / ((BARS - 1) / 2) * 0.55
            if self._state == "busy":
                # A light runs along the bars while the text is being made.
                run = (t * 1.6) % 1.6 - 0.3
                glow = max(0.0, 1.0 - abs(i / (BARS - 1) - run) * 4)
                h = BAR_W + glow * 8
                c = QColor(accent)
                c.setAlphaF(0.35 + 0.65 * glow)
            else:
                wobble = 0.55 + 0.45 * math.sin(t * 9.0 + i * 1.7)
                h = BAR_W + (top - BAR_W) * self._level * centre * wobble
                c = accent
            p.setBrush(c)
            x = x0 + i * (BAR_W + BAR_GAP)
            p.drawRoundedRect(QRectF(x, mid - h / 2, BAR_W, h), BAR_W / 2, BAR_W / 2)
        p.end()
