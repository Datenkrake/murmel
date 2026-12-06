#!/usr/bin/env python3
"""Murmel GUI — PyQt6 app for voice dictation on Linux (X11)."""
import json
import os
import re
import struct
import subprocess
import sys
import threading
import time

import numpy as np
from PyQt6.QtCore import QEvent, QBuffer, QIODevice, Qt, QObject, QTimer, pyqtSignal
from PyQt6.QtGui import (QAction, QColor, QFont, QFontMetrics, QIcon,
                         QPainter, QPixmap)
from PyQt6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog,
    QDialogButtonBox, QDoubleSpinBox, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSpinBox, QSystemTrayIcon, QTableWidget,
    QTableWidgetItem, QTabWidget, QTextEdit, QVBoxLayout, QWidget,
)
from pynput import keyboard, mouse

import assistant
import capslock
import core
import duck
import mute
import echo
import history
import i18n
import keygate
import ma
import room
import speaking
import theme
from i18n import tr

# Esc while a recording runs throws the recording away. The listeners only
# listen: the program being dictated into gets the Esc as well.
ESC = keyboard.Key.esc

# Keys that make no sense for "paste last" / "copy last" on their own:
# modifiers are half of every shortcut.
MODIFIER_KEYS = ("ctrl", "ctrl_l", "ctrl_r", "alt", "alt_l", "alt_r", "shift", "super", "caps_lock")

# Assistant keys that are half of shortcuts (Super+E, Super+arrows, Ctrl+C):
# Krake, which opens its window and takes the focus, is told only once one of
# them was held alone for the duck delay; another key first makes it a
# shortcut and the take is thrown away.
MODIFIER_ASSISTANT_KEYS = frozenset(n for n in MODIFIER_KEYS if n != "caps_lock")

# A release the tap's timer has not seen yet (the GUI thread was busy) is a
# tap only this little past assistant_tap_ms; held longer, it is nothing.
TAP_SLACK_S = 0.1

# Presses that never cancel a recording: Super and Shift. HP's Copilot key is
# a firmware macro that presses both before the key itself, and neither is a
# deliberate "other key" on its own. A letter, Ctrl+C or a mouse click still
# cancels as before. (Checked after the hotkey itself, so Shift and Super
# keep working as hotkeys.)
TOLERATED_KEYS = frozenset(core.KEY_MAP["super"]) | frozenset(core.KEY_MAP["shift"])

CAPS_SETTLE_S = 0.15  # wait before reading Caps Lock after a change
TRAILING_S = 0.15     # audio still recorded after the hotkey is released (was 0.25)

SILENT_PEAK = 300    # out of 32768; below this a recording is silence, speech is in the thousands
TOO_SHORT_S = 0.5    # a recording shorter than this cannot hold a word

PROGRESS_STEPS = 1000   # progress bar resolution (0.1 %)



def _show_fraction(bar, fraction):
    """fraction 0..1 fills the bar; None makes it a busy indicator."""
    if fraction is None:
        bar.setRange(0, 0)
    else:
        bar.setRange(0, PROGRESS_STEPS)
        bar.setValue(int(fraction * PROGRESS_STEPS))


BTN_LEFT = 272     # evdev's code of the left mouse button


def is_left_click(k) -> bool:
    """The left mouse button, from pynput or from evdev."""
    return k == ("mouse", "left") or getattr(k, "code", None) == BTN_LEFT


def _krake_problem(error) -> str:
    """What the user is told when the assistant key could not reach Krake."""
    if isinstance(error, assistant.NotRunning):
        return tr("Krake is not running: the assistant key needs it.")
    if isinstance(error, assistant.Missing):
        return tr("This Krake does not know the assistant key yet: update Krake.")
    return tr("Krake did not answer: {err}", err=str(error)[:120])


def route_key(k, target_keys, recording, paste_keys=(), copy_keys=()):
    """What a key press means to Murmel: "hotkey", "cancel" (Esc during a
    recording), "tolerated", "paste_last", "copy_last" (only while nothing
    is recorded) or "other"."""
    if k in target_keys:
        return "hotkey"
    if k == ESC and recording:
        return "cancel"
    if k in TOLERATED_KEYS:
        return "tolerated"
    if not recording and k in paste_keys:
        return "paste_last"
    if not recording and k in copy_keys:
        return "copy_last"
    return "other"


class PynputListener:
    """Global hotkey listener on pynput (X11 XRecord), for when /dev/input
    cannot be read: a keyboard hook plus a mouse hook, so the thumb buttons
    work as hotkeys and any click while the hotkey is held cancels the
    recording, the same as with evdev."""

    _BUTTONS = {
        getattr(mouse.Button, name): sentinel
        for name, sentinel in (
            ("x1", ("mouse", "x1")),
            ("x2", ("mouse", "x2")),
            ("button8", ("mouse", "x1")),   # X11 names for the same buttons
            ("button9", ("mouse", "x2")),
            ("left", ("mouse", "left")),
            ("right", ("mouse", "right")),
            ("middle", ("mouse", "middle")),
        )
        if getattr(mouse.Button, name, None) is not None
    }

    def __init__(self, on_press, on_release):
        self._kb = keyboard.Listener(on_press=on_press, on_release=on_release)
        self._kb.daemon = True

        def on_click(x, y, button, pressed):
            key = self._BUTTONS.get(button)
            if key is None:
                return
            cb = on_press if pressed else on_release
            cb(key)

        self._mouse = mouse.Listener(on_click=on_click)
        self._mouse.daemon = True

    def start(self):
        self._kb.start()
        self._mouse.start()

    def stop(self):
        for l in (self._kb, self._mouse):
            try:
                l.stop()
            except Exception:
                pass


def _make_listener(on_press, on_release):
    """evdev (works on Wayland and Xorg), else pynput."""
    try:
        import evdev_listener
        l = evdev_listener.Listener(on_press=on_press, on_release=on_release)
        l.start()
        core.log.info("keyboard listener: evdev")
        return l
    except Exception as e:
        core.log.warning("evdev unavailable (%s); falling back to pynput", e)
    l = PynputListener(on_press, on_release)
    l.start()
    core.log.info("keyboard listener: pynput")
    return l


class Bridge(QObject):
    hotkey_press = pyqtSignal(bool)         # True: Caps Lock, which always toggles
    hotkey_release = pyqtSignal(bool)
    other_press = pyqtSignal()
    tolerated_press = pyqtSignal()          # Shift or Super, which cancel no recording
    transcribed = pyqtSignal(str)
    error = pyqtSignal(str)
    notify = pyqtSignal(str, str, int)   # msg, urgency, timeout_ms
    cancel = pyqtSignal()                   # Esc during a recording
    paste_last = pyqtSignal()
    copy_last = pyqtSignal()
    history_changed = pyqtSignal()
    learn = pyqtSignal(str, object)         # what a take with the learn key heard, its audio
    key_recorded = pyqtSignal(object, str)  # record-key: the connection to answer, the answer
    assistant_text = pyqtSignal(str)        # what a take with the assistant key heard
    assistant_failed = pyqtSignal(str, float)   # Krake could not be reached: why, the press it was for
    assistant_done = pyqtSignal(str, str)   # how the text reached Krake (Krake.deliver), the text


