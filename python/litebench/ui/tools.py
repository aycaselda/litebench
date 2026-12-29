"""The Tools tab: what DB Browser for SQLite does not offer. The work itself is done in core/analysis.py.
open(id) shows a page, also from other tabs. LIST has the ids and the names of the pages."""
import html
import re
import time
from pathlib import Path

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QPainter, QTextDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import QApplication, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit, QSizePolicy, QSpinBox, QStyledItemDelegate, QTableWidget, QTableWidgetItem, QWidget

from ..core import analysis
from ..core.database import Database, fold, text_of
from ..core.i18n import T
from ..core.sqltext import ident, literal
from . import theme
from .app import DATABASES, Tab
from .files import Details, base_name, busy, in_background, save
from .prefs import add_function
from .widgets import ERRORS, Flow, button, check, column, confirm, copy_text, field, label, line_edit, plain_table, replace_children, row, scroll, select, sql_block

CHANGE_COLORS = {'added': 'leaf', 'removed': 'brick', 'changed': 'ochre'}
TOTALS = [('', 'value'), ('count', 'count'), ('countd', 'count different'), ('sum', 'sum'), ('avg', 'average'), ('min', 'lowest'), ('max', 'highest')]


# ---------------------------------------------------------------- building blocks

def tip(widget, text):
    """A tooltip with text from a database. Qt would read <b> in it as HTML."""
    widget.setToolTip(f'<span>{html.escape(text)}</span>' if text else '')


class Elided(QLabel):
    """One line that ends in ... when there is no room for all of it."""

    def __init__(self, text, bold=False):
        super().__init__(text)
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        if bold:
            self.setProperty('role', 'h3')
        tip(self, text)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(theme.color('ink'))
        painter.drawText(self.rect(), Qt.AlignVCenter | Qt.AlignLeft, self.fontMetrics().elidedText(self.text().replace('\n', ' '), Qt.ElideRight, self.width()))


