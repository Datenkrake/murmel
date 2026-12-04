"""The first start: three short steps instead of the whole settings.

    1  How Murmel works    everything on this PC (offline), or the full
                           set-up (a cloud service, a bot)
    2  The key             which key starts a dictation, hold or tap
    3  Try it              a field to dictate into, while the speech model
                           finishes loading

The window does not save anything itself: on_save(values) puts settings into the config and restarts what needs it.
"""
import threading

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar,
                             QPushButton, QRadioButton, QStackedWidget, QVBoxLayout, QWidget)

import core
import theme
from i18n import tr

LOCAL = "parakeet_local"

# What the first page chose.
USE_LOCAL, USE_ADVANCED = "local", "advanced"


def key_name(key: str) -> str:
    return (key or "").upper().replace("_", " ")


def local_model() -> str:
    """The offline model a new install starts with: the German one in German,
    else Parakeet v3, which knows English, Polish and 23 more languages."""
    import i18n
    import local_stt
    return local_stt.DEFAULT_MODEL if i18n.language() == "de" else local_stt.MULTILINGUAL_MODEL


class _Signals(QObject):
    status = pyqtSignal(str)
    fraction = pyqtSignal(object)
    done = pyqtSignal(bool, str)


class WelcomeDialog(QDialog):
    """result: Accepted when the steps are done; self.choice says which way.
    With USE_ADVANCED it closes at once and the caller opens the full set-up."""

    def __init__(self, cfg, on_save, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.on_save = on_save
        self.choice = ""
        self._loading = False
        self._sig = _Signals()
        self._sig.status.connect(self._on_status)
        self._sig.fraction.connect(self._on_fraction)
        self._sig.done.connect(self._on_downloaded)
        self.setWindowTitle(tr("Welcome to Murmel"))
        self.setMinimumWidth(560)

        v = QVBoxLayout(self)
        v.setContentsMargins(22, 18, 22, 14)
        self.title = QLabel()
        self.title.setStyleSheet(theme.heading_css(theme.TYPE["title"]))
        v.addWidget(self.title)
        self.pages = QStackedWidget()
        v.addWidget(self.pages, 1)
        self.pages.addWidget(self._page_way())
        self.pages.addWidget(self._page_key())
        self.pages.addWidget(self._page_try())

        row = QHBoxLayout()
        self.later_btn = QPushButton(tr("Later"))
        self.later_btn.clicked.connect(self.reject)
        self.back_btn = QPushButton(tr("Back"))
        self.back_btn.clicked.connect(lambda: self._go(self.pages.currentIndex() - 1))
        self.next_btn = QPushButton(tr("Next"))
        self.next_btn.setDefault(True)
        self.next_btn.clicked.connect(self._next)
        row.addWidget(self.later_btn)
        row.addStretch(1)
        row.addWidget(self.back_btn)
        row.addWidget(self.next_btn)
        v.addLayout(row)
        self._go(0)

    # --- pages ---------------------------------------------------------------------

    @staticmethod
    def _note(text, muted=True) -> QLabel:
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        if muted:
            lbl.setStyleSheet(theme.note_css())
        return lbl

    def _page_way(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 8, 0, 8)
        self.way = QButtonGroup(self)
        self.r_local = QRadioButton(tr("Everything on this PC (offline, free)"))
        local_note = self._note(tr("Downloads the speech recognition once (~640 MB). Nothing leaves this PC."))
        local_note.setContentsMargins(26, 0, 0, 6)
        self.r_advanced = QRadioButton(tr("Set it up myself (cloud service, bot)"))
        advanced_note = self._note(tr("All settings, step by step."))
        advanced_note.setContentsMargins(26, 0, 0, 0)
        for i, r in enumerate((self.r_local, self.r_advanced)):
            self.way.addButton(r, i)
        for w in (self.r_local, local_note, self.r_advanced, advanced_note):
            v.addWidget(w)
        v.addStretch(1)
        self.r_local.setChecked(True)
        return page

    def _page_key(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 8, 0, 8)
        v.addWidget(self._note(tr("This key starts a dictation, in any program."), muted=False))
        self.key_box = QComboBox()                   # the same keys as in Settings
        for k in core.KEY_MAP:
            if not core.IS_LINUX and k in core.EVDEV_ONLY_KEYS:
                continue
            self.key_box.addItem(key_name(k), k)
        self.key_box.setCurrentIndex(max(self.key_box.findData(self.cfg.get("key") or core.DEFAULT_CONFIG["key"]), 0))
        row = QHBoxLayout()
        row.addWidget(QLabel(tr("Hotkey:")))
        row.addWidget(self.key_box)
        row.addStretch(1)
        v.addLayout(row)
        self.mode = QButtonGroup(self)
        self.r_hold = QRadioButton(tr("Hold the key while speaking, let go: the text appears"))
        self.r_tap = QRadioButton(tr("Tap to start, tap again to stop"))
        self.mode.addButton(self.r_hold)
        self.mode.addButton(self.r_tap)
        (self.r_tap if self.cfg.get("mode") == "toggle" else self.r_hold).setChecked(True)
        v.addWidget(self.r_hold)
        v.addWidget(self.r_tap)
        v.addWidget(self._note(tr("While holding, move the mouse a little in one direction to choose what "
                                  "happens to the text: written text, a translation, or a question to your bot.")))
        v.addStretch(1)
        return page

    def _page_try(self) -> QWidget:
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 8, 0, 8)
        self.try_hint = self._note("", muted=False)
        v.addWidget(self.try_hint)
        self.try_field = QPlainTextEdit()
        self.try_field.setPlaceholderText(tr("Your words appear here."))
        self.try_field.setFixedHeight(90)
        v.addWidget(self.try_field)
        self.load_status = self._note("")
        self.load_bar = QProgressBar()
        self.load_bar.setMaximumHeight(8)
        self.load_bar.setTextVisible(False)
        self.load_bar.hide()
        v.addWidget(self.load_status)
        v.addWidget(self.load_bar)
        v.addWidget(self._note(tr("Everything else, any time: Settings in the Murmel window or the tray menu.")))
        v.addStretch(1)
        return page

    # --- flow ------------------------------------------------------------------------

    _TITLES = ("How should Murmel work?", "Which key?", "Try it")

    def _go(self, index: int):
        index = max(0, min(index, self.pages.count() - 1))
        self.pages.setCurrentIndex(index)
        self.title.setText(tr("Step {n} of {total} · {title}", n=index + 1, total=self.pages.count(),
                              title=tr(self._TITLES[index])))
        self.back_btn.setEnabled(index > 0)
        self.next_btn.setText(tr("Finish") if index == self.pages.count() - 1 else tr("Next"))
        if index == 2:
            self.try_hint.setText(tr("Click into the field, hold {key}, say a sentence and let go.",
                                     key=key_name(self.cfg.get("key") or core.DEFAULT_CONFIG["key"])) if self.cfg.get("mode") != "toggle"
                                  else tr("Click into the field, tap {key}, say a sentence and tap it again.",
                                          key=key_name(self.cfg.get("key") or core.DEFAULT_CONFIG["key"])))
            self.try_field.setFocus()
            self._show_readiness()

    def _next(self):
        index = self.pages.currentIndex()
        if index == 0:
            if self.r_advanced.isChecked():
                self.choice = USE_ADVANCED
                self.accept()
                return
            self.choice = USE_LOCAL
            self.on_save({"provider": LOCAL, "model": local_model()})
            self._download_if_needed()
        elif index == 1:
            values = {"mode": "toggle" if self.r_tap.isChecked() else "ptt"}
            if self.key_box.currentData():
                values["key"] = self.key_box.currentData()
            self.on_save(values)
        elif index == 2:
            self.accept()
            return
        self._go(index + 1)

    # --- the offline speech model ------------------------------------------------------

    def _download_if_needed(self):
        import local_stt
        if self._loading or local_stt.model_installed(local_model()):
            return
        self._loading = True
        self._on_fraction(None)

        def work():
            try:
                local_stt.download_model(progress_cb=self._sig.status.emit, fraction_cb=self._sig.fraction.emit,
                                         model=local_model())
                self._sig.done.emit(True, "")
            except Exception as e:  # noqa: BLE001 — shown on the last page
                self._sig.done.emit(False, str(e))
        threading.Thread(target=work, name="welcome-download", daemon=True).start()

    def _show_readiness(self):
        if self._loading:
            self.load_status.setText(tr("The speech recognition is still loading; you can try it once it is "
                                        "there."))
            self.load_bar.show()
        elif self.choice == USE_LOCAL:
            self.load_status.setText(tr("Ready."))
            self.load_bar.hide()
        else:
            self.load_status.setText("")
            self.load_bar.hide()

    def _on_status(self, text: str):
        if self.pages.currentIndex() == 2 and self._loading:
            self.load_status.setText(tr("Loading the speech recognition: {status}", status=text))

    def _on_fraction(self, f):
        if f is None:
            self.load_bar.setRange(0, 0)
        else:
            self.load_bar.setRange(0, 1000)
            self.load_bar.setValue(int(f * 1000))

    def _on_downloaded(self, ok: bool, err: str):
        self._loading = False
        self.load_bar.hide()
        if ok:
            self.on_save({})               # the model is there: the main window loads it
            self.load_status.setText(tr("Ready."))
        else:
            self.load_status.setText(tr("Download failed: {err}", err=err))
            self.load_status.setStyleSheet(f"color: {theme.ERROR};")