class SettingsDialog(QDialog):
    # Bridge signals for the background download threads.
    _dl_status = pyqtSignal(str)
    _dl_fraction = pyqtSignal(object)   # 0..1, or None while the total is unknown
    _dl_done = pyqtSignal(bool, str)
    _rooms_loaded = pyqtSignal(object)  # [(player id, name)], or an error text

    TAB_GENERAL, TAB_SOUND, TAB_PRIVACY, TAB_ADVANCED = range(4)

    def __init__(self, cfg, parent=None, krake=False):
        super().__init__(parent)
        self.setWindowTitle(tr("Murmel — Settings"))
        self.setMinimumWidth(640)
        self.cfg = dict(cfg)
        self.krake = krake           # run by Krake (--krake): its Keys window has every key

        # Four pages: what everybody sets once (General), other sound while
        # you dictate (Sound), what is kept (Privacy) and the knobs only some
        # people need (Advanced). Each section is a card with a form of its
        # own (_card_form).
        self._forms = []
        self._general_cards, self._privacy_cards, self._advanced_cards = [], [], []
        self._sound_cards = []
        self._build_general_rows()
        self._build_sound_rows()
        self._build_advanced_rows()

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(tr("Save"))
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Cancel"))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.buttons = buttons

        self.tabs = QTabWidget()
        self.tabs.addTab(self._scroll(self._build_general_page()), tr("General"))
        self.tabs.addTab(self._scroll(self._build_sound_page()), tr("Sound"))
        self.tabs.addTab(self._scroll(self._build_privacy_page()), tr("Privacy"))
        self.tabs.addTab(self._scroll(self._build_advanced_page()), tr("Advanced"))

        # A button on a page is as wide as its words, not as the page (theme: pills).
        for b in self.tabs.findChildren(QPushButton):
            b.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

        layout = QVBoxLayout(self)
        sp = theme.SPACE
        layout.setContentsMargins(sp["xl"], sp["xl"], sp["xl"], sp["l"] + 2)
        layout.setSpacing(sp["m"])
        heading = QLabel(tr("Settings"))
        heading.setStyleSheet(theme.heading_css(theme.TYPE["display"], 700))
        layout.addWidget(heading)
        layout.addWidget(self.tabs, 1)
        layout.addWidget(buttons)
        for f in self._forms:
            theme.mute_form_labels(f)
        for cards in (self._general_cards, self._privacy_cards, self._advanced_cards):
            theme.align_forms([f for f in self._forms if f.card in cards])
        screen = self.screen().availableGeometry() if self.screen() else None
        self.resize(700, min(780, screen.height() - 60) if screen else 780)

        # Wire the download-worker bridges, then sync UI to current provider.
        self._dl_status.connect(self.local_status_label.setText)
        self._dl_fraction.connect(lambda f: _show_fraction(self.local_progress, f))
        self._dl_done.connect(self._on_download_done)
        self.refresh_model_box(self.cfg.get("model", core.DEFAULT_MODEL))
        self.on_provider_changed()
        self._update_extra_key_rows()
        self._update_learn_key_rows()
        self._update_assistant_key_rows()

    # ------------------------------------------------------------------ layout helpers
    @staticmethod
    def _scroll(page):
        """Every page scrolls on its own, so the dialog fits small screens."""
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(page)
        return area

    def _card_form(self, title="", note="", cards=None):
        """A section: a card with its title, a note and a form for its rows."""
        card = theme.Card(title, note)
        form = theme.form_layout()
        card.body.addLayout(form)
        form.card = card
        self._forms.append(form)
        if cards is not None:
            cards.append(card)
        return form

    @staticmethod
    def _page(cards=(), top=None):
        """A page of cards, one under the other."""
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, theme.SPACE["xs"], theme.SPACE["s"], theme.SPACE["s"])
        v.setSpacing(theme.SPACE["l"])
        if top is not None:
            v.addWidget(top)
        for card in cards:
            v.addWidget(card)
        return page, v

    @staticmethod
    def _note(text, muted=True):
        lbl = QLabel(text)
        lbl.setWordWrap(True)
        if muted:
            lbl.setStyleSheet(f"color: {theme.TEXT_MUTED};")
        return lbl

    def _show(self, widget, on):
        """Show or hide a form row (field and label), whichever page it is on."""
        for f in self._forms:
            if f.getWidgetPosition(widget)[0] >= 0:
                f.setRowVisible(widget, on)
                return

    # ------------------------------------------------------------------ General
    def _build_general_rows(self):
        cfg = self.cfg
        self.form = self._card_form(cards=self._general_cards)
        self.lang_box = QComboBox()
        for code, label in i18n.LANGUAGES:
            self.lang_box.addItem(label, code)
        i = self.lang_box.findData(cfg.get("ui_language", "auto"))
        self.lang_box.setCurrentIndex(max(i, 0))
        self.form.addRow(tr("Language:"), self.lang_box)

        self.form = self._card_form(tr("Dictation"), cards=self._general_cards)
        if self.krake:
            # Krake's Keys window: Murmel's keys beside Krake's and Cinnamon's,
            # pressed rather than picked. Murmel's own fields below stay.
            self.krake_keys_btn = QPushButton(tr("Krake › Keys…"))
            self.krake_keys_btn.setToolTip(tr("Opens Krake's Keys window: Murmel's keys with Krake's and\n"
                                              "Cinnamon's, clashes shown, a key set by pressing it."))
            self.krake_keys_btn.clicked.connect(self.open_krake_keys)
            self.form.addRow(tr("All keys, with Krake's and Cinnamon's:"), self.krake_keys_btn)
        self.key_box = QComboBox()
        for k in core.KEY_MAP:
            self.key_box.addItem(k.upper().replace("_", " "), k)
        i = self.key_box.findData(cfg.get("key", core.DEFAULT_CONFIG["key"]))
        self.key_box.setCurrentIndex(max(i, 0))
        # Each hotkey holds or toggles on its own (core.key_mode).
        self.mode_boxes = {}
        self.form.addRow(tr("Hotkey:"), self._with_mode(self.key_box))
        # More keys that do the same, for keys only some keyboards have. A
        # further field shows once the one before it holds a key.
        extra = [k for k in (cfg.get("extra_keys") or []) if k in core.KEY_MAP]
        self.extra_key_boxes = []
        self.extra_key_rows = []
        for i in range(core.MAX_HOTKEYS - 1):
            box = QComboBox()
            box.addItem(tr("None"), "")
            for k in core.KEY_MAP:
                box.addItem(k.upper().replace("_", " "), k)
            box.setCurrentIndex(max(box.findData(extra[i] if i < len(extra) else ""), 0))
            box.setToolTip(tr("Another hotkey, for example the microphone key of a\n"
                              "Keychron keyboard (MIC KEY)."))
            box.currentIndexChanged.connect(self._update_extra_key_rows)
            row = self._with_mode(box)
            self.form.addRow(tr("Also with:"), row)
            self.extra_key_boxes.append(box)
            self.extra_key_rows.append(row)

        self.pill_box = QComboBox()
        self.pill_box.addItem(tr("At the bottom"), "bottom")
        self.pill_box.addItem(tr("At the top"), "top")
        self.pill_box.addItem(tr("Off"), "off")
        self.pill_box.setCurrentIndex(max(self.pill_box.findData(cfg.get("pill", "bottom")), 0))
        self.pill_box.setToolTip(tr("A small pill in the middle of the screen while you dictate:\n"
                                    "its bars follow your voice, then a light runs until the text is in."))
        self.form.addRow(tr("Indicator:"), self.pill_box)

        # How the text gets into the window (also under the main window's last dictation).
        self.output_box = QComboBox()
        self.output_box.addItem(tr("Paste"), "paste")
        self.output_box.addItem(tr("Type keys"), "type")
        self.output_box.setCurrentIndex(max(self.output_box.findData(cfg.get("output_method", "paste")), 0))
        self.output_box.setToolTip(tr("Paste: one key press for the whole text, your clipboard comes back after.\n"
                                      "Type keys: one key press per character; leaves the clipboard alone."))
        self.space_box = QCheckBox(tr("Space after"))
        self.space_box.setChecked(bool(cfg.get("trailing_space", True)))
        insert = QWidget()
        h = QHBoxLayout(insert)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(self.output_box, 1)
        h.addWidget(self.space_box)
        self.form.addRow(tr("Insert text by:"), insert)

        self._build_assistant_rows()

        self.form = self._card_form(tr("Speech recognition"), cards=self._general_cards)
        self.provider_box = QComboBox()
        # The offline model first, the cloud and server providers follow as "Optional".
        for pid, pdef in sorted(core.PROVIDERS.items(), key=lambda kv: not kv[1].get("is_local")):
            label = tr(pdef["label"]) if pdef.get("is_local") else tr("Optional: {label}", label=tr(pdef["label"]))
            self.provider_box.addItem(label, pid)
        i = self.provider_box.findData(cfg.get("provider", core.FRESH_PROVIDER))
        self.provider_box.setCurrentIndex(max(i, 0))
        self.provider_box.currentIndexChanged.connect(self.on_provider_changed)
        self.form.addRow(tr("Provider:"), self.provider_box)

        # --- API key row (hidden when a local provider is selected) ---
        self.api_key_edit = QLineEdit()
        self.api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        show_btn = QPushButton(tr("show"))
        show_btn.setCheckable(True)
        show_btn.toggled.connect(
            lambda on: self.api_key_edit.setEchoMode(
                QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password
            )
        )
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.api_key_edit)
        row.addWidget(show_btn)
        self.api_key_wrap = QWidget()
        self.api_key_wrap.setLayout(row)
        self.api_key_label = QLabel()
        self.form.addRow(self.api_key_label, self.api_key_wrap)

        # Per-provider key cache — only providers that actually take a key.
        self._keys = {
            pid: cfg.get(pdef["key_field"], "")
            for pid, pdef in core.PROVIDERS.items()
            if pdef.get("key_field")
        }

        self.model_box = QComboBox()
        self.form.addRow(tr("Model:"), self.model_box)
        # A local model of its own: whether it is there, and its download button.
        self.model_box.currentIndexChanged.connect(
            lambda _: self._refresh_local_status() if core.PROVIDERS[self.provider_box.currentData()].get("is_local")
            else None)

        # --- Local-STT panel (shown only when a local provider is selected) ---
        self.local_status_label = QLabel()
        self.local_status_label.setWordWrap(True)
        self.form.addRow(tr("Local model:"), self.local_status_label)
        self.local_download_btn = QPushButton()
        self.local_download_btn.clicked.connect(self.on_download_model)
        self.form.addRow("", self.local_download_btn)
        self.local_progress = QProgressBar()
        self.local_progress.setRange(0, PROGRESS_STEPS)
        self.form.addRow("", self.local_progress)
        self._downloading_local = False

        self.test_btn = QPushButton(tr("Test API key"))
        self.test_btn.clicked.connect(self.on_test)
        self.form.addRow("", self.test_btn)

        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setOpenExternalLinks(True)
        self.hint.setObjectName("cardNote")
        self.form.card.body.addWidget(self.hint)

        self.vocab_edit = QPlainTextEdit(cfg.get("vocabulary", "") or "")
        self.vocab_edit.setPlaceholderText(tr("Jane Doe\nParakeet\nPost Gres -> PostgreSQL"))
        self.vocab_edit.setToolTip(tr(
            "A term is sent to Groq and OpenAI as the Whisper prompt (the local model\n"
            "has none) and given to the written-text model as its word list.\n"
            "\"Wrong -> Right\" is replaced in every transcript, whole words, any case,\n"
            "also offline. \"#\" starts a comment."
        ))
        self.vocab_edit.setFixedHeight(140)
        self._bonus = dict(cfg.get("hotword_bonus") or {})    # the list may forget words and their preference

        self.history_box = QComboBox()
        for d in history.RETENTION_CHOICES:
            label = (tr("Off — store nothing (deletes the history)") if d == 0
                     else tr("Keep everything") if d < 0 else tr("1 day") if d == 1 else tr("{n} days", n=d))
            self.history_box.addItem(label, d)
        i = self.history_box.findData(history.days(cfg))
        self.history_box.setCurrentIndex(i if i >= 0 else self.history_box.findData(history.DEFAULT_DAYS))
        self.history_box.setToolTip(tr(
            "Every dictation is kept on this computer: time, program, the text as spoken\n"
            "and as written, for search, copying and statistics. Nothing leaves the machine."
        ))
        self.samples_box = QComboBox()
        for d in history.RETENTION_CHOICES:
            label = (tr("Don't keep them") if d == 0
                     else tr("Keep everything") if d < 0 else tr("1 day") if d == 1 else tr("{n} days", n=d))
            self.samples_box.addItem(label, d)
        self.samples_box.setCurrentIndex(max(self.samples_box.findData(int(cfg.get("word_samples_days", 0))), 0))

    def _build_general_page(self):
        import learn
        terms = theme.Card(tr("Names and terms"), tr("Words and names Murmel should spell right. A misheard "
                                                     "spelling is turned into the word in every dictation."))
        self.word_list = learn.WordList(self.vocab_edit, self._bonus)
        terms.body.addWidget(self.word_list)
        page, v = self._page(self._general_cards + [terms])
        v.addStretch()
        return page

    # ------------------------------------------------------------------ Privacy
    def _build_privacy_page(self):
        """What Murmel keeps, where, and for how long; all of it on this computer."""
        cards = self._privacy_cards
        f = self._card_form(tr("Dictation history"), tr(
            "The text of each dictation with its time, program and window title, for\n"
            "the history window and its statistics. Off deletes it at once."), cards)
        row = QHBoxLayout()
        row.addWidget(self.history_box, 1)
        clear_history = QPushButton(tr("Delete now"))
        clear_history.clicked.connect(self._delete_history_now)
        row.addWidget(clear_history)
        f.addRow(tr("Keep history:"), row)

        f = self._card_form(tr("Recordings of learned words"), tr(
            "The take of each word you teach Murmel, to check it again later.\n"
            "Learning works without them."), cards)
        row = QHBoxLayout()
        row.addWidget(self.samples_box, 1)
        clear_samples = QPushButton(tr("Delete now"))
        clear_samples.clicked.connect(self._delete_samples_now)
        row.addWidget(clear_samples)
        f.addRow(tr("Keep recordings:"), row)

        self._card_form(tr("Never kept"), tr(
            "Your dictations as sound: a recording lives in memory only until its text\n"
            "is out. The log notes times and lengths, never what you said."), cards)
        where = self._card_form(tr("Where"), tr(
            "History: {history}\nRecordings of learned words: {words}\n"
            "Settings and Names and terms: {config}\nLog: {log}",
            history=history.HISTORY_PATH, words=core.WORDS_DIR,
            config=core.CONFIG_PATH, log=core.LOG_PATH), cards)
        where.card.note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        intro = self._note(tr("Everything Murmel keeps stays on this computer. With the local model,\n"
                              "your voice and your words never leave it."), muted=False)
        page, v = self._page(cards, top=intro)
        v.addStretch()
        return page

    def _delete_history_now(self):
        history.clear()
        main = self.parent()
        if main is not None and hasattr(main, "_on_history_changed"):
            main._on_history_changed()

    def _delete_samples_now(self):
        core.prune_word_samples({"word_samples_days": 0})

    # ------------------------------------------------------------------ Advanced
    def _build_advanced_rows(self):
        import os as _os
        cfg = self.cfg
        cpu_max = max(1, _os.cpu_count() or 1)
        f = self.adv_form = self._card_form(tr("Dictation"), cards=self._advanced_cards)
        self.threshold_box = QDoubleSpinBox()
        self.threshold_box.setRange(0.0, 5.0)
        self.threshold_box.setSingleStep(0.1)
        self.threshold_box.setDecimals(1)
        self.threshold_box.setSuffix(" s")
        self.threshold_box.setValue(float(cfg.get("threshold", 0.0)))
        self.threshold_box.setToolTip(tr(
            "Recording starts immediately on press; release sends for transcription.\n"
            "If you release before this duration, the recording is discarded. 0 =\n"
            "always send. Recommended ~2.0s when bound to Ctrl/Alt/Shift so brief\n"
            "taps and shortcuts don't transcribe."
        ))
        f.addRow(tr("Min hold to send:"), self.threshold_box)
        # Single keys for the last dictation; the hotkey system knows no combos.
        self.paste_key_box = self._key_choice(cfg.get("paste_last_key", ""))
        self.paste_key_box.setToolTip(tr("Inserts the last dictation again where the cursor is.\n"
                                         "The program you type into receives this key as well."))
        f.addRow(tr("Paste last dictation:"), self.paste_key_box)
        self.copy_key_box = self._key_choice(cfg.get("copy_last_key", ""))
        self.copy_key_box.setToolTip(tr("Copies the last dictation to the clipboard.\n"
                                        "The program you type into receives this key as well."))
        f.addRow(tr("Copy last dictation:"), self.copy_key_box)
        # Dictate like a hotkey; then a window confirms or corrects the words
        # (learn.py). Several, for keyboards with different keys; a further
        # field shows once the one before it holds a key.
        chosen = [k for k in (cfg.get("learn_keys") or []) if k in core.KEY_MAP]
        self.learn_key_boxes, self.learn_key_rows = [], []
        for i in range(core.MAX_LEARN_KEYS):
            box = self._key_choice(chosen[i] if i < len(chosen) else "")
            box.setToolTip(tr("Dictate a word or a short phrase with this key: Murmel shows what it\n"
                              "heard, you correct it if needed, and Enter teaches it to Murmel."))
            box.currentIndexChanged.connect(self._update_learn_key_rows)
            row = self._with_mode(box)
            f.addRow(tr("Learn a word:") if i == 0 else tr("Also with:"), row)
            self.learn_key_boxes.append(box)
            self.learn_key_rows.append(row)

        f = self.adv_form = self._card_form(tr("Speech recognition"), cards=self._advanced_cards)
        self.local_threads_box = QSpinBox()
        self.local_threads_box.setRange(1, cpu_max)
        self.local_threads_box.setValue(int(cfg.get("local_stt_num_threads", min(4, cpu_max))))
        self.local_threads_box.setToolTip(tr(
            "sherpa-onnx CPU thread count. 4 = best latency/resource balance on\n"
            "this system; more brings little. Changing this rebuilds the recognizer."
        ))
        f.addRow(tr("CPU threads:"), self.local_threads_box)
        self.adv_stt_none = self._note(tr("Nothing to set for this provider."))
        f.addRow(self.adv_stt_none)

    def _build_advanced_page(self):
        page, v = self._page(self._advanced_cards, top=self._note(tr("Settings most people never need to change.")))
        v.addStretch()
        v.addWidget(self._about_label())
        return page

    @staticmethod
    def _about_label():
        """Who made it and under which license: the AGPL's Appropriate Legal
        Notices. Murmel is a changed version of Brepper, so it says "Based on
        Brepper by Dirk Winiecki" here (LICENSE, additional terms a)."""
        repo = "https://github.com/Datenkrake/murmel"

        def link(url, text):
            return f'<a href="{url}" style="color: {theme.SIGNAL}; text-decoration: none;">{text}</a>'
        label = QLabel(
            f"{core.APP_NAME} · Based on Brepper by Dirk Winiecki ("
            + link("https://brepper.com", "https://brepper.com") + ")<br>"
            + tr("Free software under the GNU AGPL 3.0, without any warranty.") + " "
            + link(repo, tr("Source code")) + " · " + link(f"{repo}/blob/main/LICENSE", tr("License")) + " · "
            + link(f"{repo}/blob/main/LICENSE-ADDITIONAL-TERMS", tr("Additional terms")) + " · "
            + link(f"{repo}/blob/main/THIRD_PARTY_LICENSES.md", tr("Third-party licenses")))
        label.setObjectName("aboutLabel")
        label.setWordWrap(True)
        label.setOpenExternalLinks(True)
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setStyleSheet(theme.caption_css())
        return label

    def _load_rooms(self):
        try:
            found = room.rooms()
        except Exception as e:      # noqa: BLE001 - shown in the dialog
            found = tr("Music Assistant can't be reached: {err}", err=e)
        try:
            self._rooms_loaded.emit(found)
        except RuntimeError:        # the dialog is gone
            pass

    # ------------------------------------------------------------------ Sound
    def _build_sound_rows(self):
        """Other sound while you dictate: what goes for all of it, this
        computer, and the rooms Music Assistant plays in."""
        cfg = self.cfg
        f = self._card_form(tr("While you dictate"), tr(
            "For everything that is turned down: this computer and the room you are in."), self._sound_cards)
        self.duck_delay_box = self._ms_box(core.DUCK_DELAY_MAX_MS, core.duck_delay(cfg))
        self.duck_delay_box.setToolTip(tr(
            "A held hotkey records at once, but lowers other sound only after it has\n"
            "been down this long on its own. A shortcut with it (Alt+Tab) leaves the\n"
            "sound as it is and is thrown away. 0 = at once. Keys that toggle always\n"
            "lower the sound at once."
        ))
        f.addRow(tr("Wait before ducking:"), self.duck_delay_box)
        down, up = core.duck_fade(cfg)
        self.duck_fade_box = self._ms_box(core.DUCK_FADE_MAX_MS, down)
        self.duck_fade_up_box = self._ms_box(core.DUCK_FADE_MAX_MS, up)
        fade_tip = tr("Ducked sound glides down over the first time and back up after the\n"
                      "take over the second, instead of jumping. 0 = at once. A take that\n"
                      "ends while the sound is going down brings it back up from there.\n"
                      "Muting is never faded.")
        fades = QHBoxLayout()
        for label, box in ((tr("down"), self.duck_fade_box), (tr("up"), self.duck_fade_up_box)):
            box.setToolTip(fade_tip)
            box.setPrefix(label + " ")
            fades.addWidget(box, 1)
        f.addRow(tr("Ducking fade:"), fades)

        f = self.here_form = self._card_form(tr("This computer"), tr(
            "Music, videos and calls that play here, Music Assistant players on this computer included."),
            self._sound_cards)
        self.duck_box = QComboBox()
        self.duck_box.addItem(tr("Turn it down"), "lower")
        self.duck_box.addItem(tr("Mute it"), "mute")
        self.duck_box.addItem(tr("Leave it"), "off")
        self.duck_box.setCurrentIndex(max(self.duck_box.findData(cfg.get("duck", "lower")), 0))
        self.duck_box.setToolTip(tr("Music, videos and calls while you dictate. Each gets its\n"
                                    "volume back when you let go; one you change meanwhile keeps yours."))
        f.addRow(tr("Other sound:"), self.duck_box)
        self.duck_to_box = QSpinBox()
        self.duck_to_box.setRange(0, 100)
        self.duck_to_box.setSuffix(" %")
        self.duck_to_box.setValue(round(duck.lower_to(cfg) * 100))
        self.duck_to_box.setToolTip(tr("The share of its own volume each program keeps while you dictate."))
        self.duck_box.currentIndexChanged.connect(
            lambda _=0: self.duck_to_box.setEnabled(self.duck_box.currentData() == "lower"))
        self.duck_to_box.setEnabled(self.duck_box.currentData() == "lower")
        f.addRow(tr("Turn down to:"), self.duck_to_box)
        self.echo_box = QCheckBox(tr("Take the computer's own sound out of the microphone"))
        self.echo_box.setChecked(bool(cfg.get("echo_cancel", False)))
        self.echo_box.setToolTip(tr("Echo cancellation, for laptop speakers and the built-in microphone.\n"
                                    "Speakerphones and headsets do this themselves. While loud sound plays\n"
                                    "it can cut into your voice too: if words go missing, turn it off."))
        f.addRow("", self.echo_box)
        self.mute_box = QComboBox()
        self.mute_box.addItem(tr("While dictating and for the assistant"), "both")
        self.mute_box.addItem(tr("Only while dictating"), "dictation")
        self.mute_box.addItem(tr("Only for the assistant"), "assistant")
        self.mute_box.addItem(tr("Never"), "off")
        self.mute_box.setCurrentIndex(max(self.mute_box.findData(cfg.get("mute_mics", "both")), 0))
        self.mute_box.setToolTip(tr("While Murmel records, other programs' microphones are muted, so the\n"
                                    "people in a web meeting (Brave, Zoom, Teams, Discord ...) don't hear\n"
                                    "you dictate or talk to the assistant. Each gets its sound back when\n"
                                    "you let go; one you had muted yourself stays muted."))
        f.addRow(tr("Mute other apps' microphones while recording:"), self.mute_box)
        self.here_note = self._note(tr("Music Assistant players on this computer:"))
        f.addRow(self.here_note)

        f = self._card_form(tr("Rooms (Music Assistant)"), tr(
            "Speakers elsewhere in the room are heard by the microphone too. Murmel acts only on\n"
            "the room you are in, and only while it plays. Pick it here or in Krake's Murmel menu."),
            self._sound_cards)
        self.room_form = f
        self.ma_url_edit = QLineEdit(cfg.get("music_assistant_url", ""))
        self.ma_url_edit.setPlaceholderText("http://192.168.1.10:8095")
        self.ma_url_edit.setToolTip(tr("The Music Assistant server whose speakers are your rooms."))
        f.addRow(tr("Address:"), self.ma_url_edit)
        self.ma_token_edit = QLineEdit(cfg.get("music_assistant_token", ""))
        self.ma_token_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ma_token_edit.setToolTip(tr("A long-lived token: in Music Assistant, Settings → your profile."))
        f.addRow(tr("Token:"), self.ma_token_edit)
        self.room_box = QComboBox()
        f.addRow(tr("You are in:"), self.room_box)
        self.room_status = self._note("")
        f.addRow(self.room_status)

        # Every player Music Assistant has is a room or plays on this computer
        # ("players_here"); each has a row in both cards, one of them shown.
        self._players = {}                  # player id -> {"name", "here"}
        self.room_mode_boxes = {}           # player id -> (name, its mode box, its "to" volume)
        self.room_rows = {}                 # player id -> its row under Rooms
        self.here_rows = {}                 # player id -> its row under This computer
        self._rooms_loaded.connect(self._fill_rooms)
        known = [(pid, r.get("name") or pid, False) for pid, r in (cfg.get("rooms") or {}).items()]
        known += [(pid, p.get("name") or pid, bool(p.get("here")))
                  for pid, p in (cfg.get("players_here") or {}).items()]
        self._fill_rooms(known, status=False)
        if ma.configured():
            self.room_status.setText(tr("Asking Music Assistant for its speakers…"))
            threading.Thread(target=self._load_rooms, daemon=True).start()
        else:
            self.room_status.setText(tr("Set up Music Assistant above and save; its speakers show here."))
        self.room_status.setVisible(True)

    def _build_sound_page(self):
        page, v = self._page(self._sound_cards)
        v.addStretch()
        return page

    def _fill_rooms(self, found, status=True):
        """A row per player, as a room (its mode, new ones at Nothing) or
        under This computer. A player put in either place by hand stays there;
        a new one goes where room.rooms() found it."""
        if isinstance(found, str):
            self.room_status.setText(found)
            return
        if status:
            self.room_status.setText("" if found else tr("Music Assistant has no speakers."))
        self.room_status.setVisible(bool(self.room_status.text()))
        modes = self.cfg.get("rooms") or {}
        decided = self.cfg.get("players_here") or {}
        for pid, name, here in found:
            if pid in self._players:
                continue
            if pid in decided:
                here = bool(decided[pid].get("here"))
            self._players[pid] = {"name": name, "here": here}
            mine = modes.get(pid) or {}
            box = QComboBox()
            box.addItem(tr("Nothing"), "off")
            box.addItem(tr("Turn down"), "duck")
            box.addItem(tr("Cancel out"), "cancel")
            box.addItem(tr("Turn down + cancel"), "both")
            box.setToolTip(tr("Turn down: while you dictate, to the volume beside it, if it plays louder.\n"
                              "Cancel out: its sound is taken out of the microphone; the volume stays.\n"
                              "Turn down + cancel: both. Recommended: the canceller removes a quiet room\n"
                              "well, but over a loud one it can clip your voice. Turned down first, it never has to."))
            box.setCurrentIndex(max(box.findData(mine.get("mode", "off")), 0))
            to = QSpinBox()
            to.setRange(0, 100)
            to.setPrefix(tr("to") + " ")
            to.setValue(int(mine.get("to", room.DEFAULT_TO)))
            to.setToolTip(tr("Music Assistant volume (0–100). A room that plays quieter is left as it is."))
            box.currentIndexChanged.connect(lambda _=0, b=box, t=to: t.setEnabled(b.currentData() != "off"))
            to.setEnabled(box.currentData() != "off")
            to_here = QPushButton(tr("On this computer"))
            to_here.setToolTip(tr("It plays on this computer (a web player in the browser, for one):\n"
                                  "its sound is turned down with this computer's, not as a room."))
            to_here.clicked.connect(lambda _=False, p=pid: self._move_player(p, True))
            line = QWidget()
            h = QHBoxLayout(line)
            h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(box, 1)
            h.addWidget(to)
            h.addWidget(to_here)
            self.room_form.addRow(name + ":", line)
            self.room_mode_boxes[pid] = (name, box, to)
            self.room_rows[pid] = line

            back = QPushButton(tr("A room"))
            back.setToolTip(tr("It plays elsewhere: list it under Rooms."))
            back.clicked.connect(lambda _=False, p=pid: self._move_player(p, False))
            line = QWidget()
            h = QHBoxLayout(line)
            h.setContentsMargins(0, 0, 0, 0)
            h.addWidget(QLabel(name), 1)
            h.addWidget(back)
            self.here_form.addRow("", line)
            self.here_rows[pid] = line
        self._show_players()

    def _move_player(self, pid, here):
        self._players[pid]["here"] = here
        self._show_players()

    def _show_players(self):
        """Each player in its card, and the rooms to pick the one you are in from."""
        for pid, p in self._players.items():
            self._show(self.room_rows[pid], not p["here"])
            self._show(self.here_rows[pid], p["here"])
        self._show(self.here_note, any(p["here"] for p in self._players.values()))
        current = self.room_box.currentData() if self.room_box.count() else (self.cfg.get("room") or "")
        self.room_box.blockSignals(True)
        self.room_box.clear()
        self.room_box.addItem(tr("None"), "")
        for pid, p in self._players.items():
            if not p["here"]:
                self.room_box.addItem(p["name"], pid)
        self.room_box.setCurrentIndex(max(self.room_box.findData(current), 0))
        self.room_box.blockSignals(False)

    def _with_mode(self, key_box):
        """The hotkey field with its own choice next to it: hold or toggle."""
        mode = QComboBox()
        mode.addItem(tr("Hold"), "ptt")
        mode.addItem(tr("Toggle"), "toggle")
        mode.setToolTip(tr("Hold: speak while the key is down, let go to insert.\n"
                           "Toggle: tap to start, tap again to insert."))
        self.mode_boxes[key_box] = mode

        def follow_key():
            k = key_box.currentData()
            mode.setEnabled(bool(k))
            if k:
                mode.setCurrentIndex(max(mode.findData(core.key_mode(self.cfg, k)), 0))
        key_box.currentIndexChanged.connect(follow_key)
        follow_key()
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(key_box, 1)
        h.addWidget(mode)
        return row

    def _key_modes(self):
        """Hold or toggle of every chosen hotkey, by its name."""
        out = {}
        for box in [self.key_box] + self.extra_key_boxes + getattr(self, "learn_key_boxes", []):
            k = box.currentData()
            if k and k not in out:
                out[k] = self.mode_boxes[box].currentData()
        return out

    def _chosen_cfg(self):
        return {"key": self.key_box.currentData(), "extra_keys": [b.currentData() for b in self.extra_key_boxes]}

    def _chosen_hotkeys(self):
        """The hotkeys chosen in the dialog, main one first, as core.hotkeys gives them."""
        return core.hotkeys(self._chosen_cfg())

    @staticmethod
    def open_krake_keys():
        """Krake's Keys window (ShowKeys on D-Bus), on a thread: the dialog never waits for D-Bus."""
        def run():
            try:
                assistant.call("ShowKeys")
            except assistant.KrakeError as e:
                core.log.warning("Krake's Keys window did not open: %s", e)
        threading.Thread(target=run, daemon=True).start()

    def _update_extra_key_rows(self):
        """The fields for more hotkeys: every one that holds a key, and one empty one after them."""
        self._show_filled_rows(self.extra_key_boxes, self.extra_key_rows)

    def _update_learn_key_rows(self):
        self._show_filled_rows(self.learn_key_boxes, self.learn_key_rows)

    def _show_filled_rows(self, boxes, rows):
        """Every row that holds a key, and one empty one after them."""
        show_next = True
        for box, row in zip(boxes, rows):
            has_key = bool(box.currentData())
            self._show(row, has_key or show_next)
            show_next = has_key

    def _build_assistant_rows(self):
        """The assistant keys (assistant.py): up to three, for keyboards with
        different keys; a further field shows once the one before holds a key."""
        cfg = self.cfg
        f = self._card_form(tr("Assistant (Krake)"), tr(
            "Hold an assistant key and speak: the text goes into the message field of Krake's "
            "conversation window instead of the program you are in."), cards=self._general_cards)
        chosen = [k for k in (cfg.get("assistant_keys") or []) if k in core.KEY_MAP]
        self.assistant_key_boxes, self.assistant_key_rows = [], []
        for i in range(core.MAX_ASSISTANT_KEYS):
            box = QComboBox()
            box.addItem(tr("None"), "")
            for k in core.KEY_MAP:
                box.addItem(k.upper().replace("_", " "), k)
            box.setCurrentIndex(max(box.findData(chosen[i] if i < len(chosen) else ""), 0))
            box.setToolTip(tr("For example the microphone key of a Keychron keyboard (MIC KEY),\n"
                              "and another key for keyboards without one. A key that already\n"
                              "dictates or learns stays with that."))
            box.currentIndexChanged.connect(self._update_assistant_key_rows)
            f.addRow(tr("Assistant key:") if i == 0 else tr("Also with:"), box)
            self.assistant_key_boxes.append(box)
            self.assistant_key_rows.append(box)
        self.assistant_send_box = QCheckBox(tr("Send right away"))
        self.assistant_send_box.setChecked(bool(cfg.get("assistant_send", False)))
        self.assistant_send_box.setToolTip(tr("Off: the text waits in the message field, so you can check it\n"
                                              "and send it with Enter. On: it goes to the assistant at once."))
        f.addRow("", self.assistant_send_box)
        self.assistant_tap_box = self._ms_box(core.ASSISTANT_TAP_MAX_MS, core.assistant_tap(cfg))
        self.assistant_tap_box.setToolTip(tr("SUPER (or CTRL, ALT, SHIFT) as the assistant key, let go alone sooner:\n"
                                             "Krake's search bar opens, or closes. Nothing is recorded.\n"
                                             "0 = no tap."))
        f.addRow(tr("A tap is shorter than:"), self.assistant_tap_box)

    def _update_assistant_key_rows(self):
        self._show_filled_rows(self.assistant_key_boxes, self.assistant_key_rows)

    def _chosen_assistant_keys(self):
        """The assistant keys chosen in the dialog, as core.assistant_keys gives them."""
        learn = [b.currentData() for b in getattr(self, "learn_key_boxes", [])]
        return core.assistant_keys({**self._chosen_cfg(), "learn_keys": learn,
                                    "assistant_keys": [b.currentData() for b in self.assistant_key_boxes]})

    @staticmethod
    def _ms_box(max_ms, seconds):
        box = QSpinBox()
        box.setRange(0, max_ms)
        box.setSingleStep(25)
        box.setSuffix(" ms")
        box.setValue(round(seconds * 1000))
        return box

    @staticmethod
    def _key_choice(current):
        box = QComboBox()
        box.addItem(tr("None"), "")
        for k in core.KEY_MAP:
            if k in MODIFIER_KEYS:
                continue
            box.addItem(k.upper().replace("_", " "), k)
        box.setCurrentIndex(max(box.findData(current or ""), 0))
        return box

    # ------------------------------------------------------------------ Written text
    def on_provider_changed(self):
        # Persist edits to the previously-shown provider's key (if any) before
        # swapping the display to the newly selected provider.
        prev = getattr(self, "_shown_provider", None)
        if prev is not None and prev in self._keys:
            self._keys[prev] = self.api_key_edit.text().strip()

        pid = self.provider_box.currentData()
        pdef = core.PROVIDERS[pid]
        self._shown_provider = pid
        is_local = pdef.get("is_local", False)

        # HTTP-provider widgets
        if not is_local:
            self.api_key_label.setText(tr("{label} API key:", label=tr(pdef["label"])))
            self.api_key_edit.setText(self._keys.get(pid, ""))
            self.api_key_edit.setPlaceholderText(f"{pdef['key_prefix']}...")

        # Toggle row visibility. QFormLayout.setRowVisible(widget, bool) hides
        # both the field and its label.
        self._show(self.api_key_wrap, not is_local)
        self._show(self.model_box, len(pdef["models"]) > 1 or not is_local)
        self._show(self.test_btn, not is_local)
        self._show(self.local_status_label, is_local)
        self._show(self.local_download_btn, is_local)
        self._show(self.local_progress, is_local and self._downloading_local)
        self._show(self.local_threads_box, is_local)
        self._show(self.adv_stt_none, not is_local)

        # Hint text at the bottom of the dialog.
        if is_local:
            self.hint.setText(tr(
                "Runs entirely offline on your CPU. Models: parakeet-primeline (German) or NVIDIA "
                "Parakeet TDT 0.6B v3 (25 languages, it finds the language itself), each ~650 MB, "
                "CC-BY-4.0. Attribution: primeline · NVIDIA · "
                "<a href='https://github.com/k2-fsa/sherpa-onnx'>k2-fsa/sherpa-onnx</a>."
            ))
        elif pid == "openai":
            self.hint.setText(tr(
                "OpenAI key: <a href='https://platform.openai.com/api-keys'>platform.openai.com/api-keys</a>."
            ))
        else:
            self.hint.setText(tr(
                "Get a free Groq API key at <a href='https://console.groq.com'>console.groq.com</a>."
            ))

        # The saved model while the saved provider is shown; another provider starts on its default.
        self.refresh_model_box(self.cfg.get("model") if pid == self.cfg.get("provider") else pdef["default_model"])
        if is_local:
            self._refresh_local_status()

    def _refresh_local_status(self):
        try:
            import local_stt
            installed = local_stt.model_installed(self.model_box.currentData() or "")
        except ImportError:
            self.local_status_label.setText(tr(
                "sherpa-onnx not installed — run: pip install sherpa-onnx huggingface_hub"
            ))
            self.local_download_btn.setEnabled(False)
            self.local_download_btn.setText(tr("Download model (~640 MB)"))
            return
        if installed:
            self.local_status_label.setText(tr("Installed and ready."))
            self.local_download_btn.setEnabled(True)
            self.local_download_btn.setText(tr("Re-download model"))
        else:
            self.local_status_label.setText(tr("Not installed."))
            self.local_download_btn.setEnabled(True)
            self.local_download_btn.setText(tr("Download model (~640 MB)"))

    def on_download_model(self):
        self._dl_model = self.model_box.currentData() or ""
        self.local_download_btn.setEnabled(False)
        self.local_download_btn.setText(tr("Downloading..."))
        self.local_status_label.setText(tr("Starting download..."))
        self._downloading_local = True
        _show_fraction(self.local_progress, None)   # busy until the first byte count arrives
        self._show(self.local_progress, True)
        threading.Thread(target=self._download_worker, daemon=True).start()

    def _download_worker(self):
        try:
            import local_stt
            local_stt.download_model(progress_cb=lambda m: self._dl_status.emit(m),
                                     fraction_cb=lambda f: self._dl_fraction.emit(f), model=self._dl_model)
            self._dl_done.emit(True, tr("Installed."))
        except Exception as e:
            self._dl_done.emit(False, tr("Download failed: {err}", err=e))

    def _on_download_done(self, ok, msg):
        self._downloading_local = False
        self._show(self.local_progress, False)
        self.local_status_label.setText(msg)
        self.local_download_btn.setEnabled(True)
        self.local_download_btn.setText(tr("Re-download model") if ok else tr("Retry download"))

    def refresh_model_box(self, preferred_model):
        pid = self.provider_box.currentData()
        pdef = core.PROVIDERS[pid]
        self.model_box.blockSignals(True)
        self.model_box.clear()
        for label, mid in pdef["models"]:
            self.model_box.addItem(tr(label), mid)
        i = self.model_box.findData(preferred_model)
        if i < 0:
            i = self.model_box.findData(pdef["default_model"])
        self.model_box.setCurrentIndex(max(i, 0))
        self.model_box.blockSignals(False)

    def on_test(self):
        key = self.api_key_edit.text().strip()
        if not key:
            QMessageBox.warning(self, core.APP_NAME, tr("Enter an API key first."))
            return
        self.test_btn.setEnabled(False)
        self.test_btn.setText(tr("Testing..."))
        QApplication.processEvents()
        ok = core.test_api_key(key, self.provider_box.currentData())
        self.test_btn.setEnabled(True)
        self.test_btn.setText(tr("Test API key"))
        if ok:
            QMessageBox.information(self, core.APP_NAME, tr("API key works."))
        else:
            QMessageBox.warning(self, core.APP_NAME, tr("API key rejected."))

    def values(self):
        # Sync current field back into the per-provider cache first, but only
        # if the shown provider actually has a key_field (local providers don't).
        pid = self.provider_box.currentData()
        if pid in self._keys:
            self._keys[pid] = self.api_key_edit.text().strip()
        # The dictation hotkey wins; the same key cannot do two things.
        paste_key = self.paste_key_box.currentData()
        copy_key = self.copy_key_box.currentData()
        return {
            "extra_keys":            self._chosen_hotkeys()[1:],
            "paste_last_key":        "" if paste_key in self._chosen_hotkeys() else paste_key,
            "copy_last_key":         "" if copy_key in self._chosen_hotkeys() + [paste_key] else copy_key,
            "learn_keys":            [k for k in core.learn_keys({**self._chosen_cfg(),
                                                              "learn_keys": [b.currentData() for b in self.learn_key_boxes]})
                                      if k not in (paste_key, copy_key)],
            "assistant_keys":        [k for k in self._chosen_assistant_keys() if k not in (paste_key, copy_key)],
            "assistant_send":        self.assistant_send_box.isChecked(),
            "assistant_tap_ms":      int(self.assistant_tap_box.value()),
            "history_days":          int(self.history_box.currentData()),
            "word_samples_days":     int(self.samples_box.currentData()),
            "provider":              pid,
            "api_key":               self._keys.get("groq", ""),
            "openai_api_key":        self._keys.get("openai", ""),
            "key_modes":             self._key_modes(),
            "pill":                  self.pill_box.currentData(),
            "output_method":         self.output_box.currentData(),
            "trailing_space":        self.space_box.isChecked(),
            "duck":                  self.duck_box.currentData(),
            "duck_to":               int(self.duck_to_box.value()),
            "echo_cancel":           self.echo_box.isChecked(),
            "mute_mics":             self.mute_box.currentData(),
            "rooms":                 {pid: {"name": name, "mode": box.currentData(), "to": to.value()}
                                      for pid, (name, box, to) in self.room_mode_boxes.items()
                                      if not self._players[pid]["here"]},
            "players_here":          {pid: dict(p) for pid, p in self._players.items()},
            "room":                  self.room_box.currentData(),
            "music_assistant_url":   self.ma_url_edit.text().strip(),
            "music_assistant_token": self.ma_token_edit.text().strip(),
            "mode":                  self._key_modes().get(self.key_box.currentData(), "ptt"),
            "key":                   self.key_box.currentData(),
            "model":                 self.model_box.currentData(),
            "threshold":             float(self.threshold_box.value()),
            "duck_delay_ms":         int(self.duck_delay_box.value()),
            "duck_fade_ms":          int(self.duck_fade_box.value()),
            "duck_fade_up_ms":       int(self.duck_fade_up_box.value()),
            "vocabulary":            self.vocab_edit.toPlainText().strip(),
            "hotword_bonus":         {w: b for w, b in self._bonus.items()
                                      if w in core.parse_vocabulary(self.vocab_edit.toPlainText())[0]},
            "local_stt_num_threads": int(self.local_threads_box.value()),
        }


