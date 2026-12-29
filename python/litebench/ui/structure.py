"""The Database Structure tab: the tree of all objects, their details, and the dialogs that change the schema."""
import html
import re
from dataclasses import replace
from typing import NamedTuple

from PySide6.QtCore import QEvent, QObject, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QFont, QFontMetrics, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextDocument
from PySide6.QtPrintSupport import QPrintDialog, QPrinter
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QFrame, QGridLayout, QMenu, QPlainTextEdit, QScrollArea, QSplitter, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from ..core import ddl
from ..core.database import Database, fold
from ..core.i18n import T
from ..core.sqltext import ident, split_statements, tokenize
from . import theme
from .app import Tab
from .widgets import ERRORS, Dialog, Flow, Shortcut, SqlColors, button, check, column, confirm, copy_text, field, fill_menu, label, line_edit, menu_button, plain_table, row, scroll, select, sql_block, toolbar

KEY, NOTE, SECTION = Qt.UserRole, Qt.UserRole + 1, Qt.UserRole + 2      # data of a line in the tree: 'table:books', the small text on the right, is it a title
TYPES = ['INTEGER', 'TEXT', 'REAL', 'NUMERIC', 'BLOB', 'DATE', 'BOOLEAN']
ACTIONS = ['ON DELETE CASCADE', 'ON DELETE SET NULL', 'ON DELETE RESTRICT', 'ON DELETE CASCADE ON UPDATE CASCADE']
NEW_VIEW = 'CREATE VIEW view_name AS\nSELECT * FROM table_name'
NEW_TRIGGER = 'CREATE TRIGGER trigger_name AFTER INSERT ON table_name\nBEGIN\n\tUPDATE table_name SET column_name = 1 WHERE rowid = NEW.rowid;\nEND'


class Choice(NamedTuple):
    """What is selected in the tree."""
    type: str                   # table, index, view, trigger
    name: str                   # as in SchemaObject


# ---------------------------------------------------------------- building blocks, also used by the other screens

class _IgnoreWheel(QObject):
    def eventFilter(self, watched, event):
        if event.type() == QEvent.Wheel:
            event.ignore()                                  # the wheel then scrolls the page behind
            return True
        return False


def no_wheel(widget):
    """Scrolling a page must not change the settings that pass under the mouse."""
    widget.installEventFilter(_IgnoreWheel(widget))
    return widget


class _Fit(QObject):
    """Keeps a read-only text as high as its lines, also after long lines were wrapped."""

    def __init__(self, edit):
        super().__init__(edit)
        self.edit = edit
        edit.installEventFilter(self)
        edit.textChanged.connect(self.fit)
        self.fit()

    def fit(self):
        document, height = self.edit.document(), 0
        block = document.begin()
        while block.isValid():
            height += document.documentLayout().blockBoundingRect(block).height()
            block = block.next()
        if self.edit.height() != int(height) + 14:
            self.edit.setFixedHeight(int(height) + 14)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize and event.size().width() != event.oldSize().width():
            QTimer.singleShot(0, self, self.fit)
        return False


def sql_view(sql, prefs=None):
    """Colored SQL that is shown completely. setPlainText() gives it another text."""
    e = sql_block(sql, prefs)
    e.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    no_wheel(e.viewport())
    _Fit(e)
    return e


class Wide(QScrollArea):
    """Holds something wide: scrolls sideways when needed, and is always as high as its content."""

    def __init__(self, widget):
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setWidget(widget)
        self.viewport().setAutoFillBackground(False)
        no_wheel(self.viewport())
        self.fit()

    def fit(self):
        hint = self.widget().minimumSizeHint()
        self.setFixedHeight(hint.height() + (14 if hint.width() > self.width() else 0))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


def combo_edit(options, text='', placeholder='', on_change=None, name=''):
    """A text field with a list of suggestions."""
    c = no_wheel(QComboBox())
    c.setEditable(True)
    c.addItems(options)
    c.completer().setCompletionMode(c.completer().CompletionMode.PopupCompletion)    # otherwise INT would become INTEGER by itself
    c.setCurrentIndex(-1)
    c.setEditText(text)
    c.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    c.setMinimumContentsLength(6)
    c.lineEdit().setPlaceholderText(placeholder)
    c.lineEdit().setCursorPosition(0)
    c.setAccessibleName(name)
    c.lineEdit().setAccessibleName(name)
    if on_change:
        c.editTextChanged.connect(on_change)
    return c


def code_edit(text, prefs, height, name=''):
    """A text field for SQL."""
    e = QPlainTextEdit()
    e.setFont(theme.mono(13))
    e.setTabStopDistance(prefs['tabSize'] * QFontMetrics(e.font()).horizontalAdvance(' '))
    e.setPlainText(text)
    e.setObjectName(name)
    e.setMinimumHeight(height)
    e.colors_ = SqlColors(e.document(), prefs)
    return e


