"""The Browse Data tab: one table, with filters, sorting, formats, search and editing.

DataWindow is one such window. Browse is the tab: it holds one to four windows, and what other screens ask it for
(table, grid, page) comes from the window in use."""
import copy
import math

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QTextDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QMenu, QSpinBox, QSplitter, QVBoxLayout

from ..core import analysis
from ..core.database import Database, fold, text_of
from ..core.i18n import T
from ..core.sqltext import ident, literal
from . import theme
from .app import Tab
from .grid import Grid, GridColumn
from .prefs import ColorChoice
from .widgets import Dialog, FindBar, Flow, Shortcut, ask, button, check, column, copy_text, field, fill_menu, label, later, line_edit, menu_button, pager, replace_children, row, select, sql_block, toolbar

FRESH = {'filters': {}, 'anywhere': '', 'sort': [], 'hidden': [], 'freeze': 0, 'widths': {}, 'formats': {}, 'rules': {}, 'rowid': False, 'viewKey': None, 'encoding': ''}
RAW = "CASE typeof(%1) WHEN 'text' THEN CAST(%1 AS BLOB) ELSE %1 END"      # the stored bytes, to read them in another encoding


def fresh():
    return copy.deepcopy(FRESH)


def formats():
    """Ready-made display formats. %1 is the column."""
    return [('', T('Default')), ("printf('%,d', %1)", T('Thousands separators')), ("printf('%.2f', %1)", T('Two decimals')), ("printf('%e', %1)", T('Exponent notation')), ("printf('%x', %1)", T('Hex number')), ("printf('%o', %1)", T('Octal number')), ('round(%1)', T('Rounded')),
            ("datetime(%1, 'unixepoch')", T('Unix time to date')), ("datetime(%1 / 1000, 'unixepoch')", T('Java time (ms) to date')), ("datetime(%1 + 978307200, 'unixepoch')", T('Apple time to date')), ("datetime(%1 / 10000000 - 62135596800, 'unixepoch')", T('.NET ticks to date')),
            ('datetime(%1)', T('Julian day to date')), ("strftime('%d/%m/%Y', %1)", T('Date as dd/mm/yyyy')), ('lower(%1)', T('Lower case')), ('upper(%1)', T('Upper case')), ('hex(%1)', T('Hex of the bytes'))]


ENCODINGS = [('', 'UTF-8 (normal)'), ('cp1254', 'Windows-1254 (Turkish)'), ('iso8859-9', 'ISO-8859-9'), ('cp1252', 'Windows-1252'), ('latin-1', 'ISO-8859-1'), ('cp1251', 'Windows-1251 (Cyrillic)'), ('shift_jis', 'Shift JIS'), ('gbk', 'GBK')]


def print_table(window, title, columns, rows):
    """Prints a table through the print dialog of the system."""
    from html import escape
    head = ''.join(f'<th align="left">{escape(str(c))}</th>' for c in columns)
    body = ''.join('<tr>' + ''.join(f'<td>{escape("" if v is None else T("BLOB, {0} bytes", len(v)) if isinstance(v, bytes) else text_of(v))}</td>' for v in r) + '</tr>' for r in rows)
    document = QTextDocument()
    document.setHtml(f'<h2>{escape(title)}</h2><table border="1" cellspacing="0" cellpadding="3"><tr>{head}</tr>{body}</table>')
    printer = QPrinter(QPrinter.HighResolution)
    if QPrintDialog(printer, window).exec():
        document.print_(printer)


