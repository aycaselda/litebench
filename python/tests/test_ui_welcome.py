"""The first start: the welcome dialog and the tour over the window."""
import random

import pytest
import ui
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from litebench.core.database import Database
from litebench.ui import prefs, welcome
from litebench.ui.welcome import Box, place

CARD, DESK = (310, 200), (1360, 820)


@pytest.fixture
def window():
    w = ui.open_window()
    w.raise_()
    w.activateWindow()
    yield w
    ui.close_window(w)


def overlap(a, b):
    return a.x < b.x + b.width and b.x < a.x + a.width and a.y < b.y + b.height and b.y < a.y + a.height


def test_place_beside_the_target():
    hole, card = place(Box(400, 8, 940, 34), CARD, DESK)
    assert hole == Box(397, 5, 946, 40) and card[:2] == (397, 57)
    assert place(Box(0, 790, 1360, 30), CARD, DESK)[1].y == 790 - 3 - 12 - 200
    assert place(Box(14, 90, 196, 700), CARD, DESK)[1].x == 225
    assert place(Box(1016, 90, 330, 700), CARD, DESK)[1].x == 1016 - 3 - 12 - 310


def test_place_cuts_a_target_that_fills_the_window():
    hole, card = place(Box(0, 0, 390, 844), (374, 190), (390, 844))
    assert card.y == 844 - 8 - 190 and hole.y + hole.height == card.y - 12 and hole.height > 600


def test_place_never_covers_the_target():
    r = random.Random(7)
    for _ in range(5000):
        screen = r.randrange(320, 1820), r.randrange(500, 1400)
        size = min(310, screen[0] - 16), r.randrange(120, 230)
        target = Box(r.randrange(screen[0]), r.randrange(screen[1]), r.randrange(20, 20 + screen[0]), r.randrange(20, 20 + screen[1]))
        hole, card = place(target, size, screen)
        assert not overlap(hole, card) and hole.width > 0 and hole.height > 0
        assert card.x >= 8 and card.y >= 8 and card.x + size[0] <= screen[0] - 8 and card.y + size[1] <= screen[1] - 8


def test_shown_once(tmp_path):
    w = ui.open_window(welcomed=False)
    seen = []
    try:
        welcome.maybe_show(w, True)                         # restored: not a first visit
        assert not w.prefs['welcomed'] and not QApplication.activeModalWidget()

        def close(d):
            seen.append([x.text() for x in d.findChildren(QLabel)])
            ui.shot(d, 'welcome')
            ui.click(d, 'Close')
        ui.in_dialog(close, lambda: welcome.maybe_show(w, False))
        assert 'Welcome to LiteBench' in seen[0] and not any('browser' in t for t in seen[0])
        assert w.prefs['welcomed'] and prefs.Prefs()['welcomed']
        welcome.maybe_show(w, False)
        assert not QApplication.activeModalWidget()
    finally:
        ui.close_window(w)


def test_answers_of_the_dialog(window, monkeypatch):
    called = []
    monkeypatch.setattr(window, 'open_dialog', lambda *a: called.append('open'))
    monkeypatch.setattr(window, 'set_language', called.append)
    ui.in_dialog(lambda d: ui.click(d, 'Open my own database'), lambda: welcome.dialog(window))
    ui.in_dialog(lambda d: ui.click(d, 'Türkçe'), lambda: welcome.dialog(window))
    assert called == ['open', 'tr']
    ui.in_dialog(lambda d: ui.click(d, 'Practise SQL'), lambda: welcome.dialog(window))
    assert window.tab.id == 'tools'
    window.replace(lambda: Database(name='mine.db'))
    ui.in_dialog(lambda d: ui.click(d, 'Explore the sample library'), lambda: welcome.dialog(window))
    assert window.db.name == 'library.db'
    offer = window.findChild(welcome.Offer)
    ui.shot(window, 'welcome-offer')
    assert offer.isVisible() and window.rect().contains(offer.geometry())
    ui.click(offer, 'Take the tour')
    assert not window.findChildren(welcome.Offer) and window.findChild(welcome.Tour).isVisible()


def test_tour_through_all_steps(window):
    window.prefs['sidePanel'] = False
    window.show_tab('structure')
    t = welcome.tour(window)
    ui.wait()
    names = []
    for i in range(6):
        ui.wait()
        names.append(t.title.text())
        ui.shot(window, f'tour-{i + 1}')
        corner = t.watched.mapTo(window, QPoint(0, 0))
        card = Box(*t.card.geometry().getRect())
        assert t.watched.isVisible() and not overlap(t.hole, card) and window.rect().contains(t.card.geometry())
        assert abs(max(0, corner.x() - 3) - t.hole.x) < 2 and t.count.text() == f'Step {i + 1} of 6'
        assert QApplication.focusWidget() is t.next
        QTest.keyClick(t.next, Qt.Key_Right)
    assert names == ['Files and changes', 'The menu', 'The work area', 'The side panel', 'The status line', 'Search and help']
    ui.wait()
    assert window.tab.id == 'structure' and window.dock.isHidden() and not window.findChildren(welcome.Tour)


def test_tour_with_the_keyboard(window):
    t = welcome.tour(window)
    assert welcome.tour(window) is t
    ui.wait()
    QTest.keyClick(t.next, Qt.Key_Return)
    assert t.at == 1
    QTest.keyClick(QApplication.focusWidget(), Qt.Key_Left)
    assert t.at == 0 and not t.back.isEnabled()
    for _ in range(5):                                      # Tab never leaves the card
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Tab)
        assert t.card.isAncestorOf(QApplication.focusWidget())
    QTest.keyClick(window, Qt.Key_3, Qt.AltModifier)        # and no shortcut acts behind it
    ui.wait()
    assert window.tab.id == 'structure' and t.watched
    QTest.keyClick(QApplication.focusWidget(), Qt.Key_Escape)
    ui.wait()
    assert not window.findChildren(welcome.Tour)
    QTest.keyClick(window, Qt.Key_3, Qt.AltModifier)
    ui.wait()
    assert window.tab.id == 'browse'


def test_tour_follows_the_window(window):
    t = welcome.tour(window)
    for size in ((980, 520), (1500, 900)):
        window.resize(*size)
        for n in range(6):
            t.go(n)
            ui.wait()
            assert t.size() == window.size() and window.rect().contains(t.card.geometry()) and not overlap(t.hole, Box(*t.card.geometry().getRect()))
            if size[0] == 980:
                ui.shot(window, f'tour-small-{n + 1}')
    t.finish()


def test_dark_and_turkish():
    from litebench.core import i18n
    w = ui.open_window(theme='dark', language='tr')
    try:
        ui.in_dialog(lambda d: (ui.shot(d, 'welcome-dark'), d.reject()), lambda: welcome.dialog(w))
        t = welcome.tour(w)
        t.go(3)
        ui.wait()
        ui.shot(w, 'tour-dark')
        assert w.findChild(QWidget, 'footer') and all(b.width() >= b.sizeHint().width() for b in (t.skip, t.back, t.next))
        t.finish()
    finally:
        ui.close_window(w)
        i18n.use('en')