class Cards(QWidget):
    """Widgets of equal width beside each other, as many as fit."""

    def __init__(self, children, width, gap=20):
        super().__init__()
        self.children_, self.least, self.gap, self.across = list(children), width, gap, 0
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(gap)
        self._arrange(3)

    def _arrange(self, across):
        if across == self.across:
            return
        for i in range(self.across):
            self.grid.setColumnStretch(i, 0)
        self.across = across
        for c in self.children_:
            self.grid.removeWidget(c)
        for i, c in enumerate(self.children_):
            self.grid.addWidget(c, i // across, i % across, Qt.AlignTop)
        for i in range(across):
            self.grid.setColumnStretch(i, 1)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange(max(1, (self.width() + self.gap) // (self.least + self.gap)))

    def minimumSizeHint(self):
        size = super().minimumSizeHint()
        size.setWidth(self.least)                           # otherwise the cards could never move closer together again
        return size


class Meter(QWidget):
    """A thin line that is filled in part (0 to 1)."""

    def __init__(self, part, text):
        super().__init__()
        self.part = part
        self.setFixedHeight(5)
        self.setToolTip(text)
        self.setAccessibleName(text)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), theme.color('line'))
        painter.fillRect(0, 0, round(self.width() * self.part), self.height(), theme.color('brick'))


class Histogram(QWidget):
    def __init__(self, counts, text):
        super().__init__()
        self.counts = counts
        self.setFixedHeight(56)
        self.setMouseTracking(True)
        self.setAccessibleName(text)

    def paintEvent(self, event):
        painter, n, high = QPainter(self), len(self.counts), max(self.counts)
        for i, count in enumerate(self.counts):
            left, right = self.width() * i // n, self.width() * (i + 1) // n - 2
            height = max(1, round(self.height() * count / high))
            painter.fillRect(QRect(left, self.height() - height, max(1, right - left), height), theme.color('blue'))

    def mouseMoveEvent(self, event):
        i = int(event.position().x() * len(self.counts) / max(1, self.width()))
        self.setToolTip(f'{self.counts[i]:,}' if 0 <= i < len(self.counts) else '')


class ChangedCell(QStyledItemDelegate):
    """Draws the old value struck out in front of the new one."""

    def paint(self, painter, option, index):
        pair = index.data(Qt.UserRole)
        if not pair:
            super().paint(painter, option, index)
            return
        painter.save()
        painter.setClipRect(option.rect)
        x, font = option.rect.left() + 6, option.font
        for text, name, new in ((pair[0], 'brick', False), (pair[1], 'leaf', True)):
            font.setStrikeOut(not new)
            font.setBold(new)
            painter.setFont(font)
            painter.setPen(theme.color(name))
            text = text.replace('\n', ' ')
            width = painter.fontMetrics().horizontalAdvance(text)
            painter.drawText(QRect(x, option.rect.top(), width + 4, option.rect.height()), Qt.AlignVCenter | Qt.AlignLeft, text)
            x += width + 10
        painter.restore()


def beside(text, other, bold=False):
    """A line with a text that may be cut, and something at its right end."""
    first = Elided(text, bold)
    out = row(first, other, gap=8)
    out.layout().setStretchFactor(first, 1)
    return out


def mark(kind):
    out = label(T(kind), wrap=False)
    out.setStyleSheet(f"color: {theme.colors[CHANGE_COLORS[kind]]}; background: {theme.colors['soft']}; border-radius: 5px; padding: 1px 7px; font-size: 12px; font-weight: 600;")
    return out


def number(v):
    """A value of a profile: numbers with two decimals at most."""
    if v is None:
        return ''
    if isinstance(v, float):
        return f'{v:,.2f}'.rstrip('0').rstrip('.')
    return f'{v:,}' if isinstance(v, int) else str(v)[:40]


def text_view(text):
    """Long text to look at and to copy. It scrolls by itself and takes the room that is left."""
    out = QPlainTextEdit(text)
    out.setReadOnly(True)
    out.setLineWrapMode(QPlainTextEdit.NoWrap)
    out.setFont(theme.mono(13))
    out.setMinimumHeight(260)
    return out


def print_text(window, title, text):
    document = QTextDocument()
    document.setPlainText(text)
    document.setDefaultFont(theme.mono(12))
    printer = QPrinter(QPrinter.HighResolution)
    printer.setDocName(title)
    if QPrintDialog(printer, window).exec():
        document.print_(printer)


class Tools(Tab):
    needs_room = True

    def __init__(self, window):
        super().__init__(window)
        self.title = T('Tools')
        self.LIST = [('review', T('Review changes')), ('quality', T('Data quality')), ('search', T('Search everywhere')), ('builder', T('Query builder')), ('compare', T('Compare databases')), ('samples', T('Sample rows')),
                     ('docs', T('Documentation')), ('functions', T('SQL functions'))]
        self.exercises = None                               # the page SQL practice, made when it is first opened
        if window._module('practice'):
            self.LIST.append(('practice', T('SQL practice')))
        self.current, self.profile_table, self.query, self.searched, self.other, self.forward = 'review', None, None, '', None, True
        self.buttons = {}
        for name, text in self.LIST:
            self.buttons[name] = button(text, lambda name=name: self.open(name), 'nav', name='tool-' + name, checkable=True)     # the window puts them into its menu
        self.page = column(gap=12, margins=(18, 16, 18, 16))
        self.area = scroll(self.page)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.area)

    @property
    def db(self):
        return self.app.db

    def refresh(self, schema=True):
        self.open(self.current)

    def reset(self):
        self.query, self.searched, self.profile_table = None, '', None
        self._forget_other()

    def open(self, name):
        """Shows a page of LIST."""
        same = self.current == name
        self.current = name
        if self.app.tab is not self:
            self.app.show_tab('tools')                      # comes back here through refresh()
            return
        self.app.mark_rail()
        focus, at = QApplication.focusWidget(), self.area.verticalScrollBar().value()
        focus = focus.objectName() if focus and self.page.isAncestorOf(focus) else ''
        try:
            found = getattr(self, name)()
        except ERRORS as e:
            found = [self._error(e)]
        self._fill(found)
        if same:                                            # the page was only made anew: the reader stays where they were
            QApplication.processEvents()
            self.area.verticalScrollBar().setValue(at)
            again = self.page.findChild(QWidget, focus) if focus else None
            if again:
                again.setFocus()
        else:
            self.area.verticalScrollBar().setValue(0)

    def _fill(self, widgets):
        if self.exercises is not None:                      # keeps its text and position, so it is only put aside
            self.exercises.setParent(None)
        fills = any(isinstance(w, QPlainTextEdit) and w.maximumHeight() > 10000 or w is self.exercises for w in widgets if w is not None)
        replace_children(self.page, *([] if self.current == 'practice' else [label(dict(self.LIST)[self.current], 'h2')]), *widgets, None if fills else 'stretch')
        if self.exercises is not None and self.current == 'practice':
            self.exercises.show()

    def _error(self, e):
        return label(' '.join(filter(None, [f"{str(e).rstrip('.')}.", self.app.explain(str(e))])), 'error')

    def _table_select(self, name, value, on_change=None, **options):
        return select([(n, Database.label(n)) for n in self.db.table_names(**options) if n != analysis.SEQUENCE], value, on_change, name)

    # ---------------------------------------------------------------- differences

    def differences(self, d, empty):
        """Widgets that show the result of analysis.compare."""
        if not d.schema and not d.tables:
            return [label(empty, 'good')]
        out = [Details(f'{T(s.type)} {s.name}', *(sql_block(s_, self.app.prefs) for s_ in (s.before, s.after) if s_), beside=[mark(s.change)]) for s in d.schema]
        for n, t in enumerate(sorted(d.tables, key=lambda t: t.name == analysis.SEQUENCE)):
            if t.skipped:
                out.append(label(T('{0}: too many rows to compare.', t.name) if t.skipped == 'size' else T('{0}: the rows were not compared, because they have no common key.', t.name), 'hint'))
                continue
            rows = [(kind, r) for kind in ('changed', 'added', 'removed') for r in getattr(t, kind)]
            counts = ', '.join(f'{len(getattr(t, kind)):,} {T(kind)}' for kind in ('changed', 'added', 'removed') if getattr(t, kind))
            out.append(Details(t.name, self._diff_table(t, rows[:100]), label(T('{0} more rows.', f'{len(rows) - 100:,}'), 'hint') if len(rows) > 100 else None, opened=n < 3, beside=[label(counts, 'hint', wrap=False)]))
        return out

    def _diff_table(self, t, rows):
        def cell(v):
            return self.app.prefs['nullText'] if v is None else T('BLOB, {0} bytes', f'{len(v):,}') if isinstance(v, bytes) else text_of(v)[:120]
        table = QTableWidget(len(rows), len(t.columns) + 1)
        table.setHorizontalHeaderLabels(['', *t.columns])
        table.setAccessibleName(t.name)
        table.verticalHeader().hide()
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setShowGrid(False)
        table.setItemDelegate(ChangedCell(table))
        table.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for r, (kind, change) in enumerate(rows):
            first = QTableWidgetItem(T(kind))
            first.setForeground(theme.color(CHANGE_COLORS[kind]))
            table.setItem(r, 0, first)
            for c, v in enumerate(change.before if kind == 'removed' else change.after):
                item = QTableWidgetItem(cell(v))
                if c in change.cells:
                    pair = cell(change.before[c]), cell(v)
                    item.setText(' → '.join(pair))
                    item.setData(Qt.UserRole, pair)
                elif kind == 'changed':
                    item.setForeground(theme.color('mute'))
                table.setItem(r, c + 1, item)
        table.resizeColumnsToContents()
        for c in range(table.columnCount()):
            table.setColumnWidth(c, min(table.columnWidth(c) + 16, 420))
        table.setFixedHeight(table.horizontalHeader().sizeHint().height() + sum(table.rowHeight(r) for r in range(len(rows))) + 14)
        return table

    def _compare(self, a, b):
        return in_background(self.app, lambda: analysis.compare(a, b), lambda: (a.interrupt(), b.interrupt()))

    def review(self):
        db = self.db
        attached = label(T('Changes in attached databases are not listed here.'), 'hint') if db.attached else None
        if not db.pending:
            return [label(T('Nothing is pending. After you change something, this page shows every added, changed and removed row before you write it.')),
                    Flow(button(T('Browse Data'), lambda: self.app.show_tab('browse'), icon='table'), button(T('Compare with another file'), lambda: self.open('compare'), icon='compare'))]
        before = Database(db.baseline)
        try:
            d = self._compare(before, db)
        finally:
            before.close()
        n = len(db.steps)
        return [label(T('{0} {1} since the last write. This is what Write Changes will make permanent.', n, T('action') if n == 1 else T('actions'))),
                Flow(button(T('Write Changes now'), self.app.write, 'primary'), button(T('Undo last action'), self.app.undo), button(T('Save as SQL script'), lambda: save(self.app, 'changes.sql', lambda: analysis.patch(d)))),
                attached, *self.differences(d, T('The pending actions cancel each other out: nothing would change.'))]

    # ---------------------------------------------------------------- compare with another file

    def _forget_other(self):
        if self.other:
            self.other.close()
        self.other, self.forward = None, True

    def compare(self):
        return [label(T('Finds every difference between the open database and another file, and writes the SQL that turns one into the other.')),
                row(button(T('Choose the other file'), self._choose_other, 'primary'), 'stretch'), *(self._compared() if self.other else [])]

    def _choose_other(self):
        path, _ = QFileDialog.getOpenFileName(self.app, T('Choose the other file'), str(self.app.path.parent) if self.app.path else '', f"{T('SQLite databases')} ({DATABASES});;{T('All files')} (*)")

        def run():
            found = self.app.read(Path(path))
            if found:
                self._forget_other()
                self.other = found[0]
                self.open('compare')
        if path:
            self.app.attempt(run)

    def _compared(self):
        here, there, forward = self.db, self.other, self.forward
        try:
            d = self._compare(here, there) if forward else self._compare(there, here)
        except ERRORS as e:
            return [self._error(e)]
        names = (here.name, there.name) if forward else (there.name, here.name)

        def turn():
            self.forward = not forward
            self.open('compare')

        def apply():
            if not confirm(self.app, T('Apply the differences?'), T('{0} gets the content of {1}. You can undo this until you write the changes.', here.name, there.name), T('Apply'), False):
                return

            def run():
                with busy(self.app, writes=True):
                    here.import_sql(analysis.patch(d))
                self.app.changed(True)
                self.app.toast(T('Applied. Check it under Review changes.'))
            self.app.attempt(run)
        use = button(T('Apply here'), apply) if forward else None
        if use:
            use.setEnabled(not here.read_only and bool(d.schema or d.tables))
        return [label(T('What must change in {0} to become {1}:', *names)),
                Flow(button(T('Other direction'), turn, name='turn'), button(T('Copy as SQL'), lambda: copy_text(self.app, analysis.patch(d))), button(T('Save as SQL'), lambda: save(self.app, 'patch.sql', lambda: analysis.patch(d))), use),
                *self.differences(d, T('Both databases have the same content.'))]

    # ---------------------------------------------------------------- data quality

    def quality(self):
        names, used = [n for n in self.db.table_names() if n != analysis.SEQUENCE], getattr(self.app.tabs['browse'], 'table', None)
        if self.profile_table not in names:
            self.profile_table = used if used in names else names[0] if names else None
        if not self.profile_table:
            return [label(T('There is no table yet.'))]

        def choose(table):
            self.profile_table = table
            self.open('quality')
        top = field(T('Table'), self._table_select('qualityTable', self.profile_table, choose))
        try:
            with busy(self.app):
                p = analysis.profile(self.db, self.profile_table)
        except ERRORS as e:                                 # a view may be broken; another table can still be chosen
            return [row(top, 'stretch'), self._error(e)]
        found = p.warnings + [f'{c.name}: {w}' for c in p.columns for w in c.warnings]
        return [row(top, 'stretch'), label(T('{0} rows, {1} columns.', f'{p.total:,}', len(p.columns))),
                label('\n'.join('•  ' + w for w in found), 'notice') if found else label(T('No problems found.'), 'good'), Cards([self._column_card(c, p.total) for c in p.columns], 200)]

    @staticmethod
    def _column_card(c, total):
        part = c.filled / total if total else 0
        facts = [(T('Filled'), f'{round(100 * part)}%'), (T('Different'), f'{c.distinct:,}')]
        facts += [(T(name), number(v)) for name, v in (('Lowest', c.min), ('Highest', c.max)) if not isinstance(v, bytes)]
        if c.avg is not None and not c.column.pk:
            facts.append((T('Average'), number(c.avg)))
        grid = QWidget()
        lines = QGridLayout(grid)
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setHorizontalSpacing(12)
        lines.setVerticalSpacing(1)
        lines.setColumnStretch(1, 1)
        for i, (name, v) in enumerate(facts):
            lines.addWidget(label(name, 'hint', wrap=False), i, 0)
            lines.addWidget(Elided(v), i, 1)
        shape = Histogram(c.histogram, T('Distribution from {0} to {1}', number(c.min), number(c.max))) if c.histogram else None
        often = [beside(text_of(v)[:40] or T('(blank)'), label(f'{k:,}', 'label', wrap=False)) for v, k in c.top] if not shape else []
        return column(beside(c.name, label(c.column.type, 'hint', wrap=False) if c.column.type else None, True), Meter(part, T('{0} of {1} filled', f'{c.filled:,}', f'{total:,}')), grid, shape, column(*often, gap=1) if often else None, gap=6)

    # ---------------------------------------------------------------- search

    def search(self):
        out = column(gap=12)
        text = line_edit(self.searched, T('A name, a number, a part of a word'), name='searchText')
        text.setMinimumWidth(320)

        def go():
            self.searched = text.text().strip()
            if self.searched:
                self.app.attempt(lambda: replace_children(out, *self._found()))
        text.returnPressed.connect(go)
        if self.searched:
            go()
        return [label(T('Looks in every column of every table. Capital letters and accents do not matter: yasar finds Yaşar.')), Flow(text, button(T('Search'), go, 'primary')), out]

    def _found(self):
        with busy(self.app):
            found = analysis.search(self.db, self.searched)
        if not found:
            return [label(T('Not found in any table.'))]
        lines = [(Database.label(f.table), f.column, f'{f.count:,}', ' · '.join(text_of(v)[:60] for v in f.samples), button(T('Show rows'), lambda f=f: self.app.open_table(f.table, {f.column: self._filter_for(f)}), 'plain')) for f in found]
        table = plain_table([T('Table'), T('Column'), T('Rows'), T('Examples'), ''], lines)
        for r in range(table.rowCount()):
            table.setRowHeight(r, 36)
        header = table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        table.setColumnWidth(4, table.cellWidget(0, 4).sizeHint().width() + 12)
        table.setFixedHeight(header.sizeHint().height() + 36 * table.rowCount() + 14)
        return [label(T('Found in {0} columns.', len(found))), table]

    def _filter_for(self, f):
        """The text for the filter box. The filter tells accents apart and the search does not, so where the plain text would
        miss rows, a regular expression with the letters that may stand for each other is used."""
        text = self.searched
        if not re.match(r'[=<>!/]|.*~', text):
            info = self.db.describe(f.table)
            where, params, _ = Database.conditions(info, {f.column: text})
            if self.db.value(f'SELECT count(*) FROM {self.db.table(f.table)}{where}', params) == f.count:
                return text
        alike = {}
        for c in map(chr, range(0xc0, 0x250)):
            alike.setdefault(fold(c), []).append(c)

        def letter(c):
            return f"[{c}{'ıİI' if c == 'i' else ''}{''.join(alike.get(c, []))}]" if c.isalpha() else re.escape(c)
        return f"/(?i){''.join(map(letter, fold(text)))}/"

    # ---------------------------------------------------------------- query builder

    def builder(self):
        model = {t.name: t for t in analysis.model(self.db)}
        if not model:
            return [label(T('There is no table yet.'))]
        if not self.query or self.query.base not in model:
            self.query = Query(next((t.name for t in model.values() if len(t.links) > 1), next(iter(model))))
        q, out = self.query, column()
        q.use(model)

        def update(*_):
            try:
                replace_children(out, sql_block(q.sql(), self.app.prefs))
            except ERRORS as e:
                replace_children(out, label(e, 'hint'))

        def again():
            self.open('builder')

        def change(fn):
            """A function for a control: does something with its value, then shows the page anew."""
            return lambda *value: (fn(*value), again())

        def tick(key, on):
            if on:
                q.columns.append([key, ''])
            else:
                q.columns = [c for c in q.columns if c[0] != key]

        def box(table):
            lines = []
            for key in q.fields:
                if key[0] != table:
                    continue
                chosen = next((c for c in q.columns if c[0] == key), None)
                name = check(key[1].replace('&', '&&'), chosen, change(lambda on, key=key: tick(key, on)))
                name.setObjectName(f'column:{table}.{key[1]}')
                total = None
                if chosen:
                    total = select([(k, T(v)) for k, v in TOTALS], chosen[1], change(lambda v, c=chosen: c.__setitem__(1, v)), f'total:{table}.{key[1]}')
                    total.setAccessibleName(T('Show {0} as', key[1]))
                lines.append(row(name, 'stretch', total))
            card = QFrame()
            card.setProperty('role', 'card')
            inner = QHBoxLayout(card)
            inner.setContentsMargins(12, 8, 12, 8)
            inner.addWidget(column(beside(table, button(T('Remove'), change(lambda: q.leave(table)), 'plain') if table != q.base else None, True), *lines, gap=2))
            return card

        def condition(w):
            keys = select([(k, '.'.join(k)) for k in q.fields], w[0], lambda k: (w.__setitem__(0, k), update()))
            keys.setAccessibleName(T('Column'))
            text = line_edit(w[1], T('=x, >5, 10~20, =NULL, text'), lambda t: (w.__setitem__(1, t), update()))
            text.setAccessibleName(T('Condition'))
            text.setMinimumWidth(230)
            return Flow(keys, text, button(T('Remove'), change(lambda: q.where.remove(w)), 'plain'))

        def start(base):
            self.query = Query(base)

        def run():
            sql, execute = q.sql(), self.app.tabs['execute']
            self.app.show_tab('execute')
            execute.add(T('Query'), sql + '\n')
            execute.run(False)
        order = select([('', T('nothing'))] + [q.title(c) for c in q.columns], q.order, lambda v: (setattr(q, 'order', v), update()), 'builderSort')
        limit = QSpinBox()
        limit.setRange(1, 1_000_000_000)
        limit.setValue(q.limit)
        limit.valueChanged.connect(lambda v: (setattr(q, 'limit', v), update()))
        limit.setAccessibleName(T('At most '))
        descending = check(T('Highest first'), q.descending, lambda on: (setattr(q, 'descending', on), update()))
        base = select(list(model), q.base, change(start), 'builderBase')
        update()
        return [label(T('Builds a SELECT without typing SQL. Related tables are joined through their foreign keys.')),
                Flow(label(T('Start with '), wrap=False), base, *(button(T('Add {0}', j[0]), change(lambda j=j: q.joined.append(j))) for j in q.possible())),
                Cards([box(t) for t in q.tables], 230, 12), label(T('Conditions'), 'h3'), *map(condition, q.where),
                Flow(button(T('Add condition'), change(lambda: q.where.append([next(iter(q.fields)), ''])), name='addCondition'), label(T('Sort by '), wrap=False), order, descending, label(T('At most '), wrap=False), limit, gap=10),
                out, Flow(button(T('Run in Execute SQL'), lambda: self.app.attempt(run), 'primary'), button(T('Copy SQL'), lambda: self.app.attempt(lambda: copy_text(self.app, q.sql()))))]

    # ---------------------------------------------------------------- sample rows, documentation, functions

    def samples(self):
        table = self._table_select('sampleTable', getattr(self.app.tabs['browse'], 'table', None), views=False, all=False)
        count = QSpinBox()
        count.setRange(1, 100000)
        count.setValue(50)
        count.setObjectName('sampleCount')

        def add():
            name, n = table.currentData(), count.value()
            if not name:
                self.app.toast(T('Choose a table and a number up to 100,000.'), True)
                return

            def run():
                with busy(self.app, writes=True):
                    analysis.add_sample_rows(self.db, name, n, int(time.time() * 1000) % 10 ** 9)
                self.app.open_table(name)
                self.app.changed(True)
                self.app.toast(T('{0} rows added to {1}.', f'{n:,}', name))
            self.app.attempt(run)
        go = button(T('Add rows'), add, 'primary')
        go.setEnabled(not self.db.read_only)
        return [label(T('Fills a table with invented rows, to test a design or to practise. Names and types of the columns decide what is written, and foreign keys point to rows that exist.')),
                row(field(T('Table'), table), field(T('Rows'), count), 'stretch', gap=14), row(go, 'stretch')]

    def docs(self):
        with busy(self.app):
            text = analysis.documentation(self.db)
        view = text_view(text)
        view.setAccessibleName(T('Documentation'))
        return [label(T('Describes every table, column and link of this database, ready for a report or a repository.')),
                Flow(button(T('Save as Markdown'), lambda: save(self.app, base_name(self.app) + '.md', text), 'primary'), button(T('Copy'), lambda: copy_text(self.app, text)), button(T('Print'), lambda: print_text(self.app, self.db.name, text))), view]

    def functions(self):
        prefs = self.app.prefs
        name, code = line_edit(placeholder=T('name'), name='fnName'), QPlainTextEdit()
        code.setObjectName('fnCode')
        code.setPlaceholderText('lambda a, b: a + b')
        code.setFont(theme.mono(14))
        code.setFixedHeight(96)
        code.setTabChangesFocus(True)
        name.setMaximumWidth(420)

        def fill(n, c):
            name.setText(n)
            code.setPlainText(c)
            name.setFocus()

        def keep(functions):
            prefs['functions'] = functions
            prefs.save()
            self.open('functions')

        def store():
            n, c = name.text().strip(), code.toPlainText().strip()
            add_function(self.db, n, c)
            keep([f for f in prefs['functions'] if f['name'] != n] + [{'name': n, 'code': c}])
            self.app.toast(T('{0}() can now be used in SQL.', n))

        def remove(n):
            if confirm(self.app, T('Delete {0}?', n), T('SQL that uses this function will stop working.'), T('Delete')):
                self.db.remove_function(n)
                keep([f for f in prefs['functions'] if f['name'] != n])
        saved = [Details(f['name'], sql_block(f['code']), row(button(T('Edit'), lambda f=f: fill(f['name'], f['code'])), button(T('Delete'), lambda f=f: remove(f['name'])), 'stretch'), opened=True) for f in prefs['functions']]
        return [label(T('Adds your own functions to SQL, written in Python. This replaces the loadable extensions of DB Browser for SQLite. Two functions are always there: regexp, used by REGEXP, and fold, which removes accents and capitals.')),
                label(T('A function can do everything that Python can do on this computer: read, change and delete files, or use the network. It runs whenever SQL calls it, and it is loaded again at every start. Only save code that you understand.'), 'notice'),
                Flow(button(T('Example: initials'), lambda: fill('initials', "lambda text: ''.join(word[0] for word in text.split())")),
                     button(T('Example: days between'), lambda: fill('days_between', 'lambda a, b: (datetime.datetime.fromisoformat(b) - datetime.datetime.fromisoformat(a)).total_seconds() / 86400'))),
                field(T('Name'), name), field('Python', code, T('The modules re, math and datetime can be used.')), row(button(T('Save function'), lambda: self.app.attempt(store), 'primary'), 'stretch'), *saved]

    # ---------------------------------------------------------------- SQL practice

    def practice(self):
        module = self.app._module('practice')
        if not module:
            return []
        if self.exercises is None:
            self.exercises = module.Practice(self.app)
        self.exercises.refresh()
        return [self.exercises]


