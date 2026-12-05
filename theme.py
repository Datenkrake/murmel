"""The look "Tinte" (ink): one dark scheme with a single signal-green accent.

The same colours as the Android app (ui/theme/Theme.kt there), so the phone
app, the bubble and this program look like one product. apply(app) sets the
Qt style, the palette, a style sheet and the heading font (Space Grotesk,
SIL Open Font License, in fonts/: fixed Regular, Medium and Bold cuts).

Every distance, size and corner of the windows comes from SPACE, TYPE and
RADIUS here; the windows set no colours or numbers of their own. The look
follows the picture at the top of the README (docs/make_hero.py): a dark
ground with two faint glows (ground), sections as rounded cards (Card),
small facts as chips, hotkeys drawn as keys (KeyCap).
"""
import sys
from pathlib import Path

from PyQt6.QtCore import QEvent, QObject, Qt
from PyQt6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PyQt6.QtWidgets import (QAbstractScrollArea, QAbstractSpinBox, QApplication, QComboBox, QDialog, QFrame,
                             QSizePolicy, QSlider, QWidget)

INK = "#10131C"           # ground
SURFACE = "#191D29"       # cards, fields
SURFACE_HIGH = "#232838"  # buttons, hovered rows
LINE = "#2A3040"
LINE_STRONG = "#3A4155"
TEXT = "#F3F4EE"
TEXT_MUTED = "#B4B9C6"
TEXT_FAINT = "#8A91A3"
SIGNAL = "#B8F25A"        # the accent
SIGNAL_BRIGHT = "#D3FA94"
SIGNAL_SOFT = "#2C3A1B"   # accent as a background on the dark ground
OK = "#7BE0A2"
WARN = "#F2C14E"
ERROR = "#FF8A80"
ERROR_SOFT = "#4A1F1C"
WARN_SOFT = "#3A3413"

# The ground and the cards as in the picture at the top of the README
# (docs/make_hero.py): a dark diagonal ground with two soft glows, cards a
# shade lighter with a hairline of white.
GROUND_FROM, GROUND_TO = INK, "#161A26"
GLOW_SIGNAL = (184, 242, 90, 26)      # SIGNAL, faint, up left
GLOW_BLUE = (122, 162, 255, 22)       # a cool one, down right
CARD_TOP, CARD_BOTTOM = "#1D2231", "#181C28"
HAIRLINE = "rgba(255, 255, 255, 20)"          # a card's edge
HAIRLINE_STRONG = "rgba(255, 255, 255, 31)"   # a chip's edge
WASH = "rgba(255, 255, 255, 15)"              # a chip's fill
KEY_TOP, KEY_BOTTOM, KEY_SHADOW = "#2E3446", "#232838", "#07090D"

HEADING_FAMILY = "Space Grotesk"
_heading = None


FONT_FILES = ("SpaceGrotesk-Regular.ttf", "SpaceGrotesk-Medium.ttf", "SpaceGrotesk-Bold.ttf")


def _font_files():
    """The heading font's files: fixed cuts (Regular, Medium, Bold) made from
    the variable font with fontTools' instancer. Qt took only the variable
    file's default, Light, so every heading was thin."""
    here = Path(__file__).resolve().parent
    for base in (here, Path(getattr(sys, "_MEIPASS", here))):
        files = [base / "fonts" / name for name in FONT_FILES if (base / "fonts" / name).is_file()]
        if files:
            return files
    return []


def heading_family() -> str:
    """The heading font's family name, or "" when the font file is missing."""
    global _heading
    # Loaded again when Qt lost the fonts: fonts added before the application
    # existed are gone once it starts, the family name would still be known.
    if _heading is None or (_heading and not QFontDatabase.styles(_heading)):
        _heading = ""
        for f in _font_files():
            fid = QFontDatabase.addApplicationFont(str(f))
            families = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
            if families and not _heading:
                _heading = families[0]
    return _heading


def heading_css(size_px: int, weight: int = 700) -> str:
    """Style-sheet declarations for a heading label."""
    family = heading_family()
    face = f"font-family: '{family}'; " if family else ""
    return f"{face}font-size: {size_px}px; font-weight: {weight}; color: {TEXT};"


def caption_css(colour: str = "") -> str:
    """A small line under or above something (hints, labels of a box)."""
    return f"color: {colour or TEXT_FAINT}; font-size: {TYPE['caption']}px;"


def note_css() -> str:
    """Explaining text under a choice."""
    return f"color: {TEXT_MUTED};"


def card_css(selector: str, background: str = "") -> str:
    """A panel that stands apart (the answer window, the main window's state)."""
    return (f"{selector} {{ background: {background or SURFACE}; border: 1px solid {LINE_STRONG};"
            f" border-radius: {RADIUS['panel']}px; }}")