def _linux_panel_is_dark():
    """Cinnamon and GNOME draw their panel dark whatever the window theme
    (Mint-L is a light theme with a dark panel), so the theme says nothing
    about it. Other desktops are assumed to have a light panel."""
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    return any(d in desktop for d in ("cinnamon", "gnome", "unity", "pantheon"))


def make_tray_icon(cfg=None):
    """A light microphone on a dark panel. Config "tray_icon": "light" or
    "dark" overrides the guess."""
    choice = (cfg or {}).get("tray_icon", "auto")
    if choice == "auto":
        dark_panel = _linux_panel_is_dark()
        choice = "light" if dark_panel else "dark"
    return make_mic_icon("#f0f0f0") if choice == "light" else make_mic_icon()


def make_mic_icon(color="#2b2b2b", size=64):
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 64, size / 64)
    _paint_mic(p, color)
    p.end()
    return QIcon(pix)


def _paint_mic(p, color):
    """The microphone on a 64 x 64 grid."""
    p.setBrush(QColor(color))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawRoundedRect(22, 8, 20, 32, 10, 10)
    p.setPen(QColor(color))
    p.setBrush(Qt.GlobalColor.transparent)
    pen = p.pen()
    pen.setWidth(4)
    p.setPen(pen)
    p.drawArc(16, 28, 32, 24, 0, -180 * 16)
    p.drawLine(32, 50, 32, 58)
    p.drawLine(22, 58, 42, 58)