def ask_printer(window, landscape=False):
    """Shows the print dialog of the system. The printer, or None after Cancel."""
    printer = QPrinter(QPrinter.HighResolution)
    printer.setDocName(window.db.name)
    if landscape:
        printer.setPageOrientation(printer.pageLayout().Orientation.Landscape)
    return printer if QPrintDialog(printer, window).exec() == QDialog.Accepted else None


def print_text(window, title, parts):
    """Prints a title and parts [(heading, text)], the texts in the font for SQL."""
    printer = ask_printer(window)
    if not printer:
        return
    document = QTextDocument()
    cursor, space = QTextCursor(document), QTextBlockFormat()
    space.setTopMargin(10)

    def add(text, size, bold=False, mono=False):
        look = QTextCharFormat()
        look.setFont(QFont(theme.MONO if mono else theme.FAMILY, size, QFont.Bold if bold else QFont.Normal))
        cursor.setBlockFormat(space)
        cursor.setCharFormat(look)
        cursor.insertText(text)
    add(title, 16, bold=True)
    for heading, text in parts:
        cursor.insertBlock()
        add(heading, 11, bold=True)
        cursor.insertBlock()
        add(text.replace('\t', '    '), 9, mono=True)
    document.print_(printer)


# ---------------------------------------------------------------- the tree

