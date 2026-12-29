"""The first start: a dialog that says what LiteBench is, and a tour over the real window."""
from typing import NamedTuple

from PySide6.QtCore import QEvent, QPoint, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QShortcut
from PySide6.QtWidgets import QApplication, QDialog, QFrame, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from ..core import i18n
from ..core.i18n import T
from . import theme
from .widgets import button, column, label, later, row


def maybe_show(window, restored):
    """Called once after the start. restored: the last session was brought back, so this is not a first visit."""
    if window.prefs['welcomed'] or restored:
        return
    window.prefs['welcomed'] = True
    window.prefs.save()
    dialog(window)


# ---------------------------------------------------------------- the dialog

class Choice(QPushButton):
    """A button with a title and a line that explains it."""

    def __init__(self, title, text, fn):
        super().__init__()
        self.setProperty('kind', 'choice')
        self.setAccessibleName(title)
        self.setAccessibleDescription(text)
        self.setCursor(Qt.PointingHandCursor)
        self.clicked.connect(lambda *_: fn())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 11)
        layout.setSpacing(2)
        for w in (label(title, 'h3', wrap=False), label(text, 'hint', wrap=False)):
            w.setAttribute(Qt.WA_TransparentForMouseEvents)
            layout.addWidget(w)

    def sizeHint(self):
        return self.layout().sizeHint()

    minimumSizeHint = sizeHint


def dialog(window):
    """Every choice is an answer here, there is nothing to confirm."""
    if QApplication.activeModalWidget():
        return
    d, answer = QDialog(window), []
    d.setObjectName('dialog')
    d.setWindowTitle(T('Welcome to LiteBench'))

    def then(action):
        def run():
            answer.append(action)
            d.accept()
        return run
    languages = [button(name, then(lambda language=language: window.set_language(language)), 'plain') for language, name in i18n.LANGUAGES if language != i18n.current]
    layout = QVBoxLayout(d)
    layout.setContentsMargins(24, 20, 24, 20)
    layout.setSpacing(14)
    first = Choice(T('Open my own database'), T('Choose an SQLite file from this computer.'), then(window.open_dialog))
    for w in (label(T('Welcome to LiteBench'), 'h2'),
              label(T('LiteBench shows, edits and queries SQLite databases {0}. Your data never leaves this computer.', T('on your computer'))),
              column(first, Choice(T('Explore the sample library'), T('Books, members and loans, all invented. Change anything you like.'), then(lambda: explore(window))),
                     Choice(T('Practise SQL'), T('Short exercises, from the first SELECT on, checked automatically.'), then(lambda: practise(window)))),
              label(T('You can also drop a file anywhere on this window. To see this again, choose Welcome in the Database menu.'), 'hint'),
              row(*languages, 'stretch', button(T('Take the tour'), then(lambda: tour(window))), button(T('Close'), d.reject))):
        layout.addWidget(w)
    d.setFixedWidth(max(540, layout.sizeHint().width()))
    first.setFocus()
    d.exec()
    d.deleteLater()
    for action in answer:                                   # after the dialog is gone, so that the next one can open
        action()


def practise(window):
    tools = window.tabs['tools']
    window.show_tab('tools')
    if hasattr(tools, 'open'):
        tools.open('practice')


def explore(window):
    """The sample is already open on a first visit. Later another file may be open, which must not be lost without a question."""
    if (window.db.name != 'library.db' or window.path) and not window.replace(window.sample):
        return
    offer(window)