def palette() -> QPalette:
    p = QPalette()
    roles = {
        QPalette.ColorRole.Window: INK,
        QPalette.ColorRole.WindowText: TEXT,
        QPalette.ColorRole.Base: SURFACE,
        QPalette.ColorRole.AlternateBase: SURFACE_HIGH,
        QPalette.ColorRole.Text: TEXT,
        QPalette.ColorRole.PlaceholderText: TEXT_FAINT,
        QPalette.ColorRole.Button: SURFACE_HIGH,
        QPalette.ColorRole.ButtonText: TEXT,
        QPalette.ColorRole.BrightText: SIGNAL,
        QPalette.ColorRole.Highlight: SIGNAL,
        QPalette.ColorRole.HighlightedText: INK,
        QPalette.ColorRole.Link: TEXT,
        QPalette.ColorRole.LinkVisited: TEXT,
        QPalette.ColorRole.ToolTipBase: SURFACE_HIGH,
        QPalette.ColorRole.ToolTipText: TEXT,
        QPalette.ColorRole.Light: LINE_STRONG,
        QPalette.ColorRole.Midlight: LINE,
        QPalette.ColorRole.Mid: LINE,
        QPalette.ColorRole.Dark: "#0B0D14",
        QPalette.ColorRole.Shadow: "#000000",
    }
    for role, colour in roles.items():
        p.setColor(role, QColor(colour))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor("#5E6577"))
    return p


# --- The grid -------------------------------------------------------------------
# Every distance is one of SPACE, every size one of TYPE, every corner one of
# RADIUS: the windows take them from here and set no numbers of their own.
SPACE = {"xs": 4, "s": 8, "m": 12, "l": 16, "xl": 24, "xxl": 32}
TYPE = {"caption": 12, "body": 13, "lead": 15, "title": 20, "display": 26}
RADIUS = {"field": 8, "panel": 16, "card": 18, "chip": 13}
CONTROL_HEIGHT = 34            # buttons and one-line fields; a pill's radius is half of it
DISABLED = "#5E6577"
HOVER_LINE = "#4A5269"
LINE_CONTROL = "#646B80"       # the edge of buttons and fields: 3.5:1 on the ground, so they read as controls

ICON_SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{w}" viewBox="0 0 {w} {w}">'
            '{body}</svg>')
ICONS = {
    "down": (12, '<path d="M2.5 4.5 L6 8 L9.5 4.5" fill="none" stroke="{c}" stroke-width="1.8" '
                 'stroke-linecap="round" stroke-linejoin="round"/>'),
    "up": (12, '<path d="M2.5 7.5 L6 4 L9.5 7.5" fill="none" stroke="{c}" stroke-width="1.8" '
               'stroke-linecap="round" stroke-linejoin="round"/>'),
    "check": (16, '<path d="M4 8.4 L6.8 11 L12 5.2" fill="none" stroke="{c}" stroke-width="2" '
                  'stroke-linecap="round" stroke-linejoin="round"/>'),
    "dot": (16, '<circle cx="8" cy="8" r="3.6" fill="{c}"/>'),
    "copy": (16, '<rect x="5.5" y="5.5" width="8" height="8" rx="2" fill="none" stroke="{c}" stroke-width="1.5"/>'
                 '<path d="M10.5 3.5 H4.5 a1.5 1.5 0 0 0 -1.5 1.5 V10.5" fill="none" stroke="{c}" stroke-width="1.5" '
                 'stroke-linecap="round"/>'),
    "done": (16, '<path d="M4 8.4 L6.8 11 L12 5.2" fill="none" stroke="{c}" stroke-width="2" '
                 'stroke-linecap="round" stroke-linejoin="round"/>'),
    # where a dictation in the history came from
    "pc": (16, '<rect x="2" y="3" width="12" height="8" rx="1.5" fill="none" stroke="{c}" stroke-width="1.5"/>'
               '<path d="M5.5 13.5 H10.5 M8 11 V13.5" fill="none" stroke="{c}" stroke-width="1.5" '
               'stroke-linecap="round"/>'),
    "phone": (16, '<rect x="4.5" y="1.5" width="7" height="13" rx="1.6" fill="none" stroke="{c}" '
                  'stroke-width="1.5"/><circle cx="8" cy="12" r="0.9" fill="{c}"/>'),
}


def icon(name: str, variant: str = ""):
    """One of ICONS as a QIcon (variant "", "-off" or "-ink")."""
    from PyQt6.QtGui import QIcon
    folder = arrow_dir()
    return QIcon(f"{folder}/{name}{variant}.svg") if folder else QIcon()


