"""Small building blocks for the screens. Everything a screen needs more than once is here, so that all screens look alike."""
import re
import sqlite3
from html import escape

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QFontMetrics, QKeySequence, QSyntaxHighlighter, QTextCharFormat
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QLayout, QLineEdit, QMenu, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget

from ..core.database import text_of
from ..core.i18n import T
from ..core.sqltext import tokenize
from . import theme

ERRORS = (ValueError, sqlite3.Error, sqlite3.Warning, OverflowError, OSError, re.error)     # what a user can cause; everything else is a bug and is not hidden


def later(owner, fn, ms=0):
    """Calls fn after the current event. The timer belongs to owner and dies with it: a call for a closed screen can crash Qt."""
    timer = QTimer(owner)
    timer.setSingleShot(True)
    timer.timeout.connect(fn)
    timer.timeout.connect(timer.deleteLater)
    timer.start(ms)
    return timer


def set_kind(widget, **properties):
    """Properties choose rules of the style sheet, see theme.py."""
    for name, value in properties.items():
        widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    return widget


def button(text, fn, kind='', tip='', name='', icon=None, checkable=False):
    """kind: primary (the main action), danger, lead (first action of a toolbar), quiet, plain, choice (a line of a list)"""
    b = QPushButton(text.replace('&', '&&'))                # & would mark a key, and names from a database may contain it
    b.clicked.connect(lambda *_: fn())
    b.setProperty('kind', kind)
    b.setToolTip(tip)
    b.setObjectName(name)
    b.setCheckable(checkable)
    b.setAccessibleName(text or tip)
    b.setCursor(Qt.PointingHandCursor)
    if icon:
        theme.set_icon(b, icon, 'on_brick' if kind in ('primary', 'danger') else 'ink')
    return b


def fill_menu(menu, items):
    """items: [(text, function)] or (text, function, enabled); None draws a line between groups."""
    menu.clear()
    for item in items:
        if item is None:
            menu.addSeparator()
            continue
        action = QAction(item[0].replace('&', '&&'), menu)
        action.triggered.connect(lambda *_, fn=item[1]: fn())
        action.setEnabled(item[2] if len(item) > 2 else True)
        menu.addAction(action)


class MenuButton(QToolButton):
    """Opens its menu when the mouse is released, not when it is pressed: in a window with ExpandedClientAreaHint Qt 6.12
    closes a menu that is already open at the moment of the release, so it would only flash."""

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setDown(True)
        else:
            super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.LeftButton:
            return super().mouseReleaseEvent(event)
        pressed = self.isDown()
        self.setDown(False)
        if pressed and self.rect().contains(event.position().toPoint()):
            later(self, self.showMenu)


def menu_button(text, items, kind='quiet', icon=None):
    """A button that opens a list of actions. items may be a function, then the list is made anew each time it opens."""
    b = MenuButton()
    b.setText(text)
    b.setProperty('kind', kind)
    b.setPopupMode(QToolButton.InstantPopup)
    if icon:
        b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        theme.set_icon(b, icon)
    b.setAccessibleName(text)
    b.setFocusPolicy(Qt.StrongFocus)
    menu = QMenu(b)
    if callable(items):
        menu.aboutToShow.connect(lambda: fill_menu(menu, items()))
        b.items = items
        fill_menu(menu, items())
    else:
        fill_menu(menu, items)
    b.setMenu(menu)
    return b


def label(text, role='', wrap=True):
    """role: h2, h3, hint, label, error, good, notice. The text is never read as HTML: it may come from a database."""
    out = QLabel(str(text))
    out.setTextFormat(Qt.PlainText)
    out.setProperty('role', role)
    out.setWordWrap(wrap)
    if wrap:
        out.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
    return out


def box(vertical, *children, gap=8, margins=0, stretch=False):
    """A widget with its children in a column or a row. A child may be None (left out), a layout, or 'stretch'."""
    w = QWidget()
    w.setObjectName('page')
    layout = (QVBoxLayout if vertical else QHBoxLayout)(w)
    layout.setSpacing(gap)
    layout.setContentsMargins(*([margins] * 4 if isinstance(margins, int) else margins))
    for child in children:
        if child is None:
            continue
        if child == 'stretch':
            layout.addStretch(1)
        elif isinstance(child, QLayout):
            layout.addLayout(child)
        else:
            layout.addWidget(child)
    if stretch:
        layout.addStretch(1)
    return w


