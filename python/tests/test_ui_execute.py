"""The Execute SQL tab, used as a person would."""
import json
import sqlite3
from pathlib import Path

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QTabBar
from ui import choose, click, close_window, find, in_dialog, open_window, shot, wait

from litebench.core import xlsx
from litebench.core.database import Database
from litebench.ui import execute

ENDLESS = 'WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) '


@pytest.fixture
def window():
    w = open_window()
    w.show_tab('execute')
    w.activateWindow()
    wait()
    yield w
    close_window(w)


@pytest.fixture
def tab(window):
    return window.tabs['execute']


def write(tab, text):
    tab.set_text(text)
    return tab


def type_(tab, text):
    tab.input.setFocus()
    QTest.keyClicks(tab.input, text)
    wait()


def words(tab):
    return [w for w, _, _ in tab.words.found] if tab.words.isVisible() else []


def cursor(tab, at, end=None):
    tab.input.select(at, end)


def test_example_runs_and_the_cell_goes_to_the_panel(window, tab):
    assert tab.input.hasFocus()
    click(tab, 'Execute All')
    assert tab.message.text().startswith('1 statement run in ') and tab.message.text().endswith('5 rows returned.')
    assert [c.name for c in tab.grid.columns] == ['title', 'author', 'loans'] and len(tab.grid.rows) == 5
    tab.grid.select(1, 0)
    assert window.dock.cell == {'value': tab.grid.rows[1][0], 'label': 'title, row 2', 'apply': None}
    window.changed()                            # the same result keeps its selected cell
    assert tab.grid.cell == (1, 0) and window.dock.cell['label'] == 'title, row 2'
    shot(window, 'execute')


def test_keys_run_everything_or_the_current_statement(window, tab):
    write(tab, 'SELECT 1 AS a;\nSELECT 2 AS b;\nSELECT 3 AS c;')
    cursor(tab, 18)
    QTest.keyClick(tab.input, Qt.Key_F5, Qt.ShiftModifier)
    assert tab.editor.result.columns == ['b']
    QTest.keyClick(tab.input, Qt.Key_Return, Qt.ControlModifier)
    assert tab.editor.result.columns == ['c'] and tab.message.text().startswith('3 statements run')
    QTest.keyClick(tab.grid, Qt.Key_F5)
    assert tab.input.text().count('\n') == 2


def test_only_the_selection_runs_and_errors_name_the_right_line(window, tab):
    text = "SELECT '😀😀';\nSELECT '😀' AS a;\nSELECT titel FROM books;"
    write(tab, text)
    cursor(tab, text.index('SELECT', 5), text.index(';\nSELECT titel') + 1)
    click(tab, 'Execute All')
    assert tab.editor.result.columns == ['a'] and tab.editor.result.rows == [('😀',)]
    cursor(tab, text.index('SELECT titel'), len(text))
    click(tab, 'Execute All')
    assert tab.message.text() == 'Line 3: no such column: titel. Did you mean title?'
    assert tab.message.property('role') == 'error'
    a, b = tab.input.selection()
    assert text[a:b] == 'SELECT titel FROM books' == tab.input.textCursor().selectedText()
    cursor(tab, 0)
    click(tab, 'Execute All')
    assert tab.message.text().endswith('(The 2 statements before it did run.)')
    write(tab, ' -- nothing')
    click(tab, 'Execute All')
    assert tab.message.text() == 'There is no SQL to run.'


def test_changes_are_counted_and_pending(window, tab):
    write(tab, 'UPDATE books SET copies = copies + 1 WHERE id <= 3')
    click(tab, 'Execute All')
    assert tab.message.text().endswith('3 rows changed.') and window.db.pending and window.write_button.isEnabled()
    window.undo()
    assert not window.db.pending


def test_positions_with_emoji():
    text = 'a😀b\n😀'
    assert [execute.to_qt(text, i) for i in range(6)] == [0, 1, 3, 4, 5, 7]
    assert all(execute.from_qt(text, execute.to_qt(text, i)) == i for i in range(6))