def arrow_dir() -> str:
    """The small pictures of the style sheet (arrows, the check mark, the
    radio dot) as SVG files: a style sheet can only show pictures from
    files. Written once into the cache folder."""
    import tempfile
    base = Path.home() / ".cache" / "dictate" / "theme"
    for folder in (base, Path(tempfile.gettempdir()) / "dictate-theme"):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for name, (w, body) in ICONS.items():
                for suffix, colour in (("", TEXT_MUTED), ("-off", DISABLED), ("-ink", INK)):
                    f = folder / f"{name}{suffix}.svg"
                    svg = ICON_SVG.format(w=w, body=body.format(c=colour))
                    if not f.exists() or f.read_text() != svg:
                        f.write_text(svg)
            return folder.as_posix()
        except OSError:
            continue
    return ""


def style_sheet() -> str:
    family = heading_family()
    heading = f"font-family: '{family}';" if family else ""
    icons = arrow_dir()
    sp, ty, r = SPACE, TYPE, RADIUS
    pill = CONTROL_HEIGHT // 2
    pad_v = (CONTROL_HEIGHT - 2 - 18) // 2          # 18: the line height of the button text
    return f"""
QToolTip {{ background: {SURFACE_HIGH}; color: {TEXT}; border: 1px solid {LINE_STRONG}; padding: {sp['xs']}px {sp['s']}px;
            border-radius: {r['field']}px; }}

/* Buttons: pills with a line, so they read as buttons; the default button of a window is the accent. */
QPushButton {{
    {heading} font-size: {ty['body']}px; font-weight: 500; min-height: 18px; padding: {pad_v}px {sp['l']}px;
    background: transparent; color: {TEXT}; border: 1px solid {LINE_CONTROL}; border-radius: {pill}px;
}}
QPushButton:hover {{ border-color: {TEXT_MUTED}; background: {SURFACE}; }}
QPushButton:pressed {{ background: {SURFACE_HIGH}; }}
QPushButton:focus {{ border: 2px solid {TEXT}; padding: {pad_v - 1}px {sp['l'] - 1}px; }}
QPushButton:default {{ background: {SIGNAL}; color: {INK}; border-color: {SIGNAL}; }}
QPushButton:default:hover {{ background: {SIGNAL_BRIGHT}; border-color: {SIGNAL_BRIGHT}; }}
QPushButton:default:focus {{ border: 2px solid {TEXT}; }}
QPushButton:disabled {{ background: transparent; color: {DISABLED}; border-color: {LINE}; }}
QPushButton#icon {{ min-width: 18px; padding: {pad_v}px {pad_v}px; }}
QPushButton#icon:focus {{ padding: {pad_v - 1}px {pad_v - 1}px; }}

/* Fields */
QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QComboBox, QKeySequenceEdit {{
    background: {SURFACE}; color: {TEXT}; border: 1px solid {LINE_CONTROL}; border-radius: {r['field']}px;
    padding: {sp['xs'] + 2}px {sp['s'] + 2}px;
    selection-background-color: {SIGNAL}; selection-color: {INK};
}}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QKeySequenceEdit {{ min-height: 20px; }}
QLineEdit:hover, QTextEdit:hover, QPlainTextEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {{
    border-color: {TEXT_FAINT};
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {{
    border-color: {TEXT};
}}
QLineEdit:disabled, QTextEdit:disabled, QPlainTextEdit:disabled, QSpinBox:disabled, QComboBox:disabled {{
    background: {INK}; color: {DISABLED}; border-color: {LINE}; border-style: dashed;
}}
QComboBox::drop-down {{ subcontrol-origin: padding; subcontrol-position: center right; border: 0; width: 28px; }}
QComboBox::down-arrow {{ image: url({icons}/down.svg); width: 12px; height: 12px; }}
QComboBox::down-arrow:disabled {{ image: url({icons}/down-off.svg); }}
QComboBox QAbstractItemView {{
    background: {SURFACE_HIGH}; color: {TEXT}; border: 1px solid {LINE_STRONG}; padding: {sp['xs']}px;
    selection-background-color: {LINE_STRONG}; selection-color: {TEXT}; outline: 0;
}}
QAbstractSpinBox {{ padding-right: 30px; }}
QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
    subcontrol-origin: border; width: 26px; border: 0; background: transparent;
}}
QAbstractSpinBox::up-button {{ subcontrol-position: top right; margin: 4px 4px 0 0; }}
QAbstractSpinBox::down-button {{ subcontrol-position: bottom right; margin: 0 4px 4px 0; }}
QAbstractSpinBox::up-button:hover, QAbstractSpinBox::down-button:hover {{ background: {SURFACE_HIGH}; border-radius: 4px; }}
QAbstractSpinBox::up-arrow {{ image: url({icons}/up.svg); width: 10px; height: 10px; }}
QAbstractSpinBox::down-arrow {{ image: url({icons}/down.svg); width: 10px; height: 10px; }}
QAbstractSpinBox::up-arrow:disabled, QAbstractSpinBox::up-arrow:off {{ image: url({icons}/up-off.svg); }}
QAbstractSpinBox::down-arrow:disabled, QAbstractSpinBox::down-arrow:off {{ image: url({icons}/down-off.svg); }}

/* Check boxes and radio buttons: neutral, with a mark; the focus is a ring in the text colour. */
QCheckBox, QRadioButton {{ spacing: {sp['s'] + 2}px; padding: 2px 0; }}
QCheckBox:focus, QRadioButton:focus {{ color: {TEXT}; }}
QCheckBox::indicator, QRadioButton::indicator {{
    width: 16px; height: 16px; background: {SURFACE}; border: 1.5px solid {TEXT_FAINT};
}}
QCheckBox::indicator {{ border-radius: 5px; }}
QRadioButton::indicator {{ border-radius: 9px; }}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{ border-color: {TEXT}; }}
QCheckBox::indicator:focus, QRadioButton::indicator:focus {{ border: 2px solid {TEXT}; }}
QCheckBox::indicator:checked {{ background: {TEXT}; border-color: {TEXT}; image: url({icons}/check-ink.svg); }}
QRadioButton::indicator:checked {{ background: {SURFACE}; border-color: {TEXT}; image: url({icons}/dot.svg); }}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {{ border-color: {LINE_STRONG}; background: {INK}; }}
QCheckBox:disabled, QRadioButton:disabled {{ color: {DISABLED}; }}

/* Pages that scroll, and what lies on the ground: see through, so the ground shows. */
QScrollArea {{ background: transparent; border: 0; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollArea > QWidget#qt_scrollarea_viewport {{ background: transparent; }}
QStackedWidget {{ background: transparent; }}

/* Tabs: chips in a row, the chosen one lit like the chips of the README picture. */
QTabWidget::pane {{ border: 0; background: transparent; padding-top: {sp['m']}px; }}
QTabWidget::tab-bar {{ left: 0; }}
QTabBar {{ background: transparent; }}
QTabBar::tab {{
    {heading} font-size: {ty['body']}px; font-weight: 500; background: transparent; color: {TEXT_FAINT};
    padding: {sp['xs'] + 2}px {sp['l']}px; margin-right: {sp['xs'] + 2}px;
    border: 1px solid transparent; border-radius: {r['chip'] + 2}px;
}}
QTabBar::tab:hover {{ color: {TEXT}; background: {WASH}; }}
QTabBar::tab:selected {{ color: {TEXT}; background: {WASH}; border-color: {HAIRLINE_STRONG}; }}
QTabBar::tab:focus {{ color: {TEXT}; border-color: {TEXT_MUTED}; }}

/* Cards: a shade lighter than the ground, a hairline of white, round corners. */
QFrame#card {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {CARD_TOP}, stop:1 {CARD_BOTTOM});
    border: 1px solid {HAIRLINE}; border-radius: {r['card']}px;
}}
QFrame#card[state="recording"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #26321B, stop:1 #1D2616);
    border-color: {SIGNAL};
}}
QFrame#card[state="transcribing"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #2B2919, stop:1 #222016);
    border-color: rgba(242, 193, 78, 130);
}}
QFrame#card[state="error"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #2E1C20, stop:1 #24171B);
    border-color: rgba(255, 138, 128, 130);
}}
QTextEdit#cardText, QPlainTextEdit#cardText {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {CARD_TOP}, stop:1 {CARD_BOTTOM});
    border: 1px solid {HAIRLINE}; border-radius: {r['panel']}px; padding: 0;
    font-size: {ty['lead']}px; color: {TEXT};
}}
QTextEdit#cardText:hover, QPlainTextEdit#cardText:hover {{ border-color: {HAIRLINE_STRONG}; }}
QTextEdit#cardText:focus, QPlainTextEdit#cardText:focus {{ border-color: {TEXT_FAINT}; }}
QTextEdit#cardText QScrollBar:vertical, QPlainTextEdit#cardText QScrollBar:vertical {{ margin: {sp['m']}px 4px {sp['m']}px 0; }}
QFrame#option {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {CARD_TOP}, stop:1 {CARD_BOTTOM});
    border: 1px solid {HAIRLINE}; border-radius: {r['panel']}px;
}}
QFrame#option:hover {{ border-color: {HAIRLINE_STRONG}; }}
QFrame#option[chosen="true"] {{ border-color: rgba(184, 242, 90, 150); }}
QLabel#cardTitle {{ {heading} font-size: {ty['lead']}px; font-weight: 600; color: {TEXT}; }}
QLabel#cardNote {{ color: {TEXT_MUTED}; }}
QLabel#formLabel {{ color: {TEXT_MUTED}; }}
QLabel#overline {{ color: {TEXT_FAINT}; font-size: {ty['caption']}px; font-weight: 600; letter-spacing: 1px; }}
QLabel#chip {{
    background: {WASH}; border: 1px solid {HAIRLINE_STRONG}; border-radius: {r['chip']}px;
    color: {TEXT_MUTED}; font-size: {ty['caption']}px; padding: {sp['xs']}px {sp['m']}px;
}}
QLabel#statValue {{ {heading} font-size: {ty['display']}px; font-weight: 700; color: {TEXT}; }}
QLabel#statLabel {{ color: {TEXT_FAINT}; font-size: {ty['caption']}px; }}
QPushButton#ghost {{ border-color: transparent; background: transparent; color: {TEXT_MUTED}; }}
QPushButton#ghost:hover {{ background: {WASH}; color: {TEXT}; border-color: {HAIRLINE_STRONG}; }}
QPushButton#ghost:focus {{ border: 2px solid {TEXT}; }}
QGroupBox {{
    {heading} font-weight: 600; border: 0; border-top: 1px solid {LINE};
    margin-top: {sp['l']}px; padding-top: {sp['l']}px; background: transparent;
}}
QGroupBox::title {{ subcontrol-origin: margin; left: 0; padding: 0; color: {TEXT}; }}
QFrame#step {{ background: transparent; border: 0; border-top: 1px solid {LINE}; border-radius: 0; }}

QHeaderView::section {{
    background: transparent; color: {TEXT_FAINT}; border: 0; border-bottom: 1px solid {LINE};
    padding: {sp['s']}px {sp['s']}px; font-size: {ty['caption']}px;
}}
QTableWidget, QTableView, QListWidget, QTreeView {{
    background: transparent; alternate-background-color: {SURFACE}; color: {TEXT};
    border: 0; border-top: 1px solid {LINE}; gridline-color: {LINE};
    selection-background-color: {SURFACE_HIGH}; selection-color: {TEXT}; outline: 0;
}}
QTableWidget#cardTable {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {CARD_TOP}, stop:1 {CARD_BOTTOM});
    border: 1px solid {HAIRLINE}; border-radius: {r['card']}px; padding: {sp['xs']}px {sp['s']}px;
}}
QTableWidget#cardTable::item {{ padding: 0 {sp['s']}px; border-bottom: 1px solid {LINE}; }}
QTableWidget#cardTable::item:selected {{ background: {SURFACE_HIGH}; color: {TEXT}; }}
QMenu {{ background: {SURFACE_HIGH}; color: {TEXT}; border: 1px solid {LINE_STRONG}; padding: {sp['xs']}px;
         border-radius: {r['field']}px; }}
QMenu::item {{ padding: {sp['s'] - 2}px {sp['xl']}px; border-radius: 6px; }}
QMenu::item:selected {{ background: {LINE_STRONG}; color: {TEXT}; }}
QMenu::separator {{ height: 1px; background: {LINE}; margin: {sp['xs']}px {sp['s']}px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {LINE_STRONG}; border-radius: 3px; min-height: 28px; }}
QScrollBar::handle:vertical:hover {{ background: {HOVER_LINE}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {LINE_STRONG}; border-radius: 3px; min-width: 28px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QProgressBar {{ background: {SURFACE_HIGH}; border: 0; border-radius: 3px; max-height: 6px; text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {TEXT}; border-radius: 3px; }}
QSlider::groove:horizontal {{ height: 4px; background: {SURFACE_HIGH}; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {TEXT_MUTED}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 16px; margin: -6px 0; border-radius: 8px; background: {TEXT}; }}
"""