APP_ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


def _app_icon_pixmap(size):
    """The application icon: a light microphone on a deep blue rounded square.
    Murmel must not use Brepper's mark (LICENSE-ADDITIONAL-TERMS c)."""
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size / 64, size / 64)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#2b4c7e"))
    p.drawRoundedRect(0, 0, 64, 64, 14, 14)
    _paint_mic(p, "#f0f0f0")
    p.end()
    return pix


def make_app_icon():
    icon = QIcon()
    for size in APP_ICON_SIZES:
        icon.addPixmap(_app_icon_pixmap(size))
    return icon


def write_app_icon(path):
    """Write the application icon as a Windows .ico holding every size, so
    small places get a sharp picture instead of a scaled-down 256 px one."""
    images = []
    for size in APP_ICON_SIZES:
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        if not _app_icon_pixmap(size).save(buf, "PNG"):
            raise RuntimeError(f"could not draw the {size} px icon")
        images.append((size, bytes(buf.data())))
    offset = 6 + 16 * len(images)
    header = struct.pack("<HHH", 0, 1, len(images))
    for size, png in images:
        header += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(png), offset)
        offset += len(png)
    with open(path, "wb") as f:
        f.write(header + b"".join(png for _, png in images))


STATUS_COLOURS = {          # the state's words; its card takes the state's colours (theme)
    "ready":        theme.TEXT,
    "recording":    theme.SIGNAL_BRIGHT,
    "transcribing": theme.WARN,
    "error":        theme.ERROR,
}


HISTORY_ROWS_MAX = 1000    # newest matches shown; the search reaches the rest


def _number(n):
    """12345 -> "12,345" (English) or "12.345" (German)."""
    s = f"{n:,}"
    return s.replace(",", ".") if i18n.language() == "de" else s