def column(*children, **options):
    return box(True, *children, **options)


def row(*children, **options):
    return box(False, *children, **options)


class Flow(QWidget):
    """A row of widgets that continues on the next line when the space ends."""

    def __init__(self, *children, gap=6, name='page'):
        super().__init__()
        self.setObjectName(name)
        self.setAttribute(Qt.WA_StyledBackground)
        self.gap, self.margins, self.children_, self.sizes, self.waiting = gap, (0, 0, 0, 0), [], None, False
        policy = QSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self.set_children(children)

    def set_children(self, children):
        for old in self.children_:
            old.setParent(None)
            old.deleteLater()
        self.children_ = [c for c in children if c is not None]
        for c in self.children_:
            hidden = c.isHidden() and c.testAttribute(Qt.WA_WState_ExplicitShowHide)
            c.setParent(self)
            c.setVisible(not hidden)
            c.installEventFilter(self)
        self._place(self.width())
        self.updateGeometry()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.ShowToParent, QEvent.HideToParent, QEvent.LayoutRequest) and not self.waiting:
            self.waiting = True
            later(self, self._again)
        return False

    def _again(self):
        """Places the children again, but only when one of them has another size: placing them causes such events too."""
        try:
            self.waiting = False
            sizes = [(c.isHidden(), c.sizeHint().width(), c.sizeHint().height()) for c in self.children_]
            if sizes != self.sizes:
                self.sizes = sizes
                self._place(self.width())
                self.updateGeometry()
        except RuntimeError:
            pass                                            # the widget was closed in the meantime

    def _place(self, width, move=True):
        left, top, right, bottom = self.margins
        x, y, line = left, top, []
        height = 0

        def flush():
            if move:
                for c, cx, w, h in line:
                    c.setGeometry(cx, y + (height - h) // 2, w, h)

        for c in self.children_:
            if c.isHidden():
                continue
            hint = c.sizeHint().expandedTo(c.minimumSizeHint()).expandedTo(c.minimumSize()).boundedTo(c.maximumSize())
            w = min(hint.width(), max(40, width - left - right))
            if line and x + w > width - right:
                flush()
                y += height + self.gap
                x, height, line = left, 0, []
            line.append((c, x, w, hint.height()))
            height = max(height, hint.height())
            x += w + self.gap
        flush()
        return y + height + bottom

    def resizeEvent(self, event):
        self._place(self.width())
        if self.height() != self.heightForWidth(self.width()):
            self.updateGeometry()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._place(width, move=False)

    def sizeHint(self):
        hint = super().sizeHint()
        wide = sum(c.sizeHint().width() + self.gap for c in self.children_ if not c.isHidden()) + self.margins[0] + self.margins[2]
        hint.setWidth(wide)
        hint.setHeight(self.heightForWidth(self.width() if self.width() > 40 else wide))
        return hint

    def minimumSizeHint(self):
        hint = self.sizeHint()
        hint.setWidth(60)
        return hint


def toolbar(*children):
    bar = Flow(*children, gap=2, name='tools')
    bar.margins = (12, 8, 12, 8)
    return bar


def field(text, widget, hint=''):
    """A label above an input, with an optional explanation below."""
    name = label(text.replace('&', '&&'), 'label', wrap=False)
    name.setBuddy(widget)
    if not widget.accessibleName():
        widget.setAccessibleName(text)
    return column(name, widget, label(hint, 'hint') if hint else None, gap=3)


def line_edit(text='', placeholder='', on_change=None, name='', password=False):
    e = QLineEdit(str(text))
    e.setPlaceholderText(placeholder)
    e.setObjectName(name)
    if placeholder:
        e.setAccessibleName(placeholder)
    if password:
        e.setEchoMode(QLineEdit.Password)
    if on_change:
        e.textChanged.connect(on_change)
    return e


def select(options, value=None, on_change=None, name=''):
    """options: [value] or [(value, text)]. Read the choice with .currentData()."""
    c = QComboBox()
    c.setObjectName(name)
    for o in options:
        v, text = o if isinstance(o, tuple) else (o, str(o))
        c.addItem(text, v)
    c.setCurrentIndex(max(0, c.findData(value)))
    c.setSizeAdjustPolicy(QComboBox.AdjustToContents)
    c.setMinimumContentsLength(1)
    if on_change:
        c.currentIndexChanged.connect(lambda *_: on_change(c.currentData()))
    return c


def check(text, checked=False, on_change=None):
    c = QCheckBox(text.replace('&', '&&'))
    c.setAccessibleName(text)
    c.setChecked(bool(checked))
    if on_change:
        c.toggled.connect(on_change)
    return c


def separator():
    line = QFrame()
    line.setProperty('role', 'line')
    line.setFixedHeight(1)
    return line


def scroll(widget):
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(widget)
    area.setFrameShape(QFrame.NoFrame)
    area.viewport().setAutoFillBackground(False)
    return area


def replace_children(widget, *children):
    """Empties a widget made by column() or row() and puts other children in. A trailing 'stretch' is kept."""
    layout = widget.layout()
    while layout.count():
        old = layout.takeAt(0).widget()
        if old:
            old.setParent(None)
            old.deleteLater()
    for child in children:
        if child is None:
            continue
        if child == 'stretch':
            layout.addStretch(1)
        else:
            layout.addWidget(child)
            if not (child.isHidden() and child.testAttribute(Qt.WA_WState_ExplicitShowHide)):       # hidden on purpose stays hidden
                child.show()                                # at once, so that the size of the parent is right
    layout.activate()


def to_qt(text, at):
    """The position of Qt for a position in a Python string. An emoji is one character and two units."""
    return len(text[:at].encode('utf-16-le', 'surrogatepass')) // 2


def from_qt(text, at):
    return len(text.encode('utf-16-le', 'surrogatepass')[:2 * at].decode('utf-16-le', 'surrogatepass'))


class SqlColors(QSyntaxHighlighter):
    """Colors for the lines of an editor. Each line is read alone; what is still open at its end is noted as the state of the line,
    so typing in a long script stays quick."""
    OPEN = ['', '/*', "'", '"', '`', '[']
    CLOSED = {'/*': r'/\*[\s\S]*?\*/', "'": r"[xX]?'(?:[^']|'')*'", '"': r'"(?:[^"]|"")*"', '`': r'`(?:[^`]|``)*`', '[': r'\[[^\]]*\]'}
    KINDS = {'keyword': ('brick', 'keywordColor'), 'string': ('string', 'stringColor'), 'number': ('number', 'numberColor'), 'comment': ('mute', 'commentColor')}

    def __init__(self, document, prefs=None):
        super().__init__(document)
        self.prefs = prefs

    def format_of(self, kind):
        name, setting = self.KINDS[kind]
        f = QTextCharFormat()
        chosen = self.prefs[setting] if self.prefs else ''
        f.setForeground(QColor(chosen) if chosen else theme.color(name))
        return f                                            # keywords are not bold: the line would move while a word is typed

    def highlightBlock(self, text):
        before = self.OPEN[max(0, self.previousBlockState())]
        tokens, state = tokenize(before + text), 0
        for t in tokens:
            if t.kind in self.KINDS:
                start = max(0, t.start - len(before))
                a, b = to_qt(text, start), to_qt(text, t.start + len(t.text) - len(before))
                self.setFormat(a, b - a, self.format_of(t.kind))
        if tokens:
            last = tokens[-1].text
            opener = '/*' if last.startswith('/*') else "'" if tokens[-1].kind == 'string' else last[0] if tokens[-1].kind == 'name' else ''
            if opener and not re.fullmatch(self.CLOSED[opener], last):
                state = self.OPEN.index(opener)
        self.setCurrentBlockState(state)


def sql_block(sql, prefs=None, max_height=0):
    """SQL to look at: colored, can be selected and copied."""
    e = QPlainTextEdit(sql)
    e.setReadOnly(True)
    e.setFont(theme.mono(13))
    e.setTabStopDistance(4 * QFontMetrics(e.font()).horizontalAdvance(' '))
    e.colors_ = SqlColors(e.document(), prefs)
    e.setAccessibleName('SQL')
    lines = min(sql.count('\n') + 1, 200)
    height = lines * QFontMetrics(e.font()).lineSpacing() + 24
    e.setFixedHeight(min(height, max_height) if max_height else height)
    return e


def plain_table(columns, rows, max_rows=None, null=''):
    """A small table to look at. A cell may be a widget. null: the text for NULL"""
    rows = list(rows)
    t = QTableWidget(len(rows), len(columns))
    t.setHorizontalHeaderLabels([str(c) for c in columns])
    t.verticalHeader().hide()
    t.setEditTriggers(QTableWidget.NoEditTriggers)
    t.setShowGrid(False)
    t.setSelectionMode(QTableWidget.ExtendedSelection)
    t.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    for r, values in enumerate(rows):
        for c, v in enumerate(values):
            if isinstance(v, QWidget):
                t.setCellWidget(r, c, v)
            else:
                text = T('BLOB, {0} bytes', f'{len(v):,}') if isinstance(v, bytes) else null if v is None else v if isinstance(v, str) else text_of(v)
                item = QTableWidgetItem(text)
                item.setToolTip(f'<span>{escape(text)}</span>' if len(text) > 40 else '')
                t.setItem(r, c, item)
    t.resizeColumnsToContents()
    for c in range(len(columns)):
        t.setColumnWidth(c, min(t.columnWidth(c) + 10, 360))
    t.horizontalHeader().setStretchLastSection(True)
    shown = min(len(rows), max_rows or len(rows))
    t.setFixedHeight(t.horizontalHeader().sizeHint().height() + sum(t.rowHeight(r) for r in range(shown)) + 14)
    return t


class Dialog(QDialog):
    """A dialog. on_ok may raise one of ERRORS: the message is then shown inside the dialog, which stays open."""

    def __init__(self, window, title, *body, ok=None, on_ok=None, danger=False, wide=False, cancel=True):
        super().__init__(window)
        self.window_, self.on_ok = window, on_ok
        self.setWindowTitle(title)
        self.setObjectName('dialog')
        self.error = label('', 'error')
        self.error.hide()
        self.body = column(*body, gap=12, stretch=True)
        self.ok_button = button(ok or 'OK', self.accept, 'danger' if danger else 'primary')
        self.cancel_button = button(T('Cancel'), self.reject) if cancel else None
        area = scroll(self.body)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(14)
        layout.addWidget(label(title, 'h2'))
        layout.addWidget(area, 1)
        layout.addWidget(self.error)
        layout.addWidget(row('stretch', self.cancel_button, self.ok_button))
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)
        self.ok_button.setDefault(True)                     # only now: Enter presses the default button of the dialog it is in
        width = 1020 if wide else 560
        screen = (window.screen() if window else QApplication.primaryScreen()).availableGeometry()
        width = min(width, screen.width() - 40)
        self.body.setFixedWidth(width - 40 - 12)
        needed = max(self.body.sizeHint().height(), self.body.layout().totalHeightForWidth(width - 52)) + 150
        self.body.setMinimumWidth(100)
        self.body.setMaximumWidth(16777215)
        self.resize(width, min(needed, screen.height() - 90))

    def accept(self):
        if self.on_ok:
            try:
                self.on_ok()
            except ERRORS as e:
                self.fail(e)
                return
        super().accept()

    def fail(self, e):
        text = str(e)
        hint = self.window_.explain(text) if self.window_ is not None and hasattr(self.window_, 'explain') else ''
        self.error.setText(' '.join(filter(None, [text, hint])))
        self.error.show()

    def ask(self):
        """Shows the dialog. True after OK, False after Cancel."""
        return self.exec() == QDialog.Accepted