# --- Pieces the windows are built from ---------------------------------------------

class _Ground(QObject):
    """Paints the README picture's ground under a window: a diagonal from INK
    to a bluer shade, a faint green glow up left and a cool one down right.
    Painted only when Qt paints the window anyway; nothing runs while idle."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Paint:
            try:
                paint_ground(obj, event.rect())
            except Exception as e:  # noqa: BLE001 — an exception here would end the program (PyQt6)
                print(f"ground: {e}", file=sys.stderr)
        return False


def paint_ground(widget, clip=None) -> None:
    from PyQt6.QtCore import QPointF
    from PyQt6.QtGui import QLinearGradient, QPainter, QRadialGradient
    w, h = widget.width(), widget.height()
    p = QPainter(widget)
    if clip is not None:
        p.setClipRect(clip)
    radius = getattr(widget, "_rounded", 0)     # a window without a title bar (frameless)
    if radius:
        from PyQt6.QtCore import QRectF
        from PyQt6.QtGui import QPainterPath
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(widget.rect()).adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)
        p.setClipPath(shape, Qt.ClipOperation.IntersectClip)
    line = QLinearGradient(0, 0, w, h)
    line.setColorAt(0, QColor(GROUND_FROM))
    line.setColorAt(1, QColor(GROUND_TO))
    p.fillRect(widget.rect(), line)
    for (x, y, radius), rgba in (((0.25 * w, 0.18 * h, 0.7 * max(w, h)), GLOW_SIGNAL),
                                 ((0.95 * w, 1.0 * h, 0.8 * max(w, h)), GLOW_BLUE)):
        glow = QRadialGradient(QPointF(x, y), radius)
        c = QColor(*rgba)
        glow.setColorAt(0, c)
        c.setAlpha(rgba[3] // 3)          # a soft falloff, as a blur would give
        glow.setColorAt(0.45, c)
        c.setAlpha(0)
        glow.setColorAt(1, c)
        p.fillRect(widget.rect(), glow)
    if radius:
        p.setClipping(False)
        p.setPen(QColor(LINE_STRONG))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(shape)
    p.end()


EDGE_GRAB = 7     # px at a frameless window's edge that resize it


_EDGE_CURSORS = {
    Qt.Edge.LeftEdge: Qt.CursorShape.SizeHorCursor, Qt.Edge.RightEdge: Qt.CursorShape.SizeHorCursor,
    Qt.Edge.TopEdge: Qt.CursorShape.SizeVerCursor, Qt.Edge.BottomEdge: Qt.CursorShape.SizeVerCursor,
    Qt.Edge.LeftEdge | Qt.Edge.TopEdge: Qt.CursorShape.SizeFDiagCursor,
    Qt.Edge.RightEdge | Qt.Edge.BottomEdge: Qt.CursorShape.SizeFDiagCursor,
    Qt.Edge.RightEdge | Qt.Edge.TopEdge: Qt.CursorShape.SizeBDiagCursor,
    Qt.Edge.LeftEdge | Qt.Edge.BottomEdge: Qt.CursorShape.SizeBDiagCursor,
}


class _Frameless(QObject):
    """A window without a title bar: dragged by any spot that is not a
    control, resized at its edges (the window manager does both)."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def _edges(self, pos):
        w, h, g = self.window.width(), self.window.height(), EDGE_GRAB
        edges = Qt.Edge(0)
        if pos.x() < g:
            edges |= Qt.Edge.LeftEdge
        elif pos.x() > w - g:
            edges |= Qt.Edge.RightEdge
        if pos.y() < g:
            edges |= Qt.Edge.TopEdge
        elif pos.y() > h - g:
            edges |= Qt.Edge.BottomEdge
        return edges

    def eventFilter(self, obj, event):
        t = event.type()
        if t not in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove, QEvent.Type.Leave):
            return False
        if t == QEvent.Type.Leave:
            self.window.unsetCursor()
            return False
        pos = obj.mapTo(self.window, event.position().toPoint()) if obj is not self.window \
            else event.position().toPoint()
        edges = self._edges(pos)
        if t == QEvent.Type.MouseMove:
            if event.buttons() == Qt.MouseButton.NoButton:
                cursor = _EDGE_CURSORS.get(edges)
                self.window.setCursor(cursor) if cursor else self.window.unsetCursor()
            return False
        if event.button() != Qt.MouseButton.LeftButton or self.window.windowHandle() is None:
            return False
        if edges:
            self.window.windowHandle().startSystemResize(edges)
        else:
            self.window.windowHandle().startSystemMove()
        return True


