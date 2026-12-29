"""The window: opening, saving, encrypting, attaching, undo, theme, messages, long queries."""
import sqlite3

import pytest
import ui
from litebench.core.database import Database
from litebench.core.sqltext import split_statements
from litebench.ui import app, prefs
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QComboBox, QLineEdit


@pytest.fixture
def window():
    w = ui.open_window()
    yield w
    ui.close_window(w)


@pytest.fixture
def file(tmp_path):
    db = Database()
    db.import_sql("CREATE TABLE öğrenci(id INTEGER PRIMARY KEY, ad TEXT); INSERT INTO öğrenci(ad) VALUES ('Ayşe'), ('Çağrı');")
    db.commit()
    path = tmp_path / 'okul ğ.db'
    path.write_bytes(db.to_bytes())
    return path


def test_starts_with_the_sample_and_follows_changes(window):
    assert window.db.name == 'library.db' and not window.dirty and not window.write_button.isEnabled()
    window.db.update_cell(window.db.describe('books'), [1], 'title', 'x')
    window.changed()
    assert window.write_button.isEnabled() and '(1)' in window.state_label.text() and window.windowTitle().startswith('•')
    window.undo_button.click()
    assert window.db.value('SELECT title FROM books WHERE id = 1') == 'İnce Memed' and window.redo_button.isEnabled()
    window.redo_button.click()
    ui.in_dialog(lambda d: ui.click(d, 'Revert'), window.revert_button.click)
    assert not window.dirty


def test_open_change_and_write_back(window, file):
    window.open_any(str(file))
    assert window.db.name == file.name and window.prefs['recent'][0] == str(file.resolve())
    window.db.update_cell(window.db.describe('öğrenci'), [1], 'ad', 'Değişti')
    window.changed()
    window.write_button.click()
    con = sqlite3.connect(file)
    assert con.execute('SELECT ad FROM öğrenci ORDER BY id').fetchall() == [('Değişti',), ('Çağrı',)] and not window.dirty
    con.close()
    assert not list(file.parent.glob('*.tmp')) and window.toasts[-1].text == f'Saved to {file.name}.'


def test_wrong_file_leaves_the_open_database(window, tmp_path):
    bad = tmp_path / 'bad.db'
    bad.write_bytes(b'hello' * 10)
    window.open_file(bad)
    assert window.db.name == 'library.db' and 'not an SQLite database' in window.toasts[-1].text


def test_unsaved_changes_are_asked_about(window, file):
    window.db.run_schema('CREATE TABLE extra(a)')
    window.changed(True)
    ui.in_dialog(lambda d: ui.click(d, 'Cancel'), lambda: window.open_file(file))
    assert window.db.name == 'library.db'
    ui.in_dialog(lambda d: ui.click(d, 'Discard'), lambda: window.open_file(file))
    assert window.db.name == file.name


def test_encrypt_save_and_open_again(window, file, monkeypatch):
    window.open_file(file)

    def fill(d):
        for e in d.findChildren(QLineEdit)[:2]:
            e.setText('gizli ş')
        d.findChildren(QComboBox)[0].setCurrentIndex(1)     # SQLCipher 3 needs fewer rounds, so the test is quick
        ui.click(d, 'Set')
    ui.in_dialog(fill, window.encryption_dialog)
    window.write()
    assert not file.read_bytes().startswith(b'SQLite format 3') and 'Encrypted' in window.facts.text()
    window.replace(window.sample)
    assert window.password == ''

    def unlock(d):
        password = d.findChildren(QLineEdit)[0]
        password.setText('wrong')
        ui.click(d, 'Open')
        assert d.isVisible() and 'Wrong password' in d.error.text()
        password.setText('gizli ş')
        ui.click(d, 'Open')
    ui.in_dialog(unlock, lambda: window.open_file(file))
    assert window.db.value('SELECT count(*) FROM öğrenci') == 2 and window.password == 'gizli ş' and window.cipher.version == 3


