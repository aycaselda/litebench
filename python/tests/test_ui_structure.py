import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QTableWidget
from ui import choose, click, close_window, find, in_dialog, open_window, wait

from litebench.core.database import Database
from litebench.ui import structure
from litebench.ui.structure import SECTION, Choice, split_constraints


@pytest.fixture
def window():
    w = open_window()
    yield w
    close_window(w)


def lines(tab):
    """The tree as {title: [names]}"""
    tops = [tab.tree.topLevelItem(i) for i in range(tab.tree.topLevelItemCount())]
    return {t.text(0): [t.child(i).text(0) for i in range(t.childCount())] for t in tops}


def item(tab, name):
    return next(i for i in tab.tree.findItems(name, Qt.MatchExactly | Qt.MatchRecursive) if not i.data(0, SECTION))


def pick(tab, name):
    QTest.mouseClick(tab.tree.viewport(), Qt.LeftButton, pos=tab.tree.visualItemRect(item(tab, name)).center())
    wait()


def texts(root):
    return [x.text() for x in root.findChildren(QLabel) if x.isVisible()]


def edit(root, name, kind=QLineEdit):
    """The last visible input with this accessible or object name."""
    return [e for e in root.findChildren(kind) if e.isVisible() and name in (e.accessibleName(), e.objectName())][-1]


def value(window, sql):
    return window.db.value(sql)


def test_tree_and_details(window):
    tab = window.tabs['structure']
    assert tab.selected == ('table', 'books') and '31 rows, 6 columns' in texts(tab.detail)
    found = lines(tab)
    assert found['Tables (6)'][:3] == ['activity', 'authors', 'books'] and found['Views (2)'] == ['loans_per_month', 'open_loans'] and list(found)[3] == 'Triggers (1)'
    pick(tab, 'loans')
    assert tab.selected == ('table', 'loans') and '420 rows, 6 columns' in texts(tab.detail)
    table = tab.detail.findChild(QTableWidget)
    assert [table.item(r, 4).text() for r in range(3)] == ['', 'books.id', 'members.id'] and table.item(5, 3).text() == '0' and table.item(1, 2).text() == 'yes'
    assert 'CREATE TABLE loans' in tab.detail.findChild(QPlainTextEdit).toPlainText()
    pick(tab, 'loans_by_book')
    assert not tab.browse_button.isEnabled() and tab.modify_button.isEnabled()
    pick(tab, 'sqlite_sequence')
    assert not tab.modify_button.isEnabled() and not tab.delete_button.isEnabled()


def test_columns_open_and_counts(window):
    tab = window.tabs['structure']
    item(tab, 'loans').setExpanded(True)
    line = item(tab, 'loans').child(1)
    assert line.text(0) == 'book_id' and line.data(0, structure.NOTE) == 'INTEGER'
    choose(tab, 'View', 'Show row counts')
    assert item(tab, 'loans').isExpanded() and item(tab, 'loans').data(0, structure.NOTE) == '420 rows'
    choose(tab, 'View', 'Open all')
    assert item(tab, 'open_loans').isExpanded()
    choose(tab, 'View', 'Close all')
    assert not item(tab, 'loans').isExpanded() and tab.tree.topLevelItem(0).isExpanded()
    choose(tab, 'View', 'Hide row counts')
    assert not item(tab, 'loans').data(0, structure.NOTE)
    choose(tab, 'View', 'Copy CREATE statement')
    assert QGuiApplication.clipboard().text().startswith('CREATE TABLE books') and QGuiApplication.clipboard().text().endswith(');')


def test_search_ignores_accents_and_capitals(window):
    tab = window.tabs['structure']
    window.db.run_schema('CREATE TABLE "Şehir" (a, "ülke")')
    window.changed(True)
    QTest.keyClicks(tab.search, 'SEHIR')
    assert lines(tab)['Tables (1)'] == ['Şehir']
    tab.search.setText('ulke')
    assert lines(tab)['Tables (1)'] == ['Şehir']
    tab.search.setText('book_id')
    assert lines(tab)['Tables (1)'] == ['loans'] and 'Views (0)' in lines(tab)