def frameless(window, radius=14) -> None:
    """No title bar: rounded corners, a thin edge, dragged anywhere a click
    is not taken by a control, resized at the edges. The window needs a way to
    close itself (a button of its own)."""
    window.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
    window.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
    window._rounded = radius
    window._frameless = _Frameless(window)
    for w in (window, getattr(window, "centralWidget", lambda: None)()):
        if w is not None:
            w.setMouseTracking(True)
            w.installEventFilter(window._frameless)
    ground(window)


def ground(widget) -> None:
    """Give a window the ground of the README picture (once)."""
    if getattr(widget, "_ground", None) is None:
        widget._ground = _Ground(widget)
        widget.installEventFilter(widget._ground)
        widget.update()


def _plain_layout(layout, spacing=None):
    layout.setContentsMargins(0, 0, 0, 0)
    if spacing is not None:
        layout.setSpacing(spacing)
    return layout


class Card(QFrame):
    """A rounded panel a shade lighter than the ground; body is its layout.
    With a title (and a note under it) it reads as one section."""

    def __init__(self, title: str = "", note: str = "", parent=None, pad: str = "l"):
        from PyQt6.QtWidgets import QVBoxLayout
        super().__init__(parent)
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        p = SPACE[pad] + SPACE["xs"]
        self.body.setContentsMargins(p, SPACE[pad], p, p)
        self.body.setSpacing(SPACE["m"])
        self.title = self.note = None
        if title:
            self.title = label(title, "cardTitle")
            self.body.addWidget(self.title)
        if note:
            self.note = label(note, "cardNote", wrap=True)
            self.body.addWidget(self.note)
            if self.title is not None:
                self.body.insertSpacing(1, -SPACE["xs"])


