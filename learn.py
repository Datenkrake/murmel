"""Learning a word: the window after a take with the learn key.

1. A take with the learn key opens the window with what was heard, all
   selected. Typing replaces it with the right spelling; Enter confirms it.
2. Then every further take with the learn key is one more try, said as
   often and as mumbled as one likes. Each shows how it was heard: right,
   or wrong and whether preferring the word would have fixed it. A wrongly
   heard spelling becomes a "heard -> right" rule unless its box is cleared.
3. Enter learns it all (core.learn_vocabulary, the preference that got the
   most takes right, if any beats the plain model); Esc forgets it all.

The checks run on a recognizer of the window's own (beam search, which can
prefer words), loaded when the spelling is confirmed and dropped with the
window. The takes stay in memory unless Settings > Privacy keeps them.
"""
import math
import queue
import re
import subprocess
import threading
import time

from PyQt6.QtCore import QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PyQt6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QLineEdit, QScrollArea, QVBoxLayout, QWidget

import core
import overlay
from i18n import tr

WIDTH = 480
LIST_MAX_HEIGHT = 260
NEVER = math.inf           # a take that comes out wrong however much the word is preferred
INK = "rgb(26, 28, 34)"
FAINT = "rgba(26, 28, 34, 150)"
WRONG = "rgb(170, 52, 40)"
RIGHT = "rgb(38, 120, 62)"


