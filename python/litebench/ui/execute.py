"""The Execute SQL tab: several editors, each with its own result.

Used by other screens: Execute.add(name, text), insert(text), run(only_current), open(i), editors, state() and restore(state).
SqlEdit is the SQL editor alone; save_as(), print_text() and print_table() are shared with the side panel.
"""
import contextlib
import json
import locale
import re
import sqlite3
from html import escape
from pathlib import Path

from PySide6.QtCore import QEvent, QModelIndex, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QFontMetrics, QPainter, QTextCursor, QTextDocument, QTextOption
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QListWidget, QListWidgetItem, QMenu, QPlainTextEdit, QSizePolicy, QSplitter, QStackedWidget, QStyle, QStyledItemDelegate, QTabBar, QVBoxLayout, QWidget

from ..core import analysis, xlsx
from ..core.csvtext import stringify
from ..core.database import Database, Result, text_of
from ..core.ddl import unquote
from ..core.i18n import T
from ..core.sqltext import KEYWORDS, Statement, format_sql, ident, split_statements, tokenize
from . import theme
from .app import Tab
from .assistant import AskBar
from .grid import Grid, GridColumn
from .prefs import home, write_file
from .widgets import ERRORS, FindBar, Flow, Shortcut, ask, button, check, column, confirm, copy_text, field, fill_menu, from_qt, label, later, line_edit, menu_button, pager, replace_children, row, select, set_kind, sql_block, to_qt, toolbar
from .widgets import SqlColors as Colors

EXAMPLE = '''-- The five most borrowed books
SELECT b.title, a.name AS author, count(*) AS loans
FROM loans l
JOIN books b ON b.id = l.book_id
JOIN authors a ON a.id = b.author_id
GROUP BY b.id
ORDER BY loans DESC
LIMIT 5;
'''
FUNCTIONS = 'count sum avg min max coalesce length lower upper substr round date datetime strftime group_concat printf fold'.split()
WORD = re.compile(r'(?:([^\W\d]\w*)\.)?([^\W\d]\w*)?$')
NEAR = 20000                    # suggestions look at this many characters around the cursor, so that they stay quick in a large script



def raw_text(edit):
    """The text exactly as it is. toPlainText() would turn a non-breaking space inside an SQL string into a normal one."""
    return edit.document().toRawText().replace('\u2029', '\n')


# ---------------------------------------------------------------- files and printing, also for the side panel

def save_as(window, name, data):
    """Asks for a place and writes data (text, bytes, or a function that makes them). True when the file was written."""
    path, _ = QFileDialog.getSaveFileName(window, T('Save'), name)
    if not path:
        return False

    def run():
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            content = data() if callable(data) else data
            write_file(path, content if isinstance(content, bytes) else content.encode('utf-8'))
        finally:
            QApplication.restoreOverrideCursor()
        window.toast(T('Saved to {0}.', Path(path).name))
    return window.attempt(run)