def label(text: str, name: str = "", wrap: bool = False):
    """A QLabel with one of the style sheet's names (cardTitle, cardNote,
    overline, chip, statValue, statLabel, formLabel)."""
    from PyQt6.QtWidgets import QLabel
    lbl = QLabel(text)
    if name:
        lbl.setObjectName(name)
    lbl.setWordWrap(wrap)
    return lbl


def form_layout():
    """A form for a card: labels muted on the left, fields growing."""
    from PyQt6.QtWidgets import QFormLayout
    f = QFormLayout()
    f.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    f.setHorizontalSpacing(SPACE["l"])
    f.setVerticalSpacing(SPACE["m"] - 2)
    f.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    return f


def mute_form_labels(form) -> None:
    """The text labels of a form's rows, muted (formLabel)."""
    from PyQt6.QtWidgets import QFormLayout, QLabel
    for row in range(form.rowCount()):
        item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
        w = item.widget() if item is not None else None
        if isinstance(w, QLabel) and not w.objectName():
            w.setObjectName("formLabel")


def align_forms(forms) -> None:
    """The label columns of forms in cards one under the other, equally wide."""
    from PyQt6.QtWidgets import QFormLayout
    labels = []
    for form in forms:
        for row in range(form.rowCount()):
            item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
            if item is not None and item.widget() is not None:
                labels.append(item.widget())
    width = max((w.sizeHint().width() for w in labels), default=0)
    for w in labels:
        w.setMinimumWidth(width)


