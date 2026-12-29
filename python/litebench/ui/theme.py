"""Colors, fonts, icons and the style sheet. The look is the one of the web version: a black bar, stone, and one brick red."""
from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer

from ..core.i18n import DATA

FAMILY = 'Schibsted Grotesk'
MONO = 'Consolas'
BAR_INK, BAR_MUTE = '#f6f3ee', '#b9b2a8'        # text on the black bar, the same in both themes

LIGHT = dict(rail='#d9d5ce', stone='#e7e4df', panel='#ffffff', soft='#f4f2ee', ink='#14120f', mute='#655f57', line='#cfcac2', brick='#b8321a', on_brick='#ffffff',
             bar='#14120f', pick='#f6ddd6', string='#2d6a3a', number='#7a4a00', blue='#1f6b9e', ochre='#a8740b', leaf='#3a7a4c', plum='#7b4b9c')
DARK = dict(rail='#2e2a26', stone='#171513', panel='#211e1b', soft='#2a2622', ink='#f1ede6', mute='#a9a197', line='#3d3832', brick='#e8664b', on_brick='#171513',
            bar='#0b0a09', pick='#4a2a21', string='#8cc795', number='#e0b063', blue='#6cb2e0', ochre='#e0b04a', leaf='#83c394', plum='#bf94dd')
colors = dict(LIGHT)
dark = False

