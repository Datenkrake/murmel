"""Learning a word: the window after a take with the learn key, and the
check that picks how strongly the recognizer prefers the word.

The take is dictated like any other. Instead of typing it, Murmel shows what
it heard, all selected: Enter learns it as it stands, typing replaces it with
the right spelling first, Esc forgets it. Learning puts the word or phrase
under Names and terms (core.learn_vocabulary): as a term, and as
"heard -> right" when it was heard differently, so that rule fixes it even
where the preference is not enough.
"""
import re
import subprocess
import time

from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PyQt6.QtWidgets import QLabel, QLineEdit, QVBoxLayout, QWidget

import core
import overlay
from i18n import tr

WIDTH = 460


class LearnWindow(QWidget):
    """Milk glass like the pill, in the middle of the screen."""
    learned = pyqtSignal(str, str)      # the right text, what was heard

    def __init__(self, heard: str):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(tr("Murmel — Learn a word"))
        self.heard = core.clean_heard(heard)
        ink = "rgb(26, 28, 34)"
        v = QVBoxLayout(self)
        v.setContentsMargins(22, 18, 22, 16)
        v.setSpacing(8)
        title = QLabel(tr("Learn a word"))
        title.setStyleSheet(f"color: {ink}; font-size: 13px; font-weight: 600; background: transparent;")
        v.addWidget(title)
        self.edit = QLineEdit(self.heard)
        self.edit.setStyleSheet(
            f"QLineEdit {{ color: {ink}; background: rgba(255, 255, 255, 170); font-size: 20px;"
            " border: 1px solid rgba(0, 0, 0, 45); border-radius: 10px; padding: 8px 12px;"
            " selection-background-color: rgba(26, 28, 34, 210); selection-color: white; }}")
        self.edit.returnPressed.connect(self._enter)
        v.addWidget(self.edit)
        heard_text = tr("Heard: “{heard}”", heard=self.heard) if self.heard else tr("Nothing heard — type it")
        self.hint = QLabel(heard_text + "   ·   " + tr("Enter learns it, Esc forgets it"))
        self.hint.setStyleSheet("color: rgba(26, 28, 34, 150); font-size: 12px; background: transparent;")
        v.addWidget(self.hint)
        self.setFixedWidth(WIDTH)
        self.adjustSize()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(QColor(*overlay.OUTLINE), 1.0))
        glass = QColor(*overlay.GLASS)
        glass.setAlpha(225)                    # more solid than the pill: there is text to read
        p.setBrush(glass)
        p.drawRoundedRect(r, 18, 18)
        p.setPen(QPen(QColor(*overlay.EDGE), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 17, 17)
        p.end()

    def open(self):
        screen = QGuiApplication.screenAt(self.cursor().pos()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        self.move(area.center().x() - self.width() // 2, area.top() + int(area.height() * 0.38))
        self.show()
        self.raise_()
        self.activateWindow()
        self.edit.setFocus()
        self.edit.selectAll()
        # A window manager that stops other programs from taking the focus
        # (Cinnamon does) still hands it over when asked through xdotool.
        QTimer.singleShot(120, self._make_active)

    def _make_active(self):
        if self.isActiveWindow() or not self.isVisible():
            return
        try:
            subprocess.run(["xdotool", "windowactivate", str(int(self.winId()))], timeout=2,
                           capture_output=True)
        except (OSError, subprocess.SubprocessError):
            pass
        self.edit.setFocus()

    def _enter(self):
        right = core.clean_heard(self.edit.text())
        if right:
            self.learned.emit(right, self.heard)
        self.close()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)


def slug(text: str) -> str:
    return re.sub(r"[^\w]+", "-", text.lower()).strip("-")[:40] or "word"


def save_sample(right: str, audio) -> str:
    """Keeps the take of a learned word (WAV, on this computer only), for
    checking it again later; only while Settings > Privacy says so
    (core.prune_word_samples deletes them). Returns the path."""
    folder = core.WORDS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{slug(right)}-{time.strftime('%Y%m%d-%H%M%S')}.wav"
    path.write_bytes(core.to_wav_bytes(audio).getvalue())
    return str(path)


def find_bonus(rec, audio, right: str):
    """How strongly the recognizer must prefer right for this take to come
    out with it: None when it comes out right anyway (no preference needed)
    or does not even when preferred (the "heard -> right" rule fixes it).
    rec: a recognizer with beam search (local_stt.LocalRecognizer(biased=True))."""
    import local_stt
    want = right.lower()

    def heard_right(hotwords):
        return want in " ".join(rec.transcribe_with(audio, hotwords).split()).lower()
    if heard_right(""):
        return None
    for bonus in local_stt.HOTWORD_STEPS:
        if heard_right(local_stt.hotwords_text([(right, bonus)])):
            return bonus
    return None