class LearnWindow(QWidget):
    """Milk glass like the pill, in the middle of the screen."""
    learned = pyqtSignal(str, list, object, list)   # right, heard spellings to fix, preference or None, the takes
    _checked = pyqtSignal(int, float)               # take index, the preference it needed (0: none, NEVER)

    def __init__(self, heard: str, audio=None, key_name: str = "", make_recognizer=None):
        """make_recognizer() -> a recognizer that can prefer words
        (local_stt.LocalRecognizer(biased=True)), or None: no checks."""
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle(tr("Murmel — Learn a word"))
        self.key_name = key_name
        self.right = ""
        self.takes = []                   # {"heard", "audio", "need", "row", "box", "note"}
        self._make_recognizer = make_recognizer
        self._jobs = None
        self._checked.connect(self._on_checked)

        v = QVBoxLayout(self)
        v.setContentsMargins(22, 18, 22, 16)
        v.setSpacing(8)
        title = QLabel(tr("Learn a word"))
        title.setStyleSheet(f"color: {INK}; font-size: 13px; font-weight: 600; background: transparent;")
        v.addWidget(title)
        first = core.clean_heard(heard)
        self.edit = QLineEdit(first)
        self.edit.setStyleSheet(
            f"QLineEdit {{ color: {INK}; background: rgba(255, 255, 255, 170); font-size: 20px;"
            " border: 1px solid rgba(0, 0, 0, 45); border-radius: 10px; padding: 8px 12px;"
            " selection-background-color: rgba(26, 28, 34, 210); selection-color: white; }}"
            f" QLineEdit[readOnly=\"true\"] {{ background: rgba(255, 255, 255, 110); }}")
        self.edit.returnPressed.connect(self._enter)
        v.addWidget(self.edit)

        self.list_box = QWidget()
        self.list_box.setStyleSheet("background: transparent;")
        self.rows = QVBoxLayout(self.list_box)
        self.rows.setContentsMargins(4, 0, 4, 0)
        self.rows.setSpacing(2)
        self.rows.addStretch()
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.list_box)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setStyleSheet("QScrollArea { background: transparent; }")
        self.scroll.setMaximumHeight(LIST_MAX_HEIGHT)
        self.scroll.hide()
        v.addWidget(self.scroll)

        self.summary = QLabel()
        self.summary.setStyleSheet(f"color: {INK}; font-size: 12px; background: transparent;")
        self.summary.hide()
        v.addWidget(self.summary)
        heard_text = tr("Heard: “{heard}”", heard=first) if first else tr("Nothing heard — type it")
        self.hint = QLabel(heard_text + "   ·   " + tr("Enter confirms the spelling, Esc cancels"))
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet(f"color: {FAINT}; font-size: 12px; background: transparent;")
        v.addWidget(self.hint)
        self.setFixedWidth(WIDTH)
        self.takes.append({"heard": first, "audio": audio, "need": None})
        self.adjustSize()

    # -- what the app calls ---------------------------------------------------

    @property
    def practising(self) -> bool:
        return bool(self.right)

    def add_take(self, heard: str, audio):
        """One more take with the learn key while the window is open."""
        take = {"heard": core.clean_heard(heard), "audio": audio, "need": None}
        self.takes.append(take)
        if self.practising:
            self._add_row(len(self.takes) - 1)
            self._check(len(self.takes) - 1)
            self._summarise()
        else:
            # Before the spelling is confirmed a new take simply replaces the text.
            self.edit.setText(take["heard"])
            self.edit.selectAll()

    def open(self):
        screen = QGuiApplication.screenAt(self.cursor().pos()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        self.move(area.center().x() - self.width() // 2, area.top() + int(area.height() * 0.3))
        self.show()
        self.raise_()
        self.activateWindow()
        self.edit.setFocus()
        self.edit.selectAll()
        # A window manager that stops other programs from taking the focus
        # (Cinnamon does) still hands it over when asked through xdotool.
        QTimer.singleShot(120, self._make_active)

    # -- inside -----------------------------------------------------------------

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
        if not self.practising:
            right = core.clean_heard(self.edit.text())
            if not right:
                return
            self.right = right
            self.edit.setText(right)
            self.edit.setReadOnly(True)
            self.hint.setText(tr("Say it again with {key}, as often as you like, mumbled too. "
                                 "Enter learns it, Esc cancels.", key=self.key_name or tr("the learn key")))
            self.scroll.show()
            self.summary.show()
            if self._make_recognizer is not None:
                self._jobs = queue.Queue()
                threading.Thread(target=self._checker, args=(self._jobs, self.right), daemon=True,
                                 name="learn-check").start()
            for i in range(len(self.takes)):
                self._add_row(i)
                self._check(i)
            self._summarise()
            return
        self.learned.emit(self.right, self.variants(), self.bonus(), [t["audio"] for t in self.takes])
        self.close()

    def _add_row(self, i):
        take = self.takes[i]
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 2, 0, 2)
        heard = take["heard"] or tr("(nothing)")
        if take["heard"] == self.right:
            mark = QLabel(f"✓  {heard}")
            mark.setStyleSheet(f"color: {RIGHT}; font-size: 14px; background: transparent;")
            take["box"] = None
            h.addWidget(mark, 1)
        else:
            box = QCheckBox(f"✗  {heard}")
            box.setChecked(bool(take["heard"]))
            box.setEnabled(bool(take["heard"]))
            box.setToolTip(tr("Ticked: “{heard}” is turned into “{right}” in every dictation.",
                              heard=heard, right=self.right))
            box.setStyleSheet(f"QCheckBox {{ color: {WRONG}; font-size: 14px; background: transparent; }}")
            take["box"] = box
            h.addWidget(box, 1)
        note = QLabel(tr("checking …") if self._jobs is not None and take["heard"] != self.right else "")
        note.setStyleSheet(f"color: {FAINT}; font-size: 12px; background: transparent;")
        take["note"] = note
        h.addWidget(note)
        self.rows.insertWidget(self.rows.count() - 1, row)
        # The list grows with its rows up to LIST_MAX_HEIGHT, then scrolls to the newest.
        rows = [self.rows.itemAt(j).widget() for j in range(self.rows.count())]
        need = sum(w.sizeHint().height() + self.rows.spacing() for w in rows if w is not None)
        self.scroll.setFixedHeight(min(LIST_MAX_HEIGHT, need + 4))
        QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(
            self.scroll.verticalScrollBar().maximum()))
        self.adjustSize()

    def _check(self, i):
        if self._jobs is not None:
            self._jobs.put(i)

    def _checker(self, jobs, right):
        """Worker: loads the window's recognizer, then checks take after take."""
        try:
            rec = self._make_recognizer()
        except Exception:
            core.log.exception("the learn window's recognizer did not load")
            return
        while True:
            i = jobs.get()
            if i is None:
                return
            try:
                need = needed_bonus(rec, self.takes[i]["audio"], right)
            except Exception:
                core.log.exception("checking a take of a learned word failed")
                continue
            try:
                self._checked.emit(i, need)
            except RuntimeError:       # the window is gone
                return

    def _on_checked(self, i, need):
        import local_stt
        take = self.takes[i]
        if take["heard"] == self.right:
            need = 0.0                       # heard right as Murmel decodes now: nothing to prefer
        elif need == 0:
            # Heard wrong as Murmel decodes now, right in the search that can
            # prefer words: switching that on is what it takes.
            need = local_stt.HOTWORD_STEPS[0]
        take["need"] = need
        note = take.get("note")
        if note is not None:
            if need == 0:
                note.setText("")
            elif need == NEVER:
                note.setText(tr("only the rule fixes it"))
            else:
                note.setText(tr("right when preferred"))
        self._summarise()

    def _summarise(self):
        n = len(self.takes)
        plain = sum(1 for t in self.takes if t["heard"] == self.right)
        text = tr("{right} of {n} heard right", right=plain, n=n)
        needs = [t["need"] for t in self.takes if t["need"] is not None]
        if self._jobs is not None and len(needs) < n:
            text += "   ·   " + tr("checking …")
        bonus = self.bonus()
        if bonus is not None:
            text += "   ·   " + tr("{k} of {n} when preferred", k=sum(1 for x in needs if x <= bonus), n=n)
        fixed = len(self.variants())
        if fixed:
            text += "   ·   " + (tr("1 spelling fixed by a rule") if fixed == 1
                                 else tr("{k} spellings fixed by rules", k=fixed))
        self.summary.setText(text)

    def variants(self) -> list:
        """The wrongly heard spellings to turn into the right one, once each."""
        out = {}
        for t in self.takes:
            box = t.get("box")
            if box is not None and box.isChecked() and t["heard"]:
                out.setdefault(t["heard"].lower(), t["heard"])
        return list(out.values())

    def bonus(self):
        return choose_bonus([t["need"] for t in self.takes if t["need"] is not None])

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event):
        if self._jobs is not None:
            self._jobs.put(None)            # the checker ends and its recognizer goes
            self._jobs = None
        super().closeEvent(event)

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