_ICONS = {
    'search': "<circle cx='7' cy='7' r='4.5'/><path d='M10.5 10.5 14 14'/>",
    'undo': "<path d='M5.5 3 2.500 6l3 3M2.500 6H10a3.500 3.500 0 0 1 0 7H7'/>",
    'redo': "<path d='m10.500 3 3 3-3 3M13.500 6H6a3.500 3.500 0 0 0 0 7h3'/>",
    'moon': "<path d='M13.500 9.800A6 6 0 0 1 6.200 2.500a6 6 0 1 0 7.300 7.300Z'/>",
    'sun': "<circle cx='8' cy='8' r='2.800'/><path d='M8 1.500v1.200M8 13.300v1.200M1.500 8h1.200M13.300 8h1.200M3.400 3.400l.900.900M11.700 11.700l.900.900M12.600 3.400l-.900.900M4.300 11.700l-.900.900'/>",
    'panel': "<rect x='2' y='3' width='12' height='10' rx='1.500'/><path d='M10 3v10'/>",
    'chevron': "<path d='m4.500 6.500 3.500 3.500 3.500-3.500'/>",
    'up': "<path d='m4.500 9.500 3.500-3.500 3.500 3.500'/>",
    'right': "<path d='m6.500 4.500 3.500 3.500-3.500 3.500'/>",
    'close': "<path d='M4 4l8 8M12 4l-8 8'/>",
    'minimize': "<path d='M3.500 8h9'/>",
    'maximize': "<rect x='3.500' y='3.500' width='9' height='9'/>",
    'restore': "<path d='M5.500 5.500v-2h7v7h-2'/><rect x='3.500' y='5.500' width='7' height='7'/>",
    'chart': "<path d='M3.500 13V8M8 13V3M12.500 13V6'/>",
    'check': "<path d='m3.500 8.500 3 3 6-7'/>",
    'home': "<path d='M2.500 7.500 8 2.800l5.500 4.700M4 6.500v6.700h8V6.500M6.800 13.200V9.500h2.400v3.700'/>",
    'structure': "<rect x='6' y='2' width='4' height='3.200' rx='.8'/><rect x='2' y='10.800' width='4' height='3.200' rx='.8'/><rect x='10' y='10.800' width='4' height='3.200' rx='.8'/><path d='M8 5.200V8M4 10.800V8h8v2.800'/>",
    'table': "<rect x='2' y='3' width='12' height='10' rx='1.200'/><path d='M2 6.500h12M6.500 6.500V13M2 9.800h12'/>",
    'sql': "<rect x='2' y='2.800' width='12' height='10.400' rx='1.200'/><path d='m4.800 6 2 2-2 2M8.500 10h3'/>",
    'diagram': "<rect x='2' y='2.500' width='5' height='4' rx='.8'/><rect x='9' y='9.500' width='5' height='4' rx='.8'/><path d='M4.500 6.500v3a2 2 0 0 0 2 2H9'/>",
    'ask': "<path d='M2.500 3h11v7.500H8L5 13.200V10.500H2.500Z'/><path d='M5.500 5.800h5M5.500 7.900h3'/>",
    'steps': "<path d='M2 13h3.500V9.500H9V6h3.500V2.800H14'/>",
    'review': "<path d='M5 3H3.500v10.500h9V3H11'/><rect x='5.500' y='1.800' width='5' height='2.400' rx='.8'/><path d='m5.800 9 1.600 1.600 3-3.300'/>",
    'quality': "<path d='M8 1.800 13 3.700v4c0 3-2 5.300-5 6.500-3-1.200-5-3.500-5-6.500v-4Z'/><path d='m5.800 8 1.600 1.600 2.900-3.200'/>",
    'compare': "<rect x='2' y='3' width='4.500' height='10' rx='.8'/><rect x='9.500' y='3' width='4.500' height='10' rx='.8'/><path d='M8 1.800v12.400'/>",
    'practice': "<path d='M8 3.500 1.800 6.300 8 9.100l6.200-2.800ZM4.300 7.600v3.300c1 1 2.300 1.500 3.700 1.500s2.700-.5 3.700-1.500V7.600'/>",
    'builder': "<path d='M2 4h12M4 8h8M6 12h4'/>",
    'samples': "<rect x='2.500' y='2.500' width='11' height='11' rx='2'/><path d='M5.700 5.700h.01M10.300 5.700h.01M8 8h.01M5.700 10.300h.01M10.300 10.300h.01'/>",
    'docs': "<path d='M4 1.800h5.500L12.500 5v9.200H4ZM9.300 1.800V5.200h3.200M6.200 8.300h4M6.200 11h4'/>",
    'functions': "<path d='M10.500 2.500c-2-.3-2.700.6-3 2.500L6.300 11c-.3 1.900-1 2.800-3 2.500M4.500 6.500h5.200'/>",
    'settings': "<path d='M2 4.500h6M11.500 4.500H14M2 11.500h2.500M8 11.500h6'/><circle cx='9.700' cy='4.500' r='1.700'/><circle cx='6.200' cy='11.500' r='1.700'/>",
    'plus': "<path d='M8 3v10M3 8h10'/>",
    'minus': "<path d='M3 8h10'/>",
    'trash': "<path d='M2.800 4.500h10.400M6 4.500V2.800h4v1.700M4.200 4.500l.6 8.700h6.400l.6-8.700M6.800 7v3.800M9.200 7v3.800'/>",
    'edit': "<path d='m3 13 .6-2.900L10.800 3l2.200 2.200-7.100 7.200ZM9.300 4.500l2.200 2.200'/>",
    'play': "<path d='M5 3v10l8-5Z'/>",
    'pause': "<path d='M5.500 3.500v9M10.500 3.500v9'/>",
    'left': "<path d='M9.500 4.500 6 8l3.500 3.500'/>",
    'line': "<path d='M5 3v10l6-5ZM13 3v10'/>",
    'folder': "<path d='M2 12.700V3.300h4l1.500 1.900H14v7.500Z'/>",
    'save': "<path d='M3 3h8l2 2v8H3ZM5.500 3v3.200h4.500V3M5 13V9h6v4'/>",
    'arrange': "<rect x='2.500' y='2.500' width='4.200' height='4.200' rx='.6'/><rect x='9.300' y='2.500' width='4.200' height='4.200' rx='.6'/><rect x='2.500' y='9.300' width='4.200' height='4.200' rx='.6'/><rect x='9.300' y='9.300' width='4.200' height='4.200' rx='.6'/>",
    'print': "<path d='M4.500 6V2.500h7V6M4.500 11.500h-2V6h11v5.500h-2'/><rect x='4.500' y='9.500' width='7' height='4'/>",
    'history': "<path d='M2.800 5.500A5.800 5.800 0 1 1 2.200 8M2.500 2.500v3.200h3.200M8 5v3.300l2.200 1.400'/>",
    'cell': "<rect x='2' y='4' width='12' height='8' rx='1.200'/><path d='M5 6.500v3'/>",
    'log': "<path d='M5.500 4H14M5.500 8H14M5.500 12H14M2.200 4h.01M2.200 8h.01M2.200 12h.01'/>",
    'summary': "<path d='M8 2.200A5.800 5.800 0 1 0 13.800 8H8Z'/><path d='M10.500 1.900a5.800 5.800 0 0 1 3.600 3.600h-3.600Z'/>",
    'warning': "<path d='M8 2.500 14.200 13H1.800ZM8 6.500v3M8 11.200h.01'/>",
}


def color(name):
    return QColor(colors[name])