def test_colors_follow_strings_over_lines_and_emoji(window, tab):
    write(tab, "SELECT '😀 one\nSELECT two' AS x -- end\n/* SELECT\n*/ 12")

    def kinds(line):
        block = tab.input.document().findBlockByNumber(line)
        text = block.text().encode('utf-16-le')
        return [(text[2 * f.start:2 * (f.start + f.length)].decode('utf-16-le'), f.format.foreground().color().name()) for f in block.layout().formats()]
    from litebench.ui import theme
    c = theme.colors
    assert kinds(0) == [('SELECT', c['brick']), ("'😀 one", c['string'])]
    assert kinds(1) == [("SELECT two'", c['string']), ('AS', c['brick']), ('-- end', c['mute'])]
    assert kinds(2) == [('/* SELECT', c['mute'])] and kinds(3) == [('*/', c['mute']), ('12', c['number'])]


def test_text_stays_as_it_was_typed(window, tab):
    write(tab, "SELECT 'a\u00a0b' AS x")                    # a non-breaking space is data
    click(tab, 'Execute All')
    assert tab.editor.result.rows == [('a\u00a0b',)]
    write(tab, '')
    type_(tab, 'SELECT 1')
    QTest.keyClick(tab.input, Qt.Key_Escape)
    QTest.keyClick(tab.input, Qt.Key_Return, Qt.ShiftModifier)
    assert tab.input.text() == 'SELECT 1\n'


def test_editors_new_rename_close(window, tab):
    click(tab, 'New editor')
    assert [e.name for e in tab.editors] == ['SQL 1', 'SQL 2'] and tab.active == 1 and tab.input.hasFocus()
    tab.insert('SELECT 2')

    def rename(d):
        d.findChild(execute.line_edit().__class__, 'editorName').setText('two & more')
        d.accept()
    in_dialog(rename, lambda: tab.bar.tabBarDoubleClicked.emit(1))
    assert tab.editor.name == 'two & more' and tab.bar.tabText(1) == 'two && more'
    tab.bar.setCurrentIndex(0)
    assert tab.active == 0 and 'five most' in tab.input.text()
    close = tab.bar.tabButton(1, QTabBar.RightSide)
    in_dialog(lambda d: d.reject(), close.click)
    assert len(tab.editors) == 2
    in_dialog(lambda d: d.accept(), close.click)
    assert [e.name for e in tab.editors] == ['SQL 1'] and tab.bar.tabButton(0, QTabBar.RightSide) is None


def test_text_survives_a_restart(tmp_path):
    w = open_window(home=tmp_path)
    tab = w.tabs['execute']
    tab.new()
    tab.insert("SELECT '😀'")
    assert '😀' not in (tmp_path / 'sql.json').read_text(encoding='utf-8')
    wait(500)
    assert json.loads((tmp_path / 'sql.json').read_text(encoding='utf-8')) == tab.state()
    tab.insert(' -- last')                                  # closed before the timer
    close_window(w)
    w = open_window(home=tmp_path)
    tab = w.tabs['execute']
    assert tab.active == 1 and tab.input.text() == "SELECT '😀' -- last"
    tab.restore({'editors': 'broken'})
    tab.restore({'editors': [{'name': 'x', 'text': 'y'}], 'active': 7})
    assert [e.name for e in tab.editors] == ['x'] and tab.active == 0
    close_window(w)
    (tmp_path / 'sql.json').write_text('{"editors": [3', encoding='utf-8')
    w = open_window(home=tmp_path)
    assert w.tabs['execute'].input.text() == execute.EXAMPLE
    close_window(w)


def test_suggestions(window, tab):
    write(tab, "SELECT '😀' FROM books AS b WHERE ")
    type_(tab, 'b.y')
    assert words(tab) == ['year']
    QTest.keyClick(tab.input, Qt.Key_Tab)
    assert tab.input.text().endswith('WHERE b.year') and not words(tab)
    type_(tab, ' or')
    assert words(tab)[0] == 'ORDER' and 'OR' not in words(tab)
    QTest.keyClick(tab.input, Qt.Key_Return)                # nothing was chosen with the arrows: a new line
    assert tab.input.text().endswith(' or\n')
    type_(tab, 'co')
    assert words(tab)[0] == 'copies' and 'count' in words(tab)
    QTest.keyClick(tab.input, Qt.Key_Down)
    chosen = words(tab)[1]
    QTest.keyClick(tab.input, Qt.Key_Return)
    assert tab.input.text().endswith('\n' + chosen)
    type_(tab, " 'boo")
    assert not words(tab)                                   # inside text
    tab.suggest(True)
    assert not words(tab)


