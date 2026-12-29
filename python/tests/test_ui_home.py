"""The first page, the menu on the left, the steps of a query and the chart of a result."""
import pytest
import ui
from PySide6.QtWidgets import QLabel

from litebench.core.database import Database
from litebench.ui import home
from litebench.ui.execute import ResultChart
from litebench.ui.steps import EXAMPLE


@pytest.fixture
def window():
    w = ui.open_window(start=None, sidePanel=False)
    yield w
    ui.close_window(w)


def words(widget):
    return ' | '.join(x.text() for x in widget.findChildren(QLabel) if x.isVisible())


def test_the_program_starts_with_an_overview(window):
    page = window.tabs['home']
    ui.wait(100)
    assert window.tab is page and not window.dock.isVisible() and 'library.db' in words(page) and '5 tables' in words(page)
    lines = page.findChildren(home.TableLine)
    assert [x.name for x in lines] == ['loans', 'members', 'books', 'authors', 'activity'] and lines[0].part == 1
    assert len(page.findChildren(home.Map)) == 1 and any(name == 'books' and 'author_id' in text for name, text in page.found)
    ui.shot(window, 'home')
    lines[2].click()
    assert window.tab.id == 'browse' and window.tabs['browse'].active.table == 'books'


@pytest.mark.parametrize('title, tab', [('Write a query', 'execute'), ('See how a query works', 'steps'), ('Practise SQL', 'tools'), ('Compare with another file', 'tools'), ('Diagram', 'diagram'), ('books', 'tools')])
def test_every_line_leads_somewhere(window, title, tab):
    ui.wait(100)
    ui.click(window.tabs['home'], title)
    assert window.tab.id == tab
    assert title != 'books' or window.tabs['tools'].current == 'quality' and window.tabs['tools'].profile_table == 'books'


def test_an_empty_database_offers_a_start(window):
    window.replace(Database)
    page = window.tabs['home']
    assert 'This database is empty' in words(page)
    ui.in_dialog(lambda d: d.reject(), lambda: ui.click(page, 'Create Table'))
    assert window.tab.id == 'structure'


def test_recent_files_can_be_opened_from_the_first_page(window, tmp_path):
    db = Database()
    db.import_sql('CREATE TABLE "one two"(a); INSERT INTO "one two" VALUES (1);')
    db.commit()
    (tmp_path / 'mine.db').write_bytes(db.to_bytes())
    window.prefs['recent'] = [str(tmp_path / 'mine.db'), str(tmp_path / 'gone.db')]
    window.show_tab('home')
    ui.click(window.tabs['home'], 'mine.db')
    assert window.db.name == 'mine.db' and '1 table, 1 rows' in words(window.tabs['home']) and str(tmp_path) in words(window.tabs['home'])


def test_large_tables_are_not_checked_by_themselves(window, monkeypatch):
    monkeypatch.setattr(home, 'CHECKED', 100)
    window.tabs['home'].reset()
    window.show_tab('home')
    ui.wait(60)
    assert window.tabs['home'].skipped == ['loans'] and 'large: loans' in words(window.tabs['home'])


def test_the_menu_shows_every_page_and_becomes_small(window):
    entries = {**window.tab_buttons, **window.tabs['tools'].buttons}
    assert len(entries) == 16
    for name, b in entries.items():
        b.click()
        ui.wait(5)
        assert (window.tab.id == name or window.tab.id == 'tools' and window.tab.current == name) and [n for n, x in entries.items() if x.isChecked()] == [name]
    wide = window.tab_bar.width()
    window.rail_button.click()
    assert window.tab_bar.width() < 70 < wide and not window.tab_buttons['home'].text() and window.tab_buttons['home'].toolTip() == 'Home' and not window.prefs['rail']
    ui.click(window.tab_bar, 'Browse Data')
    assert window.tab.id == 'browse'
    window.rail_button.click()
    assert window.tab_bar.width() == wide and window.tab_buttons['home'].text() == 'Home'


