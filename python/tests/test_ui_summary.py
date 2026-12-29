"""The summary of a column in the side panel."""
import pytest
import ui
from litebench.core.sqltext import split_statements
from litebench.ui import summary
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QLineEdit, QScrollArea


@pytest.fixture
def window():
    w = ui.open_window(filterDelay=0)
    w.open_table('members')
    yield w
    ui.close_window(w)


@pytest.fixture
def reads(monkeypatch):
    """How often a column was read."""
    seen, real = [], summary.summary.read
    monkeypatch.setattr(summary.summary, 'read', lambda db, table, column, **o: seen.append((table, column, o['filters'])) or real(db, table, column, **o))
    return seen


def data(w):
    return w.tabs['browse'].active


def panel(w):
    ui.wait()
    return w.dock.summary


def words(w):
    for _ in range(40):                                     # the panel follows the table a moment later
        if not panel(w).timer.isActive() and not w.running:
            break
        ui.wait(25)
    return [x.text() for x in panel(w).findChildren(QLabel)]


def marks(w, kind=summary.Line):
    return panel(w).findChildren(kind)


def script(w, sql):
    for s in split_statements(sql):
        w.db.execute(s)
    w.changed(True)


def test_counts_and_most_frequent_values(window, reads):
    grid = data(window).grid
    header = grid.horizontalHeader()
    QTest.mouseClick(header.viewport(), Qt.LeftButton, Qt.NoModifier, header.icon_rect(2).center())        # the small chart in the title
    assert window.dock.current == 'summary' and grid.summary_column == 'department' and window.focusWidget().objectName() == 'summaryColumn'
    ui.shot(window, 'summary')
    assert {'Of all 60 rows.', 'Text', 'Different values', 'Most frequent values'} <= set(words(window))
    n = window.db.value("SELECT count(*) FROM members WHERE department = 'History'")
    line = next(m for m in marks(window) if m.shown == 'History')
    assert line.accessibleName() == f'History: {n} rows' and not line.on

    line.click()
    assert data(window).s['filters'] == {'department': '=History'} and data(window).page.total == n and header.boxes[2].text() == '=History'
    assert 'Of all 60 rows.' in words(window) and f'Filter =History: {n} rows in the grid' in words(window) and len(marks(window)) > 1     # the own filter is not applied here
    ui.shot(window, 'summary-filter')
    other = next(m for m in marks(window) if not m.on)
    other.setFocus()
    other.click()
    assert data(window).s['filters']['department'] == '=' + other.shown and window.focusWidget().objectName() == 'valuestr' + other.shown
    next(m for m in marks(window) if m.on).click()                      # a second click removes it
    assert not data(window).s['filters'] and data(window).page.total == 60 and len(reads) == 1


def test_empty_values_numbers_and_the_choice_of_the_column(window):
    window.open_table('loans')
    summary.open_column(data(window), 'returned_on')
    n = window.db.value('SELECT count(*) FROM loans WHERE returned_on IS NULL')
    ui.click(panel(window), f'{n} rows, use as filter')
    assert data(window).s['filters'] == {'returned_on': '=NULL'} and data(window).page.total == n
    ui.shot(window, 'summary-dates')
    ui.click(panel(window), 'Clear filter')
    assert data(window).page.total == 420
    choice = panel(window).findChild(QComboBox, 'summaryColumn')
    choice.setCurrentIndex(choice.findData('fine'))
    ui.wait()
    assert data(window).grid.summary_column == 'fine' and {'Numbers', 'Minimum', 'Average', 'Median', 'Distribution'} <= set(words(window))
    ui.click(panel(window), 'Close')
    assert window.dock.current == 'cell' and data(window).grid.summary_column is None