class Offer(QFrame):
    """An offer that can be ignored: it stays in the corner, without blocking the window, until it is answered."""

    def __init__(self, window):
        super().__init__(window)
        self.setObjectName('toast')
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.text = T('New here? A tour in {0} short steps.', len(steps(window)))
        self.start = button(T('Take the tour'), lambda: tour(window))
        self.start.setStyleSheet(f"QPushButton {{ border: 1px solid {theme.colors['panel']}; font-weight: 700; }}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.addWidget(label(self.text, wrap=False))
        layout.addWidget(row(self.start, button(T('No thanks'), self.close, 'plain'), 'stretch'))
        self.adjustSize()
        window.installEventFilter(self)

    def place(self):
        self.move(self.parent().width() - self.width() - 16, self.parent().height() - self.height() - 52)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize:
            self.place()
        return False


def offer(window):
    drop_offer(window)
    o = Offer(window)
    o.place()
    o.show()
    o.start.setFocus()
    return o


def drop_offer(window):
    for o in window.findChildren(Offer):
        o.close()


# ---------------------------------------------------------------- the tour

class Box(NamedTuple):
    x: float
    y: float
    width: float
    height: float


def place(target, card, screen, gap=12, margin=8, around=3):
    """Where the highlight and the card go: (hole, card) as two Boxes. target: a Box, card and screen: (width, height).

    The card goes below, above, right or left of the target, wherever it fits first. If it fits nowhere it takes a strip of the
    window, and the highlight is cut to the rest of the target, so the two never overlap."""
    (cw, ch), (sw, sh) = card, screen

    def clamp(v, low, high):
        return max(low, min(v, high))

    def box(a, b, c, d):
        return Box(a, b, max(0, c - a), max(0, d - b))
    x1, y1 = clamp(target.x - around, 0, sw), clamp(target.y - around, 0, sh)
    x2, y2 = clamp(target.x + target.width + around, x1, sw), clamp(target.y + target.height + around, y1, sh)
    right, bottom = sw - margin - cw, sh - margin - ch      # the last places where the card is still inside
    x, y = clamp(x1, margin, max(margin, right)), clamp(y1, margin, max(margin, bottom))
    whole = box(x1, y1, x2, y2)
    if y2 + gap <= bottom:
        return whole, Box(x, y2 + gap, cw, ch)
    if y1 - gap - ch >= margin:
        return whole, Box(x, y1 - gap - ch, cw, ch)
    if x2 + gap <= right:
        return whole, Box(x2 + gap, y, cw, ch)
    if x1 - gap - cw >= margin:
        return whole, Box(x1 - gap - cw, y, cw, ch)
    cuts = [(box(x1, y1, x2, min(y2, bottom - gap)), Box(x, bottom, cw, ch)), (box(x1, max(y1, margin + ch + gap), x2, y2), Box(x, margin, cw, ch)),
            (box(x1, y1, min(x2, right - gap), y2), Box(right, y, cw, ch)), (box(max(x1, margin + cw + gap), y1, x2, y2), Box(margin, y, cw, ch))]
    sizes = [hole.width * hole.height for hole, _ in cuts]
    return next(c for c, size in zip(cuts, sizes) if size >= max(sizes) * .8)      # the first ones keep the top of the target, where its titles are


class Step(NamedTuple):
    target: object                  # function that gives the widget
    tab: str                        # that must be open, or '' for the one the tour started from
    title: str
    text: str


def steps(window):
    return [
        Step(lambda: window.header, '', T('Files and changes'), T('Open, import and export files here. Your changes wait until you press Write Changes. Until then, Undo and Revert Changes take them back.')),
        Step(lambda: window.tab_bar, '', T('The menu'), T('Data shows the same database in different ways. Check finds mistakes and differences. Learn SQL has exercises and plays a query step by step.')),
        Step(lambda: window.view, 'browse', T('The work area'), T('The open tab fills this area. In Browse Data, double-click a cell to change it, or type under a column title to filter.')),
        Step(lambda: window.dock.bar, 'browse', T('The side panel'), T('Opens a panel with the full value of the selected cell, a chart, the log of all SQL, the schema or the history of your changes. A second click closes it.')),
        Step(lambda: window.findChild(QWidget, 'footer'), 'browse', T('The status line'), T('The first words tell you whether changes are waiting to be written. After them come the number of tables and a few facts about the database.')),
        Step(lambda: window.search, 'home', T('Search and help'), T('Ctrl+K finds every command, table and exercise. Keyboard shortcuts and this tour are in the Database menu.')),
    ]


class TourCard(QFrame):
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(theme.color('line'))
        p.setBrush(theme.color('panel'))
        p.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 7, 7)


