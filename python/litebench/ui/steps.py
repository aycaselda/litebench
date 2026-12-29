"""How a query works: plays a SELECT clause by clause and shows the real rows after each one. The work is done in core/steps.py."""
from PySide6.QtCore import QAbstractTableModel, QEasingCurve, QModelIndex, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QColor, QFont, QTextCursor
from PySide6.QtWidgets import QAbstractItemView, QSplitter, QTableView, QTextEdit, QVBoxLayout

from ..core import analysis, steps
from ..core.database import text_of
from ..core.i18n import T
from ..core.sqltext import ident, split_statements
from . import theme
from .app import Tab
from .execute import SqlEdit
from .widgets import ERRORS, Flow, Shortcut, button, column, label, menu_button, row, set_kind, to_qt, toolbar

EXAMPLE = '''SELECT b.title, a.name AS author, count(*) AS loans
FROM loans l
JOIN books b ON b.id = l.book_id
JOIN authors a ON a.id = b.author_id
WHERE b.year >= 1950
GROUP BY b.id
HAVING loans >= 10
ORDER BY loans DESC
LIMIT 5;'''
PAUSE = 3200                                                # milliseconds for each step while it plays
BANDS = ('blue', 'ochre', 'leaf', 'plum')


def mixed(name, part):
    """A color of the theme, laid thinly over the background."""
    a, b = theme.color(name), theme.color('panel')
    return QColor(*(round(x * part + y * (1 - part)) for x, y in zip((a.red(), a.green(), a.blue()), (b.red(), b.green(), b.blue()))))