class Lines(QStyledItemDelegate):
    """A line of the tree: the name on the left, a small text on the right."""

    def sizeHint(self, option, index):
        level = 0 if index.data(SECTION) else 1 if index.parent().data(SECTION) else 2
        return QSize(super().sizeHint(option, index).width(), (30, 32, 26)[level])

    def paint(self, painter, option, index):
        option = QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        note, focused = index.data(NOTE) or '', bool(option.state & QStyle.State_HasFocus)
        if index.data(SECTION) and focused:
            option.font.setUnderline(True)                  # a title cannot be selected, but the keyboard can stand on it
        small = QFont(option.font)
        small.setPixelSize(13)
        small.setBold(False)
        small.setUnderline(False)
        space = min(QFontMetrics(small).horizontalAdvance(note) + 14, option.rect.width() // 2) if note else 0
        metrics = QFontMetrics(option.font)
        option.text = metrics.elidedText(option.text, Qt.ElideRight, option.rect.width() - space - 16)
        (option.widget.style() if option.widget else QApplication.style()).drawControl(QStyle.CE_ItemViewItem, option, painter, option.widget)
        if note:
            painter.save()
            painter.setFont(small)
            painter.setPen(theme.color('mute'))
            area = QRect(option.rect.right() - space, option.rect.top(), space - 6, option.rect.height())
            painter.drawText(area, Qt.AlignRight | Qt.AlignVCenter, QFontMetrics(small).elidedText(note, Qt.ElideRight, area.width()))
            painter.restore()


class Structure(Tab):
    def __init__(self, window):
        super().__init__(window)
        self.title = T('Database Structure')
        self.selected = Choice('table', 'books')            # the first table of the sample, activity, is empty
        self.objects, self.open, self.folded, self.counts, self.shown = [], set(), set(), False, None
        self.search = line_edit(placeholder=T('Find a table or column'), on_change=lambda *_: self.show_tree(), name='treeSearch')
        self.search.setClearButtonEnabled(True)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setAccessibleName(T('Structure'))
        self.tree.setItemDelegate(Lines(self.tree))
        self.tree.setIndentation(18)
        self.tree.setStyleSheet('QTreeView::item { border-radius: 0; }')      # the chosen line is one band, from the arrow to the end
        self.tree.setExpandsOnDoubleClick(False)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.context_menu)
        self.tree.currentItemChanged.connect(lambda item, _: self._picked(item))
        self.tree.itemExpanded.connect(lambda item: self._folded(item, False))
        self.tree.itemCollapsed.connect(lambda item: self._folded(item, True))
        self.tree.itemActivated.connect(self._activated)
        Shortcut(self.tree, 'Delete', lambda: self.delete_button.isEnabled() and self.remove())

        self.create_button = button(T('Create Table'), self.table_dialog, 'lead', icon='plus')
        self.modify_button = button(T('Modify'), self.modify, 'quiet', icon='edit')
        self.browse_button = button(T('Browse Table'), self.browse, 'quiet', icon='table')
        self.delete_button = button(T('Delete'), self.remove, 'quiet', icon='trash')
        self.tools = toolbar(self.create_button, menu_button(T('Create Other'), self._create_menu), self.modify_button, self.browse_button, self.delete_button, menu_button(T('View'), self._view_menu))
        self.tools.setAccessibleName(T('Structure'))
        self.detail = scroll(column())
        left = column(self.search, self.tree, gap=6, margins=(12, 12, 8, 8))
        left.setMinimumWidth(190)
        self.detail.setMinimumWidth(220)
        split = QSplitter()
        split.setHandleWidth(1)
        split.setChildrenCollapsible(False)
        split.addWidget(left)
        split.addWidget(self.detail)
        split.setSizes([380, 600])
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.tools)
        layout.addWidget(split, 1)

    # ---------------------------------------------------------------- what is shown

    def refresh(self, schema=True):
        self.update_tools()
        self.show_tree()
        self.show_detail()

    def reset(self):
        self.selected, self.shown = None, None
        self.open.clear()
        self.folded.clear()
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)

    def state(self):
        return self.selected and {'type': self.selected.type, 'name': self.selected.name}

    def restore(self, state):
        if isinstance(state, dict) and all(isinstance(state.get(k), str) for k in ('type', 'name')):
            self.selected = Choice(state['type'], state['name'])

    def select(self, type, name):
        """Selects an object, for example from the search for commands."""
        self.selected = Choice(type, name)
        self.refresh()

    @property
    def object(self):
        """The selected SchemaObject, or None."""
        return next((o for o in self.objects if (o.type, o.name) == self.selected), None)

    def update_tools(self):
        """Reads the objects and enables the buttons. Enough when only the toolbar is needed while another tab is open."""
        db = self.app.db
        self.objects = [o for s in ['main', *(a.schema for a in db.attached)] for o in db.objects(s) if o.kind != 'shadow']
        if not self.object:
            first = next((o for o in self.objects if o.type == 'table'), None)
            self.selected = first and Choice(first.type, first.name)
        o = self.object
        own = o is not None and o.schema == 'main' and not db.read_only
        self.create_button.setEnabled(not db.read_only)
        self.modify_button.setEnabled(own and (self._is_plain_table(o) if o.type == 'table' else bool(o.sql)))
        self.browse_button.setEnabled(o is not None and o.type in ('table', 'view'))
        self.delete_button.setEnabled(own and o.name != 'sqlite_sequence')

    @staticmethod
    def _is_plain_table(o):
        return o.type == 'table' and o.kind == 'table' and o.name != 'sqlite_sequence'

    def own_tables(self):
        return [o.name for o in self.app.db.objects() if self._is_plain_table(o)]

    def columns(self, name):
        """The columns of a table or view, or none when a view does not work any more."""
        try:
            return self.app.db.describe(name).columns
        except ERRORS:
            return []

    def count(self, name):
        try:
            return f"{self.app.db.value(f'SELECT count(*) FROM {Database.table(name)}'):,}"
        except ERRORS:
            return '?'

    def show_tree(self):
        wanted, tree, bar = fold(self.search.text()), self.tree, self.tree.verticalScrollBar()

        def hit(o):
            return not wanted or wanted in fold(Database.split(o.name)[1]) or (o.type in ('table', 'view') and any(wanted in fold(c.name) for c in self.columns(o.name)))

        position, current = bar.value(), None
        tree.blockSignals(True)
        tree.clear()
        attached = {a.schema: a.name for a in self.app.db.attached}
        for schema in ['main', *attached]:
            if schema != 'main':
                self._title(f'{schema} ({attached[schema]})', schema, large=True)
            for kind, text in (('table', T('Tables')), ('index', T('Indices')), ('view', T('Views')), ('trigger', T('Triggers'))):
                found = [o for o in self.objects if o.type == kind and o.schema == schema and hit(o)]
                if schema != 'main' and not found:
                    continue
                title = self._title(f'{text} ({len(found)})', f'{schema}:{kind}')
                for o in found:
                    item = self._line(title, o)
                    if (o.type, o.name) == self.selected:
                        current = item
                title.setExpanded(title.data(0, KEY) not in self.folded)
        if current:
            tree.setCurrentItem(current)
        tree.blockSignals(False)
        bar.setValue(position)
        if current and not tree.viewport().rect().intersects(tree.visualItemRect(current)):
            tree.scrollToItem(current)

    def _title(self, text, key, large=False):
        item = QTreeWidgetItem(self.tree, [text])
        item.setFlags(Qt.ItemIsEnabled)
        item.setData(0, SECTION, True)
        item.setData(0, KEY, key)
        font = QFont(theme.FAMILY)
        font.setPixelSize(15 if large else 13)
        font.setBold(True)
        item.setFont(0, font)
        item.setForeground(0, theme.color('ink' if large else 'mute'))
        return item

    def _line(self, parent, o):
        key, name = f'{o.type}:{o.name}', Database.split(o.name)[1]
        item = QTreeWidgetItem(parent, [name])
        item.setData(0, KEY, key)
        if len(name) > 24:
            item.setToolTip(0, f'<span>{html.escape(name)}</span>')
        note = T('on ') + o.table if o.type in ('index', 'trigger') else T('{0} rows', self.count(o.name)) if self.counts else ''
        item.setData(0, NOTE, note)
        item.setData(0, Qt.AccessibleTextRole, ', '.join(filter(None, [name, note])))
        if (o.type, o.name) == self.selected:
            font = QFont(theme.FAMILY)
            font.setPixelSize(14)
            font.setBold(True)
            item.setFont(0, font)
        if o.type in ('table', 'view'):
            item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
            if key in self.open:
                self._add_columns(item, o.name)
                item.setExpanded(True)
        return item

    def _add_columns(self, item, name):
        if item.childCount():
            return
        for c in self.columns(name):
            line = QTreeWidgetItem(item, [c.name])
            line.setData(0, KEY, item.data(0, KEY))         # a column stands for its table
            line.setData(0, NOTE, c.type or T('no type'))
            line.setData(0, Qt.AccessibleTextRole, f"{c.name}, {c.type or T('no type')}")
            if c.pk:
                font = QFont(theme.FAMILY)
                font.setPixelSize(14)
                font.setUnderline(True)
                line.setFont(0, font)

    def _folded(self, item, folded):
        key = item.data(0, KEY)
        if item.data(0, SECTION):
            (self.folded.add if folded else self.folded.discard)(key)
        elif folded:
            self.open.discard(key)
        else:
            self.open.add(key)
            self._add_columns(item, key.partition(':')[2])

    def _picked(self, item):
        if item is None or item.data(0, SECTION):
            return
        chosen = Choice(*item.data(0, KEY).split(':', 1))
        if chosen == self.selected:
            return
        before, self.selected = self.selected, chosen
        for top in range(self.tree.topLevelItemCount()):    # the chosen object is bold
            parent = self.tree.topLevelItem(top)
            for i in range(parent.childCount()):
                child = parent.child(i)
                key = Choice(*child.data(0, KEY).split(':', 1))
                if key in (before, chosen):
                    font = QFont(theme.FAMILY)
                    font.setPixelSize(14)
                    font.setBold(key == chosen)
                    child.setFont(0, font)
        self.update_tools()
        self.show_detail()

    def _activated(self, item, _=0):
        """Enter or a double-click."""
        if item.data(0, SECTION):
            item.setExpanded(not item.isExpanded())
        elif item.data(0, KEY).split(':', 1)[0] in ('table', 'view'):
            self.app.open_table(item.data(0, KEY).split(':', 1)[1])

    def show_detail(self):
        o, bar = self.object, self.detail.verticalScrollBar()
        position = bar.value() if o and self.shown == self.selected else 0
        self.shown = self.selected
        if not o:
            self.detail.setWidget(column(label(T('This database is empty. Create a table, or import a CSV, Excel or SQL file.'), 'hint'), margins=16, stretch=True))
            return
        parts = [label(Database.label(o.name), 'h2')]
        if o.type in ('table', 'view'):
            try:
                info, keys = self.app.db.describe(o.name), {k[0]: k for k in reversed(self.app.db.foreign_keys(o.name))}
                parts.append(label(T('{0} rows, {1} columns', self.count(o.name), len(info.columns))))
                refers = [keys.get(c.name) for c in info.columns]
                table = plain_table([T('Column'), T('Type'), T('Not null'), T('Default'), T('References')],
                                    [(c.name, c.type, T('yes') if c.notnull else '', c.dflt, '.'.join(filter(None, k[1:3])) if k else '') for c, k in zip(info.columns, refers)])
                font = QFont(theme.FAMILY)
                font.setPixelSize(14)
                font.setUnderline(True)
                for r, c in enumerate(info.columns):
                    if c.pk:
                        table.item(r, 0).setFont(font)
                table.setAccessibleName(T('Columns of {0}', Database.label(o.name)))
                parts.append(table)
            except ERRORS as e:
                parts.append(label(f'{e}. {self.app.explain(str(e))}', 'error'))
        if o.sql:
            parts += [label(T('Definition'), 'h3'), sql_view(o.sql, self.app.prefs)]
        self.detail.setWidget(column(*parts, gap=12, margins=14, stretch=True))
        if position:
            QTimer.singleShot(0, bar, lambda: bar.setValue(position))

    # ---------------------------------------------------------------- actions

    def _create_menu(self):
        free = not self.app.db.read_only
        return [(T('Index'), self.index_dialog, free and bool(self.own_tables())), (T('View'), lambda: self.definition_dialog('view', None, NEW_VIEW), free), (T('Trigger'), lambda: self.definition_dialog('trigger', None, NEW_TRIGGER), free)]

    def _view_menu(self):
        def counts():
            self.counts = not self.counts
            self.show_tree()

        def open_all():
            self.folded.clear()
            self.open.update(f'{o.type}:{o.name}' for o in self.objects if o.type in ('table', 'view'))
            self.show_tree()

        def close_all():
            self.open.clear()
            self.show_tree()
        o = self.object
        return [(T('Refresh'), self.refresh), (T('Hide row counts') if self.counts else T('Show row counts'), counts), (T('Open all'), open_all), (T('Close all'), close_all), None,
                (T('Copy CREATE statement'), self.copy_sql, bool(o and o.sql)), (T('Print structure'), self.print)]

    def context_menu(self, at):
        item = self.tree.itemAt(at)
        if item is None or item.data(0, SECTION):
            return
        menu = QMenu(self)
        fill_menu(menu, [(b.text(), b.click, b.isEnabled()) for b in (self.browse_button, self.modify_button, self.delete_button)] + [None, (T('Copy CREATE statement'), self.copy_sql, bool(self.object.sql))])
        menu.setAttribute(Qt.WA_DeleteOnClose)
        menu.popup(self.tree.viewport().mapToGlobal(at))

    def copy_sql(self):
        o = self.object
        if o and o.sql:
            copy_text(self.app, o.sql + ';')

    def print(self):
        print_text(self.app, T('Structure of {0}', self.app.db.name), [(f'{o.type} {Database.label(o.name)}', o.sql) for o in self.objects if o.sql])

    def browse(self):
        self.app.open_table(self.selected.name)

    def modify(self):
        o = self.object
        if o.type == 'table':
            self.table_dialog(o.name)
        elif o.type == 'index':
            self.index_dialog(o)
        else:
            self.definition_dialog(o.type, o, o.sql)

    def remove(self):
        o = self.object
        extra = T(' All of its rows are deleted too.') if o.type == 'table' else ''
        if confirm(self.app, T('Delete {0} {1}?', T(o.type), o.name), T('Undo brings it back until you write the changes.{0}', extra), T('Delete')) and self.app.attempt(lambda: self.app.db.drop(o.type, o.name)):
            self.app.changed(True)

    def table_dialog(self, table=None):
        """Create a table, or change one: the same dialog."""
        form = []
        if not self.app.attempt(lambda: form.append(TableForm(self, table))) or not form[0].ask():
            return
        name = form[0].name.text().strip()
        self.selected = Choice('table', name)
        browse = self.app.tabs['browse']
        if table is not None and getattr(browse, 'table', None) == table:
            browse.open_table(name, {})                     # its columns may have other names now
        self.app.changed(True)

    def index_dialog(self, old=None):
        """Create an index, or change one (a SchemaObject)."""
        form = IndexForm(self, old)
        if not form.complete:                               # an index that this dialog cannot show completely is edited as text
            self.definition_dialog('index', old, old.sql)
        elif form.ask():
            self.selected = Choice('index', form.name.text().strip())
            self.app.changed(True)

    def definition_dialog(self, type, old, sql):
        """Views, triggers and unusual indexes are written as SQL."""
        db, text, made = self.app.db, code_edit(sql, self.app.prefs, 260, 'definition'), []
        text.setAccessibleName('SQL')

        def names():
            return {o.name for o in db.objects() if o.type == type}

        def save():
            found = split_statements(text.toPlainText())
            if len(found) != 1 or not re.match(rf'CREATE\s+(UNIQUE\s+|TEMP\w*\s+)?{type}\b', found[0].sql, re.I):
                raise ValueError(T('Write one CREATE {0} statement.', type.upper()))

            def run():
                if old:
                    db.query(f'DROP {type.upper()} {ident(old.name)}')
                before = names()
                db.query(found[0].sql)
                made[:] = names() - before
                if type == 'view':                          # SQLite notices a wrong name only when the view is used
                    for name in made:
                        db.query(f'SELECT * FROM {ident(name)} LIMIT 0', log=False)
            db.change(run, T('Edit {0} {1}', type, old.name) if old else re.sub(r'\s+', ' ', found[0].sql)[:60])
        title = T('Modify {0} {1}', T(type), old.name) if old else T('Create {0}', T(type))
        if Dialog(self.app, title, text, ok=T('Apply') if old else T('Create'), wide=True, on_ok=save).ask():
            if made:
                self.selected = Choice(type, made[0])
            self.app.changed(True)