def decode(data):
    """The text of a file: UTF-8, UTF-16 with its mark, or what this computer used before UTF-8."""
    if data[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return data.decode('utf-16', 'replace')
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:
        return data.decode(locale.getencoding(), 'replace')


def _print(window, title, fill):
    printer = QPrinter()
    printer.setDocName(title)
    dialog = QPrintDialog(printer, window)
    dialog.setWindowTitle(title)
    if dialog.exec() == QDialog.DialogCode.Accepted:
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            document = QTextDocument()
            fill(document)
            document.print_(printer)
        finally:
            QApplication.restoreOverrideCursor()


def print_text(window, title, text):
    def fill(document):
        document.setHtml(f"<h2>{escape(title)}</h2><pre style='white-space: pre-wrap; font-family: {theme.MONO}; font-size: 10pt'>{escape(text)}</pre>")
    _print(window, title, fill)


def print_table(window, title, columns, rows):
    def cell(v):
        return escape(T('BLOB, {0} bytes', f'{len(v):,}') if isinstance(v, bytes) else text_of(v))

    def fill(document):
        head = ''.join(f'<th align="left">{escape(str(c))}</th>' for c in columns)
        body = ''.join('<tr>' + ''.join(f'<td>{cell(v)}</td>' for v in r) + '</tr>' for r in rows)
        document.setHtml(f"<h2>{escape(title)}</h2><table cellspacing='0' cellpadding='4' style='font-size: 9pt'><thead><tr>{head}</tr></thead>{body}</table>")
    _print(window, title, fill)


# ---------------------------------------------------------------- the editor

def plain_name(name):
    """A name as people write it: quoted only when SQL needs it."""
    return name if re.fullmatch(r'[A-Za-z_]\w*', name, re.A) and name.upper() not in KEYWORDS else ident(name)


class LineNumbers(QWidget):
    def __init__(self, edit):
        super().__init__(edit)
        self.edit = edit

    def paintEvent(self, event):
        self.edit.paint_numbers(event)

    def mousePressEvent(self, event):
        cursor = self.edit.cursorForPosition(QPoint(0, int(event.position().y())))
        cursor.select(QTextCursor.LineUnderCursor)
        self.edit.setTextCursor(cursor)
        self.edit.setFocus()


class SqlEdit(QPlainTextEdit):
    """An SQL editor. All positions of its methods are positions in the Python string text()."""
    left = Signal()                                         # the cursor went somewhere else: suggestions no longer fit

    def __init__(self, prefs, text=''):
        super().__init__(text)
        self.prefs, self.words = prefs, None                # words: the open list of suggestions, or None
        self.setAccessibleName('SQL')
        self.numbers = LineNumbers(self)
        self.colors = Colors(self.document(), prefs)
        self.blockCountChanged.connect(self._margin)
        self.updateRequest.connect(self._scrolled)
        self.cursorPositionChanged.connect(self.numbers.update)
        self.look()

    def look(self):
        """Takes over the preferences and the theme."""
        c, size = theme.colors, self.prefs['editorSize']
        style = f"QPlainTextEdit {{ background: {c['soft']}; border: 0; border-radius: 0; }} QPlainTextEdit:focus {{ border: 0; }}"
        looks = style, size, *(self.prefs[k] for _, k in Colors.KINDS.values()), theme.dark
        if looks != getattr(self, 'looks', None):
            self.looks = looks
            self.setStyleSheet(style)
            self.setFont(theme.mono(size))
            self.colors.rehighlight()
        self.setTabStopDistance(self.prefs['tabSize'] * QFontMetrics(self.font()).horizontalAdvance(' '))
        self.setLineWrapMode(QPlainTextEdit.WidgetWidth if self.prefs['wrapSql'] else QPlainTextEdit.NoWrap)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self._margin()

    # -------------------------------- text

    def text(self):
        return raw_text(self)

    def selection(self):
        """(from, to) of the selected text; both are the place of the cursor when nothing is selected."""
        text, cursor = self.text(), self.textCursor()
        return from_qt(text, cursor.selectionStart()), from_qt(text, cursor.selectionEnd())

    def select(self, start, end=None):
        """Selects a part of the text. The cursor stands at its start, so that the first line of a long statement is visible."""
        text, cursor = self.text(), self.textCursor()
        cursor.setPosition(to_qt(text, start if end is None else end))
        cursor.setPosition(to_qt(text, start), QTextCursor.KeepAnchor)
        self.setTextCursor(cursor)
        self.ensureCursorVisible()

    def splice(self, start, end, new):
        """Replaces a part of the text, as one step for Ctrl+Z. The cursor stands behind it."""
        self.select(start, end)
        cursor = self.textCursor()
        cursor.insertText(new)
        self.setTextCursor(cursor)

    def lines(self):
        """The lines that the selection touches: (from, to)"""
        text, (a, b) = self.text(), self.selection()
        end = text.find('\n', max(a, b - 1))
        return text.rfind('\n', 0, a) + 1, len(text) if end < 0 else end

    def change_lines(self, fn):
        a, b = self.lines()
        new = '\n'.join(map(fn, self.text()[a:b].split('\n')))
        self.splice(a, b, new)
        self.select(a, a + len(new))

    def indent(self, back=False):
        size = self.prefs['tabSize']
        unit, (a, b) = ' ' * size if self.prefs['spaces'] else '\t', self.selection()
        if back:
            self.change_lines(lambda line: re.sub(rf'^(\t| {{1,{size}}})', '', line))
        elif '\n' in self.text()[a:b]:
            self.change_lines(lambda line: line and unit + line)
        else:
            self.splice(a, b, unit)

    def comment(self):
        a, b = self.lines()
        on = all(re.match(r'\s*--', line) for line in self.text()[a:b].split('\n') if line.strip())
        self.change_lines(lambda line: re.sub(r'^(\s*)-- ?', r'\1', line) if on else '-- ' + line if line.strip() else line)

    # -------------------------------- line numbers

    def _margin(self, *_):
        digits = max(2, len(str(self.blockCount())))
        self.margin = QFontMetrics(self.font()).horizontalAdvance('9') * digits + 22
        self.setViewportMargins(self.margin, 6, 0, 0)
        self._place()

    def _place(self):
        area = self.contentsRect()
        self.numbers.setGeometry(QRect(area.left(), area.top() + 6, self.margin - 4, area.height() - 6))

    def _scrolled(self, rect, dy):
        if dy:
            self.numbers.scroll(0, dy)
        else:
            self.numbers.update(0, rect.y(), self.numbers.width(), rect.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place()
        self.left.emit()

    def paint_numbers(self, event):
        painter = QPainter(self.numbers)
        painter.setFont(self.font())
        now, block = self.textCursor().blockNumber(), self.firstVisibleBlock()
        while block.isValid():
            area = self.blockBoundingGeometry(block).translated(self.contentOffset())
            if area.top() > event.rect().bottom():
                break
            if block.isVisible() and area.bottom() >= event.rect().top():
                painter.setPen(theme.color('ink' if block.blockNumber() == now else 'mute'))
                painter.drawText(QRect(0, int(area.top()), self.numbers.width() - 8, self.fontMetrics().height()), Qt.AlignRight, str(block.blockNumber() + 1))
            block = block.next()

    # -------------------------------- keys

    def keyPressEvent(self, event):
        key, held = event.key(), event.modifiers() & ~Qt.KeypadModifier
        if self.words is not None and self.words.key(key, held):
            return
        if key == Qt.Key_Backtab or (key == Qt.Key_Tab and not held):
            self.indent(back=key == Qt.Key_Backtab)
        elif key in (Qt.Key_Return, Qt.Key_Enter) and held == Qt.ShiftModifier:
            self.textCursor().insertBlock()                 # Qt would insert U+2028 here, which is no space for SQLite
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        self.left.emit()
        super().mousePressEvent(event)

    def focusOutEvent(self, event):
        self.left.emit()
        super().focusOutEvent(event)


class WordLine(QStyledItemDelegate):
    """The word, and at the right in gray what it is."""

    def paint(self, painter, option, index):
        painter.save()
        if option.state & QStyle.State_Selected:
            painter.fillRect(option.rect, theme.color('pick'))
        area, detail = option.rect.adjusted(8, 0, -8, 0), index.data(Qt.UserRole)
        painter.setFont(theme.mono(13))
        painter.setPen(theme.color('ink'))
        word = painter.fontMetrics().elidedText(index.data(), Qt.ElideRight, area.width())
        used = painter.fontMetrics().horizontalAdvance(word) + 12
        painter.drawText(area, Qt.AlignVCenter | Qt.AlignLeft, word)
        font = QFont(theme.FAMILY)
        font.setPixelSize(12)
        painter.setFont(font)
        painter.setPen(theme.color('mute'))
        painter.drawText(area, Qt.AlignVCenter | Qt.AlignRight, painter.fontMetrics().elidedText(detail, Qt.ElideRight, max(0, area.width() - used)))
        painter.restore()

    def sizeHint(self, option, index):
        return QSize(200, 26)


class Words(QListWidget):
    """The suggestions under the cursor. The editor keeps the keyboard and passes the keys on."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setFocusPolicy(Qt.NoFocus)
        self.setItemDelegate(WordLine(self))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setAccessibleName(T('Suggest words'))
        self.itemClicked.connect(lambda item: self.take())
        self.found, self.field, self.chosen = [], None, False      # not "edit": Qt calls a method of that name
        self.hide()

    def open(self, edit, found, at):
        """found: [(word, what it is, function that inserts it)]; at: a point in the parent, with the height of the line."""
        self.close_list()
        self.field, self.found, self.chosen = edit, found, False
        self.clear()
        for word, detail, _ in found:
            item = QListWidgetItem(word)
            item.setData(Qt.UserRole, detail)
            self.addItem(item)
        self.setCurrentRow(0)
        self.setStyleSheet(f"QListWidget {{ background: {theme.colors['panel']}; border: 1px solid {theme.colors['mute']}; border-radius: 5px; padding: 3px; }}")
        width, height = 270, 26 * len(found) + 10
        room = self.parent().rect()
        below, above = room.bottom() - at.bottom() - 4, at.top() - 4
        up = below < min(height, 90) and above > below
        height = min(height, max(60, above if up else below))
        self.setGeometry(max(0, min(at.left(), room.width() - width - 4)), at.top() - height - 2 if up else at.bottom() + 2, width, height)
        self.show()
        self.raise_()
        edit.words = self

    def close_list(self):
        if self.field is not None:
            self.field.words = None
        self.field = None
        self.hide()

    def take(self):
        insert = self.found[max(0, self.currentRow())][2]
        self.close_list()
        insert()

    def key(self, key, held):
        """True when the key belongs to the list. Enter takes a word only after the arrows chose one: otherwise it is a new line."""
        if held:
            return False
        if key in (Qt.Key_Down, Qt.Key_Up):
            self.setCurrentRow((self.currentRow() + (1 if key == Qt.Key_Down else -1)) % self.count())
            self.chosen = True
        elif key == Qt.Key_Tab or (key in (Qt.Key_Return, Qt.Key_Enter) and self.chosen):
            self.take()
        elif key == Qt.Key_Escape:
            self.close_list()
        else:
            return False
        return True


class Editor:
    """One tab: its text field, and the message and result of the last run."""

    def __init__(self, name, edit):
        self.name, self.edit = name, edit
        self.clear()

    def clear(self):
        self.message, self.error, self.result, self.sql, self.offset = '', False, None, '', 0
        self.failed = None                                  # the statement that failed in the last run and the message of SQLite

    def say(self, message, error=False):
        self.message, self.error = message, error

    @property
    def text(self):
        return self.edit.text()


class EditorTabs(QTabBar):
    def minimumSizeHint(self):
        """By itself the bar keeps room for its scroll buttons, and "+" would stand far away from a single tab."""
        size = self.sizeHint()
        return QSize(min(100, size.width()), size.height())

    def resizeEvent(self, event):
        """The bar scrolled while it was still narrow: start again from the first tab, so that as many as possible are visible."""
        super().resizeEvent(event)
        now, quiet = self.currentIndex(), self.blockSignals(True)
        self.setCurrentIndex(0)
        self.setCurrentIndex(now)
        self.blockSignals(quiet)


# ---------------------------------------------------------------- the tab

class ResultChart(QWidget):
    """The result as a picture, with its axes chosen from the columns. The side panel has the larger version with several series."""
    MOST = 1000

    def __init__(self, tab):
        super().__init__()
        self.tab, self.result, self.x, self.y, self.kind = tab, None, '', '', 'bar'
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 6, 12, 8)
        self.body = column(gap=8)
        layout.addWidget(self.body)

    def show_result(self, result):
        from .dock import Chart  # dock.py needs this file
        self.result, rows = result, result.rows[:self.MOST]
        numeric = [n for i, n in enumerate(result.columns) if result.columns.index(n) == i and any(r[i] is not None for r in rows) and all(r[i] is None or isinstance(r[i], (int, float)) for r in rows)]
        if not numeric:
            replace_children(self.body, label(T('A chart needs a column with numbers. Try count(*) or sum() together with GROUP BY.')), 'stretch')
            return
        names = list(dict.fromkeys(result.columns))
        if self.x not in names:
            self.x = next((n for n in names if n not in numeric), names[0])
        if self.y not in numeric:
            self.y = next((n for n in reversed(numeric) if n != self.x), numeric[0])

        def choose(key):
            def change(value):
                setattr(self, key, value)
                later(self, lambda: self.show_result(self.result))
            return change
        chart = Chart(result.columns, rows, {'x': self.x, 'ys': [self.y], 'type': self.kind, 'shape': 'circle'})
        chart.setMinimumHeight(170)
        chart.setMaximumHeight(520)
        chart.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        boxes = [field(T('X axis'), select(names, self.x, choose('x'), 'resultX')), field(T('Y axis'), select(numeric, self.y, choose('y'), 'resultY')),
                 field(T('Type'), select([('bar', T('Bars')), ('line', T('Line')), ('point', T('Points'))], self.kind, choose('kind'), 'resultType'))]
        more = label(T('The first {0} rows are drawn.', f'{self.MOST:,}'), 'hint') if len(result.rows) > self.MOST else None
        replace_children(self.body, Flow(*boxes, gap=12), chart, more)
        self.body.layout().setStretch(1, 1)


class Execute(Tab):
    takes_focus = True

    def __init__(self, window):
        super().__init__(window)
        self.title = T('Execute SQL')
        self.prefs = window.prefs
        self.editors, self.active, self.running, self._columns, self._shown = [], 0, False, {}, None
        self.path = home() / 'sql.json'
        self.timer = QTimer(self, singleShot=True, interval=400)
        self.timer.timeout.connect(self.keep)
        self._build()
        try:
            saved = json.loads(self.path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            saved = None                                    # first start, or a damaged file
        self.restore(saved)
        if not self.editors:
            self.add('SQL 1', EXAMPLE)
        window.installEventFilter(self)

    def _build(self):
        self.run_button = button(T('Execute All'), self.run, 'primary', tip='Ctrl+Enter, F5', name='executeAll', icon='play')
        self.tools = toolbar(
            self.run_button, button(T('Execute Current'), lambda: self.run(True), 'quiet', tip=T('The statement at the cursor. Shift+F5'), icon='line'),
            button(T('Ask'), lambda: self.asking.open(), 'quiet', tip=T('Write SQL from a question in plain words, or have SQL explained'), icon='ask'),
            button(T('Step by Step'), self.steps, 'quiet', tip=T('Shows what each clause of the SELECT at the cursor does'), icon='steps'),
            menu_button(T('Speed'), [(T('Explain Plan'), self.explain), (T('Suggest Indexes'), self.advise)]),
            menu_button(T('Edit'), [(T('Format'), self.format), (T('Find and replace'), lambda: self.find.open()), (T('Comment or uncomment'), lambda: self.input.comment()), (T('Query builder'), self.builder)]),
            menu_button(T('File'), [(T('Open SQL file'), self.open_file), (T('Save SQL file'), self.save_file), (T('Rename editor'), self.rename), (T('Print SQL'), lambda: print_text(self.app, self.editor.name, self.editor.text))]),
            menu_button(T('Results'), [(T('Export as CSV'), lambda: self.export('csv')), (T('Export as Excel'), lambda: self.export('xlsx')), (T('Export as JSON'), lambda: self.export('json')),
                                       (T('Copy with column names'), lambda: self.copy('names')), (T('Save query as view'), self.save_view), (T('Print results'), self.print_results)]))
        self.bar = EditorTabs()
        self.bar.setObjectName('editorTabs')
        self.bar.setAccessibleName(T('SQL editors'))
        self.bar.setExpanding(False)
        self.bar.setDrawBase(False)
        self.bar.setElideMode(Qt.ElideNone)
        self.bar.setContextMenuPolicy(Qt.CustomContextMenu)
        self.bar.currentChanged.connect(self.open)
        self.bar.tabBarDoubleClicked.connect(lambda i: i >= 0 and self.rename())
        self.bar.customContextMenuRequested.connect(self._bar_menu)
        self.new_button = button('+', self.new, 'plain', tip=T('New editor'))
        self.new_button.setAccessibleName(T('New editor'))
        self.find = FindBar(self.app, self.find_next, self.replace_one, self.replace_all, lambda: self.input.setFocus())
        self.asking = AskBar(self)
        self.fix_button = button(T('Suggest a fix'), self.asking.fix, icon='ask')
        self.stack = QStackedWidget()
        self.stack.setMinimumHeight(70)
        self.message = label('')
        self.message.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.message.setContentsMargins(12, 8, 12, 8)
        self.message.setAccessibleName(T('Results'))
        self.grid = Grid(self.prefs, on_select=self.send_cell, on_range=lambda text: self.range.setText(text))
        self.grid.setMinimumHeight(90)
        self.grid.setContextMenuPolicy(Qt.CustomContextMenu)
        self.grid.customContextMenuRequested.connect(self._grid_menu)
        self.range = label('', 'hint', wrap=False)
        self.pages = QVBoxLayout()
        self.foot = row(self.pages, self.range, 'stretch', margins=(12, 4, 12, 4))
        self.foot.setObjectName('foot')
        self.foot.setAttribute(Qt.WA_StyledBackground)
        self.split = QSplitter(Qt.Vertical)
        self.split.setChildrenCollapsible(False)
        self.split.setHandleWidth(3)
        self.split.addWidget(self.stack)
        self.as_table = button(T('Table'), lambda: self.show_as('table'), 'segment', checkable=True, icon='table')
        self.as_chart = button(T('Chart'), lambda: self.show_as('chart'), 'segment', checkable=True, icon='chart')
        self.shape = 'table'
        self.head = row(self.message, self.fix_button, self.as_table, self.as_chart, gap=4, margins=(0, 0, 12, 0))
        self.head.layout().setStretch(0, 1)
        self.head.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)     # else a message alone would stand in the middle
        self.chart = ResultChart(self)
        self.blank = column(label(T('The result will stand here'), 'h3'), label(T('Write SQL above and press Execute All. Ctrl+Enter does the same. When text is selected, only that part runs.')),
                            Flow(button(T('Build a query by clicking'), self.builder, icon='builder'), button(T('See how this query works'), self.steps, icon='steps'), gap=8), gap=10, margins=(12, 14, 12, 12), stretch=True)
        self.split.addWidget(column(self.head, self.grid, self.chart, self.blank, gap=0))
        self.split.widget(1).layout().addStretch(0)
        self.split.setStretchFactor(0, 0)
        self.split.setStretchFactor(1, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        for w in (self.tools, row(self.bar, self.new_button, 'stretch', gap=2, margins=(12, 6, 12, 0)), self.find, self.asking):
            layout.addWidget(w)
        layout.addWidget(self.split, 1)
        layout.addWidget(self.foot)
        self.words = Words(self)
        Shortcut(self, ['Ctrl+Return', 'Ctrl+Enter', 'F5'], self.run)
        Shortcut(self, ['Shift+F5', 'Ctrl+Shift+Return', 'Ctrl+Shift+Enter'], lambda: self.run(True))
        Shortcut(self, 'Ctrl+F', self.find.open)
        Shortcut(self, 'F3', self.find.go)
        Shortcut(self, 'Shift+F3', lambda: self.find.go(back=True))
        Shortcut(self, 'Ctrl+/', lambda: self.input.comment())
        Shortcut(self, 'Ctrl+Space', lambda: self.suggest(True))
        self._look()

    def _look(self):
        c = theme.colors
        self.bar.setStyleSheet(f'''
            QTabBar::tab {{ background: transparent; color: {c['mute']}; border: 1px solid transparent; border-bottom: 0; border-top-left-radius: 5px; border-top-right-radius: 5px; padding: 5px 10px; min-width: 40px; }}
            QTabBar::tab:hover {{ color: {c['ink']}; }}
            QTabBar::tab:selected {{ background: {c['soft']}; color: {c['ink']}; border-color: {c['line']}; }}
            QTabBar::tab:focus {{ text-decoration: underline; }}
            QTabBar QToolButton {{ min-height: 22px; padding: 0; border: 0; background: {c['panel']}; }}''')
        beside = Qt.Horizontal if self.prefs['sqlBeside'] else Qt.Vertical
        if self.split.orientation() != beside or not getattr(self, '_sized', False):
            self._sized = self.isVisible()                  # before that there is no size to divide
            self.split.setOrientation(beside)
            whole = self.split.width() if self.prefs['sqlBeside'] else self.split.height()
            part = whole // 2 if self.prefs['sqlBeside'] else max(130, whole * 36 // 100)
            self.split.setSizes([part, max(1, whole - part)])
        for e in self.editors:
            e.edit.look()
        for i in range(self.bar.count()):
            b = self.bar.tabButton(i, QTabBar.RightSide)
            if b:
                b.setIcon(theme.icon('close', 'mute', 12))

    # ---------------------------------------------------------------- what the window calls

    def refresh(self, schema=True):
        if schema:
            self._columns = {}
        self._look()
        self.show_result()

    def reset(self):
        self._columns = {}
        for e in self.editors:
            e.clear()

    def state(self):
        return {'active': self.active, 'editors': [{'name': e.name, 'text': e.text} for e in self.editors]}

    def restore(self, state):
        """Puts back the editors of state(). Anything else is ignored: the file may have been changed by hand."""
        try:
            found = [(str(e['name']), str(e['text'])) for e in state['editors']]
            active = int(state.get('active') or 0)
        except (TypeError, KeyError, AttributeError, ValueError):
            return
        if not found:
            return
        for e in self.editors:
            self.stack.removeWidget(e.edit)
            e.edit.deleteLater()
        self.editors, self.active = [], 0
        for name, text in found:
            self._make(name, text)
        self._tabs(active if 0 <= active < len(found) else 0)

    def keep(self):
        """The text of the editors survives a restart."""
        self.timer.stop()
        with contextlib.suppress(OSError):                  # the disk is full or the folder is locked
            write_file(self.path, json.dumps(self.state(), ensure_ascii=False).encode('utf-8', 'surrogatepass'))

    def eventFilter(self, watched, event):
        if watched is self.app and event.type() == QEvent.Close and self.timer.isActive():
            self.keep()
        return False

    def showEvent(self, event):
        super().showEvent(event)
        if not event.spontaneous():
            self.input.setFocus()

    # ---------------------------------------------------------------- the editors

    @property
    def editor(self):
        return self.editors[self.active]

    @property
    def input(self):
        """The text field of the active editor."""
        return self.editor.edit

    def _make(self, name, text):
        edit = SqlEdit(self.prefs, text)
        e = Editor(name, edit)
        edit.textChanged.connect(lambda: self._typed(edit))
        edit.left.connect(self.words.close_list)
        edit.verticalScrollBar().valueChanged.connect(self.words.close_list)
        self.editors.append(e)
        self.stack.addWidget(edit)

    def _typed(self, edit):
        """textChanged also comes when only colors change, so the number of the change decides."""
        now = edit.document().revision()
        if now == getattr(edit, 'revision', None):
            return
        edit.revision = now
        self.timer.start()
        self.words.close_list()
        if edit.hasFocus() and not getattr(self, '_inserting', False):
            QTimer.singleShot(0, lambda: edit is self.input and self.suggest())     # the cursor moves only after this signal

    def _tabs(self, active):
        self.bar.blockSignals(True)
        while self.bar.count():
            self.bar.removeTab(0)
        for e in self.editors:
            i = self.bar.addTab((e.name[:29] + '…' if len(e.name) > 30 else e.name).replace('&', '&&'))
            self.bar.setTabToolTip(i, f'<qt>{escape(e.name)}</qt>' if len(e.name) > 30 else '')
            if len(self.editors) > 1:
                b = button('', lambda e=e: self.close_editor(self.editors.index(e)), 'plain', tip=T('Close {0}', e.name))
                b.setIcon(theme.icon('close', 'mute', 12))
                b.setIconSize(QSize(12, 12))
                b.setStyleSheet('min-height: 18px; max-height: 18px; min-width: 18px; max-width: 18px; padding: 0;')
                self.bar.setTabButton(i, QTabBar.RightSide, b)
        self.bar.setCurrentIndex(active)
        self.bar.blockSignals(False)
        self.open(active)

    def add(self, name, text=''):
        self._make(name, text)
        self._tabs(len(self.editors) - 1)

    def new(self):
        numbers = [int(m[1]) for e in self.editors if (m := re.fullmatch(r'SQL (\d{1,9})', e.name))]
        self.add(f'SQL {max(numbers, default=0) + 1}')
        self.input.setFocus()

    def open(self, i):
        if not 0 <= i < len(self.editors):
            return
        self.words.close_list()
        self.active = i
        if self.bar.currentIndex() != i:
            self.bar.setCurrentIndex(i)
        self.stack.setCurrentWidget(self.input)
        self.keep()
        self.show_result()

    def rename(self):
        name = line_edit(self.editor.name, name='editorName')
        if ask(self.app, T('Rename editor'), field(T('Name'), name)) and name.text().strip():
            self.editor.name = name.text().strip()
            self._tabs(self.active)

    def close_editor(self, n):
        e = self.editors[n]
        if len(self.editors) < 2 or (e.text.strip() and not confirm(self.app, T('Close {0}?', e.name), T('Its SQL text will be lost.'), T('Close'))):
            return
        self.editors.pop(n)
        self.stack.removeWidget(e.edit)
        e.edit.deleteLater()
        self._tabs(min(self.active - (n < self.active), len(self.editors) - 1))

    def _bar_menu(self, point):
        i = self.bar.tabAt(point)
        if i >= 0:
            self.open(i)
            menu = QMenu(self)
            fill_menu(menu, [(T('Rename editor'), self.rename), (T('Close'), lambda: self.close_editor(i), len(self.editors) > 1)])
            menu.popup(self.bar.mapToGlobal(point))

    def _grid_menu(self, point):
        menu, some = QMenu(self), bool(self.grid.cells())
        fill_menu(menu, [(T('Copy'), lambda: self.copy('plain'), some), (T('Copy with column names'), lambda: self.copy('names'), some)])
        menu.popup(self.grid.viewport().mapToGlobal(point))

    def insert(self, text):
        """Writes text at the cursor, in place of the selection."""
        self._quietly(lambda: self.input.splice(*self.input.selection(), text))
        self.input.setFocus()

    def _quietly(self, fn):
        """Changes made by the program do not open the list of suggestions."""
        self._inserting = True
        try:
            fn()
        finally:
            self._inserting = False

    def set_text(self, text):
        self._quietly(lambda: self.input.splice(0, len(self.input.text()), text))

    def format(self):
        self.app.attempt(lambda: self.set_text(format_sql(self.input.text())))

    def builder(self):
        self.app.show_tab('tools')
        tools = self.app.tabs['tools']
        if hasattr(tools, 'open'):
            tools.open('builder')

    # ---------------------------------------------------------------- suggestions while typing

    def columns_of(self, table):
        if table not in self._columns:
            try:
                self._columns[table] = [c.name for c in self.app.db.describe(table).columns]
            except sqlite3.Error:
                self._columns[table] = []                   # a broken view
        return self._columns[table]

    def suggest(self, asked=False):
        """Lists words that fit at the cursor. asked: Ctrl+Space, which works even when the preference is off."""
        self.words.close_list()
        if (not asked and not self.prefs['complete']) or self.running:
            return
        edit, db = self.input, self.app.db
        whole, at = edit.text(), edit.selection()[1]
        near = max(0, at - NEAR)
        text = whole[near:at]
        last = next(reversed(tokenize(text)), None)
        if last and last.kind in ('string', 'comment'):
            return
        quoted = last and last.kind == 'name' and (len(last.text) == 1 or last.text[-1] not in '"`]')
        before = text[:last.start] if quoted else text
        m = WORD.search(before)
        alias, word = (m[1] if before.endswith('.') else None, last.text[1:]) if quoted else (m[1], m[2] or '')
        start = near + last.start if quoted else at - len(word)
        if not asked and not alias and len(word) < 2:
            return
        s = self._statement(whole[near:at + NEAR], at - near)
        found = [f for f in self._candidates(db, s.sql if s else '', alias) if f[0].lower().startswith(word.lower()) and (asked or f[0].lower() != word.lower())]
        found = list({f[0]: f for f in reversed(found)}.values())[::-1][:12]
        if not found:
            return

        def insert(text):
            self._quietly(lambda: edit.splice(start, at, text))
        cursor = edit.textCursor()
        cursor.setPosition(to_qt(whole, start))
        r = edit.cursorRect(cursor)
        place = QRect(edit.viewport().mapTo(self, r.topLeft()), r.size())
        self.words.open(edit, [(name, detail, lambda text=text: insert(text)) for name, detail, text in found], place)

    def _candidates(self, db, statement, alias):
        """[(word, what it is, text to insert)]"""
        try:
            tables = db.table_names()
        except sqlite3.Error:
            return []
        split = {t: db.split(t) for t in tables}

        def columns(t):
            return [(c, db.label(t), plain_name(c)) for c in self.columns_of(t)]

        def table(t, full=True):
            schema, name = split[t]
            return (db.label(t) if full else name, T('table'), plain_name(name) if schema == 'main' or not full else f'{plain_name(schema)}.{plain_name(name)}')
        if alias:                                           # after "b." only the columns of b, which may be an alias
            m = re.search(rf'(?:\b(?:FROM|JOIN)|,)\s*(?:\w+\.)?("(?:[^"]|"")+"|\w+)\s+(?:AS\s+)?{re.escape(alias)}\b', statement, re.I)
            name = (unquote(m[1]) if m else alias).lower()
            found = [c for t in tables if split[t][1].lower() == name for c in columns(t)]
            return found or [table(t, False) for t in tables if split[t][0] == alias]
        used = {unquote(t.text).lower() for t in tokenize(statement) if t.kind in ('word', 'name', 'keyword')}
        near = [t for t in tables if split[t][1].lower() in used]
        words = [k if self.prefs['upperKeywords'] else k.lower() for k in sorted(KEYWORDS)]
        return ([c for t in near or tables for c in columns(t)] + [table(t) for t in tables] + [(k, T('keyword'), k) for k in words]
                + [(f, T('function'), f) for f in [*FUNCTIONS, *db.functions]])

    # ---------------------------------------------------------------- find and replace

    def find_next(self, pattern, back=False):
        text, (a, b) = self.input.text(), self.input.selection()
        found = [m.span() for m in pattern.finditer(text) if m[0]]
        if not found:
            self.app.toast(T('Nothing found.'))
            return
        n = next((i for i in reversed(range(len(found))) if found[i][1] <= a), len(found) - 1) if back else next((i for i, (s, _) in enumerate(found) if s >= b), 0)
        self.input.select(*found[n])
        if not self.find.isAncestorOf(QApplication.focusWidget() or self):      # Enter in the search field goes on searching
            self.input.setFocus()
        self._say(T('{0} of {1} matches', n + 1, len(found)))

    def replace_one(self, pattern, text):
        value, (a, b) = self.input.text(), self.input.selection()
        m = next((m for m in pattern.finditer(value) if m.span() == (a, b)), None)
        if m and b > a:
            new = self.find.replacement(text)
            new = new(m) if callable(new) else m.expand(new)
            self._quietly(lambda: self.input.splice(a, b, new))
        self.find_next(pattern)

    def replace_all(self, pattern, text):
        new, n = pattern.subn(self.find.replacement(text), self.input.text())
        if n:
            self.set_text(new)
        self.app.toast(T('{0} replaced.', n))

    # ---------------------------------------------------------------- running

    @staticmethod
    def _statement(text, at):
        found = split_statements(text)
        return next((s for s in found if at <= s.end + 1), found[-1] if found else None)

    def current_statement(self):
        """The statement at the cursor, or the last one before it."""
        return self._statement(self.input.text(), self.input.selection()[0])

    def _chosen(self, only_current):
        """What to run: the current statement, the selected text, or everything."""
        text, (a, b) = self.input.text(), self.input.selection()
        if only_current:
            return [s for s in [self.current_statement()] if s]
        if a == b:
            return split_statements(text)
        return [Statement(s.sql, s.start + a, s.end + a, s.line + text.count('\n', 0, a), s.keyword) for s in split_statements(text[a:b])]

    @staticmethod
    def writes(db, sql):
        """Would this statement change the file? SQLite says so in the first steps of its program."""
        try:
            return any(r[1] == 'Transaction' and r[3] for r in db.con.execute('EXPLAIN ' + sql))
        except (sqlite3.Error, sqlite3.Warning):
            return False                                    # it is wrong, or already an EXPLAIN

    def run(self, only_current=False):
        """Runs all statements, the selected text, or the current statement. Stops at the first error."""
        if self.running or self.app.running:
            return
        self.words.close_list()
        e, db, todo = self.editor, self.app.db, self._chosen(only_current)
        if not todo:
            e.say(T('There is no SQL to run.'))
            self.show_result()
            return
        e.clear()
        ms, affected, changed, last = 0, 0, False, None
        self.running = True
        self._say(T('Running …'))
        try:
            with self.app.working() as beat:
                for s in todo:
                    last = s
                    if beat:
                        beat()                              # many short statements: the window and Stop stay alive between them
                    if self.app.stopped:
                        raise sqlite3.OperationalError('interrupted')
                    r = db.execute(s)
                    ms, affected, changed = ms + r.ms, affected + r.affected, changed or r.changed
                    if r.columns:
                        e.result, e.sql = r, s.sql
            parts = [T('{0} {1} run in {2} ms', len(todo), T('statement') if len(todo) == 1 else T('statements'), f'{ms:.1f}')]
            if e.result:
                parts.append(T('{0} rows returned{1}', f'{len(e.result.rows):,}', T(' (stopped there, the query has more)') if e.result.truncated else ''))
            if affected:
                parts.append(T('{0} rows changed', f'{affected:,}'))
            e.say('. '.join(parts) + '.')
        except ERRORS as x:
            if self.app.stopped:
                e.say(T('The query was stopped.'))
            else:
                e.say(self._problem(last, x) + self._before(todo.index(last)), True)
                e.failed = (last.sql, str(x))
            if last and e is self.editor and self.app.tab is self:
                self.input.select(last.start, last.end)
        finally:
            self.running = False
        self.app.changed(changed)

    def _problem(self, s, x):
        hint = self.app.explain(str(x))
        return T('Line {0}: {1}.{2}', s.line, str(x).rstrip('.'), hint and ' ' + hint)

    @staticmethod
    def _before(done):
        return T(' (The {0} before it did run.)', T('statement') if done == 1 else f"{done}{T(' statements')}") if done else ''

    def explain(self):
        s, e = self.current_statement(), self.editor
        if not s or self.running:
            return
        e.clear()
        try:
            depth, rows = {0: -1}, []
            for n, parent, _, text in self.app.db.query('EXPLAIN QUERY PLAN ' + s.sql, who='user').rows:
                depth[n] = depth.get(parent, -1) + 1
                rows.append(('\u2003' * depth[n] + text,))
            e.result = Result(['plan'], rows)
            e.say(T('How SQLite will run this statement. SCAN reads the whole table, SEARCH uses an index.'))
        except ERRORS as x:
            e.say(self._problem(s, x), True)
        self.show_result()

    def advise(self):
        """Tries indexes for the current query and offers the ones that SQLite would use."""
        s, db, found = self.current_statement(), self.app.db, []
        if not s or s.keyword not in ('SELECT', 'WITH') or self.writes(db, s.sql):
            self.app.toast(T('Place the cursor in a SELECT statement.'))
            return

        def run():
            # First once alone, where Stop works. While indexes are tried, Stop would drop all pending changes, see Database.step.
            with self.app.working():
                for _ in db.con.execute(s.sql):
                    pass
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                found.append(analysis.advise_indexes(db, s.sql))
            finally:
                QApplication.restoreOverrideCursor()
        try:
            run()
        except ERRORS as x:
            self.app.toast(T('The query was stopped.') if self.app.stopped else x, not self.app.stopped)
            return
        a = found[0]

        def plan(title, lines):
            return column(label(title, 'h3'), sql_block('\n'.join(lines), self.prefs), gap=4)
        if not a.indexes:
            ask(self.app, T('Suggest indexes'), label(T('No single index would change how SQLite runs this query.')), plan(T('Plan now'), a.plan_before), ok=T('Done'), cancel=False)
            return
        boxes = [(check(f'{i.table} ({i.column})', True), i.sql) for i in a.indexes]

        def create():
            chosen = [sql for box, sql in boxes if box.isChecked()]
            if chosen:
                db.run_schema(*chosen)
        text = T('SQLite would use {0}. Measured here: {1} ms without, {2} ms with.', T('this index') if len(boxes) == 1 else T('these indexes'), f'{a.before:.1f}', f'{a.after:.1f}')
        if ask(self.app, T('Suggest indexes'), label(text), *(box for box, _ in boxes), plan(T('Plan now'), a.plan_before), plan(T('Plan with index'), a.plan_after),
               label(T('An index makes the file larger and writing a little slower.'), 'hint'), ok=T('Create'), wide=True, on_ok=create):
            self.app.changed(True)

    # ---------------------------------------------------------------- the result

    def _say(self, text, error=False):
        set_kind(self.message, role='error' if error else '')
        self.message.setText(text)

    def show_result(self):
        """The message and the visible page of the result. The selected cell stays when the result is the same as before."""
        if self.app.tab is not self or self.running:
            return
        e, size = self.editor, self.prefs['pageSize']
        self._say(e.message or T('Ctrl+Enter runs everything, or only the selected text. Ctrl+Space suggests words.'), e.error)
        result, total = e.result, len(e.result.rows) if e.result else 0
        e.offset = min(e.offset // size, max(0, (total - 1) // size)) * size
        rows = result.rows[e.offset:e.offset + size] if result else []
        if self._shown is None or self._shown[0] is not result:
            self.grid.set_columns([GridColumn(name, i) for i, name in enumerate(result.columns)] if result else [])
        elif self._shown[1] != e.offset:
            self.grid.setCurrentIndex(QModelIndex())
        self._shown = result, e.offset
        self.grid.set_rows(rows, e.offset + 1)
        while self.pages.count():
            old = self.pages.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        if total > size:
            self.pages.addWidget(pager(e.offset, size, total, self.go))
        chart = bool(result) and self.shape == 'chart'
        self.fix_button.setVisible(bool(e.failed))
        for w, on in ((self.foot, bool(result) and not chart), (self.head, bool(result or e.message)), (self.as_table, bool(result)), (self.as_chart, bool(result)), (self.grid, bool(result) and not chart), (self.chart, chart), (self.blank, not result and not e.message)):
            w.setVisible(on)
        self.as_table.setChecked(not chart)
        self.as_chart.setChecked(chart)
        if chart:
            self.chart.show_result(result)
        self.app.dock.set_data(result.columns if result else [], rows, (lambda: result.rows) if total > size else None)
        if self.grid.cell:
            self.send_cell(*self.grid.cell)
        else:
            self.app.dock.set_cell(None)

    def show_as(self, shape):
        self.shape = shape
        self.show_result()

    def steps(self):
        s = self.current_statement()
        if s:
            self.app.tabs['steps'].open(s.sql)
        else:
            self.app.toast(T('There is no SQL to run.'))

    def go(self, offset):
        self.editor.offset = offset
        self.show_result()

    def send_cell(self, r, c):
        e = self.editor
        self.app.dock.set_cell({'value': e.result.rows[e.offset + r][c], 'label': T('{0}, row {1}', e.result.columns[c], e.offset + r + 1), 'apply': None})

    def copy(self, kind):
        copy_text(self.app, self.grid.selection_text(kind))

    # ---------------------------------------------------------------- files

    def open_file(self):
        paths, _ = QFileDialog.getOpenFileNames(self.app, T('Open SQL file'), '', f"SQL (*.sql *.txt);;{T('All files')} (*)")
        for path in paths:
            self.app.attempt(lambda path=path: self.add(Path(path).name, decode(Path(path).read_bytes())))

    def save_file(self):
        save_as(self.app, re.sub(r'\.sql$', '', self.editor.name, flags=re.I) + '.sql', self.editor.text)

    def export(self, kind):
        r = self.editor.result
        if not r:
            self.app.toast(T('Run a query first.'), True)
            return
        make = {'csv': lambda: '\ufeff' + stringify(r.columns, r.rows, text_of), 'xlsx': lambda: xlsx.write([('result', r.columns, r.rows)]), 'json': lambda: Database.to_json(r.columns, r.rows)}
        save_as(self.app, f'result.{kind}', make[kind])

    def print_results(self):
        r = self.editor.result
        if not r:
            self.app.toast(T('Run a query first.'), True)
            return
        print_table(self.app, self.editor.name, r.columns, r.rows)

    def save_view(self):
        sql = self.editor.sql
        if not re.match(r'(SELECT|WITH|VALUES)\b', sql, re.I):
            self.app.toast(T('Run a SELECT query first.'), True)
            return
        name = line_edit(name='viewName')

        def save():
            if not name.text().strip():
                raise ValueError(T('Give the view a name.'))
            self.app.db.run_schema(f'CREATE VIEW {ident(name.text().strip())} AS {sql}')
        if ask(self.app, T('Save query as view'), field(T('View name'), name), sql_block(sql, self.prefs, 260), ok=T('Save'), on_ok=save):
            self.app.changed(True)
            self.app.toast(T('View {0} was created.', name.text().strip()))
