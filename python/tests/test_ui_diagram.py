import xml.etree.ElementTree as ET

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QImage, QMouseEvent, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLabel
from ui import choose, click, close_window, find, in_dialog, open_window, wait

from litebench.core import analysis
from litebench.core.database import Database
from litebench.ui import diagram, structure


@pytest.fixture
def window():
    w = open_window()
    w.show_tab('diagram')
    wait()
    yield w
    close_window(w)


def point(tab, table, column=None):
    """The place of a title or a column on the screen."""
    item = tab.items[table]
    y = item.y() + 10 if column is None else item.row_y(column)
    return tab.view.mapFromScene(QPointF(item.x() + 60, y))


def drag(tab, start, end):
    view = tab.view.viewport()
    QTest.mousePress(view, Qt.LeftButton, pos=start)
    for p in (start + (end - start) / 2, end):
        QApplication.sendEvent(view, QMouseEvent(QEvent.MouseMove, QPointF(p), view.mapToGlobal(QPointF(p)), Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
    QTest.mouseRelease(view, Qt.LeftButton, pos=end)


def keys(window, table):
    return [k[:3] + (k[4],) for k in window.db.foreign_keys(table)]


def test_tables_and_relations(window):
    tab = window.tabs['diagram']
    assert set(tab.items) == {'activity', 'authors', 'books', 'loans', 'members'} and len(tab.relations) == 3 and not window.dock.isVisible()
    assert [tab.items[t].x() for t in ('authors', 'books', 'members', 'loans')] == [20, 320, 320, 620]
    assert 'loans.member_id refers to members.id, on delete cascade' in {r.toolTip()[6:-7] for r in tab.relations}


def test_circles_and_references_to_itself():
    db = Database()
    db.run_schema('CREATE TABLE a (id INTEGER PRIMARY KEY, b REFERENCES b, a REFERENCES a)', 'CREATE TABLE b (id INTEGER PRIMARY KEY, a REFERENCES A(ID))', 'CREATE TABLE c (x REFERENCES missing)')
    places = diagram.arrange(analysis.model(db))
    assert len(set(places.values())) == 3 and diagram.arrange([]) == {}


def test_move_a_table(window):
    tab = window.tabs['diagram']
    start = point(tab, 'activity')
    old = tab.items['activity'].pos()
    drag(tab, start, start + QPoint(100, 60))
    assert tab.state() == {'activity': [old.x() + 100, old.y() + 60]}
    drag(tab, point(tab, 'books'), QPoint(2, 2))
    assert min(tab.state()['books']) >= 0
    window.show_tab('structure')
    window.show_tab('diagram')
    assert tab.items['activity'].x() == old.x() + 100
    saved = tab.state()
    click(tab, 'Arrange')
    assert tab.state() == {} and tab.items['activity'].pos() == old
    tab.restore(saved)
    tab.refresh()
    assert tab.items['activity'].x() == old.x() + 100
    tab.restore({'a': 'x', 'b': [1], 'c': [1, 2]})
    assert tab.state() == {'c': [1, 2]}
    tab.restore(None)
    assert tab.state() == {}


def test_the_line_follows_its_table(window):
    tab = window.tabs['diagram']
    r = next(r for r in tab.relations if r.child.table.name == 'books')
    before = r.path.pointAtPercent(0)
    tab.move_table(tab.items['books'], 400, 200)
    assert r.path.pointAtPercent(0) - before == QPointF(400, 200) - QPointF(320, 20)


def test_double_click_opens_the_table(window, monkeypatch):
    opened, tab = [], window.tabs['diagram']
    monkeypatch.setattr(window, 'open_table', lambda name, filters=None: opened.append(name))
    QTest.mouseDClick(tab.view.viewport(), Qt.LeftButton, pos=point(tab, 'books'))
    wait()
    assert opened == ['books']


def test_drag_creates_a_foreign_key(window):
    tab = window.tabs['diagram']

    def act(d):
        assert 'activity.message will refer to members.id.' in [x.text() for x in d.findChildren(QLabel)]
        d.findChild(QComboBox, 'onDelete').setCurrentIndex(1)
        click(d, 'Create')
    in_dialog(act, lambda: [drag(tab, point(tab, 'activity', 'message'), point(tab, 'members', 'id')), wait(60)])
    assert keys(window, 'activity') == [('message', 'members', 'id', 'CASCADE')] and len(tab.relations) == 4 and window.db.pending
    window.undo()
    assert keys(window, 'activity') == [] and len(tab.relations) == 3


def test_the_target_must_be_unique(window):
    tab = window.tabs['diagram']

    def act(d):
        click(d, 'Create')
        assert d.isVisible() and d.error.text().startswith('members.name must be a primary key or unique.')
        window.db.query('CREATE UNIQUE INDEX u ON members (id, name)')
        click(d, 'Create')
        assert d.isVisible()
        d.reject()
    in_dialog(act, lambda: [drag(tab, point(tab, 'activity', 'message'), point(tab, 'members', 'name')), wait(60)])
    assert keys(window, 'activity') == []


def test_no_link_to_itself_to_nothing_or_read_only(window):
    tab = window.tabs['diagram']
    drag(tab, point(tab, 'books', 'year'), point(tab, 'books', 'year'))
    drag(tab, point(tab, 'books', 'year'), point(tab, 'authors'))
    wait(60)
    assert QApplication.activeModalWidget() is None and len(tab.scene.items()) == 8
    window.db.read_only = True
    drag(tab, point(tab, 'activity', 'message'), point(tab, 'members', 'id'))
    wait(60)
    assert QApplication.activeModalWidget() is None


def test_zoom(window):
    tab = window.tabs['diagram']
    click(tab, 'Zoom in')
    assert tab.zoom == pytest.approx(1.2) and tab.view.transform().m11() == pytest.approx(1.2)
    view, at = tab.view.viewport(), QPointF(100, 100)
    QApplication.sendEvent(view, QWheelEvent(at, view.mapToGlobal(at), QPoint(), QPoint(0, -240), Qt.NoButton, Qt.ControlModifier, Qt.NoScrollPhase, False))
    assert tab.zoom == pytest.approx(1 / 1.2)
    for _ in range(20):
        click(tab, 'Zoom out')
    assert tab.zoom == .3


def test_keyboard(window, monkeypatch):
    opened, tab = [], window.tabs['diagram']
    monkeypatch.setattr(window, 'open_table', lambda name, filters=None: opened.append(name))
    window.activateWindow()
    tab.view.setFocus()
    QTest.keyClick(tab.view, Qt.Key_Tab)
    first = next(iter(tab.items))
    assert tab.scene.current == first
    x = tab.items[first].x()
    QTest.keyClick(tab.view, Qt.Key_Right)
    assert tab.items[first].x() == x + 10
    QTest.keyClick(tab.view, Qt.Key_Return)
    assert opened == [first]


def test_save(window, tmp_path, monkeypatch):
    tab = window.tabs['diagram']
    monkeypatch.setattr(diagram.QFileDialog, 'getSaveFileName', lambda parent, title, name, kinds: (str(tmp_path / name), ''))
    choose(tab, 'Save', 'Save as SVG')
    choose(tab, 'Save', 'Save as PNG')
    svg = (tmp_path / 'diagram.svg').read_text(encoding='utf-8')
    words = {(e.text or '').strip() for e in ET.fromstring(svg).iter() if e.tag.endswith('text')}
    assert {'members', 'book_id', 'integer'} <= words
    picture, size = QImage(str(tmp_path / 'diagram.png')), tab.scene.sceneRect().size().toSize()
    assert (picture.width(), picture.height()) == (size.width() * 2, size.height() * 2)


def test_print(window, tmp_path, monkeypatch):
    path = tmp_path / 'out.pdf'

    class Fake:
        def __init__(self, printer, parent):
            printer.setOutputFileName(str(path))

        def exec(self):
            return QDialog.Accepted
    monkeypatch.setattr(structure, 'QPrintDialog', Fake)
    click(window.tabs['diagram'], 'Print')
    assert path.read_bytes().startswith(b'%PDF') and window.tabs['diagram'].scene.colors is None


def test_empty_database(window):
    window.replace(Database)
    tab = window.tabs['diagram']
    assert tab.empty.isVisible() and not tab.view.isVisible() and find(tab, 'Create Table').isEnabled()