def ask(window, title, *body, **options):
    return Dialog(window, title, *body, **options).ask()


def confirm(window, title, text, ok, danger=True):
    return ask(window, title, label(text), ok=ok, danger=danger)


class Toast(QFrame):
    """A message in the lower right corner that goes away by itself."""

    def __init__(self, parent, text, error=False):
        super().__init__(parent)
        self.setObjectName('toast')
        self.setProperty('error', error)
        message = label(text)
        message.setMaximumWidth(340)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 8, 8, 8)
        layout.addWidget(message, 1)
        layout.addWidget(button(T('Close'), self.close, 'plain'))
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.text = text
        width = min(340, QFontMetrics(message.font()).horizontalAdvance(text) + 12)
        message.setMinimumWidth(width)
        self.adjustSize()
        later(self, self.close, 9000 if error else 3500)


class FindBar(QFrame):
    """Search and replace fields, used by the data grid and by the SQL editor.
    find(regex, backwards), replace(regex, text), replace_all(regex, text) with a compiled regular expression."""

    def __init__(self, window, find, replace, replace_all, close, whole_cell=False):
        super().__init__()
        self.setObjectName('findBar')
        self.window_, self.whole_cell, self.on_close = window, whole_cell, close
        self.actions_ = find, replace, replace_all
        self.text = line_edit(placeholder=T('Find'))
        self.other = line_edit(placeholder=T('Replace with'))
        self.case, self.whole, self.regex = check(T('Match case')), check(T('Whole')), check(T('Regex'))
        flow = Flow(self.text, button(T('Previous'), lambda: self.go(back=True)), button(T('Next'), self.go), self.case, self.whole, self.regex,
                    self.other, button(T('Replace'), lambda: self.run(1, self.other.text())), button(T('Replace all'), lambda: self.run(2, self.other.text())), button(T('Close'), self.close_bar, 'plain'))
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.addWidget(flow)
        for e in (self.text, self.other):
            e.setFixedWidth(160)
        self.text.installEventFilter(self)
        self.other.installEventFilter(self)
        self.hide()

    def pattern(self):
        source = self.text.text() if self.regex.isChecked() else re.escape(self.text.text())
        if self.whole.isChecked():
            source = f'^(?:{source})$' if self.whole_cell else rf'(?<!\w)(?:{source})(?!\w)'
        return re.compile(source, 0 if self.case.isChecked() else re.I)

    def replacement(self, text):
        """The text to insert: plain, or with \\1 in regular expression mode."""
        return text if self.regex.isChecked() else lambda m: text

    def run(self, which, argument):
        if self.text.text():
            self.window_.attempt(lambda: self.actions_[which](self.pattern(), argument))

    def go(self, back=False):
        self.run(0, back)

    def open(self):
        self.show()
        self.text.setFocus()
        self.text.selectAll()

    def close_bar(self):
        self.hide()
        self.on_close()

    def eventFilter(self, watched, event):
        if event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_F3) and watched is self.text:
                self.go(back=bool(event.modifiers() & Qt.ShiftModifier))
                return True
            if event.key() == Qt.Key_Escape:
                self.close_bar()
                return True
        return False


