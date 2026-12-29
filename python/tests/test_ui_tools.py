"""The Tools tab, through its buttons."""
import re

import pytest
import ui
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QLabel, QLineEdit, QPlainTextEdit, QSpinBox, QTableWidget

from litebench.core.database import Database
from litebench.core.sqltext import split_statements
from litebench.ui import files, tools
from litebench.ui.files import Details


@pytest.fixture
def window():
    w = ui.open_window()
    w.show_tab('tools')
    yield w
    ui.close_window(w)


@pytest.fixture
def tab(window):
    return window.tabs['tools']


def words(tab):
    return '\n'.join(w.text() for w in tab.page.findChildren(QLabel) if w.isVisible())


def sql_shown(tab):
    return '\n'.join(e.toPlainText() for e in tab.page.findChildren(QPlainTextEdit) if e.isVisible() and e.isReadOnly())


def pick(tab, name, value):
    c = tab.page.findChild(QComboBox, name)
    at = c.findData(value)
    assert at >= 0, f'{value!r} is not in {name}'
    c.setCurrentIndex(at)
    ui.wait(10)


def tick(tab, name):
    tab.page.findChild(QCheckBox, name).click()
    ui.wait(10)


def run(window, sql):
    for s in split_statements(sql):
        window.db.execute(s)
    window.changed(True)


def test_every_page_opens_and_hides_the_side_panel(window, tab):
    assert not window.dock.isVisible()
    for name, title in tab.LIST:
        ui.click(window.tab_bar, title)
        assert tab.current == name and tab.buttons[name].isChecked()
        ui.shot(window, f'tools-{name}')
    window.show_tab('structure')
    tab.open('docs')                                        # also from another tab
    assert window.tab is tab and 'Describes every table' in words(tab)


def test_review_shows_the_pending_changes(window, tab, monkeypatch, tmp_path):
    assert 'Nothing is pending.' in words(tab)
    run(window, "UPDATE books SET title = 'Yeni' WHERE id = 1; DELETE FROM loans WHERE id = 1; CREATE TABLE extra(a); INSERT INTO extra VALUES (NULL), (x'01')")
    text = words(tab)
    assert '4 actions since the last write.' in text and '1 changed' in text and '2 added' in text and '1 removed' in text
    table = next(t for t in tab.page.findChildren(QTableWidget) if t.accessibleName() == 'books')
    cells = [table.item(0, c).text() for c in range(table.columnCount())]
    assert cells[0] == 'changed' and 'İnce Memed → Yeni' in cells
    ui.shot(window, 'review')
    monkeypatch.setattr(files.QFileDialog, 'getSaveFileName', lambda *a, **k: (str(tmp_path / 'changes.sql'), ''))
    ui.click(tab, 'Save as SQL script')
    script = (tmp_path / 'changes.sql').read_text(encoding='utf-8')
    other = Database(window.db.baseline)
    other.import_sql(script)
    assert other.value('SELECT title FROM books WHERE id = 1') == 'Yeni' and other.value('SELECT count(*) FROM extra') == 2
    ui.click(tab, 'Undo last action')
    assert '3 actions since' in words(tab)
    monkeypatch.setattr(tools.save.__globals__['QFileDialog'], 'getSaveFileName', lambda *a, **k: (str(tmp_path / 'library.db'), ''))
    ui.click(tab, 'Write Changes now')
    assert not window.db.pending and 'Nothing is pending.' in words(tab)


def test_review_when_nothing_changes_or_keys_differ(window, tab):
    run(window, "UPDATE books SET title = title || 'x' WHERE id = 1; UPDATE books SET title = rtrim(title, 'x') WHERE id = 1")
    assert 'cancel each other out' in words(tab)
    run(window, 'CREATE TABLE w(a INTEGER PRIMARY KEY, b); INSERT INTO w VALUES (1, 2)')
    window.db.commit()
    run(window, 'DROP TABLE w; CREATE TABLE w(a, b PRIMARY KEY) WITHOUT ROWID; INSERT INTO w VALUES (1, 2)')
    assert 'w: the rows were not compared' in words(tab)


def test_text_from_the_database_is_not_html(window, tab):
    run(window, 'CREATE TABLE "<b>&x"(a); INSERT INTO "<b>&x" VALUES (\'<img src=x>\')')
    assert any(d.button.accessibleName() == '<b>&x' for d in tab.page.findChildren(Details))
    tab.profile_table = '<b>&x'
    tab.open('quality')
    assert all('<img' not in w.toolTip() for w in tab.page.findChildren(QLabel))