class Query:
    """What was chosen in the query builder. A column is addressed by (table, name)."""

    def __init__(self, base):
        self.base = base
        self.joined = []            # [(new table, child, from, parent, to)]
        self.columns = []           # [[key, total]]
        self.where = []             # [[key, condition]]
        self.order, self.descending, self.limit = '', False, 100
        self.model, self.fields = {}, {}

    @property
    def tables(self):
        return [self.base] + [j[0] for j in self.joined]

    def use(self, model):
        """Takes the tables as they are now, and forgets what is gone."""
        self.model = model
        links, kept = self._links(), []
        for j in self.joined:
            if j[1:] not in links:
                break                                       # later tables may hang on this one
            kept.append(j)
        self.joined = kept
        self._read()

    def _read(self):
        self.fields = {(t, c.name): c for t in self.tables for c in self.model[t].columns}
        self.columns = [c for c in self.columns if c[0] in self.fields]
        self.where = [w for w in self.where if w[0] in self.fields]

    def _links(self):
        return [(t.name, x.column, x.table, x.to) for t in self.model.values() for x in t.links if x.to and x.table in self.model]

    def possible(self):
        """Every link between a table that is in the query and one that is not can be added."""
        inside, out = self.tables, {}
        for link in self._links():
            for new, old in ((link[2], link[0]), (link[0], link[2])):
                if old in inside and new not in inside:
                    out.setdefault(new, (new, *link))
        return list(out.values())

    def leave(self, table):
        """Removes a table, and the ones added after it, which may hang on it."""
        del self.joined[self.tables.index(table) - 1:]
        self._read()

    def title(self, chosen):
        (table, name), total = chosen
        if total:
            return f"{'count' if total == 'countd' else total}_{name}"
        return f'{table}_{name}' if sum(c[0][1] == name for c in self.columns) > 1 else name

    def sql(self):
        if not self.columns:
            raise ValueError(T('Tick at least one column.'))

        def place(key):
            return f'{ident(key[0])}.{ident(key[1])}'

        def show(key, total):
            return f'count(DISTINCT {place(key)})' if total == 'countd' else f'{total}({place(key)})' if total else place(key)

        def test(key, text):
            condition, params = Database.filter(self.fields[key], text.strip())
            first, *rest = condition[len(ident(key[1])):].split('?')            # the column stands first; ? are the values
            return place(key) + first + ''.join(literal(v) + part for v, part in zip(params, rest))
        out = ['SELECT ' + ',\n       '.join(f'{show(*c)} AS {ident(self.title(c))}' for c in self.columns), f'FROM {ident(self.base)}']
        out += [f'JOIN {ident(new)} ON {place((child, a))} = {place((parent, b))}' for new, child, a, parent, b in self.joined]
        where = [test(*w) for w in self.where if w[1].strip()]
        if where:
            out.append('WHERE ' + '\n  AND '.join(where))
        groups = [place(c[0]) for c in self.columns if not c[1]] if any(c[1] for c in self.columns) else []
        if groups:
            out.append('GROUP BY ' + ', '.join(groups))
        if self.order and self.order in map(self.title, self.columns):
            out.append(f"ORDER BY {ident(self.order)}{' DESC' if self.descending else ''}")
        return '\n'.join([*out, f'LIMIT {self.limit};'])
