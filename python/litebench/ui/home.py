"""The first page: what is in the open database, how its tables hang together, what is worth a look, and where to go on."""
import os
import time
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QBoxLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from ..core import analysis
from ..core.database import Database
from ..core.i18n import T
from . import theme
from .app import Tab
from .diagram import arrange
from .welcome import practise
from .widgets import ERRORS, Flow, button, column, label, later, replace_children, scroll

LINES, FILES, FINDINGS = 10, 5, 6
CHECKED, SECONDS = 20000, .5                                # larger tables are not checked by themselves, and all checks together stop after this time


def _font(size=14, bold=False):
    font = QFont(theme.FAMILY)
    font.setPixelSize(size)
    font.setBold(bold)
    return font


def _gap():
    """More room above a title than below it."""
    space = QWidget()
    space.setFixedHeight(10)
    return space


class Line(QPushButton):
    """A button that draws its own content."""

    def __init__(self, tall, name, fn):
        super().__init__()
        self.tall = tall
        self.setProperty('kind', 'line')
        self.setAccessibleName(name)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.clicked.connect(lambda *_: fn())

    def sizeHint(self):
        return QSize(200, self.tall)

    minimumSizeHint = sizeHint


class TableLine(Line):
    """One table: its name, a bar that compares its rows with the other tables, and the numbers. A click opens it."""

    def __init__(self, name, rows, most, columns, fn):
        self.name, self.rows, self.part, self.numbers = name, rows, (rows or 0) / most if most else 0, T('{0} rows', f'{rows:,}') if rows is not None else T('cannot be read')
        super().__init__(34, f'{name}, {self.numbers}', fn)
        self.setToolTip(T('{0} columns', columns))

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        name, right = min(190, self.width() * .34), 96
        p.setFont(_font(14, True))
        p.setPen(theme.color('ink'))
        p.drawText(QRectF(8, 0, name - 12, self.height()), Qt.AlignVCenter, QFontMetricsF(p.font()).elidedText(self.name, Qt.ElideRight, name - 12))
        track = QRectF(name, self.height() / 2 - 4, max(20, self.width() - name - right - 10), 8)
        p.setPen(Qt.NoPen)
        p.setBrush(theme.color('soft') if not self.underMouse() else theme.color('panel'))
        p.drawRoundedRect(track, 2, 2)
        if self.rows:
            p.setBrush(theme.color('brick'))
            p.drawRoundedRect(QRectF(track.x(), track.y(), max(3, track.width() * self.part), 8), 2, 2)
        p.setFont(_font(13))
        p.setPen(theme.color('mute'))
        p.drawText(QRectF(self.width() - right, 0, right - 8, self.height()), Qt.AlignVCenter | Qt.AlignRight, self.numbers)


class Map(Line):
    """The diagram in small: only the names and the lines between them. A click opens the real one."""
    TALL, STEP = 32, 46

    def __init__(self, tables, fn):
        self.tables, places = tables, arrange(tables)
        levels = sorted({x for x, _ in places.values()})
        self.levels = [sorted((n for n in places if places[n][0] == x), key=lambda n: places[n][1]) for x in levels]
        super().__init__(max(map(len, self.levels)) * self.STEP + 8, T('Diagram'), fn)
        self.setToolTip(T('Open the diagram'))

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        step = (self.width() - 16) / len(self.levels)
        wide = min(170, step - min(60, step * .3))
        boxes = {n: QRectF(8 + i * step, 8 + k * self.STEP, wide, self.TALL) for i, names in enumerate(self.levels) for k, n in enumerate(names)}
        p.setPen(QPen(theme.color('brick'), 1.8))
        for t in self.tables:
            for name in {k.table for k in t.links} & boxes.keys() - {t.name}:
                a, b = sorted((boxes[t.name], boxes[name]), key=lambda r: r.x())
                start, end = QPointF(a.right(), a.center().y()), QPointF(b.left(), b.center().y())
                if a.x() == b.x():                          # both in one column: a bow at the right side
                    end = QPointF(b.right(), b.center().y())
                    path = QPainterPath(start)
                    path.cubicTo(start + QPointF(24, 0), end + QPointF(24, 0), end)
                else:
                    bend = QPointF((end.x() - start.x()) / 2, 0)
                    path = QPainterPath(start)
                    path.cubicTo(start + bend, end - bend, end)
                p.drawPath(path)
        p.setFont(_font(13, True))
        for name, r in boxes.items():
            p.setPen(Qt.NoPen)
            p.setBrush(theme.color('bar'))
            p.drawRoundedRect(r, 4, 4)
            p.setPen(QColor(theme.BAR_INK))
            p.drawText(r.adjusted(10, 0, -8, 0), Qt.AlignLeft | Qt.AlignVCenter, QFontMetricsF(p.font()).elidedText(name, Qt.ElideRight, r.width() - 18))