def test_create_table(window):
    tab = window.tabs['structure']

    def act(d):
        click(d, 'Create')
        assert d.isVisible() and 'Give the table a name.' in texts(d)
        QTest.keyClicks(edit(d, 'tableName'), 'shelf')
        click(d, 'Add column')
        click(d, 'Create')
        assert 'Every column needs a name.' in texts(d)
        QTest.keyClicks(edit(d, 'Column name'), 'code')
        edit(d, 'Not null', QCheckBox).click()
        edit(d, 'Unique', QCheckBox).click()
        edit(d, 'Check').setText("code <> ''")
        edit(d, 'Default').setText('A1')
        edit(d, 'Collation', QComboBox).setCurrentText('NOCASE')
        click(d, 'Add column')
        edit(d, 'Column name').setText('book')
        edit(d, 'Type', QComboBox).setEditText('INTEGER')
        edit(d, 'Foreign key', QComboBox).setCurrentText('books.id')
        edit(d, 'On delete, on update', QComboBox).setEditText('ON DELETE CASCADE')
        [b for b in d.findChildren(QPushButton) if b.accessibleName() == 'Move to the top'][-1].click()
        edit(d, 'constraints', QPlainTextEdit).setPlainText('UNIQUE (code, book)')
        next(c for c in d.findChildren(QCheckBox) if c.text() == 'Strict types').click()
        shown = d.findChildren(QPlainTextEdit)[-1].toPlainText()
        assert 'STRICT' in shown and shown.index('"book"') < shown.index('"id"')
        click(d, 'Create')
    in_dialog(act, lambda: click(tab, 'Create Table'))
    sql = value(window, "SELECT sql FROM sqlite_master WHERE name = 'shelf'")
    assert sql == '''CREATE TABLE "shelf" (
	"book" INTEGER,
	"id" INTEGER PRIMARY KEY AUTOINCREMENT,
	"code" TEXT NOT NULL UNIQUE DEFAULT 'A1' CHECK (code <> '') COLLATE NOCASE,
	FOREIGN KEY ("book") REFERENCES "books" ("id") ON DELETE CASCADE,
	UNIQUE (code, book)
) STRICT'''
    assert tab.selected == ('table', 'shelf') and window.db.pending
    window.undo()
    assert 'shelf' not in lines(tab)['Tables (6)']


def test_auto_increment_sets_key_and_type_and_columns_can_go(window):
    def act(d):
        d.findChild(QLineEdit, 'tableName').setText('t')
        click(d, 'Remove')
        assert 'A table needs at least one column.' in texts(d)
        click(d, 'Add column')
        edit(d, 'Column name').setText('n')
        edit(d, 'Auto-increment', QCheckBox).click()
        assert edit(d, 'Primary key', QCheckBox).isChecked() and edit(d, 'Type', QComboBox).currentText() == 'INTEGER'
        click(d, 'Create')
    in_dialog(act, lambda: click(window.tabs['structure'], 'Create Table'))
    assert value(window, "SELECT sql FROM sqlite_master WHERE name = 't'") == 'CREATE TABLE "t" (\n\t"n" INTEGER PRIMARY KEY AUTOINCREMENT\n)'


