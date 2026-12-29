"""The side panel, used as a person would."""
import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPointF, Qt, QTimer
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QFileDialog, QLabel, QPlainTextEdit, QTreeWidget
from ui import click, close_window, find, in_dialog, open_window, shot, wait

from litebench.core.database import Database
from litebench.ui import dock as module

PNG = bytes.fromhex('89504e470d0a1a0a0000000d4948445200000001000000010806000000 1f15c489 0000000d49444154789c6360f8cfc0f01f0005000 1ff89993d1d 0000000049454e44ae426082'.replace(' ', ''))


@pytest.fixture
def window():
    w = open_window()
    yield w
    close_window(w)


@pytest.fixture
def dock(window):
    return window.dock


def cell(dock, value, read_only=False):
    """Shows a value; what is applied is collected in the list that comes back."""
    got = []
    dock.set_cell(SimpleNamespace(value=value, label='name, row 1', apply=None if read_only else got.append))
    wait()
    return got


def text(dock):
    return dock.findChild(QPlainTextEdit, 'cellText')


def pick(dock, name, value):
    box = dock.body.findChild(QComboBox, name)
    box.setCurrentIndex(box.findData(value))
    wait()


def shown(dock):
    return ' | '.join(w.text() for w in dock.body.findChildren(QLabel) if w.isVisible())


def run(window, sql):
    window.show_tab('execute')
    window.tabs['execute'].set_text(sql)
    window.tabs['execute'].run()
    wait()


def test_the_strip_at_the_edge_opens_and_closes_the_panel(window, dock):
    buttons = dock.tabs
    assert [b.accessibleName() for b in buttons.values()] == ['Edit Cell', 'Plot', 'SQL Log', 'Schema', 'History', 'Summary']
    assert dock.minimumSizeHint().width() <= 330 and all(b.width() >= b.sizeHint().width() - 8 for b in buttons.values())
    buttons['log'].click()
    assert dock.isVisible() and dock.current == 'log' and dock.heading.text() == 'SQL Log'
    buttons['log'].click()
    assert not dock.isVisible() and dock.bar.isVisible() and not buttons['log'].isChecked()
    buttons['schema'].click()
    assert dock.isVisible() and dock.current == 'schema'
    dock.close_button.click()
    assert not dock.isVisible() and not window.prefs['sidePanel']
    window.show_tab('diagram')
    assert not dock.bar.isVisible()


def test_show_opens_a_hidden_panel(window, dock):
    window.show_panel(False)
    dock.set_cell({'value': 'x', 'label': 'l', 'apply': None})
    assert not dock.isVisible() and dock.stale
    dock.show('history')
    assert dock.isVisible() and window.prefs['sidePanel'] and dock.current == 'history' and dock.tabs['history'].isChecked()
    click(dock.bar, 'Edit Cell')
    assert text(dock).toPlainText() == 'x'


def test_edit_cell_text(window, dock):
    assert 'Select a cell' in shown(dock)
    got = cell(dock, 'ab😀')
    assert 'TEXT, 3 characters' in shown(dock) and 'name, row 1' in shown(dock)
    text(dock).setPlainText('new')
    click(dock, 'Apply')
    text(dock).setFocus()
    QTest.keyClick(text(dock), Qt.Key_Return, Qt.ControlModifier)
    click(dock, 'Set NULL')
    assert got == ['new', 'new', None]
    got = cell(dock, 'a\r\nb\u00a0')                        # line ends and special spaces are data
    click(dock, 'Apply')
    assert got == ['a\r\nb\u00a0']
    cell(dock, 5, read_only=True)
    assert text(dock).isReadOnly() and 'read-only' in shown(dock) and 'INTEGER' in shown(dock)
    cell(dock, None)
    assert text(dock).placeholderText() == 'NULL' and text(dock).toPlainText() == ''