class Rows(QAbstractTableModel):
    """The rows of one stage. fade runs from 0 to 1 when the stage appears: dropped rows turn pale, new columns and groups get their color."""

    def __init__(self):
        super().__init__()
        self.stage, self.fade, self.null = None, 1, 'NULL'

    def set_stage(self, stage):
        self.beginResetModel()
        self.stage = stage
        self.endResetModel()

    def set_fade(self, value):
        self.fade = value
        if self.stage and self.stage.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(self.rowCount() - 1, self.columnCount() - 1))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() or not self.stage else len(self.stage.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() or not self.stage else len(self.stage.columns)

    def headerData(self, n, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and self.stage:
            if orientation == Qt.Horizontal:
                return self.stage.columns[n]
            return T('Group {0}', self.stage.groups[n]) if self.stage.groups else str(n + 1)
        if role == Qt.TextAlignmentRole and orientation == Qt.Horizontal:
            return int(Qt.AlignLeft | Qt.AlignVCenter)
        return None

    def data(self, index, role=Qt.DisplayRole):
        s, r, c = self.stage, index.row(), index.column()
        v, gone = s.rows[r][c], s.kept is not None and not s.kept[r]
        if role == Qt.DisplayRole:
            return self.null if v is None else T('BLOB, {0} bytes', f'{len(v):,}') if isinstance(v, bytes) else text_of(v)[:200].replace('\n', ' ↵ ')
        if role == Qt.TextAlignmentRole:
            return int(Qt.AlignVCenter | (Qt.AlignRight if isinstance(v, (int, float)) else Qt.AlignLeft))
        if role == Qt.BackgroundRole:
            if gone:
                return mixed('brick', .12 * self.fade)
            if s.kept is not None:
                return mixed('leaf', .16 * self.fade)
            if s.groups:
                return mixed(BANDS[s.groups[r] % len(BANDS)], .2 * self.fade)
            return mixed('leaf', .16 * self.fade) if c in s.fresh else None
        if role == Qt.ForegroundRole:
            return theme.color('mute') if gone or v is None else theme.color('ink')
        if role == Qt.FontRole and (gone or v is None):
            font = QFont(theme.FAMILY)
            font.setPixelSize(14)
            font.setStrikeOut(gone and self.fade > .5)
            font.setItalic(v is None)
            return font
        return None


class Steps(Tab):
    needs_room = True

    def __init__(self, window):
        super().__init__(window)
        self.title = T('How a query works')
        self.stages, self.at, self.other, self.seen, self.started = [], 0, None, None, False
        self.edit = SqlEdit(window.prefs, EXAMPLE)
        self.edit.setMinimumHeight(90)
        self.known = EXAMPLE
        self.edit.textChanged.connect(self._typed)
        self.start_button = button(T('Show the steps'), self.start, 'primary', 'Ctrl+Enter', icon='steps')
        self.tools = toolbar(self.start_button, menu_button(T('Examples'), self._examples), button(T('Take from Execute SQL'), self.take, 'quiet', icon='sql'))
        self.line = Flow(gap=6)
        self.text, self.where = label(''), label('', 'hint', wrap=False)
        self.text.setStyleSheet('font-size: 16px;')
        self.back = button(T('Previous'), lambda: self.go(self.at - 1), icon='left')
        self.play_button = button(T('Play'), self.play, icon='play')
        self.next = button(T('Next'), lambda: self.go(self.at + 1), icon='right')
        self.model = Rows()
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.setAccessibleName(T('Rows after this step'))
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.setFocusPolicy(Qt.ClickFocus)
        self.foot = row(self.where, 'stretch', margins=(12, 5, 12, 5))
        self.foot.setObjectName('foot')
        self.foot.setAttribute(Qt.WA_StyledBackground)
        self.shown = column(column(self.line, self.text, row(self.back, self.play_button, self.next, 'stretch', gap=6), gap=12, margins=(16, 14, 16, 12)), gap=0)
        self.shown.layout().addWidget(self.table, 1)
        self.shown.layout().addWidget(self.foot)
        split = QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(3)
        split.addWidget(self.edit)
        split.addWidget(self.shown)
        split.setSizes([215, 600])
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.tools)
        layout.addWidget(split, 1)
        self.timer = QTimer(self, interval=PAUSE)
        self.timer.timeout.connect(self._tick)
        self.motion = QVariantAnimation(self, startValue=0.0, endValue=1.0, duration=650)
        self.motion.setEasingCurve(QEasingCurve.OutCubic)
        self.motion.valueChanged.connect(self.model.set_fade)
        Shortcut(self, ['Ctrl+Return', 'Ctrl+Enter', 'F5'], self.start)
        for keys, move in (('Alt+Left', -1), ('Alt+Right', 1)):
            Shortcut(self, keys, lambda move=move: self.go(self.at + move))
        self._show()

    # ---------------------------------------------------------------- what the window calls

    @property
    def db(self):
        return self.other or self.app.db

    def refresh(self, schema=True):
        if self.other:
            try:
                self._state()
            except ERRORS:                                  # the exercise set was closed in the meantime
                self.other, self.stages = None, []
        self.edit.look()
        self.model.null = self.app.prefs['nullText']
        if not self.started:                                # the first visit shows something at once
            self.started = True
            if self.app.db.name != 'library.db':
                self.set_text(self._example())
            if self.edit.text().strip():
                self.start(quiet=True)
        elif self.stages and self.seen != self._state():
            self.start(quiet=True)
        else:
            self._show()

    def reset(self):
        self.other, self.started, self.stages = None, False, []
        if self.app.db.name == 'library.db':
            self.set_text(EXAMPLE)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.stop()

    def _state(self):
        return id(self.db), self.db.fingerprint()

    # ---------------------------------------------------------------- the query

    def open(self, sql, db=None):
        """Shows the steps of a query. db: another database than the open one, for the exercises."""
        self.other, self.started = db, True
        self.set_text(sql.strip())
        self.app.show_tab('steps')
        self.start()

    def set_text(self, sql):
        self.edit.splice(0, len(self.edit.text()), sql)

    def take(self):
        s = self.app.tabs['execute'].current_statement()
        if s:
            self.open(s.sql)
        else:
            self.app.toast(T('There is no SQL in Execute SQL.'))

    def _example(self):
        """A query over the open database: the rows of one table counted for another one."""
        try:
            tables = analysis.model(self.app.db)
            for t in tables:
                for k in t.links:
                    parent = next((p for p in tables if p.name == k.table and p is not t), None)
                    name = parent and next((c.name for c in parent.columns if not c.pk and any(w in c.type.upper() for w in ('TEXT', 'CHAR'))), None)
                    if name and k.to:
                        return f'SELECT p.{ident(name)}, count(*) AS n\nFROM {ident(t.name)} c\nJOIN {ident(parent.name)} p ON p.{ident(k.to)} = c.{ident(k.column)}\nGROUP BY p.{ident(k.to)}\nORDER BY n DESC\nLIMIT 5;'
            names = [n for n in self.app.db.table_names(views=False) if n != 'sqlite_sequence']
        except ERRORS:
            names = []
        return f'SELECT *\nFROM {ident(names[0])}\nLIMIT 10;' if names else ''

    def _examples(self):
        def use(sql):
            return lambda: self.open(sql)
        if self.app.db.name != 'library.db':
            return [(T('Count rows of a table'), use(self._example()), bool(self._example()))]
        return [(T('The most borrowed books'), use(EXAMPLE)), (T('Books of one genre'), use("SELECT title, year\nFROM books\nWHERE genre = 'Novel'\nORDER BY year;")),
                (T('Authors without a book'), use('SELECT a.name\nFROM authors a\nLEFT JOIN books b ON b.author_id = a.id\nWHERE b.id IS NULL;')),
                (T('Books in each century'), use('SELECT year / 100 + 1 AS century, count(*) AS books, sum(copies) AS copies\nFROM books\nGROUP BY century\nORDER BY century;')), (T('Every genre once'), use('SELECT DISTINCT genre\nFROM books\nORDER BY genre;'))]

    def _typed(self):
        now = self.edit.text()
        if now != self.known:             # textChanged also comes when only colors change
            self.known = now
            if self.stages:
                self.stop()
                self.stages = []
                self._show()

    def _statement(self):
        found, at = split_statements(self.edit.text()), self.edit.selection()[0]
        return next((s for s in found if at <= s.end + 1), found[-1] if found else None)

    def start(self, quiet=False):
        """Runs all steps and shows the first one, or the same one again when only the data has changed."""
        self.stop()
        s, app = self._statement(), self.app
        if not s or app.running:
            self.stages = []
            self._show(T('Write a SELECT above, or choose an example.'))
            return
        at = self.at if quiet and self.stages else 0
        try:
            with app.working(self.db) as beat:
                self.stages = steps.explain(self.db, s.sql, beat)
        except ERRORS as e:
            self.stages = []
            self._show(T('The query was stopped.') if app.stopped else ' '.join(filter(None, [str(e).rstrip('.') + '.', app.explain(str(e))])), True)
            return
        self.start_at, self.seen = s.start, self._state()
        self.go(min(at, len(self.stages) - 1))

    # ---------------------------------------------------------------- the steps

    def go(self, n):
        if not 0 <= n < len(self.stages):
            return
        self.at = n
        self._show()
        self.motion.stop()
        self.motion.start()

    def play(self):
        if self.timer.isActive():
            self.stop()
            return
        if self.stages:
            self.go(0 if self.at == len(self.stages) - 1 else self.at + 1)
            self.timer.start()
            self._buttons()

    def stop(self):
        self.timer.stop()
        self._buttons()

    def _tick(self):
        if self.at < len(self.stages) - 1:
            self.go(self.at + 1)
        if self.at >= len(self.stages) - 1:
            self.stop()

    def _buttons(self):
        playing = self.timer.isActive()
        self.play_button.setText(T('Pause') if playing else T('Play'))
        self.play_button.setAccessibleName(self.play_button.text())
        theme.set_icon(self.play_button, 'pause' if playing else 'play')
        self.back.setEnabled(bool(self.stages) and self.at > 0)
        self.next.setEnabled(bool(self.stages) and self.at < len(self.stages) - 1)
        self.play_button.setEnabled(len(self.stages) > 1)

    def _show(self, message='', error=False):
        self._buttons()
        self._mark()
        set_kind(self.text, role='error' if error else '')
        on = bool(self.stages)
        for w in (self.table, self.foot, self.back, self.play_button, self.next, self.line):
            w.setVisible(on)
        if not on:
            self.model.set_stage(None)
            self.text.setText(message or T('Press Show the steps to see what each clause does to the rows.'))
            if self.shown.layout().count() == 3:
                self.shown.layout().addStretch(1)
            return
        if self.shown.layout().count() == 4:
            self.shown.layout().takeAt(3)
        if len(self.line.children_) != len(self.stages) or [c.stage for c in self.line.children_] != self.stages:
            self.line.set_children([self._station(i, s) for i, s in enumerate(self.stages)])
        for i, b in enumerate(self.line.children_):
            b.setChecked(i == self.at)
            set_kind(b, past=i < self.at)
        s = self.stages[self.at]
        self.text.setText(s.text)
        self.model.set_stage(s)
        self.table.resizeColumnsToContents()
        for c in range(self.model.columnCount()):
            self.table.setColumnWidth(c, min(260, self.table.columnWidth(c) + 14))
        if s.fresh:                                         # the columns that a JOIN adds stand at the right
            self.table.scrollTo(self.model.index(0, s.fresh[0]), QAbstractItemView.PositionAtCenter)
        else:
            self.table.horizontalScrollBar().setValue(0)
        listed = len(s.rows)
        of = s.before if s.kept is not None or s.groups else s.total
        note = ' ' + T('This is the data of the exercises, not the open database.') if self.other else ''
        self.where.setText((T('The first {0} of {1} rows. The numbers above count all of them.', f'{listed:,}', f'{of:,}') if listed < of else T('All {0} rows.', f'{listed:,}') if listed != 1 else T('One row.')) + note)

    def _station(self, i, s):
        count = T('{0} groups', f'{s.total:,}') if s.kind in ('group', 'having') else T('{0} rows', f'{s.total:,}')
        title = s.title if len(s.title) <= 24 else s.title[:23] + '…'
        b = button(f'{i + 1}. {title}\n{count}', lambda: (self.stop(), self.go(i)), 'stage', name=f'stage{i}', checkable=True)
        b.setAccessibleName(f'{s.title}, {count}')
        b.setToolTip(s.title if title != s.title else '')
        b.stage = s
        return b

    def _mark(self):
        """Marks the clause of this step in the text of the query."""
        marks = []
        if self.stages:
            whole, (a, b) = self.edit.text(), self.stages[self.at].span
            mark = QTextEdit.ExtraSelection()
            mark.format.setBackground(theme.color('pick'))
            mark.cursor = self.edit.textCursor()
            mark.cursor.setPosition(to_qt(whole, self.start_at + a))
            mark.cursor.setPosition(to_qt(whole, self.start_at + b), QTextCursor.KeepAnchor)
            marks.append(mark)
        self.edit.setExtraSelections(marks)