def test_steps_of_a_query(window):
    page = window.tabs['steps']
    window.show_tab('steps')
    assert [s.kind for s in page.stages] == ['from', 'join', 'join', 'where', 'group', 'having', 'select', 'order', 'limit'] and page.at == 0
    ui.click(page, 'Next')
    assert page.at == 1 and page.model.stage.fresh and page.edit.extraSelections()[0].cursor.selectedText().startswith('JOIN books')
    page.line.children_[3].click()
    ui.wait(700)
    assert page.model.fade == 1 and page.text.text() == page.stages[3].text and page.line.children_[3].isChecked()
    ui.click(page, 'Previous')
    assert page.at == 2
    window.toggle_theme()
    assert page.stages and page.at == 2                     # other colors are no other query
    page.timer.setInterval(30)
    page.go(6)
    ui.click(page, 'Play')
    ui.wait(250)
    assert page.at == 8 and not page.timer.isActive() and page.play_button.text() == 'Play'
    page.timer.setInterval(5000)
    ui.click(page, 'Play')                                  # again from the start
    ui.click(page, 'Pause')
    assert page.at == 0 and not page.timer.isActive()


def test_steps_follow_the_data_and_explain_what_is_not_possible(window):
    page = window.tabs['steps']
    window.show_tab('steps')
    page.go(3)
    before = page.stages[0].total
    window.db.delete_rows(window.db.describe('loans'), [[1]])
    window.changed()
    assert page.stages[0].total == before - 1 and page.at == 3
    page.set_text('DELETE FROM books')
    assert not page.stages and not page.table.isVisible()
    page.start()
    assert 'Only a SELECT' in page.text.text() and window.db.value('SELECT count(*) FROM books') == 31
    page.set_text('SELECT titel FROM books')
    page.start()
    assert 'Did you mean title' in page.text.text()
    menu = page.tools.children_[1].menu()
    menu.aboutToShow.emit()
    for i in range(len(menu.actions())):
        menu.aboutToShow.emit()
        menu.actions()[i].trigger()
        assert len(page.stages) > 2


def test_steps_from_the_editor_and_from_an_exercise(window):
    window.show_tab('execute')
    window.tabs['execute'].set_text('SELECT 1; SELECT name FROM authors WHERE born > 1900;')
    ui.click(window.tab, 'Step by Step')
    page = window.tab
    assert page.id == 'steps' and [s.kind for s in page.stages] == ['from', 'where', 'select'] and page.other is None
    window.tabs['tools'].open('practice')
    exercise = window.tabs['tools'].exercises
    exercise.input.setPlainText('')
    ui.click(exercise, 'Step by Step')
    assert window.tab.id == 'tools' and 'Write an answer first.' in words(exercise)
    exercise.input.setPlainText('SELECT title FROM books')
    ui.click(exercise, 'Step by Step')
    assert window.tab is page and page.other and 'data of the exercises' in page.where.text()
    ui.click(page, 'Take from Execute SQL')
    assert page.other is None and 'authors' in page.edit.text()


def test_an_example_for_any_database(window):
    window.replace(_shop)
    window.show_tab('steps')
    page = window.tab
    assert page.edit.text() != EXAMPLE and page.stages[-1].rows == [('Ada', 2), ('Ece', 1)]
    window.replace(Database)
    assert not page.stages and 'Write a SELECT' not in page.edit.text()


def _shop():
    db = Database(name='shop.db')
    db.import_sql("CREATE TABLE buyer(id INTEGER PRIMARY KEY, name TEXT); CREATE TABLE sale(id INTEGER PRIMARY KEY, who INTEGER REFERENCES buyer(id)); INSERT INTO buyer VALUES (1,'Ada'),(2,'Ece'); INSERT INTO sale(who) VALUES (1),(1),(2);")
    db.commit()
    db.unsaved = False                                      # as if it came from a file
    return db


def test_the_result_as_a_chart(window):
    window.show_tab('execute')
    tab = window.tab
    assert tab.blank.isVisible() and not tab.grid.isVisible() and not tab.as_chart.isVisible()
    tab.run()
    assert tab.grid.isVisible() and not tab.blank.isVisible()
    ui.click(tab, 'Chart')
    chart = tab.findChild(ResultChart)
    assert chart.isVisible() and not tab.grid.isVisible() and (chart.x, chart.y) == ('title', 'loans')
    ui.shot(window, 'chart')
    tab.set_text('SELECT name FROM authors')
    tab.run()
    assert 'needs a column with numbers' in words(chart)
    ui.click(tab, 'Table')
    assert tab.grid.isVisible() and not chart.isVisible()