def test_attach_edit_and_write_the_other_file(window, file, monkeypatch, tmp_path):
    monkeypatch.setattr(app.QFileDialog, 'getOpenFileName', lambda *a, **k: (str(file), ''))
    monkeypatch.setattr(app.QFileDialog, 'getSaveFileName', lambda *a, **k: (str(tmp_path / 'main.db'), ''))
    ui.in_dialog(lambda d: (d.findChildren(QLineEdit)[0].setText('okul'), ui.click(d, 'Attach')), window.attach_dialog)
    assert 'okul' in window.facts.text()
    window.db.execute(split_statements("UPDATE okul.öğrenci SET ad = 'Yeni' WHERE id = 1")[0])
    window.changed()
    window.save_as()
    window.db.execute(split_statements("UPDATE okul.öğrenci SET ad = 'Yeni 2' WHERE id = 1")[0])
    window.write()
    con = sqlite3.connect(file)
    assert con.execute('SELECT ad FROM öğrenci WHERE id = 1').fetchone() == ('Yeni 2',)
    con.close()
    ui.in_dialog(lambda d: ui.click(d, 'Detach'), window.detach_dialog)
    assert not window.db.attached


def test_theme_and_preferences(window):
    from litebench.ui import theme
    assert not theme.dark
    window.theme_button.click()
    assert theme.dark and window.theme_button.accessibleName() == 'Light mode'

    def change(d):
        ui.shot(d, 'preferences')
        next(c for c in d.findChildren(QComboBox) if c.objectName() == 'theme').setCurrentIndex(1)
        ui.click(d, 'Save')
    ui.in_dialog(change, lambda: prefs.dialog(window))
    assert not theme.dark and prefs.Prefs()['theme'] == 'light'


def test_a_long_query_can_be_stopped_and_the_window_stays_alive(window):
    seen = []
    QTimer.singleShot(400, lambda: (seen.append(window.stop_button.isVisible()), window.stop()))
    window.db.update_cell(window.db.describe('books'), [1], 'title', 'x')           # also with pending changes
    with pytest.raises(sqlite3.OperationalError, match='interrupted'), window.working():
        window.db.execute(split_statements('WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n) SELECT count(*) FROM n')[0])
    assert seen == [True] and not window.running and not window.stop_button.isVisible() and len(window.db.steps) == 1


def test_functions_in_python(window):
    prefs.add_function(window.db, 'plus', 'lambda a, b: a + b')
    assert window.db.value('SELECT plus(2, 3)') == 5
    for name, code in (('x y', 'lambda: 1'), ('f', '5'), ('f', 'lambda')):
        with pytest.raises(ValueError):
            prefs.add_function(window.db, name, code)


def test_turkish(tmp_path):
    from litebench.core import i18n
    w = ui.open_window(language='tr')
    try:
        assert ui.find(w, 'Değişiklikleri Kaydet') and 'tablo' in w.facts.text()
        ui.shot(w, 'turkish')
    finally:
        ui.close_window(w)
        i18n.use('en')


def test_menus_open_when_the_mouse_is_released(window):
    """A menu that is open at the moment of the release is closed at once by Qt in a window without the frame of Windows."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QToolButton
    buttons = [b for b in window.findChildren(QToolButton) if b.menu()]
    assert len(buttons) >= 10
    for button in buttons:
        window.show_tab(next((name for name, tab in window.tabs.items() if tab.isAncestorOf(button)), window.tab.id))
        if not button.isVisible() or not button.isEnabled():
            continue
        menu, at = button.menu(), button.rect().center()
        QTest.mousePress(button, Qt.LeftButton, Qt.NoModifier, at)
        ui.wait(20)
        assert not menu.isVisible(), button.text()
        QTimer.singleShot(150, menu.close)
        QTest.mouseRelease(button, Qt.LeftButton, Qt.NoModifier, at)
        opened = []
        menu.aboutToShow.connect(lambda opened=opened: opened.append(1))
        ui.wait(300)
        assert opened, button.text()
        menu.close()
    QTest.mousePress(window.database_menu, Qt.LeftButton)       # pressed, but let go somewhere else
    QTest.mouseRelease(window.database_menu, Qt.LeftButton, Qt.NoModifier, QPoint(-30, 200))
    ui.wait(60)
    assert not window.database_menu.menu().isVisible()


def test_cancelled_save_keeps_undo(window, monkeypatch):
    monkeypatch.setattr(app.QFileDialog, 'getSaveFileName', lambda *a, **k: ('', ''))
    window.db.update_cell(window.db.describe('books'), [1], 'title', 'x')
    window.changed()
    window.write_button.click()
    assert window.dirty and window.undo_button.isEnabled() and window.revert_button.isEnabled()
    window.undo_button.click()
    assert window.db.value('SELECT title FROM books WHERE id = 1') == 'İnce Memed'