def test_bars_are_filters(window):
    window.open_table('books')
    summary.open_column(data(window), 'year')
    bars = marks(window, summary.Bar)
    bar = max(bars, key=lambda b: b.part)
    n = int(bar.accessibleName().split(': ')[1].split()[0])
    QTest.mouseClick(bar, Qt.LeftButton, Qt.NoModifier, QPoint(bar.width() // 2, 5))
    assert data(window).page.total == n and '~' in data(window).s['filters']['year'] and [b.on for b in marks(window, summary.Bar)].count(True) == 1
    ui.shot(window, 'summary-bars')
    window.open_table('members')
    summary.open_column(data(window), 'joined')
    assert 'Rows per year' in words(window) or 'Rows per month' in words(window)
    bar = next(b for b in marks(window, summary.Bar) if b.part)
    bar.click()
    assert data(window).page.total == int(bar.accessibleName().split(': ')[1].split()[0])


def test_scope_with_other_filters(window):
    n = window.db.value("SELECT count(*) FROM members WHERE department = 'History'")
    data(window).s['filters'] = {'department': '=History'}
    data(window).load(True)
    summary.open_column(data(window), 'name')
    assert f'Of the {n} filtered rows.' in words(window)
    ui.shot(window, 'summary-scope')
    panel(window).findChild(QCheckBox, 'summaryWhole').click()
    assert 'Of all 60 rows.' in words(window)
    summary.open_column(data(window), 'phone')
    assert not panel(window).whole and f'Of the {n} filtered rows.' in words(window)


def test_reads_again_only_when_something_changed(window, reads):
    summary.open_column(data(window), 'department')
    data(window)._sort(1, False)
    data(window).load()
    window.toggle_theme()
    ui.shot(window, 'summary-dark')
    window.toggle_theme()
    ui.wait()
    assert len(reads) == 1
    window.db.change(lambda: window.db.query("UPDATE members SET department = 'Law' WHERE id < 40"), 'x')
    window.changed()
    assert marks(window)[0].shown == 'Law' and len(reads) == 2
    window.undo()
    assert 'Law' not in [m.shown for m in marks(window)] and len(reads) == 3
    box = data(window).grid.horizontalHeader().boxes[1]
    box.setFocus()
    ui.type_text(box, 'kaya')
    ui.wait(60)
    assert reads[-1] == ('members', 'department', {'name': 'kaya'}) and window.focusWidget() is box
    window.dock.show('cell')
    n = len(reads)
    data(window).clear_filters()
    ui.wait()
    assert len(reads) == n                      # hidden: nothing is read
    window.dock.show('summary')
    assert 'Of all 60 rows.' in words(window) and len(reads) == n + 1


def test_follows_the_table_the_tab_and_the_window_in_use(window):
    tab = window.tabs['browse']
    summary.open_column(data(window), 'name')
    window.open_table('authors')
    assert 'Of all 28 rows.' in words(window) or f"Of all {window.db.value('SELECT count(*) FROM authors')} rows." in words(window)
    window.open_table('loans')
    assert words(window) == ['Press the small chart in a column title to see what the column contains.'] and data(window).grid.summary_column is None
    window.show_tab('tools')
    window.show_tab('execute')
    assert words(window) == ['Open a table in Browse Data to see what its columns contain.']
    window.open_table('members')
    assert 'Of all 60 rows.' in words(window)
    tab.add()
    second = data(window)
    second.s['filters'] = {'department': '=History'}
    second.load(True)
    assert any('filtered rows' in x for x in words(window)) and second.grid.summary_column == 'name' and tab.windows[0].grid.summary_column is None
    tab.use(tab.windows[0])
    assert 'Of all 60 rows.' in words(window) and second.grid.summary_column is None
    tab.close_window(second)
    window.replace(window.sample)
    window.open_table('members')
    assert 'Of all 60 rows.' in words(window)


def test_mixed_values_strange_texts_and_no_filter(window):
    script(window, """CREATE TABLE t (x, y TEXT COLLATE NOCASE);
        INSERT INTO t VALUES (1, 'a'), (1.5, 'a'), ('5', 'A'), (5, ''), (NULL, '<b>x</b>'), (x'0102', 'two' || char(10) || 'lines'), ('2026-01-01', replace(hex(zeroblob(200)), '0', 'w')), (9007199254740993, 'b')""")
    window.open_table('t')
    summary.open_column(data(window), 'x')
    text = words(window)
    assert 'Mixed: 4 numbers, 1 date, 1 other text, 1 BLOB.' in text and 'Different values, without BLOBs' in text and '9007199254740993' in text and 'Largest BLOB' in text and '2 bytes' in text
    ui.shot(window, 'summary-mixed')
    next(m for m in marks(window) if m.shown == '5' and 'str' in m.objectName()).click()
    assert 'cannot tell these rows' in window.toasts[-1].text and data(window).page.total == 8 and not any(m.isChecked() for m in marks(window))
    summary.open_column(data(window), 'y')
    ui.wait(60)
    ui.shot(window, 'summary-texts')
    assert panel(window).body.height() <= panel(window).body.sizeHint().height() + 20      # not spread over the height of the longer column before
    assert window.dock.findChild(QScrollArea).verticalScrollBar().maximum() == 0
    assert panel(window).width() <= window.dock.width() and 'Empty text: 1 row' in [m.accessibleName() for m in marks(window)]
    next(m for m in marks(window) if m.shown == 'A').click()            # the filter must not mix up A and a
    assert [r[1] for r in data(window).page.rows] == ['A']


def slow_table(window, rows=300_000):
    window.db.change(lambda: window.db.query(f'CREATE TABLE big AS WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < {rows}) SELECT i, hex(randomblob(6)) AS h FROM n'), 'big')
    window.changed(True)
    window.open_table('big')


def test_stop_and_count_again(window):
    slow_table(window)
    seen = []

    def stop():
        if window.stop_button.isVisible():
            seen.append('Counting' in [x.text() for x in window.dock.summary.findChildren(QLabel)])
            window.stop_button.click()
            timer.stop()
    timer = summary.QTimer(window, interval=5)
    timer.timeout.connect(stop)
    timer.start()
    summary.open_column(data(window), 'h')
    timer.stop()
    assert seen == [True] and 'Stopped.' in words(window) and not window.running
    ui.wait(150)
    assert 'Stopped.' in words(window)          # it does not start again by itself
    ui.click(panel(window), 'Count again')
    assert 'Of all 300,000 rows.' in words(window)


def test_typing_ends_the_reading_and_no_letter_is_lost(window):
    slow_table(window)
    box = data(window).grid.horizontalHeader().boxes[1]
    box.setFocus()

    def type_():
        assert window.running
        ui.QTest.keyClick(box, Qt.Key_A)
    summary.QTimer.singleShot(60, window, type_)
    panel_ = summary.Panel(window)
    panel_.column = 'h'
    window.dock.set_summary(panel_)
    window.dock.show('summary')
    ui.wait(100)
    assert isinstance(box, QLineEdit) and box.text() == 'a' and 'Stopped.' not in words(window)
    ui.wait(1500)
    assert any('filtered rows' in x for x in words(window))