# ---------------------------------------------------------------- dialogs

class Preview:
    """The SQL that a dialog will run, or what is still missing. make() may raise."""

    def __init__(self, make, prefs):
        self.make = make
        self.sql, self.hint = sql_view('', prefs), label('', 'hint')
        self.widget = column(self.sql, self.hint)

    def update(self, *_):
        try:
            text, message = self.make(), ''
        except ERRORS as e:
            text, message = '', str(e)
        if text != self.sql.toPlainText():
            self.sql.setPlainText(text)
        self.hint.setText(message)
        self.sql.setVisible(not message)
        self.hint.setVisible(bool(message))


def split_constraints(text):
    """One constraint per line. A constraint whose brackets are still open continues on the next line."""
    out, now = [], ''
    for line in text.split('\n'):
        now = f'{now}\n{line}' if now else line
        tokens = [t.text for t in tokenize(now) if t.kind not in ('string', 'name', 'comment')]
        if tokens.count('(') <= tokens.count(')'):
            out.append(now)
            now = ''
    return [c.strip() for c in out + [now] if c.strip()]


class ColumnLine:
    """The widgets for one column of the table dialog."""

    def __init__(self, form, init):
        self.form, self.init = form, init
        changed = form.preview.update
        self.name = line_edit(init.name, on_change=changed)
        self.name.setAccessibleName(T('Column name'))
        self.type = combo_edit(TYPES, init.type, on_change=changed, name=T('Type'))
        self.ticks = {}
        for key, title in (('notnull', T('Not null')), ('pk', T('Primary key')), ('ai', T('Auto-increment')), ('unique', T('Unique'))):
            self.ticks[key] = c = check('', getattr(init, key), self._auto if key == 'ai' else changed)
            c.setAccessibleName(title)
            c.setToolTip(title)
            c.setStyleSheet('min-height: 32px;')            # as high as the fields beside it
        self.dflt, self.check = line_edit(init.dflt, on_change=changed), line_edit(init.check, on_change=changed)
        self.dflt.setAccessibleName(T('Default'))
        self.check.setAccessibleName(T('Check'))
        collations = ['NOCASE', 'RTRIM', 'BINARY']
        collate = init.collate.upper() if init.collate.upper() in collations else init.collate
        self.collate = no_wheel(select([('', ''), *collations, *([collate] if collate and collate not in collations else [])], collate, changed))
        self.collate.setAccessibleName(T('Collation'))
        old = [('old', form.link_text(init.fk.table, init.fk.column) + (' …' if init.fk.rest else ''))] if init.fk else []
        self.fk = no_wheel(select([('', T('none')), *old, *((str(i), form.link_text(t, c)) for i, (t, c) in enumerate(form.targets))], 'old' if init.fk else '', self._linked))
        self.fk.setAccessibleName(T('Foreign key'))
        self.fk.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.fk.setMinimumContentsLength(11)
        self.fk.view().setMinimumWidth(min(420, self.fk.view().sizeHintForColumn(0) + 30))
        self.rest = combo_edit(ACTIONS, init.fk.rest if init.fk else '', 'ON DELETE CASCADE', changed, T('On delete, on update'))
        self.rest.view().setMinimumWidth(self.rest.view().sizeHintForColumn(0) + 30)
        self.rest.setVisible(bool(init.fk))
        for w, width in ((self.name, 110), (self.type, 104), (self.dflt, 84), (self.check, 90)):
            w.setMinimumWidth(width)

        def arrow(text, title, to):
            b = button(text, lambda: form.move(self, to), 'plain', tip=title)
            b.setAccessibleName(title)
            b.setFixedWidth(24)
            b.setStyleSheet('padding: 0;')
            return b
        self.arrows = row(arrow('↑', T('Move up'), -1), arrow('↓', T('Move down'), 1), arrow('⇈', T('Move to the top'), 'top'), arrow('⇊', T('Move to the bottom'), 'bottom'), gap=0)
        self.cells = [self.arrows, self.name, self.type, *self.ticks.values(), self.dflt, self.check, self.collate, column(self.fk, self.rest, gap=4), button(T('Remove'), lambda: form.remove(self), 'plain')]

    def _auto(self, on):
        if on:
            self.ticks['pk'].setChecked(True)
            self.type.setEditText('INTEGER')
        self.form.preview.update()

    def _linked(self, value):
        self.rest.setVisible(bool(value))
        self.form.preview.update()
        QTimer.singleShot(0, self.form.area, self.form.area.fit)

    def get(self):
        fk = None
        if chosen := self.fk.currentData():
            fk = self.init.fk if chosen == 'old' else ddl.Reference(*self.form.targets[int(chosen)])
            fk = replace(fk, rest=self.rest.currentText().strip())
        return replace(self.init, name=self.name.text().strip(), type=self.type.currentText().strip(), dflt=self.dflt.text().strip(), check=self.check.text().strip(), collate=self.collate.currentData(),
                       fk=fk, **{k: c.isChecked() for k, c in self.ticks.items()})