class DataWindow(QFrame):
    def __init__(self, tab, number):
        super().__init__()
        self.tab, self.app, self.number = tab, tab.app, number
        self.table, self.offset, self.page, self.links, self.settings = None, 0, None, [], {}
        self.setProperty('role', 'data')
        self.setAccessibleName(T('Data window {0}', number))
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self._filtered)
        prefs = self.app.prefs
        self.grid = Grid(prefs, name=lambda: self.table, on_sort=self._sort, on_filter=self._filter, on_select=self.send_cell, can_edit=self.can_edit, on_edit=self.update, on_menu=self._column_menu_at, on_follow=self.follow,
                         on_clear=lambda cells: self.update_many([(r, c, None) for r, c in cells]), on_paste=lambda r, c, m: self.update_many([(r + i, c + j, v) for i, line in enumerate(m) for j, v in enumerate(line)]),
                         on_summary=self.open_summary, on_resize=self._resized, on_range=lambda text: self.range.setText(text), style_of=self.style_of)
        self.grid.setAccessibleName(T('Browse Data'))
        self.find = FindBar(self.app, self.find_next, self.replace_one, self.replace_all, self.grid.setFocus, whole_cell=True)

        self.choice = select([], on_change=self._chosen, name='browseTable')
        self.choice.setAccessibleName(T('Table'))
        self.choice.setToolTip(T('Table'))
        self.choice.setMaximumWidth(190)
        self.anywhere = line_edit(placeholder=T('Filter rows'), name='anywhere')
        self.anywhere.textEdited.connect(self._anywhere)
        self.anywhere.setToolTip(T('Filter any column'))
        self.anywhere.setAccessibleName(T('Filter any column'))
        self.anywhere.setFixedWidth(130)
        self.add_button = button(T('New Record'), lambda: self.form(new=True), 'lead', icon='plus')
        self.delete_button = button(T('Delete Record'), self.delete_records, 'quiet', icon='trash')
        self.clear_button = button(T('Clear Filters'), self.clear_filters, 'quiet', icon='close')
        self.tools = toolbar(self.choice, self.anywhere, self.add_button, self.delete_button, button(T('Find'), self.find.open, 'quiet', 'Ctrl+F', icon='search'),
                             menu_button(T('Record'), [(T('Edit in form'), self.form), (T('Insert row of defaults'), lambda: self.insert({})), (T('Duplicate row'), self.duplicate), (T('Copy with column names'), lambda: self.copy('names')), (T('Copy as INSERT'), lambda: self.copy('insert')),
                                                       (T('Follow foreign key'), lambda: self.grid.cell and self.follow(*self.grid.cell)), (T('Show rows that refer to this'), self.referring)]),
                             menu_button(T('Column'), self._column_items()), menu_button(T('View'), self._view_items),
                             menu_button(T('Save'), [(T('Rows as CSV'), lambda: self.export_all('csv')), (T('Rows as Excel'), lambda: self.export_all('xlsx')), (T('Rows as JSON'), lambda: self.export_all('json')), (T('Filter as view'), self.save_view)]), self.clear_button,
                             button('', lambda: tab.close_window(self), 'quiet', T('Close this window'), 'closeData', 'close') if number > 1 else None)
        self.nothing = column(label(T('There is no table yet.')), row(button(T('Create Table'), lambda: (self.app.show_tab('structure'), self.app.tabs['structure'].table_dialog()), icon='plus'), 'stretch'), gap=10, margins=20)
        self.pages, self.range, self.hint = row(gap=4), label('', wrap=False), label('', 'hint', wrap=False)
        self.go = QSpinBox()
        self.go.setAccessibleName(T('Go to row'))
        self.go.setToolTip(T('Go to row'))
        self.go.setButtonSymbols(QSpinBox.NoButtons)
        self.go.setFixedWidth(74)
        self.go.editingFinished.connect(lambda: self.go.value() and self.go_to(self.go.value()))
        self.go.setSpecialValueText(T('Row'))
        self.foot = Flow(self.pages, self.go, self.range, self.hint, gap=14, name='foot')
        self.foot.margins = (12, 6, 12, 6)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        for w in (self.tools, self.find, self.nothing):
            layout.addWidget(w)
        layout.addWidget(self.grid, 1)
        layout.addWidget(self.foot)
        Shortcut(self, 'Ctrl+F', self.find.open)
        Shortcut(self, 'F4', self.form)
        Shortcut(self, 'F3', self.find.go)
        Shortcut(self, 'Shift+F3', lambda: self.find.go(back=True))

    @property
    def db(self):
        return self.app.db

    @property
    def s(self):
        """The settings of the table on the screen, kept while the database is open and saved in projects."""
        return self.settings.setdefault(self.table, fresh())

    # ---------------------------------------------------------------- menus

    def _with_column(self, fn):
        def run():
            c = self.grid.columns[self.grid.cell[1]] if self.grid.cell else None
            if not c or c.no_filter:
                self.app.toast(T('Select a cell of the column first.'))
            else:
                fn(c.name)
        return run

    def _column_items(self):
        w = self._with_column
        return [(T('Summary'), w(self.open_summary)), (T('Display format'), w(self.format_dialog)), (T('Conditional formats'), w(self.rules_dialog)), (T('Hide'), w(lambda n: self._set('hidden', self.s['hidden'] + [n]))),
                (T('Freeze up to here'), w(lambda n: self._set('freeze', self.grid.cell[1] + 1))), (T('Copy name'), w(lambda n: copy_text(self.app, n))), (T('Show statistics'), w(lambda n: self.statistics()))]

    def _view_items(self):
        if not self.table:
            return [(T('Refresh'), self.show_table)]
        s = self.s
        return [(T('New data window'), self.tab.add), (T('Windows side by side') if self.tab.stacked else T('Windows one above the other'), self.tab.turn), None, (T('Refresh'), self.show_table), (T('Clear sorting'), lambda: self._set('sort', [])),
                (T('Hide rowid') if s['rowid'] else T('Show rowid'), lambda: self._set('rowid', not s['rowid'])), (T('Show all columns'), self.show_all_columns), (T('Find column'), self.find_column),
                (T('Lock view editing') if s['viewKey'] else T('Unlock view editing'), self.unlock), (T('Text encoding'), self.encoding_dialog), (T('Clear all formats'), self.clear_formats), (T('Print'), self.print_)]

    def _column_menu_at(self, c, position):
        if self.grid.rows:
            self.grid.select(self.grid.cell[0] if self.grid.cell else 0, c)
        menu = QMenu(self)
        fill_menu(menu, self._column_items())
        menu.exec(position)

    def _set(self, key, value):
        self.s[key] = value
        self.load(True)

    def show_all_columns(self):
        self.s['hidden'], self.s['freeze'] = [], 0
        self.load(True)

    def clear_formats(self):
        self.s['formats'], self.s['rules'] = {}, {}
        self.load(True)

    def statistics(self):
        tools = self.app.tabs['tools']
        tools.profile_table = self.table
        self.app.show_tab('tools')
        tools.open('quality')

    def open_summary(self, name):
        self.tab.use(self)
        summary = self.app._module('summary')
        if summary:
            summary.open_column(self, name)

    # ---------------------------------------------------------------- choosing and loading

    def open(self, table):
        self.timer.stop()
        self.table, self.offset = table, 0
        self.grid.clearSelection()
        self.grid.setCurrentIndex(self.grid.model_.index(-1, -1))

    def _chosen(self, name):
        if name and name != self.table:
            self.tab.use(self)
            self.open(name)
            self.show_table()

    def show_table(self):
        """Brings everything up to date: the list of tables, the toolbar, the header and the rows."""
        names = self.db.table_names()
        if self.table not in names:
            filled = next((n for n in names if self.db.query(f'SELECT 1 FROM {Database.table(n)} LIMIT 1', log=False).rows), None)
            self.open(filled or (names[0] if names else None))
        self.choice.blockSignals(True)
        self.choice.clear()
        for n in names:
            self.choice.addItem(Database.label(n), n)
        self.choice.setCurrentIndex(self.choice.findData(self.table))
        self.choice.setEnabled(bool(names))
        self.choice.blockSignals(False)
        if self.table:
            self.anywhere.setText(self.s['anywhere'])
        self.tools._again()
        self.load(True)

    def _anywhere(self, text):
        if self.table:
            self.s['anywhere'] = text
            self.timer.start(self.app.prefs['filterDelay'])

    def _filter(self, i, text):
        self.s['filters'][self.grid.columns[i].name] = text
        self.timer.start(self.app.prefs['filterDelay'])

    def _filtered(self):
        if self.app.running:                                # a long query of another tab: try again later
            self.timer.start(200)
            return
        self.offset = 0
        self.load()

    def clear_filters(self):
        if self.table:
            self.s['filters'], self.s['anywhere'], self.offset = {}, '', 0
            self.show_table()

    def _sort(self, i, add):
        """First click ascending, second descending, third back to the natural order; Ctrl sorts by several columns."""
        name, sort = self.grid.columns[i].name, self.s['sort']
        old = next((x for x in sort if x[0] == name), None)
        new = [(name, False)] if old is None else [(name, True)] if not old[1] else []
        if add:
            self.s['sort'] = [y for x in sort for y in (new if x == old else [x])] if old else sort + new
        else:
            self.s['sort'] = new
        self.offset = 0
        self.load(True)

    def _resized(self, i, width):
        self.s['widths'][self.grid.columns[i].name] = width

    def options(self, everything=False):
        s = self.s
        display = {k: v for k, v in s['formats'].items() if v}
        if s['encoding']:
            for c in self.db.describe(self.table).columns:
                display.setdefault(c.name, RAW)
        return dict(filters=s['filters'], anywhere=s['anywhere'], sort=[tuple(x) for x in s['sort']], display=display, view_key=s['viewKey'], limit=None if everything else self.app.prefs['pageSize'], offset=0 if everything else self.offset)

    def _decoded(self, page):
        encoding = self.s['encoding']
        if encoding and page.shown:
            page.shown = [{k: v.decode(encoding, 'replace') if isinstance(v, bytes) else v for k, v in r.items()} for r in page.shown]
        return page

    def _read(self):
        self.page = self._decoded(self.db.browse(self.table, **self.options()))
        size = self.app.prefs['pageSize']
        if self.offset and self.offset >= self.page.total:              # the last page became empty
            self.offset = max(0, (self.page.total - 1) // size * size)
            self.page = self._decoded(self.db.browse(self.table, **self.options()))

    def load(self, with_header=False):
        """Reads the current page. The header is only built again when needed, so that a filter box keeps its focus."""
        there = bool(self.table)
        self.nothing.setVisible(not there)
        self.grid.setVisible(there)
        self.foot.setVisible(there)
        if not there:
            self.clear_button.hide()
            self.page = None
            self.grid.set_columns([])
            self.grid.set_rows([])
            self.add_button.setEnabled(False)
            self.delete_button.setEnabled(False)
            self.tell(None)
            self.tell_rows()
            return
        s = self.s
        self.clear_button.setVisible(bool(s['anywhere'] or any(s['filters'].values())))
        if not self.app.attempt(self._read):
            known = {c.name for c in self.db.describe(self.table).columns}
            s['sort'], s['formats'] = [x for x in s['sort'] if x[0] in known], {}
            return
        info = self.page.info
        if with_header:
            self.links = self.db.foreign_keys(self.table)
            parents = {k[0]: k[1] for k in self.links}
            columns = [GridColumn(c.name, at, c.type, c.pk, parents.get(c.name), s['widths'].get(c.name, 0), generated=c.generated) for at, c in enumerate(info.columns) if c.name not in s['hidden']]
            if s['rowid'] and len(info.key) == 1 and not info.key[0].startswith('"'):
                columns.insert(0, GridColumn('rowid', type='INTEGER', no_filter=True, get=lambda r: self.page.keys[r][0]))
            self.grid.set_columns(columns, s['sort'], s['filters'], s['freeze'])
        self.grid.set_rows(self.page.rows, self.offset + 1, self.page.shown)
        self.add_button.setEnabled(info.editable)
        self.delete_button.setEnabled(info.editable)
        replace_children(self.pages, pager(self.offset, self.app.prefs['pageSize'], self.page.total, self._go_page))
        self.go.blockSignals(True)
        self.go.setRange(0, max(1, self.page.total))
        self.go.setValue(0)
        self.go.blockSignals(False)
        self.hint.setText(T('{0}Filters: text, =x, >5, 10~20, =NULL, /regex/', T('Double-click to edit, F4 for a form. ') if info.editable else T('Read-only. ')))
        self.foot._again()
        if self.grid.cell:
            self.send_cell(*self.grid.cell)
        else:
            self.tell(None)
        self.tell_rows()

    def _go_page(self, offset):
        self.offset = offset
        self.load()
        self.grid.scrollToTop()

    def go_to(self, number):
        size = self.app.prefs['pageSize']
        if self.page and 1 <= number <= self.page.total:
            c = self.grid.cell[1] if self.grid.cell else 0
            self.offset = (number - 1) // size * size
            self.load()
            self.grid.select((number - 1) % size, c)
            self.grid.setFocus()

    # ---------------------------------------------------------------- the side panel follows the window in use

    def tell(self, cell):
        if self.tab.active is self and hasattr(self.app.dock, 'set_cell'):
            self.app.dock.set_cell(cell)

    def tell_rows(self):
        if self.tab.active is self and hasattr(self.app.dock, 'set_data'):
            if self.page:
                self.app.dock.set_data([c.name for c in self.page.info.columns], self.page.rows, lambda: self.db.browse(self.table, **self.options(True)).rows)
            else:
                self.app.dock.set_data([], [])

    def send_cell(self, r, c):
        if not self.page or r >= len(self.page.rows):
            return
        col = self.grid.columns[c]
        free = self.page.info.editable and not col.generated and not col.no_filter
        self.tell({'value': self.grid.value(r, c), 'label': T('{0}, row {1}', col.name, self.offset + r + 1), 'type': col.type, 'apply': (lambda v: self.update(r, c, v)) if free else None})

    # ---------------------------------------------------------------- editing

    def can_edit(self, c):
        col = self.grid.columns[c]
        if self.page.info.editable and not col.generated and not col.no_filter:
            return True
        self.app.toast(T('This database was opened read-only.') if self.db.read_only else T('The rowid is given by SQLite.') if col.no_filter else T('This column is generated by an expression.') if col.generated else T('Views are read-only. See View, Unlock view editing.'))
        return False

    def update(self, r, c, value):
        self.app.attempt(lambda: self.db.update_cell(self.page.info, self.page.keys[r], self.grid.columns[c].name, value))
        later(self, lambda: self.app.changed())              # not while Qt still closes the editor of the cell

    def update_many(self, cells):
        """cells: [(row, column, value)]. Used by paste and by the Delete key."""
        inside = [x for x in cells if x[0] < len(self.page.rows) and x[1] < len(self.grid.columns)]
        if not inside or not all(self.can_edit(c) for c in {x[1] for x in inside}):
            return
        if self.app.attempt(lambda: self.db.update_cells(self.page.info, [(self.page.keys[r], self.grid.columns[c].name, v) for r, c, v in inside])) and len(inside) < len(cells):
            self.app.toast(T('{0} pasted cells did not fit on this page.', len(cells) - len(inside)))
        self.app.changed()

    def form(self, new=False):
        self.tab.use(self)
        module = self.app._module('form')
        if module and self.page:
            module.create(self) if new else module.edit(self)

    def insert(self, values):
        if self.page and self.page.info.editable and self.app.attempt(lambda: self.db.insert_row(self.page.info, values)):
            self.to_end()

    def to_end(self):
        """Shows the end of the table, where a new row usually is."""
        size = self.app.prefs['pageSize']
        if not self.s['sort']:
            self.offset = self.page.total // size * size
        self.app.changed()
        if not self.s['sort']:
            self.grid.scrollToBottom()

    def duplicate(self):
        rows, info = self.grid.selected_rows(), self.page.info
        if not rows:
            self.app.toast(T('Select a row first.'))
            return
        single = sum(bool(c.pk) for c in info.columns) == 1

        def values(r):
            return {c.name: v for c, v in zip(info.columns, self.page.rows[r]) if not c.generated and not (c.pk and single and c.type.upper() == 'INTEGER')}

        def run():
            for r in rows:
                self.db.insert_row(info, values(r))
        self.to_end() if self.app.attempt(run) else self.app.changed()

    def delete_records(self):
        rows = self.grid.selected_rows()
        if not rows:
            self.app.toast(T('Select a cell, or click row numbers to select rows.'))
            return
        if self.app.attempt(lambda: self.db.delete_rows(self.page.info, [self.page.keys[r] for r in rows])):
            self.app.toast(T('1 record deleted. Undo brings it back.') if len(rows) == 1 else T('{0} records deleted. Undo brings them back.', len(rows)))
        self.app.changed()

    def copy(self, kind):
        copy_text(self.app, self.grid.selection_text(kind))

    # ---------------------------------------------------------------- foreign keys

    def follow(self, r, c):
        link, v = next((k for k in self.links if k[0] == self.grid.columns[c].name), None), self.grid.value(r, c)
        if not link or v is None:
            self.app.toast(T('This cell does not refer to another table.'))
            return
        schema, _ = Database.split(self.table)
        name = ('' if schema == 'main' else schema + Database.SEP) + link[1]

        def run():
            parent = link[2] or next(x.name for x in self.db.describe(name).columns if x.pk)
            self.app.open_table(name, {parent: '=' + text_of(v)})
        self.app.attempt(run)

    def referring(self):
        if not self.grid.cell:
            self.app.toast(T('Select a row first.'))
            return
        values = dict(zip((c.name.lower() for c in self.page.info.columns), self.page.rows[self.grid.cell[0]]))
        found = []
        for t in analysis.model(self.db):
            for k in t.links:
                if k.table.lower() == self.table.lower():
                    v = values.get((k.to or '').lower())
                    found.append((t.name, k.column, v, 0 if v is None else self.db.value(f'SELECT count(*) FROM {ident(t.name)} WHERE {ident(k.column)} = ?', [v])))
        if not found:
            self.app.toast(T('No table refers to this one.'))
            return

        def show(table, name, v):
            d.accept()
            self.app.open_table(table, {name: '=' + text_of(v)})
        lines = []
        for table, name, v, n in found:
            b = button(T('{0}.{1}: {2} rows', table, name, n), lambda table=table, name=name, v=v: show(table, name, v), 'choice')
            b.setEnabled(n > 0)
            lines.append(b)
        d = Dialog(self.app, T('Rows that refer to this row'), column(*lines, gap=6), ok=T('Done'), cancel=False)
        d.ask()

    # ---------------------------------------------------------------- find and replace

    def find_next(self, pattern, back):
        """Searches the cells from the current one on, over all pages, and comes back to where it began."""
        grid, size, step, wide = self.grid, self.app.prefs['pageSize'], -1 if back else 1, len(self.grid.columns)
        at = grid.cell[0] * wide + grid.cell[1] + step if grid.cell else len(self.page.rows) * wide - 1 if back else 0
        pages, first = max(1, math.ceil(self.page.total / size)), self.offset
        for turn in range(pages + 1):
            while 0 <= at < len(self.page.rows) * wide:
                r, c = divmod(at, wide)
                v = grid.columns[c].get(r) if grid.columns[c].get else self.page.rows[r][grid.columns[c].at]
                if v is not None and not isinstance(v, bytes) and pattern.search(text_of(v)):
                    if turn:
                        self.load()
                    grid.select(r, c)
                    return True
                at += step
            self.offset = (self.offset // size + step) % pages * size
            self.page = self._decoded(self.db.browse(self.table, **self.options()))
            at = len(self.page.rows) * wide - 1 if back else 0
        self.offset = first
        self.load()
        self.app.toast(T('Nothing found.'))
        return False

    def replace_one(self, pattern, text):
        cell = self.grid.cell
        v = self.grid.value(*cell) if cell else None
        if v is not None and not isinstance(v, bytes) and pattern.search(text_of(v)) and self.can_edit(cell[1]):
            new = pattern.sub(self.find.replacement(text), text_of(v))
            self.app.attempt(lambda: self.db.update_cell(self.page.info, self.page.keys[cell[0]], self.grid.columns[cell[1]].name, new))
            self.app.changed()
        self.find_next(pattern, False)

    def replace_all(self, pattern, text):
        info = self.page.info
        if not info.editable:
            self.app.toast(T('This table is read-only.'), True)
            return
        everything, cells = self.db.browse(self.table, **self.options(True)), []
        free = [i for i, c in enumerate(info.columns) if not c.generated and c.name not in self.s['hidden']]
        for key, r in zip(everything.keys, everything.rows):
            for i in free:
                if r[i] is not None and not isinstance(r[i], bytes):
                    old = text_of(r[i])
                    new = pattern.sub(self.find.replacement(text), old)
                    if new != old:
                        cells.append((key, info.columns[i].name, new))
        if cells:
            self.db.update_cells(info, cells, T('Replace in {0} cells', len(cells)))
        self.app.toast(T('{0} cells changed.', len(cells)))
        self.app.changed()

    def find_column(self):
        text = line_edit(name='columnSearch')

        def go():
            i = next((i for i, c in enumerate(self.grid.columns) if fold(text.text()) in fold(c.name)), None)
            if i is None:
                raise ValueError(T('No visible column has this name.'))
            self.grid.select(self.grid.cell[0] if self.grid.cell else 0, i)
        ask(self.app, T('Find column'), field(T('Part of the name'), text), ok=T('Go'), on_ok=go)

    # ---------------------------------------------------------------- formats

    def style_of(self, r, c):
        rules = self.s['rules'].get(self.grid.columns[c].name) if self.table else None
        if not rules:
            return None
        v = self.grid.value(r, c)
        return next((x for x in rules if Database.matches(x.get('when', ''), v)), None)

    def format_dialog(self, name):
        old, ready = self.s['formats'].get(name, ''), formats()
        custom = line_edit(old, name='formatSql')
        custom.setFont(theme.mono(13))
        choice = select(ready + ([(old, T('Custom'))] if old and old not in dict(ready) else []), old, custom.setText)

        def test():
            if custom.text().strip():
                self.db.browse(self.table, display={name: custom.text()}, limit=1)
        if ask(self.app, T('Display format of {0}', name), field(T('Format'), choice), field(T('SQL expression'), custom, T('%1 stands for the column. The stored value does not change.')), on_ok=test):
            self.s['formats'].pop(name, None)
            if custom.text().strip():
                self.s['formats'][name] = custom.text().strip()
            self.load(True)

    def rules_dialog(self, name):
        rows, area = [], column(gap=8)

        def draw():
            for r in rows:
                area.layout().addWidget(r['widget'])

        def move(r, by):
            at = rows.index(r)
            if 0 <= at + by < len(rows):
                rows.insert(at + by, rows.pop(at))
                draw()

        def remove(r):
            rows.remove(r)
            r['widget'].setParent(None)
            r['widget'].deleteLater()

        def add(rule=None):
            rule = rule or {'when': '', 'background': '#ffe08a'}
            when = line_edit(rule.get('when', ''), T('every value'))
            when.setAccessibleName(T('Condition'))
            when.setFixedWidth(130)
            text, back = ColorChoice(T('Text'), rule.get('color', '')), ColorChoice(T('Background'), rule.get('background', ''))
            b, i, u = check(T('Bold'), rule.get('bold')), check(T('Italic'), rule.get('italic')), check(T('Underline'), rule.get('underline'))
            align = select([('', T('Default')), ('left', T('Left')), ('center', T('Center')), ('right', T('Right')), ('justify', T('Justify'))], rule.get('align', ''))
            align.setAccessibleName(T('Alignment'))
            r = {'get': lambda: {'when': when.text(), 'color': text.get(), 'background': back.get(), 'bold': b.isChecked(), 'italic': i.isChecked(), 'underline': u.isChecked(), 'align': align.currentData()}}
            up, down = button('↑', lambda: move(r, -1), tip=T('Move up')), button('↓', lambda: move(r, 1), tip=T('Move down'))
            up.setAccessibleName(T('Move up'))
            down.setAccessibleName(T('Move down'))
            r['widget'] = Flow(when, *text.widgets, *back.widgets, b, i, u, align, up, down, button(T('Remove'), lambda: remove(r), 'plain'), gap=8)
            rows.append(r)
            draw()
        for rule in self.s['rules'].get(name) or [None]:
            add(rule)
        if ask(self.app, T('Conditional formats of {0}', name), label(T('Conditions are written like filters: >5, =NULL, 10~20, text. The first rule that fits is used. An empty condition fits every value.'), 'hint'), area, row(button(T('Add rule'), add), 'stretch'), wide=True):
            self.s['rules'][name] = [r['get']() for r in rows]
            self.load(True)

    def encoding_dialog(self):
        choice, everywhere = select([(k, T(v)) for k, v in ENCODINGS], self.s['encoding']), check(T('Use it for all tables'))
        if ask(self.app, T('Text encoding of this table'), field(T('Show stored text as'), choice, T('For old files that hold text in another encoding. Edits are written as UTF-8.')), everywhere):
            for t in self.db.table_names() if everywhere.isChecked() else [self.table]:
                self.settings.setdefault(t, fresh())['encoding'] = choice.currentData()
            self.load(True)

    def unlock(self):
        info = self.page.info
        if info.kind != 'view':
            self.app.toast(T('This is a table: it can be edited already.'))
        elif self.s['viewKey']:
            self._set('viewKey', None)
        else:
            key = select([c.name for c in info.columns])
            if ask(self.app, T('Unlock view editing'), field(T('Column that identifies a row'), key, T('Changes work only if the view has INSTEAD OF triggers.')), ok=T('Unlock')):
                self._set('viewKey', key.currentData())

    # ---------------------------------------------------------------- output

    def visible(self):
        """Names of the visible columns and all rows as they are shown."""
        page = self._decoded(self.db.browse(self.table, **self.options(True)))
        keep = [(i, c.name) for i, c in enumerate(page.info.columns) if c.name not in self.s['hidden']]

        def value(n, r, i, name):
            shown = page.shown[n].get(name, r[i]) if page.shown else r[i]
            return r[i] if isinstance(shown, bytes) else shown
        return [name for _, name in keep], [[value(n, r, i, name) for i, name in keep] for n, r in enumerate(page.rows)]

    def export_all(self, kind):
        files = self.app._module('files')
        if self.table and files:
            self.app.attempt(lambda: files.export_rows(self.app, kind, Database.label(self.table), *self.visible()))

    def print_(self):
        if self.table:
            self.app.attempt(lambda: print_table(self.app, Database.label(self.table), *self.visible()))

    def save_view(self):
        if not self.table:
            return
        name, info, s, o = line_edit(name='viewName'), self.page.info, self.s, self.options()
        where, params, order = Database.conditions(info, o['filters'], o['anywhere'], o['sort'])
        parts = where.split('?')                            # a view cannot have parameters, so the values are written into it
        where = ''.join(p + (literal(params[i]) if i < len(params) else '') for i, p in enumerate(parts))
        columns = [f"{s['formats'][c.name].replace('%1', ident(c.name))} AS {ident(c.name)}" if s['formats'].get(c.name) else ident(c.name) for c in info.columns if c.name not in s['hidden']]
        sql = f"SELECT {', '.join(columns)}\nFROM {Database.table(self.table)}{where}{order}"

        def save():
            if not name.text().strip():
                raise ValueError(T('Give the view a name.'))
            self.db.run_schema(f'CREATE VIEW {ident(name.text().strip())} AS {sql}')
        if ask(self.app, T('Save filter as view'), field(T('View name'), name), sql_block(sql, self.app.prefs, 200), ok=T('Save'), on_ok=save):
            self.app.changed(True)


class Browse(Tab):
    LIMIT = 4

    def __init__(self, window):
        super().__init__(window)
        self.title = T('Browse Data')
        self.windows, self.active, self.stacked = [], None, False
        self.splitter = QSplitter()
        self.splitter.setChildrenCollapsible(False)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.splitter)
        self._make()
        QApplication.instance().focusChanged.connect(self._focus)

    # what other screens ask for, from the window in use
    table = property(lambda self: self.active.table)
    grid = property(lambda self: self.active.grid)
    page = property(lambda self: self.active.page)
    settings = property(lambda self: self.active.settings)

    def _make(self):
        w = DataWindow(self, max([x.number for x in self.windows], default=0) + 1)
        self.windows.append(w)
        self.splitter.addWidget(w)
        self.active = self.active or w
        self._mark()
        return w

    def _mark(self):
        self.splitter.setOrientation(Qt.Vertical if self.stacked else Qt.Horizontal)
        for w in self.windows:
            in_use = len(self.windows) > 1 and w is self.active
            w.setStyleSheet(f"DataWindow {{ border-top: 3px solid {theme.colors['brick'] if in_use else theme.colors['panel']}; }}" if len(self.windows) > 1 else '')

    def _focus(self, _, now):
        while now is not None and not isinstance(now, DataWindow):
            now = now.parentWidget()
        if now is not None:
            self.use(now)

    def use(self, w):
        """Makes a window the one in use."""
        if w is self.active or w not in self.windows:
            return
        self.active = w
        self._mark()
        if w.page and w.grid.cell:
            w.send_cell(*w.grid.cell)
        else:
            w.tell(None)
        w.tell_rows()

    def add(self):
        """A new window shows the same table with its own filters, sorting and position."""
        if len(self.windows) >= self.LIMIT:
            self.app.toast(T('There is room for {0} windows.', self.LIMIT))
            return
        table, w = self.table, self._make()
        w.open(table)
        self.use(w)
        w.show_table()
        w.choice.setFocus()

    def close_window(self, w):
        w.timer.stop()
        self.windows.remove(w)
        w.setParent(None)
        w.deleteLater()
        if self.active is w:
            self.active = None
            self.use(self.windows[-1])
        self._mark()
        if self.app.session:
            self.app.session.touch()

    def turn(self):
        self.stacked = not self.stacked
        self._mark()

    def open_table(self, name, filters):
        self.active.open(name)
        if filters:
            self.active.s['filters'], self.active.s['anywhere'] = dict(filters), ''

    def refresh(self, schema=True):
        for w in list(self.windows):
            w.show_table() if schema else w.load()

    def reset(self):
        for w in self.windows[1:]:
            self.close_window(w)
        self.active = self.windows[0]
        self.active.settings = {}
        self.active.open(None)
        self._mark()

    def state(self):
        """The first window stands alone, as in older files. The JSON is the one of the JavaScript version."""
        def one(w):
            return {'table': w.table, 'settings': {t: {**s, 'sort': [{'name': n, 'descending': d} for n, d in s['sort']]} for t, s in w.settings.items() if t}}
        first, *more = map(one, self.windows)
        return {**first, 'more': more, 'stacked': self.stacked}

    def restore(self, state):
        self.reset()
        state = state if isinstance(state, dict) else {}

        def fill(w, part):
            settings = part.get('settings') if isinstance(part, dict) else None
            for t, s in settings.items() if isinstance(settings, dict) else ():
                clean = fresh()
                clean.update({k: v for k, v in s.items() if k in FRESH and (type(v) is type(FRESH[k]) or k == 'viewKey')} if isinstance(s, dict) else {})
                clean['sort'] = [(x['name'], bool(x.get('descending'))) for x in clean['sort'] if isinstance(x, dict) and 'name' in x]
                w.settings[t] = clean
            w.table = part.get('table') if isinstance(part, dict) and isinstance(part.get('table'), str) else None
        fill(self.windows[0], state)
        for part in (state.get('more') or [])[:self.LIMIT - 1]:
            fill(self._make(), part)
        self.stacked = bool(state.get('stacked'))
        self._mark()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.PaletteChange and self.windows:
            self._mark()