def test_suggestions_follow_the_preferences_and_quote_names(window, tab):
    window.db.run_schema('CREATE TABLE odd ("my col" TEXT, "order" INT)')
    window.changed(True)
    window.prefs.update(complete=False, upperKeywords=False)
    write(tab, 'SELECT ')
    type_(tab, 'sel')
    assert not words(tab)
    QTest.keyClick(tab.input, Qt.Key_Space, Qt.ControlModifier)
    assert words(tab) == ['select']
    QTest.keyClick(tab.input, Qt.Key_Escape)
    assert not words(tab)
    for typed, left in (('my', '"my col"'), ('"my', '"my col"'), ('ord', '"order"')):
        write(tab, f'SELECT odd.{typed}')
        tab.suggest(True)
        tab.words.take()
        assert tab.input.text() == f'SELECT odd.{left}'


def test_find_and_replace(window, tab):
    write(tab, "SELECT '😀', id, ID FROM books")
    QTest.keyClick(tab.input, Qt.Key_F, Qt.ControlModifier)
    assert tab.find.text.hasFocus()
    tab.find.text.setText('id')
    QTest.keyClick(tab.find.text, Qt.Key_Return)
    assert tab.input.textCursor().selectedText() == 'id' and tab.message.text() == '1 of 2 matches' and tab.find.text.hasFocus()
    tab.find.other.setText('year')
    click(tab.find, 'Replace')
    assert tab.input.text() == "SELECT '😀', year, ID FROM books"
    tab.find.regex.setChecked(True)
    tab.find.text.setText(r'(\w+) FROM')
    tab.find.other.setText(r'max(\1) FROM')
    click(tab.find, 'Replace all')
    assert tab.input.text() == "SELECT '😀', year, max(ID) FROM books"
    tab.input.undo()
    assert tab.input.text() == "SELECT '😀', year, ID FROM books"
    tab.find.text.setText('(')
    click(tab.find, 'Next')
    assert window.toasts[-1].property('error')
    QTest.keyClick(tab.find.text, Qt.Key_Escape)
    assert tab.input.hasFocus() and not tab.find.isVisible()


def test_indent_comment_format(window, tab):
    write(tab, 'a\n\nb')
    cursor(tab, 0, 4)
    QTest.keyClick(tab.input, Qt.Key_Tab)
    assert tab.input.text() == '\ta\n\n\tb'
    QTest.keyClick(tab.input, Qt.Key_Backtab)
    assert tab.input.text() == 'a\n\nb'
    QTest.keyClick(tab.input, Qt.Key_Slash, Qt.ControlModifier)
    assert tab.input.text() == '-- a\n\n-- b'
    choose(tab, 'Edit', 'Comment or uncomment')
    assert tab.input.text() == 'a\n\nb'
    window.prefs.update(spaces=True, tabSize=2)
    cursor(tab, 0)
    QTest.keyClick(tab.input, Qt.Key_Tab)
    assert tab.input.text() == '  a\n\nb'
    write(tab, 'select a,b from t where x=1')
    choose(tab, 'Edit', 'Format')
    assert tab.input.text().startswith('SELECT a,\n  b\nFROM t')


def test_paging(window, tab):
    window.prefs['pageSize'] = 100
    write(tab, 'WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c LIMIT 250) SELECT x FROM c')
    click(tab, 'Execute All')
    assert len(tab.grid.rows) == 100
    tab.grid.select(5, 0)
    click(tab, 'Last page')
    assert [r[0] for r in tab.grid.rows] == list(range(201, 251)) and tab.grid.cell is None and window.dock.cell is None
    tab.grid.select(1, 0)
    assert window.dock.cell['value'] == 202 and window.dock.cell['label'] == 'x, row 202'
    assert len(window.dock.data[2]()) == 250