def _pixmap(name, tint, size, ratio=2, gap=0):
    svg = f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16' fill='none' stroke='{tint}' stroke-width='1.5' stroke-linecap='round' stroke-linejoin='round'>{_ICONS[name]}</svg>"
    pixmap = QPixmap((size + gap) * ratio, size * ratio)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(0, 0, size * ratio, size * ratio))
    painter.end()
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def icon(name, tint=None, size=16, gap=0):
    """A line icon. tint is a color name of the theme or a color like '#fff'. gap: empty pixels at the right."""
    tint = colors.get(tint, tint) if tint else colors['ink']
    out = QIcon(_pixmap(name, tint, size, gap=gap))
    out.addPixmap(_faded(name, tint, size, gap), QIcon.Disabled)
    return out


def set_icon(widget, name, tint='ink', size=16):
    """Gives a button an icon that retint() draws again when the colors of the theme change."""
    widget.setProperty('iconName', name)
    widget.setProperty('iconTint', tint)
    widget.setProperty('iconPixels', size)
    gap = 5 if widget.text() and widget.inherits('QPushButton') else 0     # Qt sets the text of a QPushButton too close to its icon
    widget.setIcon(icon(name, tint, size, gap))
    widget.setIconSize(QSize(size + gap, size))


def retint(root):
    from PySide6.QtWidgets import QAbstractButton
    for b in root.findChildren(QAbstractButton):
        if b.property('iconName'):
            set_icon(b, b.property('iconName'), b.property('iconTint'), b.property('iconPixels'))


def _faded(name, tint, size, gap):
    source = _pixmap(name, tint, size, gap=gap)
    out = QPixmap(source.size())
    out.setDevicePixelRatio(source.devicePixelRatio())
    out.fill(Qt.transparent)
    painter = QPainter(out)
    painter.setOpacity(.4)
    painter.drawPixmap(0, 0, source)
    painter.end()
    return out


def app_icon():
    """LB with a brick red line, drawn here so that no picture file is needed."""
    out = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.transparent)
        p = QPainter(pixmap)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor('#14120f'))
        p.drawRoundedRect(QRectF(0, 0, size, size), size * .18, size * .18)
        p.setBrush(QColor('#e8664b'))
        p.drawRoundedRect(QRectF(size * .2, size * .7, size * .6, size * .08), size * .04, size * .04)
        font = QFont(FAMILY)
        font.setPixelSize(int(size * .48))
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor(BAR_INK))
        p.drawText(QRectF(0, 0, size, size * .82), Qt.AlignCenter, 'LB')
        p.end()
        out.addPixmap(pixmap)
    return out


def mono(size=14):
    """The font of SQL and code, size in pixels."""
    font = QFont(MONO)
    font.setStyleHint(QFont.Monospace)
    font.setPixelSize(size)
    return font


def load_fonts():
    for path in DATA.glob('SchibstedGrotesk-*.ttf'):
        QFontDatabase.addApplicationFont(str(path))


def system_is_dark():
    return QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark


def apply(app, choice, prefs=None):
    """choice: '' follows the system, 'light' or 'dark'."""
    global dark
    hints = app.styleHints()
    hints.unsetColorScheme()
    dark = system_is_dark() if not choice else choice == 'dark'
    if choice:
        hints.setColorScheme(Qt.ColorScheme.Dark if dark else Qt.ColorScheme.Light)
    colors.update(DARK if dark else LIGHT)
    c = colors
    palette = QPalette()
    for role, name in [(QPalette.Window, 'panel'), (QPalette.WindowText, 'ink'), (QPalette.Base, 'panel'), (QPalette.AlternateBase, 'soft'), (QPalette.Text, 'ink'), (QPalette.Button, 'panel'),
                       (QPalette.ButtonText, 'ink'), (QPalette.Highlight, 'pick'), (QPalette.HighlightedText, 'ink'), (QPalette.ToolTipBase, 'ink'), (QPalette.ToolTipText, 'panel'), (QPalette.PlaceholderText, 'mute'),
                       (QPalette.Mid, 'line'), (QPalette.Link, 'blue'), (QPalette.Accent, 'brick')]:
        palette.setColor(role, QColor(c[name]))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        palette.setColor(QPalette.Disabled, role, QColor(c['mute']))
    app.setPalette(palette)
    font = QFont(FAMILY)
    font.setPixelSize(14)
    font.setHintingPreference(QFont.PreferNoHinting)
    app.setFont(font)
    app.setStyleSheet(_style(c))