def test_edit_cell_json_and_xml(window, dock):
    got = cell(dock, '{"a":[1,12345678901234567890],"ğ":"😀"}')
    assert '"a": [\n' in text(dock).toPlainText()
    shot(window, 'dock-json')
    click(dock, 'Apply')
    assert got == ['{"a":[1,12345678901234567890],"ğ":"😀"}']
    find(dock, 'Pretty').setFocus()
    click(dock, 'Pretty')
    assert text(dock).toPlainText().startswith('{"a":[1,') and find(dock, 'Pretty').hasFocus()
    text(dock).setPlainText('{"a": NaN}')
    click(dock, 'Apply')
    assert len(got) == 1 and window.toasts[-1].property('error')
    click(dock, 'Pretty')
    got = cell(dock, '<a><b>x</b><c/><d><e>1</e></d></a>')
    assert text(dock).toPlainText() == '<a>\n  <b>x</b>\n  <c/>\n  <d>\n    <e>1</e>\n  </d>\n</a>'
    click(dock, 'Apply')
    assert got == ['<a><b>x</b><c/><d><e>1</e></d></a>']
    text(dock).setPlainText('<a>')
    click(dock, 'Apply')
    assert window.toasts[-1].text.startswith('Not valid XML: ') and len(got) == 1
    assert module.mode_of('<a>') == module.mode_of('[1') == module.mode_of('[' * 100000) == module.mode_of(5) == 'text'


def test_edit_cell_binary_and_picture(window, dock):
    got = cell(dock, b'\x00AB\xff')
    assert text(dock).toPlainText() == '00 41 42 FF' and 'BLOB, 4 bytes' in shown(dock)
    text(dock).setPlainText('00 41\n42')
    click(dock, 'Apply')
    text(dock).setPlainText('0')
    click(dock, 'Apply')
    assert got == [b'\x00AB'] and window.toasts[-1].text.startswith('Not valid hexadecimal')
    click(dock, 'Copy hex and text')
    assert QApplication.clipboard().text() == '00000000  00 41 42 ff                                      .AB.'
    image = QImage(4, 2, QImage.Format_RGB32)
    image.fill(Qt.red)
    cell(dock, PNG)
    assert dock.body.findChild(QComboBox, 'cellMode').currentText() == 'Automatic (image)'
    cell(dock, b'\x89PNG broken')
    assert 'BLOB' in shown(dock)


def test_edit_cell_sql_expression(window, dock):
    got = cell(dock, 'x')
    pick(dock, 'cellMode', 'sql')
    text(dock).setPlainText("upper('abc') || (2 * 21)")
    click(dock, 'Apply')
    text(dock).setPlainText('1 WHERE 0')
    click(dock, 'Apply')
    text(dock).setPlainText('1; DELETE FROM books')
    click(dock, 'Apply')
    assert got == ['ABC42'] and window.db.value('SELECT count(*) FROM books') > 0 and not window.db.pending


def test_long_values_show_their_beginning(window, dock):
    got = cell(dock, 'x' * 5_000_000)
    assert len(text(dock).toPlainText()) == module.SHOWN and text(dock).isReadOnly() and 'Only the beginning' in shown(dock)
    click(dock, 'Set NULL')
    click(dock, 'Copy')
    assert got == [None] and len(QApplication.clipboard().text()) == 5_000_000


def test_load_and_save(window, dock, tmp_path, monkeypatch):
    got = cell(dock, 'ğ')
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda parent, title, name, *_: (str(tmp_path / name), ''))
    click(dock, 'Save value as file')
    assert (tmp_path / 'value.txt').read_bytes() == 'ğ'.encode()
    (tmp_path / 'p.png').write_bytes(PNG)
    for name in ('value.txt', 'p.png', 'missing'):
        monkeypatch.setattr(QFileDialog, 'getOpenFileName', lambda *a, name=name: (str(tmp_path / name), ''))
        click(dock, 'Load file')
    assert got == ['ğ', PNG] and window.toasts[-1].property('error')
    cell(dock, PNG)
    click(dock, 'Save value as file')
    assert (tmp_path / 'value.png').read_bytes() == PNG