def slug(text: str) -> str:
    return re.sub(r"[^\w]+", "-", text.lower()).strip("-")[:40] or "word"


def save_sample(right: str, audio) -> str:
    """Keeps the take of a learned word (WAV, on this computer only), for
    checking it again later; only while Settings > Privacy says so
    (core.prune_word_samples deletes them). Returns the path."""
    folder = core.WORDS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{slug(right)}-{time.strftime('%Y%m%d-%H%M%S')}-{time.monotonic_ns() % 10**6}.wav"
    path.write_bytes(core.to_wav_bytes(audio).getvalue())
    return str(path)


def needed_bonus(rec, audio, right: str) -> float:
    """How strongly the recognizer must prefer right for this take to come
    out with it: 0 when it does anyway, NEVER when it does not even at the
    strongest preference. rec: a recognizer with beam search."""
    import local_stt
    want = right.lower()

    def heard_right(hotwords):
        return want in " ".join(rec.transcribe_with(audio, hotwords).split()).lower()
    if heard_right(""):
        return 0.0
    for bonus in local_stt.HOTWORD_STEPS:
        if heard_right(local_stt.hotwords_text([(right, bonus)])):
            return bonus
    return NEVER


def choose_bonus(needs):
    """The weakest preference that gets the most takes right, or None when
    no preference gets more of them right than none does."""
    import local_stt
    best, best_count = None, sum(1 for n in needs if n == 0)
    for step in local_stt.HOTWORD_STEPS:
        count = sum(1 for n in needs if n <= step)
        if count > best_count:
            best, best_count = step, count
    return best