def test_modify_table_keeps_everything(window):
    tab = window.tabs['structure']
    window.db.run_schema("CREATE TABLE k (a TEXT CONSTRAINT short CHECK (length(a) < 9), b REFERENCES books ON DELETE SET NULL, CHECK (a <> b\n OR a = ''))", "INSERT INTO k VALUES ('x', 1)")
    window.changed(True)
    pick(tab, 'k')

    def act(d):
        assert 'Also kept: a: CONSTRAINT short CHECK (length(a) < 9)' in texts(d)
        names = [e for e in d.findChildren(QLineEdit) if e.accessibleName() == 'Column name']
        names[0].setText('word')
        d.findChild(QLineEdit, 'tableName').setText('keys')
        click(d, 'Apply')
    in_dialog(act, lambda: click(tab, 'Modify'))
    sql = value(window, "SELECT sql FROM sqlite_master WHERE name = 'keys'")
    assert 'CHECK (length("word") < 9)' in sql and 'ON DELETE SET NULL' in sql and 'CHECK ("word" <> b' in sql and window.db.query('SELECT * FROM keys').rows == [('x', 1)]
    assert tab.selected == ('table', 'keys')

    def nothing(d):
        click(d, 'Apply')
    before = value(window, "SELECT sql FROM sqlite_master WHERE name = 'loans'")
    in_dialog(nothing, lambda: tab.table_dialog('loans'))
    assert value(window, "SELECT sql FROM sqlite_master WHERE name = 'loans'") == before and value(window, 'SELECT count(*) FROM loans') == 420


def test_constraints_may_run_over_several_lines():
    assert split_constraints("UNIQUE (a)\n\nCHECK (a <> '('\n AND b)\nCHECK (c)") == ['UNIQUE (a)', "CHECK (a <> '('\n AND b)", 'CHECK (c)']


def test_create_and_modify_index(window):
    tab = window.tabs['structure']

    def act(d):
        edit(d, 'indexName').setText('by_title')
        assert 'Tick at least one column.' in texts(d)
        for name in ('year', 'title'):
            next(c for c in d.findChildren(QCheckBox) if c.text() == name).click()
        edit(d, 'Order of year', QComboBox).setCurrentIndex(1)
        edit(d, 'indexWhere').setText('year > 1900')
        click(d, 'Create')
    in_dialog(act, lambda: choose(tab, 'Create Other', 'Index'))
    assert value(window, "SELECT sql FROM sqlite_master WHERE name = 'by_title'") == 'CREATE INDEX "by_title" ON "books" ("year" DESC, "title") WHERE year > 1900'
    assert tab.selected == ('index', 'by_title')

    def change(d):
        assert edit(d, 'indexWhere').text() == 'year > 1900' and edit(d, 'Order of year', QComboBox).currentData() is True
        next(c for c in d.findChildren(QCheckBox) if c.text() == 'Unique').click()
        next(c for c in d.findChildren(QCheckBox) if c.text() == 'year').click()
        click(d, 'Apply')
    in_dialog(change, lambda: click(tab, 'Modify'))
    assert value(window, "SELECT sql FROM sqlite_master WHERE name = 'by_title'") == 'CREATE UNIQUE INDEX "by_title" ON "books" ("title") WHERE year > 1900'


@pytest.mark.parametrize('sql', ['CREATE INDEX x ON books (lower(title))', 'CREATE INDEX x ON books (title COLLATE NOCASE)', 'CREATE INDEX x ON c ("a,b")'])
def test_unusual_indexes_are_edited_as_text(window, sql):
    window.db.run_schema('CREATE TABLE c ("a,b", d)', sql)
    window.tabs['structure'].select('index', 'x')

    def act(d):
        assert edit(d, 'definition', QPlainTextEdit).toPlainText() == sql
        d.reject()
    in_dialog(act, lambda: click(window.tabs['structure'], 'Modify'))