class TableForm:
    def __init__(self, tab, table=None):
        self.app, self.db, self.table, self.lines = tab.app, tab.app.db, table, []
        old = ddl.parse(next(o.sql for o in self.db.objects() if o.type == 'table' and o.name == table)) if table is not None else ddl.TableDef('')
        columns = [(c.pk, t, c.name) for t in tab.own_tables() for c in tab.columns(t)]
        self.targets = [(t, c) for pk, t, c in sorted(columns, key=lambda x: not x[0])]     # keys first: they are what a foreign key refers to
        self.preview = Preview(self.sql, self.app.prefs)
        self.name = line_edit(old.name, on_change=self.preview.update, name='tableName')
        self.constraints = code_edit('\n'.join(old.constraints), self.app.prefs, 60, 'constraints')
        self.constraints.setFixedHeight(64)
        self.constraints.setTabChangesFocus(True)
        self.constraints.setPlaceholderText(T('One per line, for example: UNIQUE (first_name, last_name)'))
        self.constraints.textChanged.connect(self.preview.update)
        self.without_rowid, self.strict = check(T('Without rowid'), old.without_rowid, self.preview.update), check(T('Strict types'), old.strict, self.preview.update)
        page = QWidget()
        page.setObjectName('page')
        self.grid = QGridLayout(page)
        self.grid.setContentsMargins(0, 0, 0, 4)
        self.grid.setHorizontalSpacing(6)
        self.grid.setVerticalSpacing(6)
        self.grid.setColumnStretch(1, 3)
        for i in (2, 7, 8, 10):
            self.grid.setColumnStretch(i, 2)
        for i, (text, title) in enumerate([('', ''), (T('Name'), ''), (T('Type'), ''), ('NN', T('Not null')), ('PK', T('Primary key')), ('AI', T('Auto-increment')), ('U', T('Unique')), (T('Default'), ''),
                                           (T('Check'), ''), (T('Collation'), ''), (T('Foreign key'), '')]):
            head = label(text, 'label', wrap=False)
            head.setToolTip(title)
            self.grid.addWidget(head, 0, i)
        self.area = Wide(page)
        for f in old.fields if table is not None else [ddl.Field('id', 'INTEGER', pk=True, ai=True)]:
            self.lines.append(ColumnLine(self, replace(f, original=f.name) if table is not None else f))
        self.place()
        kept = '; '.join(f'{f.name}: {f.extra}' for f in old.fields if f.extra)
        self.dialog = Dialog(self.app, T('Create table') if table is None else T('Modify table {0}', table), field(T('Table name'), self.name), self.area,
                             Flow(button(T('Add column'), self.add), self.without_rowid, self.strict, gap=20), label(T('Also kept: {0}', kept), 'hint') if kept else None,
                             field(T('More constraints'), self.constraints), self.preview.widget, ok=T('Create') if table is None else T('Apply'), wide=True, on_ok=self.save)
        self.preview.update()
        self.name.setFocus()

    @staticmethod
    def link_text(table, column):
        return f'{table}.{column}' if column else table

    def place(self):
        """Puts the lines into the grid, in their order."""
        previous = self.name
        for r, line in enumerate(self.lines, 1):
            for c, w in enumerate(line.cells):              # all at the top: the action of a foreign key stands below it
                self.grid.addWidget(w, r, c, Qt.AlignTop | Qt.AlignHCenter if w in line.ticks.values() else Qt.AlignTop)
                for part in w.findChildren(QWidget, options=Qt.FindDirectChildrenOnly) if w.focusPolicy() == Qt.NoFocus else [w]:
                    if part.focusPolicy() != Qt.NoFocus:
                        QWidget.setTabOrder(previous, part)
                        previous = part
        self.area.fit()
        QTimer.singleShot(0, self.area, self.area.fit)

    def add(self):
        line = ColumnLine(self, ddl.Field('', self.app.prefs['fieldType']))
        self.lines.append(line)
        self.place()
        line.name.setFocus()
        self.preview.update()

    def move(self, line, to):
        at, last = self.lines.index(line), len(self.lines) - 1
        new = {'top': 0, 'bottom': last}.get(to, at + to if isinstance(to, int) else 0)
        if 0 <= new <= last and new != at:
            self.lines.insert(new, self.lines.pop(at))
            self.place()
            self.preview.update()

    def remove(self, line):
        self.lines.remove(line)
        for w in line.cells:
            self.grid.removeWidget(w)
            w.hide()
            w.deleteLater()
        self.place()
        self.preview.update()

    def definition(self):
        name, fields = self.name.text().strip(), [line.get() for line in self.lines]
        if not name:
            raise ValueError(T('Give the table a name.'))
        if not fields:
            raise ValueError(T('A table needs at least one column.'))
        if any(not f.name for f in fields):
            raise ValueError(T('Every column needs a name.'))
        return ddl.TableDef(name, fields, split_constraints(self.constraints.toPlainText()), self.without_rowid.isChecked(), self.strict.isChecked())

    def sql(self):
        return ddl.build_def(self.definition())

    def save(self):
        if self.table is None:
            self.db.run_schema(self.sql())
        else:
            self.db.alter_table(self.table, self.definition())

    def ask(self):
        return self.dialog.ask()