def pager(offset, size, total, go):
    """"1-200 of 420" with buttons. go(offset) loads another page."""
    last = max(0, (total - 1) // size * size)

    def b(text, name, target, enabled):
        out = button(text, lambda: go(target), tip=name)
        out.setAccessibleName(name)
        out.setEnabled(enabled)
        out.setFixedWidth(34)
        return out
    text = f'{offset + 1:,}–{min(offset + size, total):,} ' + T('of {0}', f'{total:,}') if total else T('0 rows')
    return row(b('«', T('First page'), 0, offset > 0), b('‹', T('Previous page'), max(0, offset - size), offset > 0), label(text, wrap=False),
               b('›', T('Next page'), offset + size, offset + size < total), b('»', T('Last page'), last, offset + size < total), gap=4)


def copy_text(window, text, message=None):
    QApplication.clipboard().setText(text)
    window.toast(message or T('Copied.'))


class Shortcut(QObject):
    """A key for one widget and what is inside it."""

    def __init__(self, widget, keys, fn):
        super().__init__(widget)
        action = QAction(widget)
        action.setShortcuts([QKeySequence(k) for k in ([keys] if isinstance(keys, str) else keys)])
        action.setShortcutContext(Qt.WidgetWithChildrenShortcut)
        action.triggered.connect(lambda *_: fn())
        widget.addAction(action)