def test_open_in_another_program(window, dock, monkeypatch):
    opened = []
    monkeypatch.setattr(module.QDesktopServices, 'openUrl', lambda url: opened.append(module.Path(url.toLocalFile())) or True)
    got = cell(dock, '{"a":1}')

    def change(d):
        opened[0].write_text('{"a":2}', encoding='utf-8')
        find(d, 'Use the changed value').click()
    in_dialog(change, lambda: click(dock, 'Open in another program'))
    assert opened[0].name == 'value.json' and got == ['{"a":2}']
    in_dialog(lambda d: d.accept(), lambda: click(dock, 'Open in another program'))
    assert len(got) == 1                                    # nothing changed there
    cell(dock, 'x', read_only=True)
    click(dock, 'Open in another program')
    assert 'read-only here' in window.toasts[-1].text
    cell(dock, b'MZ\x90')
    click(dock, 'Open in another program')
    assert len(opened) == 3 and window.toasts[-1].text.startswith('This kind of value cannot be opened')
    module.forget_cells()
    assert not any(p.parent.exists() for p in opened)


def test_plot(window, dock, tmp_path, monkeypatch):
    dock.show('plot')
    assert 'Open a table or run a query' in shown(dock)
    run(window, "SELECT '<b>' || id AS name, id, copies * 1.5 AS half, NULL AS none FROM books LIMIT 6")
    assert dock.plot['x'] == 'name' and dock.plot['ys'] == ['id']
    boxes = dock.body.findChildren(QCheckBox)
    assert [b.text() for b in boxes if b.isVisible()] == ['id', 'half']
    boxes[-1].click()
    wait()
    assert dock.plot['ys'] == ['id', 'half'] and len(dock.chart.marks) == 12
    area, k, i = dock.chart.marks[0]
    assert dock.chart.explain(QPointF(area.center())) == 'name: <b>1\nid: 1' and dock.chart.explain(QPointF(1, 1)) == ''
    pick(dock, 'plotX', 'id')
    for kind in ('line', 'step', 'point'):
        pick(dock, 'plotType', kind)
        assert dock.chart.by_value and dock.chart.grab().width() == dock.chart.width()
    pick(dock, 'plotShape', 'none')
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda parent, title, name, *_: (str(tmp_path / name), ''))
    click(dock, 'Save as PNG')
    click(dock, 'Save as SVG')
    assert QImage(str(tmp_path / 'plot.png')).width() == 2 * dock.chart.width()
    assert '<svg' in (tmp_path / 'plot.svg').read_text(encoding='utf-8')


def test_plot_all_rows_and_strange_numbers(window, dock):
    dock.show('plot')
    run(window, 'WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c LIMIT 5000) SELECT x, x * x AS y FROM c')
    assert 'Shows 200 rows.' in shown(dock)
    click(dock, 'Plot all rows')
    assert 'Shows 5,000 rows.' in shown(dock)
    dock.plot['type'] = 'bar'
    for values in ([0], [5, 5], [None, 3], [float('inf'), 1], [float('inf')], [2 ** 63 - 1, -2 ** 63], [1e308, -1e308], [1e-300], [2 ** 60]):
        for kind in ('bar', 'line', 'point'):
            dock.plot.update(type=kind, x='v', ys=['v'])
            dock.set_data(['v'], [(v,) for v in values])
            dock.chart.grab()
    assert module.ticks(0, 33) == [0, 10, 20, 30, 40] and module.ticks(-1, 1) == [-1, -.5, 0, .5, 1]
    assert [module.short_number(v) for v in (0, -0.0, 1.5, 2500000, 0.0001, -3)] == ['0', '0', '1.5', '2.5e+6', '1.0e-4', '-3']


def test_log(window, dock, tmp_path, monkeypatch):
    dock.show('log')
    run(window, "SELECT 'one'; SELECT nonsense")
    log = dock.log_view.toPlainText()
    assert log.index('no such column') < log.index("SELECT 'one'")
    pick(dock, 'logFilter', 'error')
    assert "SELECT 'one'" not in dock.log_view.toPlainText() and 'no such column' in dock.log_view.toPlainText()
    monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda parent, title, name, *_: (str(tmp_path / name), ''))
    click(dock, 'Save')
    assert "user\nSELECT 'one';" in (tmp_path / 'log.sql').read_text(encoding='utf-8')
    click(dock, 'Clear')
    assert dock.log_view.toPlainText() == '' and not window.db.log
    window.db.add_log('error', 'last')
    assert dock.log_view.toPlainText().endswith('last\n\n')