class Tour(QWidget):
    """Covers the window, so that nothing behind it can be clicked, and paints everything dark except for one part."""

    def __init__(self, window):
        super().__init__(window)
        self.app, self.steps, self.at, self.start, self.hole, self.watched = window, steps(window), 0, window.tab.id, None, None
        self.before = QApplication.focusWidget() if window.header.isAncestorOf(QApplication.focusWidget() or window) else window.view     # tabs remake their widgets
        self.count, self.title, self.text = label('', 'hint'), label('', 'h2'), label('')
        self.back, self.next = button(T('Back'), lambda: self.go(self.at - 1), tip=T('Left arrow')), button('', lambda: self.go(self.at + 1), 'primary', T('Right arrow or Enter'))
        self.skip = button(T('Skip tour'), self.finish, 'plain', T('Escape'))
        self.card = TourCard(self)
        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(5)
        for w in (self.count, self.title, self.text):
            layout.addWidget(w)
        layout.addSpacing(8)
        line = QHBoxLayout()
        line.addWidget(self.skip)
        line.addStretch(1)
        line.addWidget(self.back)
        line.addWidget(self.next)
        layout.addLayout(line)
        self.card.setFixedWidth(max(320, layout.minimumSize().width()))
        self.setFocusPolicy(Qt.StrongFocus)
        for w in (window, self.back, self.next, self.skip):
            w.installEventFilter(self)
        self.shortcuts = [s for s in window.findChildren(QShortcut) if s.isEnabled()]
        for s in self.shortcuts:                            # Ctrl+S and the like would act behind the tour
            s.setEnabled(False)
        self.setGeometry(window.rect())
        self.show()
        self.raise_()
        self.go(0)
        self.next.setFocus()

    def go(self, n):
        if n < 0:
            return
        if n >= len(self.steps):
            self.finish()
            return
        self.at, step, last = n, self.steps[n], n == len(self.steps) - 1
        tab = step.tab or self.start
        if self.app.tab.id != tab:
            self.app.show_tab(tab)
        target = step.target()
        target.show()                                       # the side panel may be switched off; show_tab() at the end hides it again
        if self.watched:
            self.watched.removeEventFilter(self)
        self.watched = target
        target.installEventFilter(self)
        self.count.setText(T('Step {0} of {1}', n + 1, len(self.steps)))
        self.title.setText(step.title)
        self.text.setText(step.text)
        self.card.setAccessibleName(step.title)
        self.next.setText(T('Done') if last else T('Next'))
        self.next.setAccessibleName(self.next.text())
        self.next.setAccessibleDescription(f'{step.title}. {step.text}')
        self.back.setEnabled(n > 0)
        self.skip.setVisible(not last)
        if not self.card.isAncestorOf(QApplication.focusWidget() or self) or not QApplication.focusWidget().isEnabled():
            self.next.setFocus()
        self.raise_()
        self.arrange()
        later(self, self.arrange)            # once more when the layout of the new tab is done

    def arrange(self):
        if not self.watched:
            return
        self.setGeometry(self.app.rect())
        corner, size = self.watched.mapTo(self.app, QPoint(0, 0)), self.watched.size()
        width = self.card.width()
        height = self.card.layout().totalHeightForWidth(width)
        self.hole, card = place(Box(corner.x(), corner.y(), size.width(), size.height()), (width, height), (self.width(), self.height()))
        self.card.setGeometry(int(card.x), int(card.y), width, height)
        self.update()

    def paintEvent(self, event):
        if not self.hole:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        shade, hole = QPainterPath(), QPainterPath()
        shade.addRect(QRectF(self.rect()))
        hole.addRoundedRect(QRectF(*self.hole), 6, 6)
        dark = QColor(theme.color('bar'))
        dark.setAlphaF(.62)
        p.fillPath(shade.subtracted(hole), dark)
        p.setPen(QPen(theme.color('brick'), 2))
        p.drawRoundedRect(QRectF(*self.hole).adjusted(1, 1, -1, -1), 6, 6)

    def finish(self):
        """Goes back to where the tour started."""
        if not self.watched:
            return
        self.watched.removeEventFilter(self)
        self.watched = None
        self.app.removeEventFilter(self)
        for s in self.shortcuts:
            s.setEnabled(True)
        self.hide()
        self.app.show_tab(self.start)
        self.before.setFocus()
        self.deleteLater()

    def eventFilter(self, watched, event):
        kind = event.type()
        if kind == QEvent.KeyPress and watched in (self.back, self.next, self.skip) and event.key() in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Escape):
            self.keyPressEvent(event)                       # a button would move the keyboard to its neighbour
            return True
        if kind in (QEvent.Resize, QEvent.Move, QEvent.LayoutRequest) and self.watched and watched in (self.app, self.watched):
            later(self, self.arrange)
        return False

    def keyPressEvent(self, event):
        """Keys that the buttons of the card do not take arrive here."""
        key = event.key()
        if key in (Qt.Key_Right, Qt.Key_Return, Qt.Key_Enter):
            self.go(self.at + 1)
        elif key == Qt.Key_Left:
            self.go(self.at - 1)
        elif key == Qt.Key_Escape:
            self.finish()

    def focusNextPrevChild(self, onward):
        """Tab stays inside the card."""
        order = [b for b in (self.skip, self.back, self.next) if b.isVisible() and b.isEnabled()]
        if not order or not self.watched:                   # Qt also asks while the tour is being hidden
            return super().focusNextPrevChild(onward)
        now = QApplication.focusWidget()
        at = order.index(now) if now in order else -1 if onward else 0
        order[(at + (1 if onward else -1)) % len(order)].setFocus(Qt.TabFocusReason if onward else Qt.BacktabFocusReason)
        return True

    def mousePressEvent(self, event):
        event.accept()

    def wheelEvent(self, event):
        event.accept()


def tour(window):
    """Starts the tour. Returns it, or None when a dialog is open."""
    if QApplication.activeModalWidget() or window.running:
        return None
    running = window.findChild(Tour)
    if running and running.watched:
        return running
    drop_offer(window)
    return Tour(window)
