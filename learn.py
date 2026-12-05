"""Learning a word from a mistake: the window the learn key opens.

1. The learn key opens the window with the last dictation: the sentence as
   it was heard, with its audio (kept in memory only, until the next one).
   Fix the wrong word in it (double-click it, type the right one); Enter
   confirms. Only the changed words count (core.changed_words): "Daten
   Krake" -> "Datenkrake". The model hears words better in a sentence than
   alone, so this is also how the word is best learned.
2. Then every take with the learn key is a test, said as often and as
   mumbled as one likes, in any sentence with the word. Each shows whether
   the word came out right, or how it was heard instead (core.misheard_as)
   and whether preferring the word would have fixed it. A wrongly heard
   spelling becomes a "heard -> right" rule unless its box is cleared.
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
from PyQt6.QtWidgets import (QCheckBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout,
                             QWidget)

import core
import overlay
from i18n import tr

WIDTH = 580                # room for a sentence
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

        import theme
        v = QVBoxLayout(self)
        v.setContentsMargins(24, 20, 24, 18)
        v.setSpacing(10)
        # The title with the key that learns, as a small key of glass at the right.
        head = QHBoxLayout()
        head.setSpacing(8)
        dot = QLabel()
        dot.setFixedSize(8, 8)
        dot.setStyleSheet(f"background: {INK}; border-radius: 4px;")
        head.addWidget(dot)
        title = QLabel(tr("Learn a word"))
        family = theme.heading_family()
        face = f"font-family: '{family}'; " if family else ""
        title.setStyleSheet(f"{face}color: {INK}; font-size: 15px; font-weight: 700; background: transparent;")
        head.addWidget(title)
        head.addStretch()
        if key_name:
            key = QLabel(key_name)
            key.setStyleSheet(f"color: {INK}; background: rgba(255, 255, 255, 150); font-size: 12px;"
                              " font-weight: 600; border: 1px solid rgba(0, 0, 0, 40);"
                              " border-bottom: 2px solid rgba(0, 0, 0, 60); border-radius: 6px; padding: 1px 8px;")
            head.addWidget(key)
        v.addLayout(head)
        self.original = " ".join((heard or "").split())    # the sentence as it was heard
        self.sentence = ""                                  # ...and as corrected
        self.edit = QLineEdit(self.original)
        self.edit.setStyleSheet(
            f"QLineEdit {{ color: {INK}; background: rgba(255, 255, 255, 185); font-size: 18px;"
            f" {face}font-weight: 500;"
            " border: 1px solid rgb(206, 209, 216); border-radius: 12px; padding: 10px 14px;"
            " selection-background-color: rgba(26, 28, 34, 210); selection-color: white; }"
            " QLineEdit:focus { border: 2px solid rgb(120, 124, 134); padding: 9px 13px; }"
            " QLineEdit[readOnly=\"true\"] { background: rgba(255, 255, 255, 110); }")
        self.edit.returnPressed.connect(self._enter)
        v.addWidget(self.edit)

        self.list_box = QWidget()
        self.list_box.setStyleSheet("background: transparent;")
        self.rows = QVBoxLayout(self.list_box)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(4)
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
        self.summary.setStyleSheet(f"color: {INK}; font-size: 12px; font-weight: 600; background: transparent;")
        self.summary.hide()
        v.addWidget(self.summary)
        first_hint = (tr("Fix the wrong word: double-click it and type the right one.") if self.original
                      else tr("Nothing dictated yet: type the word."))
        self.hint = QLabel(first_hint + "   ·   " + tr("Enter confirms, Esc cancels"))
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet(f"color: {FAINT}; font-size: 12px; background: transparent;")
        v.addWidget(self.hint)
        self.setFixedWidth(WIDTH)
        self.takes.append({"heard": self.original, "variant": "", "audio": audio, "need": None})
        self.adjustSize()

    # -- what the app calls ---------------------------------------------------

    @property
    def practising(self) -> bool:
        return bool(self.right)

    def add_take(self, heard: str, audio):
        """One more take with the learn key while the window is open."""
        heard = " ".join((heard or "").split())
        if not self.practising:
            # Before the word is confirmed a new take simply takes the place of the sentence.
            self.original = heard
            self.takes[0].update(heard=heard, audio=audio)
            self.edit.setText(heard)
            return
        take = {"heard": heard, "variant": core.misheard_as(self.sentence, self.right, heard),
                "audio": audio, "need": None}
        self.takes.append(take)
        self._add_row(len(self.takes) - 1)
        self._check(len(self.takes) - 1)
        self._summarise()

    def open(self, pill=None):
        """pill: (where the pill shows, "bottom" or "top"), from
        overlay.DictationPill.spot: the window sits right above it (below it
        at the top) and grows away from it. None: in the middle of the screen."""
        self._pill = pill
        self._place()
        self.show()
        self.raise_()
        self.activateWindow()
        self.edit.setFocus()
        self.edit.end(False)
        # A window manager that stops other programs from taking the focus
        # (Cinnamon does) still hands it over when asked through xdotool.
        QTimer.singleShot(120, self._make_active)

    # -- inside -----------------------------------------------------------------

    def _place(self):
        import overlay as ov
        if self._pill is None:
            screen = QGuiApplication.screenAt(self.cursor().pos()) or QGuiApplication.primaryScreen()
            area = screen.availableGeometry()
            self.move(area.center().x() - self.width() // 2, area.top() + int(area.height() * 0.3))
            return
        rect, where = self._pill
        x = rect.center().x() - self.width() // 2
        y = rect.bottom() + 1 + ov.GAP if where == "top" else rect.top() - ov.GAP - self.height()
        self.move(x, y)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_pill", None) is not None:
            self._place()          # new rows: it grows away from the pill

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
            edited = " ".join(self.edit.text().split())
            if not self.original:
                heard, right = "", core.clean_heard(edited)
            else:
                heard, right = core.changed_words(self.original, edited)
                if not right and self.edit.hasSelectedText():      # right as it is: learn it as a term
                    heard, right = "", core.clean_heard(self.edit.selectedText())
            if not right:
                self.hint.setText(tr("Change the wrong word first, or select a word to learn it as it is."))
                return
            self.right = right
            self.sentence = edited if self.original else right
            self.takes[0]["variant"] = heard
            self.edit.setText(self.sentence)
            self.edit.setReadOnly(True)
            at = self.sentence.lower().find(right.lower())
            self.edit.setCursorPosition(0)
            if at > 0:                                  # the word in view
                self.edit.setCursorPosition(min(len(self.sentence), at + len(right) + 12))
            learning = (tr("Learning “{right}” instead of “{heard}”.", right=right, heard=heard) if heard
                        else tr("Learning “{right}”.", right=right))
            self.hint.setText(learning + " " + tr("To test it, say a sentence with it using {key}, as often as you "
                                                  "like. Enter learns it, Esc cancels.",
                                                  key=self.key_name or tr("the learn key")))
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
        row.setObjectName("take")
        row.setStyleSheet("QWidget#take { background: rgba(255, 255, 255, 95); border-radius: 10px; }")
        h = QHBoxLayout(row)
        h.setContentsMargins(12, 5, 12, 5)
        sentence = take["heard"] or tr("(nothing)")
        variant = take["variant"]
        if core.says(take["heard"], self.right):
            mark = QLabel(f"✓  {elide(sentence)}")
            mark.setToolTip(sentence)
            mark.setStyleSheet(f"color: {RIGHT}; font-size: 14px; font-weight: 600; background: transparent;")
            take["box"] = None
            h.addWidget(mark, 1)
        elif not variant:
            # Wrong, but where: another sentence, or the word left out.
            mark = QLabel(f"✗  {elide(sentence)}")
            mark.setToolTip(sentence)
            mark.setStyleSheet(f"color: {WRONG}; font-size: 14px; background: transparent;")
            take["box"] = None
            h.addWidget(mark, 1)
        else:
            box = QCheckBox(f"✗  “{variant}”")
            box.setChecked(True)
            box.setToolTip(sentence + "\n" + tr("Ticked: “{heard}” is turned into “{right}” in every dictation.",
                                                heard=variant, right=self.right))
            import theme
            box.setStyleSheet(f"QCheckBox {{ color: {WRONG}; font-size: 14px; background: transparent; }}"
                              " QCheckBox::indicator { background: rgba(255, 255, 255, 200);"
                              " border: 1.5px solid rgba(26, 28, 34, 120); }"
                              " QCheckBox::indicator:checked { background: rgb(26, 28, 34); border-color: rgb(26, 28, 34);"
                              f" image: url({theme.arrow_dir()}/check.svg); }}")
            take["box"] = box
            h.addWidget(box, 1)
        note = QLabel(tr("checking …") if self._jobs is not None and not core.says(take["heard"], self.right)
                      else "")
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
        if core.says(take["heard"], self.right):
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
        plain = sum(1 for t in self.takes if core.says(t["heard"], self.right))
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
            if box is not None and box.isChecked() and t["variant"]:
                out.setdefault(t["variant"].lower(), t["variant"])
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


def elide(text: str, n: int = 48) -> str:
    return text if len(text) <= n else text[:n - 1].rstrip() + "…"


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


class WordList(QWidget):
    """Settings > General > Names and terms: the learned words as a list.

    The vocabulary text (a QPlainTextEdit, which "Edit as text" shows) stays
    the one source: every change here rewrites its lines (core.forget_word,
    core.learn_vocabulary), so comments and lines written by hand survive.
    One row per word: the word, "preferred" when recognition prefers it, its
    misheard spellings as chips that remove their rule, a button to add one,
    and one to forget the word."""

    def __init__(self, text_edit, bonus: dict, parent=None):
        super().__init__(parent)
        import theme
        self._theme = theme
        self.text = text_edit
        self.bonus = bonus
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        self.box = QWidget()
        self.lines = QVBoxLayout(self.box)
        self.lines.setContentsMargins(0, 0, 6, 0)
        self.lines.setSpacing(6)
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.box)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setMaximumHeight(240)
        v.addWidget(self.scroll)
        add = QHBoxLayout()
        self.add_edit = QLineEdit()
        self.add_edit.setPlaceholderText(tr("Add a word or phrase, then Enter"))
        self.add_edit.returnPressed.connect(self._add_word)
        add.addWidget(self.add_edit, 1)
        self.as_text = QPushButton(tr("Edit as text"))
        self.as_text.setCheckable(True)
        self.as_text.toggled.connect(self._show_text)
        add.addWidget(self.as_text)
        v.addLayout(add)
        v.addWidget(text_edit)
        text_edit.hide()
        self.refresh()

    def refresh(self):
        while self.lines.count():
            item = self.lines.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        words = core.vocabulary_words(self.text.toPlainText())
        if not words:
            empty = QLabel(tr("No words yet. Teach one with the Learn a word key (Advanced), or add it below."))
            empty.setWordWrap(True)
            empty.setStyleSheet(self._theme.caption_css())
            self.lines.addWidget(empty)
        for word, spellings in words:
            self.lines.addWidget(self._row(word, spellings))
        self.lines.addStretch()
        # As tall as the rows, up to 240 px; then it scrolls.
        rows = [self.lines.itemAt(j).widget() for j in range(self.lines.count())]
        self.scroll.setFixedHeight(min(240, 8 + sum(w.sizeHint().height() + 6 for w in rows if w is not None)))

    def _row(self, word, spellings):
        t = self._theme
        row = QWidget()
        row.setObjectName("wordRow")
        row.setStyleSheet(f"QWidget#wordRow {{ background: {t.WASH}; border: 1px solid {t.HAIRLINE};"
                          f" border-radius: {t.RADIUS['field'] + 4}px; }}")
        v = QVBoxLayout(row)
        v.setContentsMargins(14, 8, 8, 8)
        v.setSpacing(6)
        top = QHBoxLayout()
        name = QLabel(word)
        name.setStyleSheet(f"font-weight: 600; color: {t.TEXT}; background: transparent; border: none;")
        top.addWidget(name)
        if word in self.bonus:
            badge = QLabel(tr("preferred"))
            badge.setToolTip(tr("Recognition prefers this word a little: its takes came out right more often that way."))
            badge.setStyleSheet(f"color: {t.SIGNAL}; background: {t.SIGNAL_SOFT}; border-radius: 7px;"
                                " padding: 0 7px; font-size: 11px; border: none;")
            badge.setFixedHeight(18)
            top.addWidget(badge)
        top.addStretch()
        flat = (f"QPushButton {{ background: transparent; border: none; color: {t.TEXT_MUTED};"
                f" padding: 2px 8px; min-height: 0; font-size: 12px; }}"
                f" QPushButton:hover {{ color: {t.TEXT}; background: {t.SURFACE_HIGH}; border-radius: 8px; }}")
        plus = QPushButton(tr("+ spelling"))
        plus.setStyleSheet(flat)
        plus.setToolTip(tr("Add a way Murmel mishears it; that spelling then becomes “{word}”.", word=word))
        plus.clicked.connect(lambda: self._add_spelling(word))
        top.addWidget(plus)
        drop = QPushButton("✕")
        drop.setStyleSheet(flat)
        drop.setToolTip(tr("Forget “{word}” and its spellings", word=word))
        drop.clicked.connect(lambda: self._change(core.forget_word(self.text.toPlainText(), word), forget=word))
        top.addWidget(drop)
        v.addLayout(top)
        if spellings:
            chips = QHBoxLayout()
            chips.setSpacing(6)
            arrow = QLabel(tr("heard as:"))
            arrow.setStyleSheet(f"color: {t.TEXT_MUTED}; font-size: 12px; background: transparent; border: none;")
            chips.addWidget(arrow)
            for s in spellings:
                chip = QPushButton(f"{s}  ×")
                chip.setToolTip(tr("Remove this spelling: “{s}” is no longer turned into “{word}”.", s=s, word=word))
                chip.setStyleSheet(f"QPushButton {{ background: {t.WASH}; color: {t.TEXT_MUTED};"
                                   f" border: 1px solid {t.HAIRLINE_STRONG}; border-radius: 11px; padding: 2px 10px;"
                                   " min-height: 0; font-size: 12px; }"
                                   f" QPushButton:hover {{ color: {t.TEXT}; border-color: {t.TEXT_FAINT}; }}")
                chip.clicked.connect(lambda _=False, s=s: self._change(
                    core.forget_word(self.text.toPlainText(), word, s)))
                chips.addWidget(chip)
            chips.addStretch()
            v.addLayout(chips)
        return row

    def _change(self, text, forget=None):
        self.text.setPlainText(text)
        if forget is not None:
            self.bonus.pop(forget, None)
        self.refresh()

    def _add_word(self):
        word = core.clean_heard(self.add_edit.text())
        if word:
            self._change(core.learn_vocabulary(self.text.toPlainText(), word))
            self.add_edit.clear()

    def _add_spelling(self, word):
        from PyQt6.QtWidgets import QInputDialog
        s, ok = QInputDialog.getText(self, tr("Add a spelling"),
                                     tr("How Murmel mishears “{word}”:", word=word))
        if ok and core.clean_heard(s):
            self._change(core.learn_vocabulary(self.text.toPlainText(), word, [s]))

    def _show_text(self, on):
        self.text.setVisible(on)
        self.scroll.setVisible(not on)
        self.add_edit.setVisible(not on)
        self.as_text.setText(tr("Show as list") if on else tr("Edit as text"))
        if not on:
            self.refresh()