def test_explain_and_index_advice(window, tab):
    window.db.run_schema('CREATE TABLE big (a, b)')
    window.db.query('INSERT INTO big WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c LIMIT 3000) SELECT x, x FROM c')
    window.db.commit()
    write(tab, 'SELECT * FROM big WHERE a = 5')
    choose(tab, 'Speed', 'Explain Plan')
    assert tab.grid.rows == [('SCAN big',)] and 'SCAN reads the whole table' in tab.message.text()

    def create(d):
        shot(d, 'execute-advice')
        assert 'big (a)' in [b.text() for b in d.findChildren(execute.check('').__class__)]
        d.accept()
    in_dialog(create, lambda: choose(tab, 'Speed', 'Suggest Indexes'))
    assert [o.name for o in window.db.objects() if o.type == 'index' and o.table == 'big'] == ['big_by_a'] and len(window.db.steps) == 1
    in_dialog(lambda d: d.accept(), lambda: choose(tab, 'Speed', 'Suggest Indexes'))
    write(tab, 'WITH x AS (SELECT 1) DELETE FROM big')
    choose(tab, 'Speed', 'Suggest Indexes')
    assert window.toasts[-1].text == 'Place the cursor in a SELECT statement.' and window.db.value('SELECT count(*) FROM big') == 3000
    write(tab, 'SELECT FROM')
    choose(tab, 'Speed', 'Explain Plan')
    assert tab.message.text().startswith('Line 1: near "FROM": syntax error.')


def test_stop_a_query_while_changes_are_pending(window, tab):
    write(tab, 'UPDATE books SET copies = 77;\n' + ENDLESS + 'SELECT count(*) FROM c')
    seen = []
    QTimer.singleShot(400, lambda: (seen.append(window.stop_button.isVisible()), window.stop_button.click()))
    click(tab, 'Execute All')
    assert seen == [True] and tab.message.text() == 'The query was stopped.' and tab.message.property('role') == ''
    assert window.db.value('SELECT min(copies) FROM books') == 77 and len(window.db.steps) == 1
    assert tab.input.textCursor().selectedText().startswith('WITH') and not window.stop_button.isVisible()


def test_stop_never_costs_the_pending_changes(window, tab):
    """SQLite would drop the whole transaction, so with older changes pending a change runs to its end, and what follows does not run."""
    write(tab, 'UPDATE books SET copies = 77; CREATE TABLE n (x)')
    click(tab, 'Execute All')
    write(tab, ENDLESS.replace('FROM c)', 'FROM c LIMIT 1500000)') + 'INSERT INTO n SELECT x FROM c; DROP TABLE n')
    QTimer.singleShot(150, window.stop)
    click(tab, 'Execute All')
    assert window.db.value('SELECT count(*) FROM n') == 1500000 and window.db.value('SELECT min(copies) FROM books') == 77
    assert len(window.db.steps) == 3 and tab.message.text() == 'The query was stopped.'
    assert tab.input.textCursor().selectedText() == 'DROP TABLE n'


def test_stop_a_change_when_nothing_is_pending(window, tab):
    write(tab, 'CREATE TABLE n AS ' + ENDLESS + 'SELECT x FROM c')
    QTimer.singleShot(100, window.stop)
    click(tab, 'Execute All')
    assert tab.message.text() == 'The query was stopped.' and not window.db.pending
    assert 'n' not in window.db.table_names()