class Goto(Line):
    """A line with an icon, a title and what it is good for."""

    def __init__(self, icon, title, text, fn):
        super().__init__(50, title, fn)
        self.setAccessibleDescription(text)
        self.icon_name, self.title, self.about = icon, title, text
        self.setToolTip(text)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        theme.icon(self.icon_name, 'brick', 20).paint(p, 8, 15, 20, 20)
        width = self.width() - 48
        for text, font, tint, y in ((self.title, _font(14, True), 'ink', 6), (self.about, _font(13), 'mute', 25)):
            p.setFont(font)
            p.setPen(theme.color(tint))
            p.drawText(QRectF(40, y, width, 19), Qt.AlignVCenter, QFontMetricsF(font).elidedText(text, Qt.ElideRight, width))


class Home(Tab):
    needs_room = True

    def __init__(self, window):
        super().__init__(window)
        self.title = T('Home')
        self.checked, self.found, self.skipped = None, [], []   # the result of the last check, kept while nothing changes
        self.head, self.left, self.right = column(gap=4), column(gap=8), column(gap=8)
        inside = QWidget()
        inside.setObjectName('page')
        whole = QVBoxLayout(inside)
        whole.setContentsMargins(26, 22, 26, 22)
        whole.setSpacing(20)
        whole.addWidget(self.head)
        self.halves = QBoxLayout(QBoxLayout.LeftToRight)
        self.halves.setSpacing(36)
        self.halves.addWidget(self.left, 3)
        self.halves.addWidget(self.right, 2)
        whole.addLayout(self.halves, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(scroll(inside))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.halves.setDirection(QBoxLayout.LeftToRight if self.width() >= 820 else QBoxLayout.TopToBottom)

    def reset(self):
        self.checked = None

    def refresh(self, schema=True):
        app, db = self.app, self.app.db
        tables = []
        for o in db.objects():
            if o.type == 'table' and o.kind != 'shadow' and o.name != analysis.SEQUENCE:
                try:
                    tables.append((o.name, db.value(f'SELECT count(*) FROM {Database.table(o.name)}'), len(db.describe(o.name).columns)))
                except ERRORS:
                    tables.append((o.name, None, 0))
        tables.sort(key=lambda t: -(t[1] or 0))
        size = (db.pragma('page_count') or 0) * (db.pragma('page_size') or 0)
        views = sum(o.type == 'view' for o in db.objects())
        facts = [T('1 table') if len(tables) == 1 else T('{0} tables', len(tables)), T('{0} rows', f'{sum(t[1] or 0 for t in tables):,}')]
        facts += [T('1 view') if views == 1 else T('{0} views', views)] if views else []
        facts.append(f'{size / 1048576:.1f} MiB' if size >= 1048576 else f'{size // 1024} KiB')
        where = str(app.path) if app.path else T('A sample to try things out: change anything you like.') if db.name == 'library.db' else T('Not saved to a file yet')
        replace_children(self.head, label(db.name, 'h2'), label(', '.join(facts) + '.'), label(where, 'hint'))
        if tables:
            self._filled(tables)
        else:
            self._empty()
        self._onward(bool(tables))

    def _empty(self):
        app = self.app
        files, templates = app._module('files'), app._module('templates')
        replace_children(self.left, label(T('This database is empty'), 'h3'), label(T('Create a table, bring in a file you already have, or start from a finished design with example rows.')),
                         Flow(button(T('Create Table'), lambda: (app.show_tab('structure'), app.tabs['structure'].table_dialog()), 'primary', icon='plus'),
                              button(T('Import a file'), lambda: files.import_table(app)), button(T('Choose a template'), lambda: templates.dialog(app)), gap=8), 'stretch')

    def _filled(self, tables):
        app, most = self.app, max((t[1] or 0 for t in tables), default=0)
        lines = [TableLine(n, rows, most, columns, lambda n=n: app.open_table(n)) for n, rows, columns in tables[:LINES]]
        try:
            model = analysis.model(app.db)
        except ERRORS:
            model = []
        linked = {t.name for t in model for k in t.links} | {k.table for t in model for k in t.links}
        shown = [t for t in model if t.name in linked]      # tables without any line would only make the picture smaller
        replace_children(self.left, label(T('Tables'), 'h3'), column(*lines, gap=0), button(T('Show all {0} tables', len(tables)), lambda: app.show_tab('structure'), 'plain') if len(tables) > LINES else None,
                         *([_gap(), label(T('How they are connected'), 'h3'), Map(shown, lambda: app.show_tab('diagram'))] if 1 < len(shown) <= 14 else []), 'stretch')

    def _onward(self, filled):
        app = self.app
        self.notes = column(gap=2)
        go = [Goto('sql', T('Write a query'), T('With suggestions while you type, results as a table or a chart'), lambda: app.show_tab('execute')),
              Goto('steps', T('See how a query works'), T('Plays a SELECT clause by clause, with the real rows'), lambda: app.show_tab('steps'))] if filled else []
        go += [Goto('practice', T('Practise SQL'), T('Short exercises that are checked at once'), lambda: practise(app)),
               Goto('compare', T('Compare with another file'), T('Every difference, and the SQL that removes it'), lambda: app.tabs['tools'].open('compare'))]
        recent = [p for p in app.prefs['recent'] if os.path.exists(p) and p != str(app.path)][:FILES]
        files = [Goto('folder', Path(p).name, str(Path(p).parent), lambda p=p: app.open_file(p)) for p in recent]
        replace_children(self.right, *([label(T('Worth a look'), 'h3'), self.notes, _gap()] if filled else []), label(T('Go on with'), 'h3'), column(*go, gap=0),
                         *([_gap(), label(T('Recent files'), 'h3'), column(*files, gap=0)] if files else []), 'stretch')
        if filled:
            self._note()
            later(self, self._check)

    # ---------------------------------------------------------------- what the data check found

    def _check(self):
        """Looks at the small tables, after the page is on the screen."""
        db = self.app.db
        if self.app.running or self.app.tab is not self:
            return
        state = id(db), db.fingerprint()
        if self.checked != state:
            self.found, self.skipped, end = [], [], time.monotonic() + SECONDS
            for name in db.table_names(views=False):
                if name == analysis.SEQUENCE:
                    continue
                try:
                    if time.monotonic() > end or db.value(f'SELECT count(*) FROM (SELECT 1 FROM {Database.table(name)} LIMIT {CHECKED + 1})') > CHECKED:
                        self.skipped.append(name)
                        continue
                    p = analysis.profile(db, name)
                except ERRORS:
                    continue
                self.found += [(name, w) for w in p.warnings] + [(name, f'{c.name}: {w}') for c in p.columns for w in c.warnings]
            self.checked = state
        self._note()

    def _note(self):
        app = self.app
        if self.checked is None:
            replace_children(self.notes, label(T('Looking at the data …'), 'hint'))
            return

        def quality(table):
            app.tabs['tools'].profile_table = table
            app.tabs['tools'].open('quality')
        lines = [Goto('warning', table, text, lambda table=table: quality(table)) for table, text in self.found[:FINDINGS]]
        more = len(self.found) - FINDINGS
        replace_children(self.notes, *(lines or [label(T('No problems found in the data.'), 'good')]), label(T('And {0} more under Data quality.', more), 'hint') if more > 0 else None,
                         label(T('Not checked, because they are large: {0}', ', '.join(self.skipped)), 'hint') if self.skipped else None)