class KeyCap(QWidget):
    """A key as in the README picture: a rounded cap with a dark edge below,
    pressed down a little while it is held (set_pressed)."""
    DROP = 5

    def __init__(self, text: str = "", parent=None, size: int = TYPE["lead"]):
        super().__init__(parent)
        self._text, self._pressed, self._size = text, False, size
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def _font(self) -> QFont:
        f = QFont(self.font())
        if heading_family():
            f.setFamily(heading_family())
        f.setPixelSize(self._size)
        f.setWeight(QFont.Weight.DemiBold)
        return f

    def sizeHint(self):
        from PyQt6.QtCore import QSize
        from PyQt6.QtGui import QFontMetrics
        m = QFontMetrics(self._font())
        h = m.height() + 2 * SPACE["m"] + 4
        return QSize(max(h + 6, m.horizontalAdvance(self._text) + 2 * SPACE["l"] + 4), h + self.DROP)

    def text(self) -> str:
        return self._text

    def setText(self, text: str) -> None:
        if text != self._text:
            self._text = text
            self.updateGeometry()
            self.update()

    def set_pressed(self, on: bool) -> None:
        if on != self._pressed:
            self._pressed = on
            self.update()

    def paintEvent(self, event):
        from PyQt6.QtCore import QRectF
        from PyQt6.QtGui import QLinearGradient, QPainter, QPen
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height() - self.DROP
        radius = min(12.0, h / 4)
        p.setPen(Qt.PenStyle.NoPen)
        shadow = QColor(KEY_SHADOW)
        shadow.setAlpha(180)
        p.setBrush(shadow)
        p.drawRoundedRect(QRectF(0.5, self.DROP, w - 1, h - 0.5), radius, radius)
        top = self.DROP - 1 if self._pressed else 0
        cap = QRectF(0.5, top + 0.5, w - 1, h - 1)
        fill = QLinearGradient(0, top, 0, top + h)
        fill.setColorAt(0, QColor(KEY_TOP))
        fill.setColorAt(1, QColor(KEY_BOTTOM))
        p.setBrush(fill)
        edge = QColor(SIGNAL if self._pressed else "#ffffff")
        edge.setAlpha(150 if self._pressed else 26)
        p.setPen(QPen(edge, 1))
        p.drawRoundedRect(cap, radius, radius)
        p.setFont(self._font())
        p.setPen(QColor(SIGNAL_BRIGHT if self._pressed else TEXT))
        p.drawText(cap, Qt.AlignmentFlag.AlignCenter, self._text)
        p.end()


def apply(app) -> None:
    """Give the whole application the Tinte look."""
    app.setStyle("Fusion")
    app.setPalette(palette())
    font = app.font()
    if font.pointSizeF() < 10:
        font.setPointSizeF(10)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    app.setFont(font)
    app.setStyleSheet(style_sheet())
    grow_dialogs(app)
    calm_wheel(app)
    if sys.platform == "win32":
        dark_title_bars(app)