def test_export_open_save_copy(window, tab, tmp_path, monkeypatch):
    write(tab, "SELECT 1 AS a, 'ğ,\"' AS b UNION ALL SELECT 2, NULL")
    choose(tab, 'Results', 'Export as CSV')
    assert window.toasts[-1].text.startswith('Run a query first.')
    click(tab, 'Execute All')
    for kind, name in (('CSV', 'csv'), ('Excel', 'xlsx'), ('JSON', 'json')):
        monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda parent, title, name, *_: (str(tmp_path / name), ''))
        choose(tab, 'Results', f'Export as {kind}')
        assert (tmp_path / f'result.{name}').exists()
    assert (tmp_path / 'result.csv').read_bytes().decode('utf-8') == '\ufeffa,b\r\n1,"ğ,"""\r\n2,\r\n'
    assert json.loads((tmp_path / 'result.json').read_text(encoding='utf-8')) == [{'a': 1, 'b': 'ğ,"'}, {'a': 2, 'b': None}]
    assert xlsx.read((tmp_path / 'result.xlsx').read_bytes())
    tab.grid.select_block(0, 0, 1, 0)
    assert tab.range.text().startswith('2 cells, sum 3')
    choose(tab, 'Results', 'Copy with column names')
    assert QApplication.clipboard().text() == 'a\n1\n2'
    choose(tab, 'File', 'Save SQL file')
    assert (tmp_path / 'SQL 1.sql').read_text(encoding='utf-8') == tab.input.text()
    (tmp_path / 'turkish.sql').write_bytes('SELECT 1 -- ğüş'.encode('utf-16'))
    monkeypatch.setattr(QFileDialog, 'getOpenFileNames', lambda *a: ([str(tmp_path / 'turkish.sql'), str(tmp_path / 'missing.sql')], ''))
    choose(tab, 'File', 'Open SQL file')
    assert tab.editor.name == 'turkish.sql' and tab.input.text() == 'SELECT 1 -- ğüş' and window.toasts[-1].property('error')


def test_save_as_view(window, tab):
    choose(tab, 'Results', 'Save query as view')
    assert window.toasts[-1].text == 'Run a SELECT query first.'
    click(tab, 'Execute All')

    def save(d):
        d.accept()
        assert d.error.text() == 'Give the view a name.'
        d.findChild(execute.line_edit().__class__, 'viewName').setText('top "five"')
        d.accept()
    in_dialog(save, lambda: choose(tab, 'Results', 'Save query as view'))
    assert window.db.value('SELECT count(*) FROM "top ""five"""') == 5


def test_print(window, tab, tmp_path, monkeypatch):
    printed = tmp_path / 'out.pdf'

    class Printer(execute.QPrintDialog):
        def __init__(self, printer, parent):
            super().__init__(printer, parent)
            printer.setOutputFormat(execute.QPrinter.PdfFormat)
            printer.setOutputFileName(str(printed))

        def exec(self):
            return execute.QDialog.DialogCode.Accepted
    monkeypatch.setattr(execute, 'QPrintDialog', Printer)
    choose(tab, 'File', 'Print SQL')
    assert printed.read_bytes().startswith(b'%PDF')
    printed.unlink()
    write(tab, "SELECT '<b>' AS a, x'00' AS b")
    click(tab, 'Execute All')
    choose(tab, 'Results', 'Print results')
    assert printed.read_bytes().startswith(b'%PDF')


def test_preferences_and_another_database(window, tab):
    window.prefs.update(editorSize=20, sqlBeside=True, wrapSql=True, tabSize=8)
    window.prefs_changed()
    assert tab.split.orientation() == Qt.Horizontal and tab.input.font().pixelSize() == 20
    assert tab.input.lineWrapMode() == tab.input.LineWrapMode.WidgetWidth
    click(tab, 'Execute All')
    shot(window, 'execute-beside')
    window.replace(Database)
    assert tab.editor.result is None and tab.grid.columns == [] and 'five most' in tab.input.text()


def test_a_long_script_stays_quick(window, tab):
    import time
    start = time.perf_counter()
    write(tab, "INSERT INTO books (title) VALUES ('some text 😀');\n" * 10000)
    assert time.perf_counter() - start < 6
    cursor(tab, len(tab.input.text()))
    start = time.perf_counter()
    type_(tab, 'sel')
    assert words(tab) == ['SELECT'] and time.perf_counter() - start < 2


def test_everything_has_a_name(window, tab):
    from PySide6.QtWidgets import QAbstractButton
    tab.run()
    unnamed = [b for b in tab.findChildren(QAbstractButton) if b.isVisible() and not (b.text() or b.accessibleName() or b.toolTip())]
    assert [b.metaObject().className() for b in unnamed] == ['QTableCornerButton']      # the empty corner of the grid
    assert find(tab, 'Execute All').property('kind') == 'primary'
    assert Path(tab.path).name == 'sql.json' and issubclass(sqlite3.OperationalError, execute.ERRORS)