class StatusLabel(QLabel):
    """The big status of the main window, on one line: a long text (a mode
    with its pieces, an error) gets a smaller font, down to the lead size,
    then ends in "…", the whole of it in the tooltip. It never widens the
    window, which grew to fit such a text and stayed that wide."""

    def __init__(self, text=""):
        super().__init__()
        self._full, self._frame = "", ""
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.set_status(text, "")

    def text(self):
        return self._full

    def set_status(self, text, frame_css):
        """text, and the style besides the font (padding, colours, border)."""
        self._full, self._frame = text, frame_css
        self.setToolTip("")
        self._fit()

    def _pad(self):
        m = re.search(r"padding:\s*(\d+)px", self._frame)
        return (int(m.group(1)) if m else 0) + 1          # and the border

    def _font(self, size):
        font = QFont(self.font())
        family = theme.heading_family()
        if family:
            font.setFamily(family)
        font.setPixelSize(size)
        font.setWeight(QFont.Weight.Bold)
        return font

    def _fit(self):
        room = self.width() - 2 * self._pad()
        size, text = theme.TYPE["display"], self._full
        if room > 0:
            while size > theme.TYPE["lead"] and QFontMetrics(self._font(size)).horizontalAdvance(text) > room:
                size -= 1
            metrics = QFontMetrics(self._font(size))
            if metrics.horizontalAdvance(text) > room:
                text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, room)
                self.setToolTip(self._full)
        css = f"{theme.heading_css(size, 700)} {self._frame}"
        if css != self.styleSheet():         # a new style sheet lays the label out anew
            self.setStyleSheet(css)
        # As high as with the big font, so the window below does not jump.
        self.setFixedHeight(QFontMetrics(self._font(theme.TYPE["display"])).height() + 2 * self._pad())
        super().setText(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


class HistoryWindow(QWidget):
    """The dictation history with search, and the statistics drawn from it."""

    def __init__(self, main):
        super().__init__(None, Qt.WindowType.Window)
        self.main = main
        self.entries = []
        self.shown = []
        self.setWindowTitle(tr("Murmel — History"))
        self.setWindowIcon(make_app_icon())
        self.resize(780, 560)

        theme.ground(self)
        sp = theme.SPACE
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(sp["m"])
        self.off_note = QLabel(tr("The history is switched off in Settings; nothing is stored."))
        self.off_note.setStyleSheet(f"color: {theme.ERROR};")
        v.addWidget(self.off_note)
        self.search = QLineEdit()
        self.search.setPlaceholderText(tr("Search in text, as spoken, program ..."))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._fill)
        v.addWidget(self.search)
        self.table = QTableWidget(0, 4)
        self.table.setObjectName("cardTable")
        self.table.setHorizontalHeaderLabels([tr("Time"), tr("Program"), tr("Words"), tr("Text")])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(36)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        head = self.table.horizontalHeader()
        head.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        head.setHighlightSections(False)
        for col in range(3):
            head.setSectionResizeMode(col, QHeaderView.ResizeMode.ResizeToContents)
        head.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._show_selected)
        v.addWidget(self.table, 3)
        self.meta = QLabel()
        self.meta.setStyleSheet(theme.caption_css())
        v.addWidget(self.meta)
        texts = QHBoxLayout()
        texts.setSpacing(sp["l"])
        self.written = QPlainTextEdit()
        self.spoken = QPlainTextEdit()
        for label, box in ((tr("Written text"), self.written), (tr("As spoken"), self.spoken)):
            col = QVBoxLayout()
            col.setSpacing(sp["s"])
            col.addWidget(theme.label(label.upper(), "overline"))
            box.setObjectName("cardText")
            box.setReadOnly(True)
            box.document().setDocumentMargin(sp["s"] + 2)
            col.addWidget(box)
            texts.addLayout(col)
        v.addLayout(texts, 2)
        buttons = QHBoxLayout()
        buttons.setSpacing(sp["s"])
        self.copy_btn = QPushButton(tr("Copy written text"))
        self.copy_btn.clicked.connect(lambda: self._selected_do(lambda e: self.main.copy_last(e["text"])))
        self.copy_raw_btn = QPushButton(tr("Copy as spoken"))
        self.copy_raw_btn.setToolTip(tr("The transcript before the written-text model changed it."))
        self.copy_raw_btn.clicked.connect(lambda: self._selected_do(lambda e: self.main.copy_last(e["raw"])))
        self.insert_btn = QPushButton(tr("Insert again"))
        self.insert_btn.setToolTip(tr("Hides this window and inserts the written text where the cursor was."))
        self.insert_btn.clicked.connect(self._insert_again)
        self.clear_btn = QPushButton(tr("Delete history"))
        self.clear_btn.setObjectName("ghost")
        self.clear_btn.clicked.connect(self._clear)
        for b in (self.copy_btn, self.copy_raw_btn, self.insert_btn):
            buttons.addWidget(b)
        buttons.addStretch()
        buttons.addWidget(self.clear_btn)
        v.addLayout(buttons)

        self.tabs = QTabWidget()
        self.tabs.addTab(page, tr("History"))
        self.tabs.addTab(self._build_stats_page(), tr("Statistics"))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(sp["xl"], sp["xl"], sp["xl"], sp["xl"])
        layout.addWidget(self.tabs)

    # The statistics as tiles, three in a row: (key, columns it spans).
    STAT_TILES = (("words_today", 1), ("words_week", 1), ("words", 1), ("wpm", 1), ("dictations", 1),
                  ("seconds", 1), ("streak", 1), ("longest_streak", 1), ("active_days", 1), ("saved_seconds", 3))

    def _build_stats_page(self):
        from PyQt6.QtWidgets import QGridLayout
        sp = theme.SPACE
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, sp["s"], sp["s"])
        v.setSpacing(sp["l"])
        grid = QGridLayout()
        grid.setSpacing(sp["m"])
        self.stat_labels = {}
        names = {"words_today": tr("Words today:"), "words_week": tr("Words this week:"),
                 "words": tr("Words in total:"), "wpm": tr("Words per minute:"), "dictations": tr("Dictations:"),
                 "seconds": tr("Minutes spoken:"), "streak": tr("Days in a row:"),
                 "longest_streak": tr("Longest run of days:"), "active_days": tr("Active days:"),
                 "saved_seconds": tr("Time saved:")}
        at = 0
        for key, span in self.STAT_TILES:
            tile = theme.Card(pad="m")
            tile.body.setSpacing(sp["xs"])
            value = theme.label("", "statValue")
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            if span > 1:
                value.setStyleSheet(theme.heading_css(theme.TYPE["lead"], 600))
                value.setWordWrap(True)
            tile.body.addWidget(theme.label(names[key].rstrip(": "), "statLabel"))
            tile.body.addWidget(value)
            self.stat_labels[key] = value
            grid.addWidget(tile, at // 3, at % 3, 1, span)
            at += span
        v.addLayout(grid)
        top = theme.Card(tr("Top programs:").rstrip(": "), pad="m")
        lbl = QLabel()
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        top.body.addWidget(lbl)
        self.stat_labels["top_apps"] = lbl
        v.addWidget(top)
        self.stats_note = QLabel()
        self.stats_note.setWordWrap(True)
        self.stats_note.setStyleSheet(theme.caption_css())
        v.addWidget(self.stats_note)
        v.addStretch()
        return SettingsDialog._scroll(page)

    def refresh(self):
        try:
            self.entries = history.load(self.main.cfg)
        except Exception as e:
            core.log.exception("could not read the history")
            self.entries = []
            self.meta.setText(tr("Could not read the history: {err}", err=e))
        self.off_note.setVisible(not history.enabled(self.main.cfg))
        self._fill()
        self._fill_stats()

    def _fill(self):
        self.shown = history.search(self.entries, self.search.text())[:HISTORY_ROWS_MAX]
        self.table.setRowCount(len(self.shown))
        for row, e in enumerate(self.shown):
            when = e["time"][:16].replace("T", " ")
            cells = (when, e.get("app") or "", _number(int(e.get("words") or 0)),
                     " ".join((e.get("text") or "").split())[:200])
            for col, value in enumerate(cells):
                item = QTableWidgetItem(value)
                if col == 2:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(row, col, item)
        if self.shown:
            self.table.selectRow(0)
        self._show_selected()

    def _selected(self):
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        return self.shown[rows[0].row()] if rows and rows[0].row() < len(self.shown) else None

    def _show_selected(self):
        e = self._selected()
        for b in (self.copy_btn, self.copy_raw_btn, self.insert_btn):
            b.setEnabled(e is not None)
        if e is None:
            self.written.clear()
            self.spoken.clear()
            self.meta.setText(tr("No dictations yet.") if not self.entries else "")
            return
        self.written.setPlainText(e.get("text") or "")
        self.spoken.setPlainText(e.get("raw") or "")
        parts = [e["time"][:19].replace("T", " ")]
        if e.get("app") or e.get("title"):
            parts.append(" — ".join(x for x in (e.get("app"), e.get("title")) if x))
        parts.append(tr("{secs} s audio", secs=f"{float(e.get('seconds') or 0):.1f}"))
        parts.append(tr("{n} words", n=_number(int(e.get("words") or 0))))
        if e.get("provider"):
            parts.append(e["provider"])
        if e.get("mode"):
            parts.append(tr("mode {name}", name=e["mode"]))
        self.meta.setText(" · ".join(parts))

    def _selected_do(self, fn):
        e = self._selected()
        if e is not None:
            fn(e)

    def _insert_again(self):
        e = self._selected()
        if e is None:
            return
        self.hide()
        self.main.paste_last(refocus=True, text=e.get("text") or "")

    def _clear(self):
        ok = QMessageBox.question(self, tr("Murmel — History"), tr("Delete the whole history on this computer?"),
                                  QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                  QMessageBox.StandardButton.No)
        if ok == QMessageBox.StandardButton.Yes:
            history.clear()
            self.refresh()

    def _fill_stats(self):
        s = history.stats(self.entries)
        lab = self.stat_labels
        for key in ("words", "words_today", "words_week", "wpm", "dictations"):
            lab[key].setText(_number(s[key]))
        lab["streak"].setText(tr("{n} days", n=s["streak"]))
        lab["longest_streak"].setText(tr("{n} days", n=s["longest_streak"]))
        lab["top_apps"].setText("\n".join(f"{app or tr('(unknown)')}: {_number(n)}" for app, n in s["top_apps"])
                                or "—")
        lab["seconds"].setText(_number(round(s["seconds"] / 60)))
        lab["active_days"].setText(_number(s["active_days"]))
        lab["saved_seconds"].setText(tr("about {n} min (typing at {wpm} words a minute)",
                                        n=_number(s["saved_seconds"] // 60), wpm=history.TYPING_WPM))
        keep = history.days(self.main.cfg)
        self.stats_note.setText(
            tr("Counted from the history on this computer, so from the last {n} days.", n=keep) if keep > 0
            else tr("Counted from the history on this computer.") if keep < 0
            else tr("The history is switched off, so there is nothing to count."))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(core.APP_NAME)
        self.resize(540, 470)
        self.setWindowIcon(make_app_icon())

        self.cfg = core.load_config()
        self._select_local_model()
        self.recorder = core.Recorder()
        duck.configure(self.cfg)
        self._apply_sound_setup()
        self._room_timer = QTimer(self)             # leaves a room's group after a while without a take
        self._room_timer.setInterval(60_000)
        self._room_timer.timeout.connect(duck.tick)
        self._room_timer.start()
        self.bridge = Bridge()
        self.bridge.hotkey_press.connect(self.on_press)
        self.bridge.hotkey_release.connect(self.on_release)
        self.bridge.other_press.connect(self.on_other_press)
        self.bridge.tolerated_press.connect(self.on_tolerated_press)
        self.bridge.transcribed.connect(self.on_transcribed)
        self.bridge.error.connect(self.on_error)
        self.bridge.notify.connect(self.on_notify)
        self.bridge.cancel.connect(self.cancel_recording)
        self.bridge.paste_last.connect(lambda: self.paste_last())
        self.bridge.copy_last.connect(lambda: self.copy_last())
        self.bridge.history_changed.connect(self._on_history_changed)
        self.bridge.learn.connect(self.on_learn)
        self.bridge.assistant_text.connect(self.on_assistant_text)
        self.bridge.assistant_failed.connect(self.on_assistant_failed)
        self.bridge.assistant_done.connect(self.on_assistant_done)
        self.bridge.key_recorded.connect(self._on_key_recorded)
        self._gate = keygate.KeyGate(esc=ESC)    # holds the keys still while Krake records one
        self._record_session = None
        self.krake_link = assistant.Krake()      # the assistant key's calls to Krake
        self._assistant = None           # the assistant key's hold: {"press", "name", "listening", "over"}
        self._assistant_take = False     # the take being transcribed goes to the assistant
        self._feed = None                # speaking.Feed: Krake hears when the held assistant key's take speaks
        self._caps_lock = threading.Lock()       # Caps Lock follows the recording (capslock.py)
        self._caps_want = False
        self._caps_busy = False
        self._history_win = None
        self.last_text = ""
        try:
            self.last_text = (history.last(self.cfg) or {}).get("text", "")
        except Exception:
            core.log.exception("could not read the history")
        self._live = None                # local_stt.LiveTake of the running take
        self.key_held = False
        self.combo = False
        self.recording_active = False
        self._session_toggle = False     # the running recording stops with the next press
        self._press_toggle = False       # the key now held started or stopped a toggle session
        self._last_hotkey = None         # the key the listener saw last, for the log
        self._release_t = None           # when the take ended (the timing log)
        self.listener = None
        self._target_keys = set()
        self._last_other = None
        self._duck_pending = None        # press_time of a held take not ducked yet (duck_delay_ms)
        self._mute_take = None           # the take that muted other programs' microphones (mute.py)

        self.press_time = 0.0

        central = QWidget()
        self.setCentralWidget(central)
        theme.frameless(self)
        v = QVBoxLayout(central)
        sp = theme.SPACE
        v.setContentsMargins(sp["xl"] + 4, sp["xl"], sp["xl"] + 4, sp["xl"])
        v.setSpacing(sp["l"])

        # The name as in the README picture: bold, with the green dot up at its end.
        header = QHBoxLayout()
        header.setSpacing(sp["s"])
        title = QLabel(core.APP_NAME)
        title.setStyleSheet(theme.heading_css(theme.TYPE["display"] + 4, 700) + " letter-spacing: -0.5px;")
        header.addWidget(title, 0, Qt.AlignmentFlag.AlignBottom)
        dot = QLabel()
        dot.setFixedSize(9, 9)
        dot.setStyleSheet(f"background: {theme.SIGNAL}; border-radius: 4px;")   # the brand's dot
        header.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
        header.addStretch()
        self.history_btn = QPushButton(tr("History"))
        self.history_btn.setObjectName("ghost")
        self.history_btn.clicked.connect(lambda: self.open_history())
        header.addWidget(self.history_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        self.settings_btn = QPushButton(tr("Settings"))
        self.settings_btn.clicked.connect(lambda: self.open_settings())
        header.addWidget(self.settings_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        # No title bar (theme.frameless): its close is this button.
        self.close_btn = QPushButton("×")
        self.close_btn.setObjectName("ghost")
        side = self.settings_btn.sizeHint().height()
        self.close_btn.setFixedSize(side, side)
        self.close_btn.setStyleSheet("padding: 0; font-size: 20px;")      # the theme's padding fills a square
        self.close_btn.setToolTip(tr("Close the window. Murmel keeps listening for its key."))
        self.close_btn.clicked.connect(self._close_window)
        header.addWidget(self.close_btn, 0, Qt.AlignmentFlag.AlignVCenter)
        v.addLayout(header)

        # The state: the hotkeys as keys, the state big beside them, how the key works under it.
        self.status_card = theme.Card(pad="xl")
        row = QHBoxLayout()
        row.setSpacing(sp["xl"])
        self.key_caps = QHBoxLayout()
        self.key_caps.setSpacing(sp["s"])
        row.addLayout(self.key_caps)
        words = QVBoxLayout()
        words.setSpacing(sp["xs"])
        words.addStretch()
        # StatusLabel: a long text gets a smaller font instead of widening the window.
        self.status_label = StatusLabel(tr("Ready"))
        words.addWidget(self.status_label)
        self.key_hint = theme.label("", "cardNote")
        self.key_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        words.addWidget(self.key_hint)
        words.addStretch()
        row.addLayout(words, 1)
        self.status_card.body.addLayout(row)
        v.addWidget(self.status_card)

        # Model and minimum hold as chips under the card.
        self.info_chips = QHBoxLayout()
        self.info_chips.setSpacing(sp["s"])
        v.addLayout(self.info_chips)
        v.addSpacing(sp["xs"])

        # The last dictation can be changed here and copied with the button above it.
        last_head = QHBoxLayout()
        self.last_label = theme.label(tr("Last transcription:").rstrip(": ").upper(), "overline")
        last_head.addWidget(self.last_label)
        last_head.addStretch()
        self.copy_last_btn = QPushButton(tr("Copy"))
        self.copy_last_btn.setObjectName("ghost")
        self.copy_last_btn.setIcon(theme.icon("copy"))
        self.copy_last_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_last_btn.clicked.connect(self._copy_last_field)
        last_head.addWidget(self.copy_last_btn)
        v.addLayout(last_head)
        v.addSpacing(-sp["s"])
        self.last = QTextEdit()
        self.last.setObjectName("cardText")
        self.last.setAcceptRichText(False)
        self.last.setMinimumHeight(84)
        self.last.setMaximumHeight(120)
        # The space around the text inside the field, not as padding, so
        # the scroll bar runs along the field's edge instead of in the text.
        self.last.document().setDocumentMargin(sp["m"] + 2)
        v.addWidget(self.last)

        # How the text reaches the focused window; applies to the next dictation.
        output_row = QHBoxLayout()
        output_row.setSpacing(sp["l"])
        self.output_label = theme.label(tr("Insert text by:"), "formLabel")
        output_row.addWidget(self.output_label)
        self.paste_radio = QRadioButton(tr("Paste"))
        self.type_radio = QRadioButton(tr("Type keys"))
        self.output_group = QButtonGroup(self)
        self.output_group.addButton(self.paste_radio)
        self.output_group.addButton(self.type_radio)
        (self.type_radio if self.cfg.get("output_method") == "type" else self.paste_radio).setChecked(True)
        self.paste_radio.toggled.connect(self.on_output_method_changed)
        output_row.addWidget(self.paste_radio)
        output_row.addWidget(self.type_radio)
        output_row.addStretch()
        self.space_check = QCheckBox(tr("Space after"))
        self.space_check.setToolTip(tr(
            "Adds a space after each dictation, so the next one does not\n"
            "start right after the full stop."
        ))
        self.space_check.setChecked(self.cfg.get("trailing_space", True))
        self.space_check.toggled.connect(self.on_trailing_space_changed)
        output_row.addWidget(self.space_check)
        v.addLayout(output_row)
        self._set_output_tooltips()
        self.last.setFocus()             # not the first button, which would look chosen

        v.addStretch()

        self.tray = None
        # Started by Krake (the workstation's own tray menu): Krake shows the
        # menu, so Murmel puts no icon of its own in the notification area.
        self.krake = KRAKE_FLAG in sys.argv
        if QSystemTrayIcon.isSystemTrayAvailable() and not self.krake:
            self.tray = QSystemTrayIcon(make_tray_icon(self.cfg), self)
            self.tray.setToolTip(core.APP_NAME)
            menu = QMenu()
            self.a_show = a_show = QAction(tr("Show window"), self)
            a_show.triggered.connect(self.show_window)
            self.a_quit = a_quit = QAction(tr("Quit"), self)
            a_quit.triggered.connect(QApplication.quit)
            self.a_paste_last = QAction(tr("Paste last dictation"), self)
            self.a_paste_last.triggered.connect(lambda: self.paste_last(refocus=True))
            self.a_copy_last = QAction(tr("Copy last dictation"), self)
            self.a_copy_last.triggered.connect(lambda: self.copy_last())
            self.a_history = QAction(tr("History and statistics"), self)
            self.a_history.triggered.connect(lambda: self.open_history())
            menu.addAction(a_show)
            menu.addSeparator()
            menu.addAction(self.a_paste_last)
            menu.addAction(self.a_copy_last)
            menu.addAction(self.a_history)
            menu.addSeparator()
            menu.addAction(a_quit)
            self.tray.setContextMenu(menu)
            self.tray.activated.connect(self.on_tray)
            self.tray.show()

        self.pill = None
        self._make_pill()
        core.forget_leftovers()
        duck.recover()                  # sound that a take cut short left turned down
        mute.recover()                  # and other programs' microphones it left muted
        core.prune_word_samples(self.cfg)
        self.set_status("ready", tr("Ready"))
        self.update_info()
        self.start_listener()
        self._preload_local_if_needed()

        if not core.provider_key(self.cfg):
            QTimer.singleShot(250, self.first_run)

    # ------------------------------------------------------------------ output method
    def _set_output_tooltips(self):
        self.paste_radio.setToolTip(tr(
            "Puts the text on the clipboard, presses the paste shortcut of the focused\n"
            "window (Ctrl+Shift+V in terminals) and restores your clipboard afterwards.\n"
            "One key press for the whole text, so long dictations arrive at once.\n"
            "Works on Windows and X11; on Wayland the text is typed instead."
        ))
        self.type_radio.setToolTip(tr(
            "Sends the text as key presses, one per character. Leaves the clipboard\n"
            "alone, but long text can take seconds to arrive in some terminals."
        ))

    def _sync_output_controls(self):
        """The main window's insert controls, after Settings changed them."""
        for w, on in ((self.type_radio, self.cfg.get("output_method") == "type"),
                      (self.paste_radio, self.cfg.get("output_method") != "type"),
                      (self.space_check, bool(self.cfg.get("trailing_space", True)))):
            w.blockSignals(True)
            w.setChecked(on)
            w.blockSignals(False)

    def on_trailing_space_changed(self, on):
        if on != self.cfg.get("trailing_space", True):
            self.cfg["trailing_space"] = on
            self._save_config()

    def on_output_method_changed(self):
        method = "type" if self.type_radio.isChecked() else "paste"
        if method != self.cfg.get("output_method"):
            self.cfg["output_method"] = method
            self._save_config()

    def _preload_local_if_needed(self):
        """Kick off the parakeet recognizer load in the background so the first
        real dictation isn't slowed by the ~0.8s model load + warmup."""
        provider = self.cfg.get("provider")
        pdef = core.PROVIDERS.get(provider, {})
        if not pdef.get("is_local"):
            return
        try:
            import local_stt
        except ImportError:
            return
        if not local_stt.model_installed():
            return
        local_stt.preload(core.use_local_model(self.cfg))

    def first_run(self):
        """Nothing can recognise speech yet: three short steps (welcome.py);
        "Set it up myself" opens the whole set-up as before."""
        import welcome
        dlg = welcome.WelcomeDialog(self.cfg, self._welcome_save, self)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.choice == welcome.USE_ADVANCED:
            self.open_settings()

    def _welcome_save(self, values: dict):
        """A step of the welcome is done: keep its settings and use them now."""
        self.cfg.update(values)
        self._save_config(mine=values)
        self.restart_listener()
        self.update_info()
        self._preload_local_if_needed()

    def update_info(self):
        """The hotkeys as keys in the state card, how the main one works under
        the state, the model (and the minimum hold) as chips below."""
        keys = core.hotkeys(self.cfg)
        while self.key_caps.count():
            w = self.key_caps.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        for k in keys[:3]:
            self.key_caps.addWidget(theme.KeyCap(k.upper().replace("_", " ")))
        hold = bool(keys) and core.key_mode(self.cfg, keys[0]) == "ptt"
        self.key_hint.setText(tr("Hold to talk, let go to insert.") if hold
                              else tr("Tap to start, tap again to insert."))
        self.key_hint.setToolTip(" / ".join(
            f"{k.upper().replace('_', ' ')} ({tr('Hold') if core.key_mode(self.cfg, k) == 'ptt' else tr('Toggle')})"
            for k in keys))
        while self.info_chips.count():
            w = self.info_chips.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        pdef = core.PROVIDERS.get(self.cfg.get("provider"), {})
        chips = [tr("Offline") if pdef.get("is_local") else tr(pdef.get("label", "")) if pdef else "",
                 self.cfg.get("model", "")]
        thr = float(self.cfg.get("threshold", 0.0))
        if thr > 0:
            chips.append(tr("Min hold: {thr}s", thr=f"{thr:.1f}"))
        for text in filter(None, chips):
            self.info_chips.addWidget(theme.label(text, "chip"))
        self.info_chips.addStretch()

    def retranslate(self):
        """The UI language changed in Settings: redo the main window's texts.
        Dialogs are built fresh each time, so they pick the language up."""
        self.setWindowTitle(core.APP_NAME)
        self.settings_btn.setText(tr("Settings"))
        self.history_btn.setText(tr("History"))
        if self._history_win is not None:
            self._history_win.close()
            self._history_win = None      # built again, in the new language, when next opened
        self.last_label.setText(tr("Last transcription:").rstrip(": ").upper())
        self.output_label.setText(tr("Insert text by:"))
        self.paste_radio.setText(tr("Paste"))
        self.type_radio.setText(tr("Type keys"))
        self.copy_last_btn.setText(tr("Copy"))
        self._set_output_tooltips()
        if self.tray:
            self.a_show.setText(tr("Show window"))
            self.a_paste_last.setText(tr("Paste last dictation"))
            self.a_copy_last.setText(tr("Copy last dictation"))
            self.a_history.setText(tr("History and statistics"))
            self.a_quit.setText(tr("Quit"))
        self.set_status("ready", tr("Ready"))
        self.update_info()

    def open_settings(self, tab=0):
        open_dlg = getattr(self, "_settings_dlg", None)
        if open_dlg is not None:                    # already open (Krake's menu, twice)
            open_dlg.raise_()
            open_dlg.activateWindow()
            return
        core.reread_settings(self.cfg, core.LIVE_SETTINGS)     # shows a hand edit of config.json
        self.reload_keys(retry_ms=0)                           # and the keys as Krake's Keys window set them
        # In Krake there is no main window to sit on: Settings is a window of its own.
        dlg = SettingsDialog(self.cfg, None if self.krake else self, krake=self.krake)
        dlg.tabs.setCurrentIndex(tab)
        shown = dlg.values()                        # the keys as shown: what the user changes is Murmel's
        self._settings_dlg = dlg
        try:
            accepted = dlg.exec() == QDialog.DialogCode.Accepted
        finally:
            self._settings_dlg = None
        if accepted:
            old_lang = i18n.language()
            old_room = room.selected(self.cfg)
            values = dlg.values()
            # A key the dialog left as it showed it stays as config.json has it
            # now: Krake's Keys window may have changed it meanwhile.
            mine = [f for f in core.KEY_FIELDS if values.get(f) != shown.get(f)]
            values.update(core.read_fields([f for f in core.KEY_FIELDS if f not in mine]))
            self.cfg.update(values)
            self._sync_output_controls()
            if room.selected(self.cfg) != old_room:
                duck.leave_room()                   # the group of the room before
            duck.configure(self.cfg)
            self._apply_sound_setup()
            core.save_config(self.cfg)                  # the dialog wins over a hand edit
            self._select_local_model()
            if not history.enabled(self.cfg):
                history.clear()
                self._on_history_changed()
            core.prune_word_samples(self.cfg)
            i18n.set_language(self.cfg.get("ui_language", "auto"))
            if i18n.language() != old_lang:
                install_qt_translation()
                self.retranslate()
            self.restart_listener()
            self.update_info()
            self._preload_local_if_needed()
            self._make_pill()

    def _needs_canceller(self):
        return bool(self.cfg.get("echo_cancel")) or room.wants_player(self.cfg)

    def _apply_sound_setup(self):
        """Start or stop the echo canceller (echo.py) and Murmel's Sendspin
        player (room.py) as the settings and the room you are in say."""
        if self._needs_canceller():
            pc = bool(self.cfg.get("echo_cancel"))
            if echo.running() and echo._pc != pc:
                self.recorder.use_source(None)      # off the old canceller before it goes
            if echo.start(pc=pc):
                self._wait_for_clean_mic(25)
        else:
            echo.stop()
            self.recorder.use_source(None)
        if room.wants_player(self.cfg):
            room.start_player()
        else:
            duck.leave_room()
            if room.player_running():
                duck.wait()
                room.stop_player()

    def select_room(self, pid):
        """The room you are in (Krake's Murmel menu, or Settings): a Music
        Assistant player id, or "" for none."""
        if pid == (self.cfg.get("room") or ""):
            return
        duck.leave_room()                           # the group of the room before
        self.cfg["room"] = pid
        self._save_config()
        duck.configure(self.cfg)
        self._apply_sound_setup()
        core.log.info("room: %s (%s)", pid or "none", room.selected(self.cfg)[1])

    def _wait_for_clean_mic(self, tries):
        """The canceller's source shows up a moment after it starts; then record from it."""
        if not self._needs_canceller() or not echo.running():
            return
        if echo.ready():
            self.recorder.use_source(echo.SOURCE)
        elif tries:
            QTimer.singleShot(200, lambda: self._wait_for_clean_mic(tries - 1))
        else:
            core.log.warning("echo canceller started, but its source never showed; using the plain microphone")
            echo.stop()

    def _all_hotkeys(self):
        """The dictation hotkeys, the learn keys and the assistant keys, by name."""
        return core.hotkeys(self.cfg) + core.learn_keys(self.cfg) + core.assistant_keys(self.cfg)

    def start_listener(self):
        keys = set().union(*(core.KEY_MAP[k] for k in self._all_hotkeys()))
        if not keys:
            return
        self._target_keys = keys
        # Keys that toggle (tap to start, tap to stop); the others are held.
        # An assistant key is always held, like a push-to-talk hotkey.
        toggle_keys = set().union(*(core.KEY_MAP[n] for n in self._all_hotkeys()
                                    if core.key_mode(self.cfg, n) == "toggle"
                                    and n not in core.assistant_keys(self.cfg)))
        paste_keys = core.KEY_MAP.get(self.cfg.get("paste_last_key") or "", set())
        copy_keys = core.KEY_MAP.get(self.cfg.get("copy_last_key") or "", set())

        # injected: a key sent by a program, above all our own Ctrl+V when pasting.
        def on_press(k, injected=False):
            if injected:
                return
            try:
                if self._gate.press(k):
                    return                   # Krake records a key: Murmel holds still
                what = route_key(k, self._target_keys, self.recorder.recording, paste_keys, copy_keys)
                if what == "hotkey":
                    self._last_hotkey = k
                    self.bridge.hotkey_press.emit(k in toggle_keys)
                elif what == "cancel":
                    self.bridge.cancel.emit()
                elif what == "tolerated":
                    # Super / Shift alone, e.g. from the Copilot macro: not a
                    # cancel, but within the duck delay a shortcut (Alt+Shift).
                    self.bridge.tolerated_press.emit()
                elif what == "paste_last":
                    self.bridge.paste_last.emit()
                elif what == "copy_last":
                    self.bridge.copy_last.emit()
                else:
                    self._last_other = k
                    self.bridge.other_press.emit()
            except Exception:
                pass

        def on_release(k, injected=False):
            if injected:
                return
            try:
                if self._gate.release(k):
                    return
                if k in self._target_keys:
                    self.bridge.hotkey_release.emit(k in toggle_keys)
            except Exception:
                pass

        self.listener = _make_listener(on_press, on_release)

    def restart_listener(self):
        if self.listener:
            self.listener.stop()
            self.listener = None
        self.key_held = False
        self.combo = False
        self._duck_pending = None
        self.recording_active = False
        mute.end(self._mute_take)        # a take cut off here gives the others' microphones back
        self._mute_take = None
        self._assistant_quiet()
        self._assistant = None
        self.start_listener()

    def on_press(self, toggle_key=None):
        """toggle_key: the key pressed toggles (core.key_mode); else it is
        held. None: as set for the hotkey the listener saw last."""
        if toggle_key is None:
            toggle_key = core.key_mode(self.cfg, self._hotkey_name()) == "toggle"
        if self.key_held:
            self._assistant_joined()
            return
        if self._hotkey_name() in core.assistant_keys(self.cfg):
            self._assistant_press()
            return
        self.key_held = True
        self.combo = False
        self.press_time = time.monotonic()
        stopping = self.recording_active and self._session_toggle
        toggle = stopping or toggle_key
        self._press_toggle = toggle
        core.log.info("hotkey %s down (%s)", self._hotkey_name(),
                      "stop" if stopping else "toggle" if toggle else "hold")
        if "super" in core.hotkeys(self.cfg):
            # Push-to-talk: only a hold that counts as a dictation (threshold)
            # keeps the menu shut; a short tap still opens it. Toggle: every tap dictates.
            wait = 0.0 if toggle else float(self.cfg.get("threshold", 0.0))
            press = self.press_time
            QTimer.singleShot(int(wait * 1000), lambda: self._mask_super_menu(press))
        if stopping:
            self.stop_and_transcribe()
            self.recording_active = False
            self._session_toggle = False
            return
        self._begin(toggle)

    def _save_config(self, mine=()):
        """Save, keeping a hand edit of config.json in the settings read live,
        and the keys as the file has them (Krake's Keys window writes them):
        only the key fields in `mine`, which Murmel itself just set, are
        written from memory. Until reload-keys, Murmel goes on with its own."""
        core.reread_settings(self.cfg, core.LIVE_SETTINGS)
        keep = [f for f in core.KEY_FIELDS if f not in mine]
        core.save_config({**self.cfg, **core.read_fields(keep)})

    def _take_running(self) -> bool:
        """A hotkey held, a take recording or the assistant key's hold."""
        return bool(self.key_held or self.recording_active or self.recorder.recording
                    or self._assistant is not None)

    def reload_keys(self, retry_ms=500) -> bool:
        """Take the key fields from config.json (Krake's Keys window changed
        them) and rebuild the listener if they differ. A running take is not
        cut off: the reload waits until it is over. True if keys changed now."""
        if self._take_running():
            if retry_ms:
                QTimer.singleShot(retry_ms, lambda: self.reload_keys(retry_ms))
            return False
        saved = core.read_fields(core.KEY_FIELDS)
        changed = {f: v for f, v in saved.items() if v != self.cfg.get(f)}
        if not changed:
            return False
        core.log.info("keys from config.json: %s", ", ".join(f"{f}={v!r}" for f, v in changed.items()))
        self.cfg.update(changed)
        self.restart_listener()
        self.update_info()
        return True

    def _duck_delay(self) -> float:
        """duck_delay_ms in seconds, a hand edit of config.json included."""
        core.reread_settings(self.cfg, core.LIVE_SETTINGS)
        return core.duck_delay(self.cfg)

    def _duck(self):
        core.reread_settings(self.cfg, core.LIVE_SETTINGS)
        duck.duck(self.cfg.get("duck", "lower"), core.duck_fade(self.cfg)[0])

    def _restore_sound(self):
        """Other sound back up, from wherever a fade down got to. Also from
        the transcribing thread: the settings were read again at the press."""
        duck.restore(core.duck_fade(self.cfg)[1])

    def _duck_after_delay(self, press):
        """The duck delay ran out: a take whose hotkey is still held alone
        lowers the other sound now."""
        if self._duck_pending != press or self.press_time != press:
            return                       # a newer press, or the listener restarted
        self._duck_pending = None
        if not (self.key_held and self.recording_active) or self.combo:
            return                       # let go or a shortcut: no ducking
        self._duck()

    def _begin(self, toggle, delay=None):
        """The press starts a take (or opens the learn window). Recording
        starts at once; a held hotkey ducks only after duck_delay_ms alone
        (delay: what is left of it, for a take that starts after the press)."""
        # Known before the recording starts: the pill shows it in its own colour.
        name = self._hotkey_name()
        self._learn_take = name in core.learn_keys(self.cfg)
        if self._learn_take:
            self._learn_key_name = name             # the learn window names the key you use
            if not self._learn_window_open():
                # The learn key first opens the window with the last dictation;
                # only takes while it is open are recorded (tests of the word).
                self._learn_take = False
                self.on_learn(self.last_text, getattr(self, "_last_audio", None))
                return
        if delay is None:
            delay = 0.0 if toggle else self._duck_delay()
        if self.start_recording(duck_now=delay <= 0):
            self.recording_active = True
            self._session_toggle = toggle
            if delay > 0:
                press = self.press_time
                self._duck_pending = press
                QTimer.singleShot(round(delay * 1000), lambda: self._duck_after_delay(press))
        else:
            self._learn_take = False

    SUPER_MASK_KEY = "F24"

    def _mask_super_menu(self, press):
        """Cinnamon, GNOME and KDE open their menu when Super is released
        without another key in between. One press of a key nobody uses,
        sent while Super is still down, makes the hold a shortcut instead.
        Our own listener ignores it (an injected key; evdev never sees it)."""
        if not (core.IS_LINUX and self.key_held and self.press_time == press):
            return   # let go already (a tap: the menu may open) or a newer press
        if os.environ.get("XDG_SESSION_TYPE") == "wayland":
            return   # xdotool reaches only X11 windows; no way to mask it there

        def send():
            try:
                subprocess.run(["xdotool", "key", self.SUPER_MASK_KEY], check=False, timeout=2)
            except (FileNotFoundError, subprocess.TimeoutExpired):
                core.log.warning("could not keep the Super menu shut (xdotool)")
        threading.Thread(target=send, daemon=True).start()

    def on_other_press(self):
        if not self.key_held:
            return
        self.combo = True
        self._duck_pending = None        # a shortcut never ducks
        self._assistant_shortcut()
        # Only abort if this hold started the recording (PTT). In toggle mode
        # a combo while pressing the hotkey shouldn't kill an ongoing session
        # that was started by a previous tap.
        if not self._session_toggle and self.recording_active:
            self._discard_take()
            self.recording_active = False
            self.set_status("ready", tr("Cancelled (combo)"))
            held = time.monotonic() - self.press_time
            core.log.info("cancelled after %.1fs by %s", held, self._last_other)    # no message: the pill fades out

    def on_tolerated_press(self):
        """Shift or Super: within the duck delay the hold is a shortcut
        (Alt+Shift) and its take is thrown away; after it the take goes on
        (the Copilot macro, a capital letter's Shift)."""
        if self._assistant_waits():
            self.combo = True
            self._assistant_shortcut()
            return
        if not (self.key_held and self._duck_pending is not None):
            return
        self.combo = True
        self._duck_pending = None
        if not self._session_toggle and self.recording_active:
            self._discard_take()
            self.recording_active = False
            self.set_status("ready", tr("Cancelled (combo)"))
            core.log.info("cancelled after %.2fs by Shift/Super", time.monotonic() - self.press_time)

    def cancel_recording(self):
        """Esc: drop the running recording, in either mode. Nothing is
        transcribed, typed or kept in the history."""
        if not self.recording_active and not self.recorder.recording:
            return
        self._discard_take()
        self.recording_active = False
        self.set_status("ready", tr("Cancelled (Esc)"))
        core.log.info("cancelled by Esc after %.1fs", time.monotonic() - self.press_time)

    def _hotkey_name(self) -> str:
        """Which of the hotkeys the listener saw last, by its name in Settings."""
        k = self._last_hotkey
        return next((n for n in self._all_hotkeys() if k in core.KEY_MAP[n]), "?")

    def on_release(self, toggle_key=False):
        if self._assistant is not None:
            self._assistant_release()
            return
        self.key_held = False
        self._duck_pending = None        # let go before the duck delay: no ducking
        core.log.info("hotkey %s up after %.2fs", self._hotkey_name(), time.monotonic() - self.press_time)
        if self._press_toggle:
            return                       # toggle: the take goes on until the next press
        if not self.recording_active:
            return
        duration = time.monotonic() - self.press_time
        min_hold = float(self.cfg.get("threshold", 0.0))
        if min_hold > 0 and duration < min_hold:
            self._discard_take()
            self.recording_active = False
            self.set_status("ready", tr("Discarded (held {dur}s)", dur=f"{duration:.1f}"))
            return
        self.stop_and_transcribe()
        self.recording_active = False

    # ------------------------------------------------------------------ the assistant key (assistant.py)
    def _assistant_press(self):
        """An assistant key went down: record at once, like a held hotkey
        (the duck delay, the shortcut rules, the minimum hold), and Krake
        opens its window and shows that it listens: at once for a key of its
        own (MIC KEY), only after the duck delay alone for a modifier (Super),
        which may yet turn out to be half of a shortcut. A modifier with a
        tap (assistant_tap_ms) starts nothing before the tap is over: let go
        sooner, alone, it opens or closes Krake's search bar instead."""
        name = self._hotkey_name()
        if self.recording_active:
            core.log.info("assistant key %s ignored: a dictation is running", name)
            return
        self.key_held = True
        self.combo = False
        self.press_time = press = time.monotonic()
        self._press_toggle = False
        self._assistant = {"press": press, "name": name, "listening": False, "over": False, "waiting": False}
        core.log.info("assistant key %s down", name)
        core.reread_settings(self.cfg, core.LIVE_SETTINGS)
        tap = core.assistant_tap(self.cfg) if name in MODIFIER_ASSISTANT_KEYS else 0.0
        if tap > 0:
            self._assistant["waiting"] = True
            if name == "super":
                self._assistant["masked"] = True
                self._mask_super_menu(press)   # Super alone is Krake's now, never the desktop's menu
            QTimer.singleShot(round(tap * 1000), lambda: self._assistant_held(press))
            return
        self._assistant_start()

    def _assistant_waits(self) -> bool:
        """The assistant key is down, but no take yet: it may be a tap."""
        a = self._assistant
        return a is not None and a["waiting"] and not a["over"]

    def _assistant_shortcut(self):
        """Another key while the assistant key waits for its tap: a shortcut
        (Super+L); no take, no tap."""
        if self._assistant_waits():
            self._assistant["waiting"] = False
            self._assistant["over"] = True
            core.log.info("assistant key %s: a shortcut", self._assistant["name"])

    def _assistant_held(self, press):
        """Held alone past the tap: not a tap, so the take starts now."""
        a = self._assistant
        if a is None or a["press"] != press or not self._assistant_waits():
            return                        # let go (a tap), a shortcut, or the Mic key came first
        self._assistant_start()

    def _assistant_start(self):
        """The assistant key's take starts. The duck delay and the wait for
        Krake count from the press (the preroll has the audio from then on)."""
        a = self._assistant
        a["waiting"] = False
        press = a["press"]
        delay = self._duck_delay()
        left = max(delay - (time.monotonic() - press), 0.0)
        self._begin(False, delay=left)
        if not self.recording_active:      # no microphone or no model: said already
            a["over"] = True
            return
        self._start_feed()
        if a["name"] in MODIFIER_ASSISTANT_KEYS:
            QTimer.singleShot(round(left * 1000), lambda: self._assistant_alone(press))
            return
        self._assistant_listen()

    def _assistant_listen(self):
        """Krake opens its window and shows that it listens."""
        a = self._assistant
        a["listening"] = True
        self.krake_link.post(lambda k: k.listening(True), self._krake_failed(a["press"]))
        if self._feed is not None:
            self._feed.tell()              # after SetListening: Krake takes SetSpeaking only then

    def _start_feed(self):
        """Krake hears when the take speaks, and what it said so far at a
        pause (speaking.py); only for the assistant key, never for dictation."""
        self._end_feed()
        recorder = self.recorder           # not self: the feed's thread must hold no Qt object
        take = recorder.current()
        if take is None:
            return
        seen = [0]

        def read():
            audio, seen[0] = recorder.audio_since(take, seen[0])
            return audio
        repl = core.parse_vocabulary(self.cfg.get("vocabulary"))[1]
        self._feed = speaking.Feed(read, self.krake_link, live=self._live, rate=core.SAMPLE_RATE,
                                   clean=lambda text: core.apply_replacements(text, repl)).start()

    def _end_feed(self):
        feed, self._feed = self._feed, None
        if feed is not None:
            feed.stop()

    def _assistant_alone(self, press):
        """A modifier as the assistant key was held alone for the duck delay:
        no shortcut, so it is for Krake now."""
        a = self._assistant
        if a is None or a["press"] != press or a["over"] or a["listening"]:
            return                        # let go, a shortcut, or the Mic key came first
        if self.combo or not self.recording_active:
            return
        self._assistant_listen()
        if a["name"] == "super" and not a.get("masked"):
            self._mask_super_menu(press)  # letting go must not open the desktop's menu

    def _assistant_joined(self):
        """Another hotkey while one is held. The Keychron Mic key is the macro
        Super+C: with Super an assistant key too, Super's hold waits for the
        duck delay when C (MIC KEY) comes. The take is the Mic key's from
        here, and Krake is told at once."""
        a = self._assistant
        if a is None or a["over"] or a["listening"] or a["name"] not in MODIFIER_ASSISTANT_KEYS:
            return
        name = self._hotkey_name()
        if name not in core.assistant_keys(self.cfg) or name in MODIFIER_ASSISTANT_KEYS:
            return
        core.log.info("assistant key %s with %s", name, a["name"])
        a["name"] = name
        if a["waiting"]:
            self._assistant_start()       # no tap: the take starts, and Krake hears of it at once
        elif self.recording_active:
            self._assistant_listen()

    def _assistant_quiet(self):
        """Krake stops showing that it listens, if it was told it does."""
        self._end_feed()
        a = self._assistant
        if a is not None and a["listening"]:
            a["listening"] = False
            self.krake_link.post(lambda k: k.listening(False))

    def _krake_failed(self, press):
        """A callback for Krake.post that reports a failed call to the GUI thread."""
        def done(_result, error):
            if error is not None:
                self.bridge.assistant_failed.emit(_krake_problem(error), press)
        return done

    def _assistant_release(self):
        a, self._assistant = self._assistant, None
        self._end_feed()
        self.key_held = False
        self._duck_pending = None
        held = time.monotonic() - a["press"]
        core.log.info("assistant key %s up after %.2fs", a["name"], held)
        if a["listening"]:
            self.krake_link.post(lambda k: k.listening(False))
        if a["over"]:
            return                         # a shortcut, Esc, or Krake is not there
        if a["waiting"]:
            if held < core.assistant_tap(self.cfg) + TAP_SLACK_S:
                # A tap: no take was started; Krake's search bar opens, or closes.
                core.log.info("assistant key %s tapped: Krake's launcher", a["name"])
                self.krake_link.post(lambda k: k.toggle_launcher(), self._krake_failed(a["press"]))
            return
        if not self.recording_active:
            return
        if not a["listening"] and a["name"] in MODIFIER_ASSISTANT_KEYS:
            # Let go before Krake heard of it (shorter than the duck delay;
            # without a tap, Super's menu): never for Krake.
            self._discard_take()
            self.recording_active = False
            self.set_status("ready", tr("Ready"))
            return
        min_hold = float(self.cfg.get("threshold", 0.0))
        if min_hold > 0 and held < min_hold:
            self._discard_take()
            self.recording_active = False
            self.set_status("ready", tr("Discarded (held {dur}s)", dur=f"{held:.1f}"))
            return
        self._assistant_take = True
        self.stop_and_transcribe()
        self.recording_active = False

    def on_assistant_failed(self, why, press):
        """Krake could not be reached: the take of that press is thrown
        away (nothing is typed into the focused program) and a notice says why."""
        a = self._assistant
        if a is not None and a["press"] == press and not a["over"]:
            a["listening"] = False         # nobody to tell that it stopped
            if self.recording_active:
                self._discard_take()
                self.recording_active = False
            a["over"] = True
            self.set_status("ready", tr("Ready"))
        core.log.warning("assistant key: %s", why)
        self._notice(why)

    def on_assistant_text(self, text):
        """What the assistant key heard goes to Krake's message field (or is
        sent at once, assistant_send), never into the focused program."""
        self.last_text = text
        self.last.setPlainText(text)
        self.set_status("ready", tr("Ready"))
        send = bool(self.cfg.get("assistant_send", False))

        def done(result, error):
            self.bridge.assistant_done.emit("failed:" + _krake_problem(error) if error else result, text)
        self.krake_link.post(lambda k: k.deliver(text, send), done)

    def on_assistant_done(self, result, text):
        if self._release_t is not None:
            core.log.info("assistant text (%d chars): %s, %.2fs after the take ended",
                          len(text), result.split(":")[0], time.monotonic() - self._release_t)
        if result in ("sent", "field"):
            return
        # Krake could not take it: the words are not lost, they are on the clipboard.
        QApplication.clipboard().setText(text)
        why = result[len("failed:"):] if result.startswith("failed:") else tr(
            "This Krake cannot take dictated text yet.")
        self._notice(why + " " + tr("The text is on the clipboard."))

    def _notice(self, msg):
        threading.Thread(target=core.notify, args=(msg, "normal", 5000), daemon=True).start()

    # ------------------------------------------------------------------ pie menu
    def start_recording(self, duck_now=True) -> bool:
        """Start a take; duck_now=False leaves the other sound to the caller."""
        if not core.provider_key(self.cfg):
            self.set_status("error", tr("No API key — open Settings"))
            return False
        # Other programs' microphones (a meeting) go quiet first, before the
        # duck delay: no word of the take reaches them.
        core.reread_settings(self.cfg, core.LIVE_SETTINGS)
        kind = "assistant" if self._assistant is not None else "dictation"
        self._mute_take = mute.begin() if mute.wanted(self.cfg, kind) else None
        try:
            self.recorder.start()
        except Exception as e:
            core.log.exception("could not open the microphone")
            mute.end(self._mute_take)
            self.on_error(tr("Microphone: {err}", err=e))
            return False
        if duck_now:
            self._duck()
        self._end_live()
        try:
            self._live = core.live_take(self.recorder, self.cfg)
        except Exception:
            core.log.exception("could not decode during the take")
        self.set_status("recording", tr("Recording..."))
        return True

    def _end_live(self):
        """Stop decoding during the take; returns what did it, or None."""
        live, self._live = getattr(self, "_live", None), None
        return live

    def stop_and_transcribe(self):
        # Transcription takes a while, so it runs on a worker thread and the
        # status updates immediately from the main thread.
        self._release_t = time.monotonic()
        duck.stop_fade()                # a fade down still going stops here; back up after the trailing audio
        self.set_status("transcribing", tr("Transcribing..."))
        # Detach here, on the GUI thread: the take now belongs to the worker,
        # so pressing the hotkey again right away starts a fresh recording
        # instead of being swallowed by the worker's trailing buffer.
        take = self.recorder.detach()
        live = self._end_live()
        # The window that has the focus now is the one that gets the text.
        learn, self._learn_take = getattr(self, "_learn_take", False), False
        to_assistant, self._assistant_take = self._assistant_take, False
        muted, self._mute_take = self._mute_take, None
        threading.Thread(target=self._stop_and_transcribe_worker, args=(take, live, learn, to_assistant, muted),
                         daemon=True).start()

    def _discard_take(self):
        live = self._end_live()
        if live is not None:
            live.cancel()
        self.recorder.finish(self.recorder.detach())
        mute.end(self._mute_take)                # the others' microphones back at once
        self._mute_take = None
        self._restore_sound()
        if self._assistant is not None:          # a shortcut, Esc: the assistant key is done too
            self._assistant["over"] = True
            self._assistant_quiet()

    def _stop_and_transcribe_worker(self, take, live=None, learn=False, to_assistant=False, muted=None):
        # The window that has the focus now is the one that gets the text
        # (for the history), read while the trailing audio comes in.
        t = time.monotonic()
        if to_assistant:
            ctx = ("krake", tr("Assistant"))
        else:
            ctx = core.active_window() if history.enabled(self.cfg) else ("", "")
        # Short trailing buffer: PipeWire has ~50-100ms input latency and
        # people typically finish the last syllable *after* they release the
        # hotkey. Without this the last word tends to get clipped.
        time.sleep(max(0.0, TRAILING_S - (time.monotonic() - t)))
        audio = self.recorder.finish(take)
        mute.end(muted)                 # after the trailing audio: the others' microphones too
        self._restore_sound()           # after the trailing audio: the sound comes back now
        if audio is None:
            if live is not None:
                live.cancel()
            core.log.warning("no audio captured (mic delivered no frames)")
            self.bridge.error.emit(tr("No audio captured — check the microphone"))
            return
        secs = len(audio) / core.SAMPLE_RATE
        peak = int(np.abs(audio).max())
        t0 = time.monotonic()
        try:
            text = core.transcribe(audio, self.cfg, live=live, rules=not learn)
        except Exception as e:
            # A network error, HTTP 5xx or a recognizer that failed to load.
            # The recording is not kept anywhere (no recordings are).
            core.log.exception("transcribe failed: %.1fs audio, peak %d", secs, peak)
            self.bridge.error.emit(str(e))
            return
        core.log.info("transcribed %.1fs audio, peak %d, %d chars in %.2fs (%d pieces during the take)",
                      secs, peak, len(text or ""), time.monotonic() - t0, live.pieces if live else 0)
        if not text:
            # No notification: a dead microphone shows as a flat line in the pill.
            # Peak is out of 32768; a live mic with speech is in the thousands.
            if secs < TOO_SHORT_S:
                why = "too short"
            elif peak < SILENT_PEAK:
                why = "microphone was silent"
            else:
                why = "no speech recognised"
            core.log.info("nothing transcribed (%.1fs): %s", secs, why)
            if learn:
                self.bridge.learn.emit("", audio)       # the window opens anyway: type it
            else:
                self.bridge.transcribed.emit("")
            return
        if learn:
            self.bridge.learn.emit(text, audio)          # not typed: confirmed in learn.py first
            return
        # On one line: a line break would be an Enter in a console and send half a sentence.
        text = " ".join(text.split())
        self._last_audio = audio        # for the learn key (learn.py); in memory only, until the next one
        if to_assistant:
            self.bridge.assistant_text.emit(text)   # to Krake, never typed
        else:
            self.bridge.transcribed.emit(text)
        self._remember(text, secs, ctx)

    def _remember(self, text, secs, ctx):
        """Add the dictation to the history (worker thread; a full disk must
        not cost the dictation, which is already on its way)."""
        if not history.enabled(self.cfg):
            return
        try:
            history.add(self.cfg, history.make_entry(text, text, secs, *ctx, provider=self.cfg.get("provider", "")))
            self.bridge.history_changed.emit()
        except Exception:
            core.log.exception("could not write the history")

    def _on_history_changed(self):
        if self._history_win is not None and self._history_win.isVisible():
            self._history_win.refresh()

    # ------------------------------------------------------------------ learning words (learn.py)
    def _learn_window_open(self):
        win = getattr(self, "_learn_win", None)
        try:
            return win is not None and win.isVisible()
        except RuntimeError:                # closed: Qt has deleted it
            return False

    def on_learn(self, heard, audio):
        """The learn key: opens the learn window with the last dictation
        (heard, audio); a take with it while the window is open is one more
        test of the word."""
        import learn
        self.set_status("ready", tr("Ready"))
        win = getattr(self, "_learn_win", None)
        if win is not None:
            try:
                if win.isVisible():
                    win.add_take(heard, audio)
                    return
            except RuntimeError:            # closed: Qt has deleted it
                pass
        key = (getattr(self, "_learn_key_name", "") or "").upper().replace("_", " ")
        local = core.PROVIDERS.get(self.cfg.get("provider"), {}).get("is_local")
        win = learn.LearnWindow(heard, audio, key, self._learn_recognizer if local else None,
                                suggest=self._suggester())
        win.learned.connect(self.learn_word)
        self._learn_win = win
        win.open(self.pill.spot() if self.pill is not None else None)

    def _suggester(self):
        """suggest(selected, sentence) for the learn window: the words taught
        so far and, when the history is kept, the words dictated often."""
        import suggest
        terms = [w for w, _ in core.vocabulary_words(self.cfg.get("vocabulary", ""))]
        try:
            words = suggest.history_words(history.load(self.cfg)) if history.enabled(self.cfg) else []
        except Exception:       # noqa: BLE001 - suggestions without the history then
            core.log.exception("could not read the history for suggestions")
            words = []
        return lambda selected, sentence: suggest.suggestions(selected, sentence, terms=terms, history=words)

    def _learn_recognizer(self):
        """The learn window's own recognizer, which can prefer words (worker thread)."""
        import local_stt
        rec = local_stt.LocalRecognizer(core.use_local_model(self.cfg), biased=True)
        rec.wait_ready()
        return rec

    def learn_word(self, right, variants, bonus, takes):
        """Enter in the learn window: the word and its misheard spellings go
        under Names and terms, the preference its takes needed is kept, and
        the takes too if Settings > Privacy says so."""
        import learn
        self.cfg["vocabulary"] = core.learn_vocabulary(self.cfg.get("vocabulary", ""), right, variants)
        prefs = self.cfg.setdefault("hotword_bonus", {})
        changed = prefs.get(right) != bonus
        if bonus is None:
            prefs.pop(right, None)
        else:
            prefs[right] = bonus
        self._save_config()
        core.log.info("learned a phrase of %d words from %d takes: %d rules, preference %s",
                      len(right.split()), len(takes), len(variants), bonus if bonus is not None else "none")
        if int(self.cfg.get("word_samples_days", 0)) != 0:      # Settings > Privacy
            for audio in takes:
                if audio is None:
                    continue
                try:
                    learn.save_sample(right, audio)
                except OSError:
                    core.log.exception("could not keep the sample of a learned word")
        if changed:
            self._preload_local_if_needed()    # with or without beam search from now on

    # ------------------------------------------------------------------ last dictation, history
    def paste_last(self, refocus=False, text=None):
        """Insert the last dictation (or text) again. From the hotkey the
        cursor is already in place; from the tray menu or the history window
        (refocus) the program that had the focus before gets it back first."""
        text = self.last_text if text is None else text
        if not text:
            core.notify(tr("Nothing dictated yet"), timeout_ms=2500)
            return
        threading.Thread(target=self._insert_worker, args=(text, refocus), daemon=True).start()

    def _insert_worker(self, text, refocus):
        # From a menu the focus goes back to the program by itself as the menu closes.
        time.sleep(0.35 if refocus else 0.15)     # the paste key itself is still on its way up
        if self.cfg.get("trailing_space", True):
            text = core.with_trailing_space(text)
        core.type_text(text, "", self.cfg.get("output_method", "paste"))

    def copy_last(self, text=None):
        text = self.last_text if text is None else text
        if not text:
            core.notify(tr("Nothing dictated yet"), timeout_ms=2500)
            return
        QApplication.clipboard().setText(text)

    def open_history(self):
        if self._history_win is None:
            self._history_win = HistoryWindow(self)
        self._history_win.refresh()
        self._history_win.showNormal()
        self._history_win.raise_()
        self._history_win.activateWindow()

    def on_transcribed(self, text):
        if text:
            self.last_text = text
            method = self.cfg.get("output_method", "paste")
            out = core.with_trailing_space(text) if self.cfg.get("trailing_space", True) else text
            threading.Thread(target=self._type_out, args=(out, method, self._release_t), daemon=True).start()
            self.last.setPlainText(text)
        self.set_status("ready", tr("Ready"))

    @staticmethod
    def _type_out(text, method, released=None):
        core.type_text(text, "", method)
        if released is not None:
            core.log.info("text out %.2fs after the take ended", core.sent_at - released)

    def on_notify(self, msg, urgency, timeout_ms):
        if not self.tray:
            return
        icon = (QSystemTrayIcon.MessageIcon.Critical if urgency == "critical"
                else QSystemTrayIcon.MessageIcon.Information)
        self.tray.showMessage(core.APP_NAME, msg, icon, timeout_ms)

    def on_error(self, msg):
        self.set_status("error", tr("Error: {msg}", msg=msg[:80]))
        # The window is usually hidden in the tray, so the status label alone
        # means the dictation fails without anyone noticing.
        threading.Thread(target=core.notify, args=(msg[:200], "critical", 5000), daemon=True).start()

    def _select_local_model(self):
        """The local model this PC dictates with (both recognizers use it)."""
        if core.PROVIDERS.get(self.cfg.get("provider"), {}).get("is_local"):
            try:
                import local_stt
                local_stt.select(self.cfg.get("model", ""))
            except ImportError:
                pass

    def _copy_last_field(self):
        """The button below the last dictation: copies what the field shows now."""
        QApplication.clipboard().setText(self.last.toPlainText())
        self.copy_last_btn.setIcon(theme.icon("done"))
        self.copy_last_btn.setText(tr("Copied"))
        QTimer.singleShot(1500, lambda: (self.copy_last_btn.setIcon(theme.icon("copy")),
                                         self.copy_last_btn.setText(tr("Copy"))))

    def set_status(self, state, msg):
        fg = STATUS_COLOURS.get(state, theme.TEXT)
        self.status_label.set_status(msg, f"color: {fg}; background: transparent;")
        if self.status_card.property("state") != state:
            self.status_card.setProperty("state", state)          # the card's colours (theme)
            self.status_card.style().unpolish(self.status_card)
            self.status_card.style().polish(self.status_card)
        for i in range(self.key_caps.count()):
            cap = self.key_caps.itemAt(i).widget()
            if cap is not None:
                cap.set_pressed(state == "recording")
        if self.tray:
            self.tray.setToolTip(f"{core.APP_NAME} — {msg}")
        self._sync_capslock(state == "recording")
        if self.pill is not None:
            if state == "recording":
                self.pill.recording(learn=getattr(self, "_learn_take", False))
            else:
                {"transcribing": self.pill.busy}.get(state, self.pill.done)()

    def _make_pill(self):
        """The animated pill while dictating (overlay.py), where config "pill" says."""
        where = self.cfg.get("pill", "bottom")
        if self.pill is not None:
            self.pill.done()
            self.pill.deleteLater()
            self.pill = None
        if where in ("bottom", "top"):
            import overlay
            self.pill = overlay.DictationPill(lambda: self.recorder.level, where)

    def _sync_capslock(self, on):
        """With Caps Lock as a hotkey its state follows the recording: on while
        one runs, off otherwise (capslock.py). The work runs on one worker
        thread that keeps going until the wanted state stops changing."""
        if not core.IS_LINUX or "caps_lock" not in core.hotkeys(self.cfg):
            return
        with self._caps_lock:
            self._caps_want = on
            if self._caps_busy:
                return
            self._caps_busy = True

        def work():
            done = None
            while True:
                time.sleep(CAPS_SETTLE_S)     # the press that got us here reaches the X server first
                with self._caps_lock:
                    want = self._caps_want
                    if want == done:
                        self._caps_busy = False
                        return
                try:
                    if not capslock.sync(want):
                        core.log.warning("could not set Caps Lock %s", "on" if want else "off")
                except Exception:
                    core.log.exception("caps lock sync")
                done = want
        threading.Thread(target=work, name="caps-sync", daemon=True).start()

    def on_tray(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            if self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self.show_window()

    def show_window(self):
        if self.krake:
            # Under Krake, Murmel is its tray menu: no main window; Settings instead.
            self.open_settings()
            return
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def changeEvent(self, event):
        """Minimizing hides into the tray as well, so no taskbar entry stays."""
        super().changeEvent(event)
        if (event.type() == QEvent.Type.WindowStateChange and self.isMinimized()
                and self.hides_to_background()):
            QTimer.singleShot(0, self.hide)

    def _close_window(self):
        """The ✕ in the header: into the background like the title bar's close
        did; quits only where nothing could bring the window back."""
        if self.hides_to_background():
            self.hide()
        else:
            self.close()

    def hides_to_background(self):
        """Something brings the window back: its own tray icon, or Krake."""
        return self.krake or (self.tray is not None and self.tray.isVisible())

    def remote_command(self, command, reply=None):
        """A command from another program through the show socket: a second
        start sends "show", Krake's Murmel menu and Keys window the others.
        reply: the connection's Reply, for the commands that answer a line
        (KEY_COMMANDS)."""
        reply = reply or Reply()
        keys = {
            "reload-keys": lambda: (self.reload_keys(), reply.send("ok")),
            "pause-keys": lambda: (self._gate.pause(), core.log.info("keys paused for Krake"), reply.send("ok")),
            "resume-keys": lambda: (self._gate.resume(), core.log.info("keys resumed"), reply.send("ok")),
            "key-names": lambda: reply.send(json.dumps(keygate.key_names())),
            "record-key": lambda: self.record_key(reply),
        }
        if command in keys:
            keys[command]()
            return
        actions = {
            "show": self.show_window,
            "paste-last": lambda: self.paste_last(refocus=True),
            "copy-last": self.copy_last,
            "history": self.open_history,
            "settings": self.open_settings,
        }
        if command.startswith("room"):
            self.select_room(command[4:].strip())
            return
        action = actions.get(command)
        if action is None:
            core.log.warning("unknown command on the show socket: %r", command)
            return
        action()

    def record_key(self, reply):
        """Krake records one of Murmel's keys: the next key the listener sees,
        by name, answered on Krake's connection (keygate.py)."""
        session = object()
        self._record_session = session
        core.log.info("recording a key for Krake")
        self._gate.record(lambda answer: self.bridge.key_recorded.emit(reply, answer))
        # Krake hung up (its window closed): nobody to answer, keys back.
        reply.on_close(lambda: self._record_session is session and self._gate.stop_record())
        QTimer.singleShot(int(keygate.RECORD_MAX_S * 1000),
                          lambda: self._record_session is session and self._gate.stop_record(keygate.TIMEOUT))

    def _on_key_recorded(self, reply, answer):
        core.log.info("key recorded for Krake: %s", answer)
        reply.send(answer)

    def closeEvent(self, event):
        """Closing the window by hand (its X, Alt+F4) hides it into the tray:
        Brepper Dictate keeps listening for its key. The first time a notice
        says so. Quit in the tray menu, an update or the end of the session
        close it without being asked (not spontaneous) and quit for real, and
        so does closing without a tray icon, where nothing would bring the
        window back."""
        if event.spontaneous() and self.hides_to_background():
            event.ignore()
            self.hide()
            if self.krake:
                return
            if not self.cfg.get("tray_hint_shown"):
                self.cfg["tray_hint_shown"] = True
                self._save_config()
                core.notify(tr("Murmel keeps running in the background and still reacts to its key. "
                               "Its icon in the notification area brings the window back; Quit is in the "
                               "icon's menu."), timeout_ms=8000)
            return
        QApplication.quit()


SHOW_SERVER = "brepper-dictate-show"
# The show socket's commands for Krake's Keys window; each answers one line
# on its connection and closes it (Reply): "ok", the key names as JSON, or
# the recorded key's name, "cancel", "unknown" or "timeout".
KEY_COMMANDS = ("reload-keys", "pause-keys", "resume-keys", "key-names", "record-key")

# Krake: the workstation's tray menu, which can run Murmel as a systemd user
# service (murmel.service). It starts Murmel with --krake and switches it On
# (enabled) or Off (masked).
KRAKE_FLAG = "--krake"
KRAKE_SERVICE = "murmel.service"
KRAKE_RESTART_CODE = 75        # the service restarts Murmel on this exit code


def krake_state():
    """How Krake has Murmel switched: "on", "off", or None when Krake does
    not manage Murmel on this machine (no murmel.service)."""
    if not core.IS_LINUX or KRAKE_FLAG in sys.argv:
        return None
    try:
        r = subprocess.run(["systemctl", "--user", "is-enabled", KRAKE_SERVICE],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    state = r.stdout.strip()
    if state in ("masked", "masked-runtime"):
        return "off"
    if state in ("enabled", "enabled-runtime", "static", "indirect", "linked"):
        return "on"
    return None


def show_server_name():
    """One per user, so two people signed in on one PC each have their own."""
    import getpass
    try:
        user = getpass.getuser()
    except Exception:
        user = "user"
    return f"{SHOW_SERVER}-{user}"


def ask_running_to_show():
    """Started again while running (Start Menu, desktop icon): the running
    one shows its window. True when it got the message."""
    from PyQt6.QtNetwork import QLocalSocket
    sock = QLocalSocket()
    sock.connectToServer(show_server_name())
    if not sock.waitForConnected(500):
        return False
    sock.write(b"show")
    sock.flush()
    sock.waitForBytesWritten(500)
    sock.disconnectFromServer()
    return True


class Reply:
    """A show-socket connection that waits for an answer: one line, then
    Murmel closes it. Krake sends "<command>\\n" and reads until the close;
    a command that answers nothing leaves the connection to its sender."""

    def __init__(self, write=None):
        self._write = write
        self._closers = []
        self.answer = None

    def send(self, line):
        if self.answer is not None:
            return                       # one answer per connection
        self.answer = line
        if self._write is not None:
            self._write(line)

    def on_close(self, fn):
        self._closers.append(fn)

    def closed(self):
        closers, self._closers = self._closers, []
        for fn in closers:
            try:
                fn()
            except Exception:
                core.log.exception("show socket: on close")


def listen_for_show(win):
    """The other half of ask_running_to_show. Returns the server (keep it)."""
    from PyQt6.QtNetwork import QLocalServer
    server = QLocalServer(win)
    name = show_server_name()
    QLocalServer.removeServer(name)        # a socket file left by a crash (Linux, macOS)
    if not server.listen(name):
        core.log.warning("no show server: %s", server.errorString())
        return server

    # The connections still open, kept here until Qt has deleted them. Their
    # handlers below and the connection refer to each other; once
    # on_connection had returned, nothing else held them, and a garbage
    # collection (building the Settings dialog sets one off) freed the
    # handlers while Qt still had them connected: Krake closing the socket
    # then called freed code (SIGSEGV; the Settings window stayed black until
    # the crashed Murmel was gone). Held from here, they stay reachable.
    live = {}

    def on_connection():
        conn = server.nextPendingConnection()
        if conn is None:
            win.show_window()
            return
        key = id(conn)
        live[key] = conn
        conn.destroyed.connect(lambda *_: live.pop(key, None))    # not a closure over conn
        # "<command>\n", or plain "show" from an older second start.
        state = {"buf": b"", "done": False}

        def write(line):
            c = live.get(key)
            if c is None:
                return                   # gone already: Krake gave up waiting
            c.write(line.encode("utf-8") + b"\n")
            c.flush()
            c.disconnectFromServer()

        reply = Reply(write)

        def run():
            if state["done"]:
                return
            state["done"] = True
            command = state["buf"].decode("utf-8", "ignore").strip() or "show"
            # Not from inside the socket's signal: "settings" and "history"
            # run a dialog's event loop, in which the closed connection is
            # deleted (deleteLater) while Qt is still emitting its readyRead;
            # back from the dialog, Qt touched the freed socket (SIGSEGV).
            if command in KEY_COMMANDS:
                QTimer.singleShot(0, lambda: win.remote_command(command, reply))
            else:
                QTimer.singleShot(0, lambda: win.remote_command(command))

        def on_ready():
            state["buf"] += bytes(conn.readAll())
            if b"\n" in state["buf"]:
                run()

        conn.readyRead.connect(on_ready)
        conn.disconnected.connect(lambda: (on_ready(), run(), reply.closed()))
        conn.disconnected.connect(conn.deleteLater)

    server.newConnection.connect(on_connection)
    return server


_LOCK_FD = None


def acquire_single_instance_lock():
    """Hold an OS file lock for the lifetime of the process. The lock goes
    away with the process, so a crash never leaves a stale lock behind.
    Returns False if another Dictate holds it."""
    global _LOCK_FD
    core.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    lock_path = core.CONFIG_DIR / "dictate.lock"
    fd = open(lock_path, "w")
    try:
        import fcntl
        fcntl.flock(fd.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fd.close()
        return False
    _LOCK_FD = fd
    return True


_qt_translator = None


def install_qt_translation():
    """Qt's own words (Yes, No, Cancel, OK in message boxes) in the interface
    language, from the translations that ship with Qt."""
    global _qt_translator
    from PyQt6.QtCore import QLibraryInfo, QTranslator
    app = QApplication.instance()
    if app is None:
        return
    if _qt_translator is not None:
        app.removeTranslator(_qt_translator)
        _qt_translator = None
    if i18n.language() == "en":
        return
    t = QTranslator(app)
    if t.load(f"qtbase_{i18n.language()}", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(t)
        _qt_translator = t
    else:
        core.log.debug("no Qt translation for %s", i18n.language())


def main():
    # Let Ctrl+C in the terminal actually kill us — Qt's C++ event loop
    # otherwise never yields to Python's SIGINT handler.
    import signal
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    app = QApplication(sys.argv)
    app.setApplicationName("Dictate")
    theme.apply(app)
    app.setWindowIcon(make_app_icon())
    i18n.set_language(core.load_config().get("ui_language", "auto"))
    install_qt_translation()
    krake = krake_state()
    if krake == "off":
        # Off in Krake means off: no launcher starts it behind Krake's back.
        core.notify(tr("Murmel is switched off. Turn it on in Krake's Murmel menu."))
        sys.exit(0)
    if krake == "on":
        # The service is the one Murmel; start it if needed and show it.
        subprocess.run(["systemctl", "--user", "start", KRAKE_SERVICE], check=False)
        for _ in range(50):
            if ask_running_to_show():
                break
            time.sleep(0.2)
        sys.exit(0)
    if not acquire_single_instance_lock():
        if ask_running_to_show():
            sys.exit(0)
        if core.IS_LINUX:
            core.notify(tr("Murmel is already running"), urgency="low")
        else:
            QMessageBox.information(None, core.APP_NAME, tr("Murmel is already running."))
        sys.exit(0)
    core.setup_logging()
    core.log.info("started")
    has_tray = QSystemTrayIcon.isSystemTrayAvailable()
    app.setQuitOnLastWindowClosed(not has_tray and KRAKE_FLAG not in sys.argv)
    win = MainWindow()
    win._show_server = listen_for_show(win)
    if not win.krake and not starts_in_tray(sys.argv, win):
        win.show()
    code = app.exec()
    mute.stop()                     # a take still running: the others' microphones back
    duck.leave_room()               # out of a room's group, then the player and canceller go
    duck.wait()
    mute.wait()
    room.stop_player()
    echo.stop()                     # these also end with Murmel on their own, even after a crash
    sys.exit(code)


def starts_in_tray(argv, win) -> bool:
    """--tray (the login autostart): only the tray icon, no window and no
    taskbar entry. Not before setup is done, and never without a tray icon,
    where nothing would bring the window back."""
    return ("--tray" in argv and (win.tray is not None or win.krake)
            and bool(core.provider_key(win.cfg)))


if __name__ == "__main__":
    main()