class IndexForm:
    """complete is False when an index has something that this dialog cannot show."""

    def __init__(self, tab, old=None):
        self.app, self.db, self.old, self.complete = tab.app, tab.app.db, old, True
        parts = old and re.match(r'CREATE\s+(UNIQUE\s+)?INDEX\s+[\s\S]*?\sON\s+[^(]+\(([\s\S]*?)\)\s*(?:WHERE\s+([\s\S]+))?$', old.sql, re.I)
        if old and (not parts or re.search('[()]|COLLATE', parts[2], re.I)):
            self.complete = False
            return
        tables = tab.own_tables()
        self.before = []                                    # [(column, descending)] of the old index
        for part in parts[2].split(',') if parts else ():
            m = re.fullmatch(r'\s*([\s\S]*?)(\s+(ASC|DESC))?\s*', part, re.I)
            known = self.db.describe(old.table).column(ddl.unquote(m[1]))
            if not known:                                   # a name with a comma inside, or an expression without brackets
                self.complete = False
                return
            self.before.append((known.name, (m[3] or '').upper() == 'DESC'))
        self.preview = Preview(self.sql, self.app.prefs)
        update = self.preview.update
        self.name = line_edit(old.name if old else '', on_change=update, name='indexName')
        chosen = old.table if old else tab.selected.name if tab.selected and tab.selected.name in tables else tables[0]
        self.table = select(tables, next((t for t in tables if t.lower() == chosen.lower()), None), lambda _: self.list([]), 'indexTable')
        self.unique = check(T('Unique'), bool(parts and parts[1]), update)
        self.where = line_edit(parts[3] or '' if parts else '', T('for example: returned_on IS NULL'), update, 'indexWhere')
        self.expression = line_edit('', T('for example: lower(name)'), update, 'indexExpression')
        self.columns = scroll(column())
        self.list(self.before)
        self.dialog = Dialog(self.app, T('Modify index {0}', old.name) if old else T('Create index'), row(field(T('Index name'), self.name), field(T('Table'), self.table), gap=12), self.unique, self.columns,
                             field(T('Expression (optional)'), self.expression), field(T('Only rows where (optional)'), self.where), self.preview.widget, ok=T('Apply') if old else T('Create'), on_ok=self.save)
        self.name.setFocus()

    def list(self, before):
        """The columns of the chosen table. picked keeps the order in which the user ticked them."""
        self.picked, self.order = [n for n, _ in before], {}
        page = QWidget()
        page.setObjectName('page')
        grid = QGridLayout(page)
        grid.setContentsMargins(0, 0, 8, 0)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(0, 1)
        columns = [c.name for c in self.db.describe(self.table.currentData()).columns]
        for i, name in enumerate(columns):
            self.order[name] = no_wheel(select([(False, T('Ascending')), (True, T('Descending'))], dict(before).get(name, False), self.preview.update))
            self.order[name].setAccessibleName(T('Order of {0}', name))
            grid.addWidget(check(name.replace('&', '&&'), name in self.picked, lambda on, name=name: self.pick(name, on)), i, 0)
            grid.addWidget(self.order[name], i, 1)
        self.columns.setWidget(page)
        self.columns.setFixedHeight(min(220, page.sizeHint().height()))
        self.preview.update()

    def pick(self, name, on):
        if on:
            self.picked.append(name)
        else:
            self.picked.remove(name)
        self.preview.update()

    def sql(self):
        columns, expression = [(n, False, self.order[n].currentData()) for n in self.picked], self.expression.text().strip()
        if expression:
            columns.append((expression, True, False))
        if not self.name.text().strip():
            raise ValueError(T('Give the index a name.'))
        if not columns:
            raise ValueError(T('Tick at least one column.'))
        return Database.create_index_sql(self.name.text().strip(), self.table.currentData(), columns, self.unique.isChecked(), self.where.text().strip())

    def save(self):
        if self.old:
            self.db.redefine('index', self.old.name, self.sql())
        else:
            self.db.run_schema(self.sql())

    def ask(self):
        return self.dialog.ask()