class _GrowDialogs(QObject):
    """A dialog sized before its style sheet was applied can open smaller
    than its content then wants (the fields and pills are taller): on its
    first showing it grows to what its layout asks for, never shrinks."""

    def eventFilter(self, obj, event):
        try:
            if (event.type() == QEvent.Type.Show and isinstance(obj, QDialog) and obj.isWindow()
                    and not obj.property("_grown")):
                obj.setProperty("_grown", True)
                if not obj.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground):
                    ground(obj)
                want = obj.sizeHint()
                if want.height() > obj.height() or want.width() > obj.width():
                    obj.resize(max(obj.width(), want.width()), max(obj.height(), want.height()))
        except Exception as e:  # noqa: BLE001 — an exception here would end the program (PyQt6)
            print(f"grow dialog: {e}", file=sys.stderr)
        return False


class _CalmWheel(QObject):
    """The mouse wheel over a drop-down, a number field or a slider scrolls
    the page, unless that control was clicked first: scrolling down a page of
    settings must not change them on the way."""
    KINDS = (QComboBox, QAbstractSpinBox, QSlider)

    def eventFilter(self, obj, event):
        try:
            if isinstance(obj, self.KINDS):
                if event.type() == QEvent.Type.Polish:
                    obj.setFocusPolicy(Qt.FocusPolicy.StrongFocus)     # the wheel no longer gives the focus
                elif event.type() == QEvent.Type.Wheel and not obj.hasFocus():
                    area = obj.parentWidget()
                    while area is not None and not isinstance(area, QAbstractScrollArea):
                        area = area.parentWidget()
                    if area is not None:
                        QApplication.sendEvent(area.verticalScrollBar(), event)
                    return True
        except Exception as e:  # noqa: BLE001 — an exception here would end the program (PyQt6)
            print(f"calm wheel: {e}", file=sys.stderr)
        return False


def calm_wheel(app) -> None:
    app._calm_wheel = _CalmWheel(app)
    app.installEventFilter(app._calm_wheel)


def grow_dialogs(app) -> None:
    app._grow_dialogs = _GrowDialogs(app)
    app.installEventFilter(app._grow_dialogs)


# Windows draws the title bar of every window itself, light unless the user
# set Windows to dark. Dictate is dark either way, so every window of it asks
# the Desktop Window Manager for a dark bar (Windows 10 20H1 on; 19 is the
# number before that) in the ground's colour (Windows 11 on; older ones
# ignore those three).
DWMWA_DARK_MODE = (20, 19)
DWMWA_COLOURS = ((34, LINE), (35, INK), (36, TEXT))     # border, caption, caption text


def colorref(colour: str) -> int:
    """'#RRGGBB' as Windows' COLORREF, 0x00BBGGRR."""
    c = QColor(colour)
    return c.red() | c.green() << 8 | c.blue() << 16


def dark_title_bar(hwnd: int, set_attribute=None) -> bool:
    """Ask Windows for the dark title bar on window hwnd; False where it
    refused the dark mode."""
    if set_attribute is None:
        set_attribute = _dwm_set_attribute
    dark = any(set_attribute(hwnd, attr, 1) for attr in DWMWA_DARK_MODE)
    for attr, colour in DWMWA_COLOURS:
        set_attribute(hwnd, attr, colorref(colour))
    return dark


def _dwm_set_attribute(hwnd: int, attr: int, value: int) -> bool:
    import ctypes
    from ctypes import wintypes
    fn = ctypes.windll.dwmapi.DwmSetWindowAttribute
    fn.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
    v = wintypes.DWORD(value)
    return fn(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v)) == 0


class _DarkTitleBars(QObject):
    """Gives each window the dark bar when Qt shows it."""

    def __init__(self, parent, set_attribute=None):
        super().__init__(parent)
        self.set_attribute = set_attribute

    def eventFilter(self, obj, event):
        # On Show the window exists but is not on screen yet, so the bar is
        # dark from the first frame. Only made ones: winId() on another would
        # make a window (Qt also says WinIdChange while taking one down).
        if event.type() == QEvent.Type.Show and isinstance(obj, QWidget) and obj.isWindow() \
                and obj.testAttribute(Qt.WidgetAttribute.WA_WState_Created):
            try:
                dark_title_bar(int(obj.winId()), self.set_attribute)
            except Exception as e:      # in a filter it would end the program; a light bar is fine
                print(f"dark title bar: {e!r}", file=sys.stderr)
        return False


def dark_title_bars(app, set_attribute=None):
    """Every window of app, now and later, with the dark title bar; only on
    Windows' own platform (not offscreen, where there are no title bars)."""
    if set_attribute is None and app.platformName() != "windows":
        return None
    if getattr(app, "_dark_title_bars", None) is None:
        app._dark_title_bars = _DarkTitleBars(app, set_attribute)
        app.installEventFilter(app._dark_title_bars)
    return app._dark_title_bars