def test_quality(window, tab):
    run(window, "CREATE TABLE q(id INTEGER PRIMARY KEY, n REAL, s TEXT); INSERT INTO q(n, s) VALUES (1.5, ' a'), (2, 'a'), (3, 'A'), (4, NULL), (5, 'b'), (6, 'b'), (700.123, 'b')")
    tab.open('quality')
    pick(tab, 'qualityTable', 'q')
    text = words(tab)
    assert '7 rows, 3 columns.' in text and 's: 1 values start or end with a space.' in text and '700.12' in text and '86%' in text
    assert len(tab.page.findChildren(tools.Histogram)) == 1 and tab.profile_table == 'q'
    ui.shot(window, 'quality-q')
    run(window, 'CREATE VIEW broken AS SELECT * FROM no_table')
    pick(tab, 'qualityTable', 'broken')
    assert 'no such table' in words(tab)
    pick(tab, 'qualityTable', 'books')
    ui.shot(window, 'quality')
    window.resize(980, 520)
    ui.wait()
    assert tab.page.findChild(tools.Cards).width() <= tab.area.viewport().width()
    ui.shot(window, 'quality-small')


def test_search_and_show_rows(window, tab):
    run(window, "CREATE TABLE n(name TEXT); INSERT INTO n VALUES ('Yaşar'), ('YASAR K.'), ('x.y')")
    tab.open('search')
    tab.page.findChild(QLineEdit, 'searchText').setText('yasar')
    ui.click(tab, 'Search')
    table = tab.page.findChild(QTableWidget)
    at = next(r for r in range(table.rowCount()) if table.item(r, 0).text() == 'n')
    assert table.item(at, 2).text() == '2' and 'Yaşar · YASAR K.' in table.item(at, 3).text()
    ui.shot(window, 'search')
    seen = []
    window.open_table = lambda name, filters=None: seen.append((name, filters))
    ui.click(table.cellWidget(at, 4).parent(), 'Show rows') if at == 0 else table.cellWidget(at, 4).click()
    name, filters = seen[0]
    assert name == 'n' and window.db.browse('n', filters=filters).total == 2
    tab.searched = 'x.y'
    assert tab._filter_for(tools.analysis.Found('n', 'name', 1, [])) == 'x.y'
    tab.searched = 'nowhere at all'
    tab.open('search')
    assert 'Not found in any table.' in words(tab)


def test_query_builder(window, tab):
    tab.open('builder')
    pick(tab, 'builderBase', 'books')
    assert 'Tick at least one column.' in words(tab)
    ui.click(tab, 'Add authors')
    tick(tab, 'column:authors.name')
    tick(tab, 'column:books.id')
    pick(tab, 'total:books.id', 'count')
    ui.click(tab, 'Add condition')
    tab.page.findChildren(QLineEdit)[0].setText('>5')
    pick(tab, 'builderSort', 'count_id')
    ui.shot(window, 'builder')
    sql = sql_shown(tab)
    assert 'JOIN "authors" ON "books"."author_id" = "authors"."id"' in sql and "WHERE \"books\".\"id\" > '5'" in sql and 'GROUP BY "authors"."name"' in sql and 'ORDER BY "count_id"' in sql
    assert window.db.query(sql).columns == ['name', 'count_id']
    ui.click(tab, 'Copy SQL')
    assert QApplication.clipboard().text() == sql
    ran = []
    execute = window.tabs['execute']
    execute.add, execute.run = (lambda name, text: ran.append((name, text))), (lambda current: ran.append(current))
    ui.click(tab, 'Run in Execute SQL')
    assert ran == [('Query', sql + '\n'), False] and window.tab is execute
    run(window, 'DROP TABLE loans; DROP TABLE books')
    window.show_tab('tools')
    assert tab.query.base != 'books'


def test_builder_keeps_the_focus_and_forgets_removed_tables(window, tab):
    tab.open('builder')
    pick(tab, 'builderBase', 'loans')
    ui.click(tab, 'Add books')
    ui.click(tab, 'Add authors')
    assert tab.query.tables == ['loans', 'books', 'authors']
    window.activateWindow()
    box = tab.page.findChild(QCheckBox, 'column:authors.name')
    box.setFocus()
    box.click()
    ui.wait()
    assert QApplication.focusWidget().objectName() == 'column:authors.name'
    tab.query.leave('books')
    assert tab.query.tables == ['loans'] and not tab.query.columns
    q = tools.Query('t')
    window.db.run_schema('CREATE TABLE t("a?" TEXT, "a" TEXT)')
    q.use({t.name: t for t in tools.analysis.model(window.db)})
    q.columns, q.where = [[('t', 'a?'), '']], [[('t', 'a?'), "=it's ?"]]
    assert "WHERE \"t\".\"a?\" = 'it''s ?'" in q.sql() and window.db.query(q.sql()).rows == []