def test_views_and_triggers(window):
    tab = window.tabs['structure']

    def act(d):
        text = edit(d, 'definition', QPlainTextEdit)
        text.setPlainText('SELECT 1')
        click(d, 'Create')
        assert d.error.text().startswith('Write one CREATE VIEW statement.')
        text.setPlainText('CREATE VIEW v AS SELECT nope FROM books')
        click(d, 'Create')
        assert 'no such column: nope' in d.error.text() and not window.db.pending     # the broken view is not kept
        text.setPlainText('CREATE VIEW v AS SELECT title FROM books')
        click(d, 'Create')
    in_dialog(act, lambda: choose(tab, 'Create Other', 'View'))
    assert tab.selected == ('view', 'v') and '31 rows, 1 columns' in texts(tab.detail)

    def change(d):
        edit(d, 'definition', QPlainTextEdit).setPlainText('CREATE VIEW v AS SELECT id, title FROM books')
        click(d, 'Apply')
    in_dialog(change, lambda: click(tab, 'Modify'))
    assert '31 rows, 2 columns' in texts(tab.detail)

    def trigger(d):
        edit(d, 'definition', QPlainTextEdit).setPlainText("CREATE TRIGGER g AFTER INSERT ON books BEGIN INSERT INTO activity VALUES (1, 'x'); END")
        click(d, 'Create')
    in_dialog(trigger, lambda: choose(tab, 'Create Other', 'Trigger'))
    assert tab.selected == ('trigger', 'g')


def test_a_broken_view_is_explained(window):
    window.db.run_schema('CREATE TABLE gone (a)', 'CREATE VIEW v AS SELECT * FROM gone', 'DROP TABLE gone')
    window.tabs['structure'].select('view', 'v')
    assert any('no such table' in t for t in texts(window.tabs['structure'].detail))


def test_delete(window):
    tab = window.tabs['structure']
    pick(tab, 'log_new_loan')

    def act(d):
        assert 'Delete trigger log_new_loan?' in texts(d)
        click(d, 'Delete')
    in_dialog(act, lambda: click(tab, 'Delete'))
    assert value(window, "SELECT count(*) FROM sqlite_master WHERE type = 'trigger'") == 0 and window.db.pending and tab.object


def test_double_click_and_enter_open_the_table(window, monkeypatch):
    opened, tab = [], window.tabs['structure']
    monkeypatch.setattr(window, 'open_table', lambda name, filters=None: opened.append(name))
    pick(tab, 'books')
    QTest.mouseDClick(tab.tree.viewport(), Qt.LeftButton, pos=tab.tree.visualItemRect(item(tab, 'books')).center())
    pick(tab, 'open_loans')
    QTest.keyClick(tab.tree, Qt.Key_Return)
    click(tab, 'Browse Table')
    assert opened == ['books', 'open_loans', 'open_loans']


def test_attached_databases(window, library):
    window.db.attach('other', 'other.db', library.to_bytes())
    window.changed(True)
    tab, name = window.tabs['structure'], 'other' + Database.SEP + 'loans'
    assert 'other (other.db)' in lines(tab)
    tab.select('table', name)
    assert '420 rows, 6 columns' in texts(tab.detail) and 'other.loans' in texts(tab.detail) and not tab.modify_button.isEnabled() and not tab.delete_button.isEnabled()


def test_read_only_and_empty(window):
    tab = window.tabs['structure']
    window.replace(lambda: Database(read_only=True))
    assert tab.selected is None and any(t.startswith('This database is empty.') for t in texts(tab.detail))
    assert not any(find(tab, t).isEnabled() for t in ('Create Table', 'Modify', 'Browse Table', 'Delete'))


def test_state(window):
    tab = window.tabs['structure']
    tab.restore({'type': 'view', 'name': 'open_loans'})
    tab.refresh()
    assert tab.state() == {'type': 'view', 'name': 'open_loans'}
    tab.restore({'type': 'view'})
    tab.restore(None)
    assert tab.selected == Choice('view', 'open_loans')


def test_print(window, tmp_path, monkeypatch):
    path = tmp_path / 'out.pdf'

    class Fake:
        def __init__(self, printer, parent):
            printer.setOutputFileName(str(path))

        def exec(self):
            return QDialog.Accepted
    monkeypatch.setattr(structure, 'QPrintDialog', Fake)
    choose(window.tabs['structure'], 'View', 'Print structure')
    assert path.read_bytes().startswith(b'%PDF')
