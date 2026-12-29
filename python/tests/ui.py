"""Helpers for the tests of the screens: the real window, without showing it on the screen, with a settings folder of its own.
Run a test file with  python -m pytest  or  look at a screen with  shot(window, 'name')  (files go to LITEBENCH_SHOTS)."""
import os
import tempfile
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QPA_FONTDIR', r'C:\Windows\Fonts' if os.name == 'nt' else '')

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QAbstractButton, QApplication, QToolButton  # noqa: E402


def open_window(files=(), start='structure', **settings):
    """settings: values of prefs.DEFAULTS. The welcome dialog is off unless welcomed=False is given.
    The side panel is open, and start names the first tab, because most tests are about one tab; None: as the program starts."""
    import json
    home = settings.pop('home', None) or tempfile.mkdtemp(prefix='litebench-test-')
    os.environ['LITEBENCH_HOME'] = str(home)
    path = Path(home) / 'settings.json'
    if not path.exists():
        path.write_text(json.dumps({'theme': 'light', 'welcomed': True, 'sidePanel': True, **settings}), encoding='utf-8')
    from litebench.ui import app
    _, window = app.create(['litebench'], files)
    window.resize(1360, 860)
    window.show()
    if window.tab.id == 'home' and start:
        window.show_tab(start)
    wait(50)
    return window


def close_window(window):
    window.restarting = True                    # no question about unsaved changes
    window.close()
    window.deleteLater()
    wait(20)


def wait(ms=30):
    QTest.qWait(ms)


def find(root, text, kind=QAbstractButton):
    """A visible button by its text or accessible name."""
    wait(1)                                     # new buttons are shown by the next event
    found = [b for b in root.findChildren(kind) if b.isVisible() and text in (b.text(), b.accessibleName())]
    assert found, f'no visible button {text!r}: {sorted({b.text() or b.accessibleName() for b in root.findChildren(kind) if b.isVisible()})}'
    return found[0]


def click(root, text):
    find(root, text).click()
    wait()


def choose(root, menu, item):
    """An entry of a menu button."""
    b = find(root, menu, QToolButton)
    b.menu().aboutToShow.emit()
    action = next((a for a in b.menu().actions() if a.text() == item), None)
    assert action, f'{item!r} is not in {[a.text() for a in b.menu().actions()]}'
    action.trigger()
    wait()


def in_dialog(act, start):
    """Dialogs stop the program until they are closed: start() opens one, act(dialog) is called when it stands there and must close it."""
    seen = []

    def run():
        dialog = QApplication.activeModalWidget()
        if dialog is None:
            QTimer.singleShot(20, run)
            return
        try:
            seen.append(act(dialog))
        except BaseException as e:              # noqa: BLE001 - raised again below, outside of Qt
            seen.append(e)
            dialog.reject()
    QTimer.singleShot(20, run)
    start()
    assert seen, 'no dialog was opened'
    if isinstance(seen[0], BaseException):
        raise seen[0]
    wait()
    return seen[0]


def shot(widget, name):
    folder = os.environ.get('LITEBENCH_SHOTS')
    if folder:
        wait(60)
        widget.grab().save(str(Path(folder) / f'{name}.png'))


def type_text(widget, text):
    """Types into a widget. QTest.keyClicks hangs on letters like ö, so the events are made here."""
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    for c in text:
        for kind in (QEvent.KeyPress, QEvent.KeyRelease):
            QApplication.sendEvent(widget, QKeyEvent(kind, Qt.Key_unknown, Qt.NoModifier, c))
    wait(1)