def _icon_file(name, tint):
    """Style sheets can only name files, so the few icons they need are written once to a temporary folder."""
    import tempfile
    from pathlib import Path
    folder = Path(tempfile.gettempdir()) / 'litebench-icons'
    folder.mkdir(exist_ok=True)
    path = folder / f"{name}-{tint.lstrip('#')}.png"
    if not path.exists():
        _pixmap(name, tint, 16, 1).save(str(path))
        _pixmap(name, tint, 16, 2).save(str(path.with_name(path.stem + '@2x.png')))
    return path.as_posix()


def _style(c):
    chevron, tick = _icon_file('chevron', c['mute']), _icon_file('check', c['on_brick'])
    return f'''
* {{ outline: 0; }}
QToolTip {{ background: {c['ink']}; color: {c['panel']}; border: 0; padding: 4px 7px; }}
#root, #footer, #rail, #railList, #dockTabs {{ background: {c['stone']}; }}
#view, #dock, QDialog {{ background: {c['panel']}; }}
QLabel {{ background: transparent; }}
QLabel[role=hint] {{ color: {c['mute']}; font-size: 13px; }}
QLabel[role=h2] {{ font-size: 20px; font-weight: 700; }}
QLabel[role=h3] {{ font-size: 14px; font-weight: 700; }}
QLabel[role=label] {{ font-weight: 700; font-size: 13px; }}
QLabel[role=error] {{ color: {c['brick']}; font-weight: 700; }}
QLabel[role=good] {{ color: {c['string']}; font-weight: 700; }}
QLabel[role=notice] {{ background: {c['pick']}; padding: 8px 10px; border-radius: 5px; }}

QPushButton, QToolButton {{ background: {c['panel']}; color: {c['ink']}; border: 1px solid {c['line']}; border-radius: 5px; padding: 0 11px; min-height: 30px; }}
QPushButton:hover, QToolButton:hover {{ border-color: {c['ink']}; }}
QPushButton:focus, QToolButton:focus {{ border: 2px solid {c['brick']}; padding: 0 10px; min-height: 28px; }}
QPushButton:disabled, QToolButton:disabled {{ color: {c['mute']}; border-color: {c['line']}; }}
QToolButton::menu-indicator {{ image: url({chevron}); subcontrol-position: right center; right: 5px; width: 14px; height: 14px; }}
QToolButton[popupMode="2"] {{ padding-right: 22px; }}
QPushButton[kind=primary], QPushButton[kind=danger] {{ background: {c['brick']}; color: {c['on_brick']}; border-color: {c['brick']}; font-weight: 700; }}
QPushButton[kind=primary]:hover, QPushButton[kind=danger]:hover {{ background: {QColor(c['brick']).darker(112).name()}; }}
QPushButton[kind=primary]:focus, QPushButton[kind=danger]:focus {{ border-color: {c['ink']}; }}
QPushButton[kind=primary]:disabled {{ background: {c['line']}; border-color: {c['line']}; color: {c['mute']}; }}
QPushButton[kind=lead] {{ font-weight: 700; }}
QPushButton[kind=quiet], QToolButton[kind=quiet], QPushButton[kind=plain] {{ background: transparent; border-color: transparent; padding-left: 8px; }}
QPushButton[kind=quiet]:hover, QToolButton[kind=quiet]:hover, QToolButton[kind=quiet]:open {{ background: {c['soft']}; border-color: transparent; }}
QToolButton[kind=quiet][popupMode="2"] {{ padding-left: 5px; padding-right: 13px; }}
QPushButton[kind=plain]:hover {{ background: {c['soft']}; }}
QPushButton[kind=quiet]:focus, QToolButton[kind=quiet]:focus, QPushButton[kind=plain]:focus {{ border: 2px solid {c['brick']}; padding-left: 7px; }}
QPushButton[kind=choice] {{ text-align: left; min-height: 34px; }}
QPushButton:checked {{ background: {c['pick']}; font-weight: 700; }}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QDateTimeEdit, QPlainTextEdit, QTextEdit {{ background: {c['panel']}; color: {c['ink']}; border: 1px solid {c['line']}; border-radius: 5px;
  selection-background-color: {c['pick']}; selection-color: {c['ink']}; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QDateEdit, QDateTimeEdit {{ padding: 0 7px; min-height: 30px; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDateEdit:focus, QDateTimeEdit:focus, QPlainTextEdit:focus, QTextEdit:focus {{ border: 2px solid {c['brick']}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDateEdit:focus, QDateTimeEdit:focus {{ padding: 0 6px; min-height: 28px; }}
QLineEdit:disabled, QComboBox:disabled, QPlainTextEdit:disabled {{ color: {c['mute']}; }}
QComboBox::drop-down, QDateEdit::drop-down, QDateTimeEdit::drop-down {{ border: 0; width: 24px; }}
QComboBox::down-arrow, QDateEdit::down-arrow, QDateTimeEdit::down-arrow {{ image: url({chevron}); width: 16px; height: 16px; }}
QComboBox QAbstractItemView {{ background: {c['panel']}; border: 1px solid {c['line']}; selection-background-color: {c['pick']}; selection-color: {c['ink']}; padding: 3px; }}
QSpinBox::up-button, QSpinBox::down-button {{ border: 0; width: 20px; background: transparent; subcontrol-origin: border; }} QSpinBox::up-button {{ subcontrol-position: top right; top: 3px; }} QSpinBox::down-button {{ subcontrol-position: bottom right; bottom: 3px; }}
QSpinBox::up-arrow {{ image: url({_icon_file('up', c['mute'])}); width: 12px; height: 12px; }} QSpinBox::down-arrow {{ image: url({chevron}); width: 12px; height: 12px; }}
QCheckBox, QRadioButton {{ spacing: 8px; min-height: 26px; background: transparent; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {c['mute']}; border-radius: 3px; background: {c['panel']}; }}
QCheckBox::indicator:checked {{ background: {c['brick']}; border-color: {c['brick']}; image: url({tick}); }}
QCheckBox:focus, QRadioButton:focus {{ text-decoration: underline; }}
QRadioButton::indicator {{ width: 14px; height: 14px; border: 1px solid {c['mute']}; border-radius: 8px; background: {c['panel']}; }}
QRadioButton::indicator:checked {{ border: 5px solid {c['brick']}; width: 6px; height: 6px; }}

QMenu {{ background: {c['panel']}; color: {c['ink']}; border: 1px solid {c['line']}; border-radius: 5px; padding: 4px; }}
QMenu::item {{ padding: 6px 26px 6px 12px; border-radius: 4px; }}
QMenu::item:selected {{ background: {c['pick']}; }}
QMenu::item:disabled {{ color: {c['mute']}; }}
QMenu::separator {{ height: 1px; background: {c['line']}; margin: 4px 8px; }}

QTableView, QTreeView, QListView {{ background: {c['panel']}; border: 0; gridline-color: {c['line']}; selection-background-color: {c['pick']}; selection-color: {c['ink']}; }}
QTableView::item {{ padding: 0 6px; }}
QTreeView::item, QListView::item {{ padding: 5px 6px; border-radius: 5px; }}
QTreeView::item:hover, QListView::item:hover {{ background: {c['soft']}; }}
QTreeView::item:selected, QListView::item:selected {{ background: {c['pick']}; color: {c['ink']}; }}
QTreeView::branch {{ background: transparent; }}
QTreeView::branch:has-children:closed {{ image: url({_icon_file('right', c['mute'])}); }}
QTreeView::branch:has-children:open {{ image: url({chevron}); }}
QHeaderView {{ background: {c['soft']}; border: 0; }}
QHeaderView::section {{ background: {c['soft']}; color: {c['ink']}; border: 0; border-right: 1px solid {c['line']}; border-bottom: 1px solid {c['line']}; padding: 4px 8px; font-weight: 700; }}
QHeaderView::section:vertical {{ color: {c['mute']}; font-weight: 400; font-size: 12px; }}
QTableCornerButton::section {{ background: {c['soft']}; border: 0; border-right: 1px solid {c['line']}; border-bottom: 1px solid {c['line']}; }}

QScrollBar {{ background: transparent; border: 0; }}
QScrollBar:vertical {{ width: 11px; }} QScrollBar:horizontal {{ height: 11px; }}
QScrollBar::handle {{ background: {c['line']}; border-radius: 4px; margin: 2px; min-height: 26px; min-width: 26px; }}
QScrollBar::handle:hover {{ background: {c['mute']}; }}
QScrollBar::add-line, QScrollBar::sub-line, QScrollBar::add-page, QScrollBar::sub-page {{ background: none; border: 0; width: 0; height: 0; }}
QScrollArea {{ background: transparent; border: 0; }} #page {{ background: transparent; }}
QSplitter::handle {{ background: {c['line']}; }} #body::handle {{ background: transparent; }}
QFrame[role=line] {{ background: {c['line']}; max-height: 1px; border: 0; }}
QFrame[role=card] {{ border: 1px solid {c['line']}; border-radius: 5px; }}
QProgressBar {{ border: 0; background: {c['line']}; border-radius: 3px; max-height: 6px; }} QProgressBar::chunk {{ background: {c['brick']}; border-radius: 3px; }}

#tools {{ border-bottom: 1px solid {c['line']}; }} #foot {{ border-top: 1px solid {c['line']}; }}
#findBar {{ background: {c['soft']}; border-bottom: 1px solid {c['line']}; }}
#footer QLabel {{ color: {c['mute']}; font-size: 13px; }} #footer #state {{ color: {c['ink']}; font-weight: 700; }}

#header {{ background: {c['bar']}; }}
#header QLabel {{ color: {BAR_MUTE}; }} #header #logo {{ color: {BAR_INK}; font-size: 20px; font-weight: 700; }}
#header QPushButton, #header QToolButton {{ background: transparent; color: {BAR_INK}; border: 1px solid transparent; font-size: 15px; min-height: 32px; padding: 0 10px; }}
#header QToolButton[popupMode="2"] {{ padding-right: 22px; }} #header QToolButton::menu-indicator {{ image: url({_icon_file('chevron', BAR_MUTE)}); }}
#header QPushButton:hover, #header QToolButton:hover, #header QToolButton:open {{ background: #35322e; }}
#header QPushButton:focus, #header QToolButton:focus {{ border: 1px solid {BAR_MUTE}; }}
#header QPushButton:disabled {{ color: #716b63; }}
#header #search {{ background: #2b2925; color: #d8d2c9; padding: 0 12px; }} #header #search:hover {{ background: #3a3732; }}
#header #write[accent=true] {{ background: {c['brick']}; color: {c['on_brick']}; font-weight: 700; }}
#header [kind=window] {{ border-radius: 0; min-width: 46px; max-width: 46px; min-height: 50px; padding: 0; border: 0; }}
#header #closeWindow:hover {{ background: #c42b1c; }}

#rail QPushButton {{ background: transparent; border: 0; border-radius: 5px; color: {c['ink']}; font-size: 14px; text-align: left; padding: 0 10px; min-height: 30px; max-height: 30px; }}
#rail QPushButton:hover {{ background: {c['rail']}; }}
#rail QPushButton:focus {{ text-decoration: underline; }}
#rail QPushButton:checked {{ background: {c['panel']}; font-weight: 700; }}
#rail QPushButton:disabled {{ color: {c['mute']}; }}
#rail[small=true] QPushButton {{ padding: 0; text-align: center; }}
#rail QLabel {{ color: {c['mute']}; font-size: 12px; padding: 0 10px; }}
#dockTabs QToolButton {{ background: transparent; border: 0; border-radius: 5px; color: {c['mute']}; font-size: 12px; padding: 5px 0; min-height: 34px; }}
#dockTabs QToolButton:hover {{ background: {c['rail']}; color: {c['ink']}; }} #dockTabs QToolButton:focus {{ text-decoration: underline; }}
#dockTabs QToolButton:checked {{ background: {c['panel']}; color: {c['ink']}; font-weight: 700; }}
QPushButton[kind=line] {{ background: transparent; border: 0; border-radius: 5px; text-align: left; padding: 4px 8px; }}
QPushButton[kind=line]:hover {{ background: {c['soft']}; }}
QPushButton[kind=line]:focus {{ background: {c['soft']}; text-decoration: underline; }}
QPushButton[kind=stage] {{ border-radius: 5px; padding: 6px 12px; min-height: 40px; text-align: left; }}
QPushButton[kind=stage]:checked {{ background: {c['ink']}; color: {c['panel']}; border-color: {c['ink']}; font-weight: 400; }}
QPushButton[kind=stage][past=true] {{ border-color: {c['mute']}; }}
QPushButton[kind=segment] {{ min-height: 24px; padding: 0 10px; font-size: 13px; }}
#toast {{ background: {c['ink']}; border-radius: 7px; }} #toast QLabel {{ color: {c['panel']}; }} #toast QPushButton {{ color: {c['panel']}; background: transparent; border: 0; }}
#toast[error=true] {{ background: {c['brick']}; }} #toast[error=true] QLabel, #toast[error=true] QPushButton {{ color: {c['on_brick']}; }}
#sessionBar {{ background: {c['panel']}; border-bottom: 1px solid {c['line']}; }}
'''