def test_compare_with_a_file_and_apply(window, tab, tmp_path, monkeypatch):
    other = Database(window.db.to_bytes())
    other.import_sql("UPDATE authors SET name = 'Başka' WHERE id = 1; CREATE TABLE only_there(a);")
    other.commit()
    path = tmp_path / 'other.db'
    path.write_bytes(other.to_bytes())
    monkeypatch.setattr(tools.QFileDialog, 'getOpenFileName', lambda *a, **k: (str(path), ''))
    tab.open('compare')
    ui.click(tab, 'Choose the other file')
    assert 'What must change in library.db to become other.db:' in words(tab)
    ui.shot(window, 'compare')
    ui.click(tab, 'Other direction')
    assert 'What must change in other.db to become library.db:' in words(tab)
    ui.click(tab, 'Copy as SQL')
    assert 'DROP TABLE' in QApplication.clipboard().text()
    ui.click(tab, 'Other direction')
    ui.in_dialog(lambda d: ui.click(d, 'Apply'), lambda: ui.click(tab, 'Apply here'))
    assert window.db.value('SELECT name FROM authors WHERE id = 1') == 'Başka' and 'Both databases have the same content.' in words(tab)
    window.undo()
    assert 'only_there' not in window.db.table_names()
    window.db.revert()
    window.replace(window.sample)
    assert tab.other is None


def test_a_long_comparison_can_be_stopped(window, tab, monkeypatch):
    run(window, 'CREATE TABLE extra(a)')
    slow = 'WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n) SELECT count(*) FROM n'
    monkeypatch.setattr(tools.analysis, 'compare', lambda a, b: b.query(slow, log=False))
    QTimer.singleShot(400, window.stop_button.click)
    tab.open('review')
    assert 'The query was stopped.' in words(tab) and window.db.pending and not window.running


def test_sample_rows(window, tab):
    tab.open('samples')
    pick(tab, 'sampleTable', 'books')
    before = window.db.value('SELECT count(*) FROM books')
    tab.page.findChild(QSpinBox, 'sampleCount').setValue(20)
    opened = []
    window.open_table = opened.append
    ui.click(tab, 'Add rows')
    assert window.db.value('SELECT count(*) FROM books') == before + 20 and opened == ['books'] and window.db.steps[-1].label.startswith('Add 20 sample rows')


def test_documentation(window, tab, monkeypatch, tmp_path):
    tab.open('docs')
    monkeypatch.setattr(files.QFileDialog, 'getSaveFileName', lambda parent, title, name, *a: (str(tmp_path / name), ''))
    ui.click(tab, 'Save as Markdown')
    text = (tmp_path / 'library.md').read_text(encoding='utf-8')
    assert text.startswith('# library.db') and '## books' in text and sql_shown(tab) == text
    monkeypatch.setattr(tools, 'QPrintDialog', lambda *a: type('No', (), {'exec': lambda self: 0})())
    ui.click(tab, 'Print')


def test_functions_in_python(window, tab):
    tab.open('functions')
    assert 'A function can do everything that Python can do' in words(tab)
    ui.click(tab, 'Example: initials')
    ui.click(tab, 'Save function')
    assert window.db.value("SELECT initials('Orhan Pamuk')") == 'OP' and window.prefs['functions'][0]['name'] == 'initials'
    ui.click(tab, 'Example: days between')
    ui.click(tab, 'Save function')
    assert window.db.value("SELECT days_between('2026-01-01', '2026-01-02 12:00')") == 1.5
    ui.shot(window, 'functions')
    tab.page.findChild(QLineEdit, 'fnName').setText('x y')
    ui.click(tab, 'Save function')
    assert 'Use letters, digits and _' in window.toasts[-1].text
    ui.in_dialog(lambda d: ui.click(d, 'Delete'), lambda: ui.click(tab, 'Delete'))
    assert [f['name'] for f in window.prefs['functions']] == ['days_between']
    with pytest.raises(Exception, match='function'):
        window.db.value("SELECT initials('a')")


def test_an_empty_database(window, tab):
    window.replace(Database)
    for name, _ in tab.LIST:
        if name != 'practice':
            tab.open(name)
    assert re.search('no table yet', words(tab)) or tab.current == 'functions'


def test_dark_and_turkish():
    from litebench.core import i18n
    w = ui.open_window(language='tr', theme='dark')
    try:
        w.resize(980, 520)
        run(w, "UPDATE books SET title = 'Yeni' WHERE id = 1")
        for name, _ in w.tabs['tools'].LIST:
            w.tabs['tools'].open(name)
            ui.shot(w, f'dark-{name}')
    finally:
        ui.close_window(w)
        i18n.use('en')