def test_schema_writes_names_into_the_editor(window, dock):
    window.db.run_schema('CREATE TABLE "odd name" (a, "order" INT, b AS (a + 1))')
    dock.show('schema')
    tree = dock.body.findChild(QTreeWidget)
    item = next(tree.topLevelItem(i) for i in range(tree.topLevelItemCount()) if tree.topLevelItem(i).text(0) == 'odd name')
    item.setExpanded(True)
    assert [item.child(i).text(0) for i in range(item.childCount())] == ['a', 'order', 'b']
    box = window.tabs['execute']
    box.set_text('')
    tree.itemActivated.emit(item.child(1), 0)
    assert window.tab is box and box.input.text() == '"order"' and box.input.hasFocus()
    for kind, expected in (('full', '"odd name"."order"'), ('select', 'SELECT "order"\nFROM "odd name";\n'), ('insert', 'INSERT INTO "odd name" ("order")\nVALUES (?);\n')):
        dock.insert_as = kind
        assert tree.mimeData([item.child(1)]).text() == expected
    assert tree.mimeData([item]).text() == 'INSERT INTO "odd name" (a, "order")\nVALUES (?, ?);\n'
    window.changed(True)
    assert next(t for t in [dock.body.findChildren(QTreeWidget)[-1]]).findItems('order', Qt.MatchRecursive)     # still unfolded


def steps(dock):
    tree = dock.body.findChild(QTreeWidget, 'historySteps')
    return tree, [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())]


def test_history_goes_back_and_forward(window, dock):
    dock.show('history')
    assert 'Nothing has been changed' in shown(dock)
    run(window, 'CREATE TABLE a (x); CREATE TABLE b (x); CREATE TABLE c (x)')
    tree, names = steps(dock)
    assert names == ['CREATE TABLE c (x)', 'CREATE TABLE b (x)', 'CREATE TABLE a (x)']
    QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=tree.visualItemRect(tree.topLevelItem(2)).center())
    wait()
    assert 'a' in window.db.table_names() and 'b' not in window.db.table_names() and len(window.db.undone) == 2
    tree, names = steps(dock)
    assert names[0] == 'CREATE TABLE c (x)' and tree.topLevelItem(0).text(1) == 'undone'
    QTest.mouseClick(tree.viewport(), Qt.LeftButton, pos=tree.visualItemRect(tree.topLevelItem(1)).center())
    wait()
    assert 'b' in window.db.table_names() and 'c' not in window.db.table_names()
    tree, _ = steps(dock)
    tree.setCurrentItem(tree.topLevelItem(0))
    tree.setFocus()
    QTest.keyClick(tree, Qt.Key_Return)
    wait()
    assert 'c' in window.db.table_names()
    find(dock, 'Undo').click()
    wait()
    assert 'c' not in window.db.table_names()
    window.db.commit()
    window.changed(True)
    assert 'written in memory' in shown(dock)


def test_summary_is_a_place_for_another_screen(window, dock):
    dock.show('summary')
    assert 'Open a table in Browse Data' in shown(dock)
    window.show_tab('browse')
    dock.refresh()
    assert 'small chart in a column title' in shown(dock)
    mine = QLabel('mine')
    dock.set_summary(mine)
    assert mine.isVisible()
    dock.show('plot')
    dock.show('summary')
    assert mine.isVisible()                                 # the panel does not delete it
    dock.set_summary(None)
    assert 'small chart' in shown(dock) and not mine.isVisible()


def test_another_database(window, dock):
    cell(dock, 'x')
    window.replace(Database)
    assert dock.cell is None and dock.data == ([], [], None)
    for name in dock.tabs:
        dock.show(name)
        wait()


def test_dark_and_turkish():
    w = open_window(theme='dark', language='tr')
    d = w.dock
    assert d.minimumSizeHint().width() <= 330
    run(w, 'SELECT id, copies FROM books')
    for name in d.tabs:
        d.show(name)
        shot(w, f'dock-tr-{name}')
        assert d.body.width() <= d.width()
    w.toggle_theme()
    assert json.dumps(d.plot)
    close_window(w)


def test_stop_reaches_an_expression(window, dock):
    got = cell(dock, 'x')
    pick(dock, 'cellMode', 'sql')
    text(dock).setPlainText('(WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT count(*) FROM c)')
    QTimer.singleShot(200, window.stop)
    click(dock, 'Apply')
    assert got == [] and window.toasts[-1].text == 'The query was stopped.'
