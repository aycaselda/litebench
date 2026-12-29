"""The Diagram tab: tables and their foreign keys as a drawing. Dragging from one column to another creates a foreign key."""
import html
import math
import re

from PySide6.QtCore import QBuffer, QByteArray, QLineF, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPainterPathStroker, QPen
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import QFileDialog, QFrame, QGraphicsItem, QGraphicsScene, QGraphicsView, QVBoxLayout, QWidget

from ..core import analysis, ddl
from ..core.i18n import T
from . import theme
from .app import Tab
from .prefs import write_file
from .structure import ask_printer
from .widgets import Dialog, button, column, field, label, menu_button, row, select, toolbar

WIDTH, ROW, HEAD = 210, 22, 30


def _font(size=13, bold=False):
    font = QFont(theme.FAMILY)
    font.setPixelSize(size)
    font.setBold(bold)
    return font


def height(table):
    return HEAD + len(table.columns) * ROW + 6


def arrange(tables):
    """{name: (x, y)}. Tables that refer to nothing stand on the left, the ones that refer to them further right."""
    level, by_name = {}, {t.name: t for t in tables}

    def visit(t, path):
        if t.name in level:
            return level[t.name]
        if t.name in path:                                  # a circle of references
            return 0
        up = [by_name[x.table] for x in t.links if x.table != t.name and x.table in by_name]
        n = 1 + max(visit(u, path | {t.name}) for u in up) if up else 0
        level[t.name] = n
        return n
    for t in tables:
        visit(t, frozenset())
    users = {t.name: [x.name for x in tables if x is not t and any(k.table == t.name for k in x.links)] for t in tables}
    # A table that only one level refers to moves next to it, so that its line does not cross other tables.
    for t in tables:
        if users[t.name] and not any(k.table != t.name for k in t.links):
            level[t.name] = max(0, min(level[u] for u in users[t.name]) - 1)
    bottom = [20] * max(3, max(level.values(), default=0) + 1)
    linked = {t.name: bool(t.links or users[t.name]) for t in tables}
    place = {}
    for t in sorted(tables, key=lambda t: not linked[t.name]):
        x = level[t.name] if linked[t.name] else bottom.index(min(bottom))      # lone tables fill the shortest column
        place[t.name] = (20 + x * (WIDTH + 90), bottom[x])
        bottom[x] += height(t) + 30
    return place


class Scene(QGraphicsScene):
    """colors: another set of colors, for paper. Otherwise the ones of the theme."""

    def __init__(self, screen):
        super().__init__(screen)
        self.screen, self.colors, self.current = screen, None, None

    def color(self, name):
        return QColor((self.colors or theme.colors)[name])


class TableItem(QGraphicsItem):
    def __init__(self, screen, table):
        super().__init__()
        self.screen, self.table, self.hover, self.moving, self.linking = screen, table, None, None, None
        self.links = {k.column.lower() for k in table.links}
        self.setAcceptHoverEvents(True)
        self.setZValue(1)

    def boundingRect(self):
        return QRectF(-2, -2, WIDTH + 4, height(self.table) + 4)

    def column_at(self, p):
        i = math.floor((p.y() - HEAD - 2) / ROW)
        return self.table.columns[i] if 0 <= i < len(self.table.columns) and 0 <= p.x() <= WIDTH else None

    def row_y(self, name):
        """The middle of a column, in the scene."""
        i = next((i for i, c in enumerate(self.table.columns) if c.name.lower() == (name or '').lower()), 0)
        return self.y() + HEAD + (i + .5) * ROW + 2

    def texts(self, c):
        """(name, type) as they fit into a row."""
        small = QFontMetricsF(_font(13))
        kind = small.elidedText(c.type.lower(), Qt.ElideRight, 80)
        return QFontMetricsF(_font(13, bool(c.pk))).elidedText(c.name, Qt.ElideRight, WIDTH - 30 - small.horizontalAdvance(kind)), kind

    def paint(self, painter, option, widget=None):
        color, full = self.scene().color, QRectF(0, 0, WIDTH, height(self.table))
        painter.setRenderHint(QPainter.Antialiasing)
        focused = widget is not None and self.scene().current == self.table.name and self.screen.view.hasFocus()
        painter.setPen(QPen(color('brick' if focused else 'line'), 2.5 if focused else 1))
        painter.setBrush(color('panel'))
        painter.drawRoundedRect(full, 3, 3)
        painter.setPen(Qt.NoPen)
        painter.setBrush(color('bar'))
        painter.drawRoundedRect(QRectF(0, 0, WIDTH, HEAD), 3, 3)
        painter.setPen(QColor(theme.BAR_INK))
        painter.setFont(_font(14, True))
        painter.drawText(QRectF(10, 0, WIDTH - 20, HEAD), Qt.AlignVCenter, QFontMetricsF(_font(14, True)).elidedText(self.table.name, Qt.ElideRight, WIDTH - 20))
        for i, c in enumerate(self.table.columns):
            line = QRectF(1, HEAD + i * ROW + 2, WIDTH - 2, ROW)
            if self.hover == c.name:
                painter.fillRect(line, color('pick'))
            name, kind = self.texts(c)
            painter.setFont(_font(13, bool(c.pk)))
            painter.setPen(color('brick' if c.name.lower() in self.links and not c.pk else 'ink'))
            painter.drawText(line.adjusted(9, 0, -9, 0), Qt.AlignLeft | Qt.AlignVCenter, name)
            painter.setFont(_font(13))
            painter.setPen(color('mute'))
            painter.drawText(line.adjusted(9, 0, -9, 0), Qt.AlignRight | Qt.AlignVCenter, kind)

    # ---------------------------------------------------------------- mouse

    def set_hover(self, column):
        name = column.name if column else None
        if name != self.hover:
            self.hover = name
            self.update()

    def hoverMoveEvent(self, event):
        c = self.column_at(event.pos())
        self.set_hover(c)
        self.setCursor(Qt.CrossCursor if c else Qt.SizeAllCursor if event.pos().y() < HEAD else Qt.ArrowCursor)
        whole = f'{c.name} {c.type}'.strip() if c and self.texts(c) != (c.name, c.type.lower()) else '' if c else self.table.name if len(self.table.name) > 20 else ''
        self.setToolTip(whole and f'<span>{html.escape(whole)}</span>')

    def hoverLeaveEvent(self, event):
        self.set_hover(None)

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton:
            event.ignore()
            return
        self.screen.set_current(self.table.name)
        c = self.column_at(event.pos())
        if event.pos().y() < HEAD:
            self.moving = event.scenePos() - self.pos()
        elif c and self.screen.can_link(self.table):
            self.linking = c, self.scene().addLine(QLineF(event.scenePos(), event.scenePos()), QPen(self.scene().color('brick'), 1.8, Qt.DashLine))
            self.linking[1].setZValue(3)

    def mouseMoveEvent(self, event):
        if self.moving is not None:
            p = event.scenePos() - self.moving
            self.screen.move_table(self, max(0, p.x()), max(0, p.y()))
        elif self.linking:
            line = self.linking[1]
            line.setLine(QLineF(line.line().p1(), event.scenePos()))
            target, column = self.screen.at(event.scenePos())
            for item in self.screen.items.values():
                item.set_hover(column if item is target else None)

    def mouseReleaseEvent(self, event):
        if self.moving is not None:
            self.moving = None
            self.screen.fit()
        elif self.linking:
            source, line = self.linking
            self.linking = None
            self.scene().removeItem(line)
            for item in self.screen.items.values():
                item.set_hover(None)
            target, column = self.screen.at(event.scenePos())
            if column and (target is not self or column.name != source.name):
                table, screen = self.table, self.screen     # the dialog replaces this item, so it opens after this event has ended
                QTimer.singleShot(0, screen, lambda: screen.link_dialog(table, source, target.table, column))

    def mouseDoubleClickEvent(self, event):
        name, app = self.table.name, self.screen.app
        QTimer.singleShot(0, app, lambda: app.open_table(name))


class Relation(QGraphicsItem):
    """A curve from a column to the column it refers to."""

    def __init__(self, child, link, parent):
        super().__init__()
        self.child, self.link, self.parent_, self.hover = child, link, parent, False
        self.setAcceptHoverEvents(True)
        text = T('{0}.{1} refers to {2}.{3}, on delete {4}', child.table.name, link.column, parent.table.name, link.to or '', link.on_delete.lower())
        self.setToolTip(f'<span>{html.escape(text)}</span>')
        self.route()

    def route(self):
        x1, x2, y1, y2 = self.child.x(), self.parent_.x(), self.child.row_y(self.link.column), self.parent_.row_y(self.link.to)
        right, left = x1 > x2 + WIDTH, x2 > x1 + WIDTH
        a, b = x1 if right else x1 + WIDTH, x2 if left else x2 + WIDTH
        bend, end = -45 if right else 45, -45 if left else 45
        self.prepareGeometryChange()
        self.path = QPainterPath(QPointF(a, y1))
        self.path.cubicTo(a + bend, y1, b + end, y2, b, y2)
        self.ends = QPainterPath()
        self.ends.addEllipse(QPointF(a, y1), 3.5, 3.5)
        tip = -9 if left else 9
        self.ends.moveTo(b, y2)
        self.ends.lineTo(b + tip, y2 - 5)
        self.ends.lineTo(b + tip, y2 + 5)
        self.ends.closeSubpath()

    def boundingRect(self):
        return self.path.boundingRect().united(self.ends.boundingRect()).adjusted(-5, -5, 5, 5)

    def shape(self):
        stroke = QPainterPathStroker()
        stroke.setWidth(9)
        return stroke.createStroke(self.path)

    def paint(self, painter, option, widget=None):
        brick = self.scene().color('brick')
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(brick, 3.5 if self.hover else 1.8))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(self.path)
        painter.setPen(Qt.NoPen)
        painter.setBrush(brick)
        painter.drawPath(self.ends)

    def hoverEnterEvent(self, event):
        self.hover = True
        self.update()

    def hoverLeaveEvent(self, event):
        self.hover = False
        self.update()


class View(QGraphicsView):
    """Tab goes from table to table, the arrows move the chosen one, Enter opens it."""

    def __init__(self, screen, scene):
        super().__init__(scene)
        self.screen = screen
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.setFrameShape(QFrame.NoFrame)
        self.setRenderHint(QPainter.Antialiasing)
        self.setAccessibleName(T('Tables and foreign keys'))
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)

    def drawBackground(self, painter, rect):
        painter.fillRect(rect, theme.color('soft'))

    def wheelEvent(self, event):
        if event.modifiers() & Qt.ControlModifier:
            self.screen.scale(1.2 ** (event.angleDelta().y() / 120))
            event.accept()
        else:
            super().wheelEvent(event)

    def focusNextPrevChild(self, forward):
        names = list(self.screen.items)
        at = names.index(self.scene().current) + (1 if forward else -1) if self.scene().current in names else 0 if forward else len(names) - 1
        if self.hasFocus() and 0 <= at < len(names):
            self.screen.set_current(names[at])
            self.ensureVisible(self.screen.items[names[at]], 20, 20)
            return True
        self.screen.set_current(None)
        return super().focusNextPrevChild(forward)

    def keyPressEvent(self, event):
        item, key = self.screen.items.get(self.scene().current), event.key()
        step = {Qt.Key_Left: (-10, 0), Qt.Key_Right: (10, 0), Qt.Key_Up: (0, -10), Qt.Key_Down: (0, 10)}.get(key)
        if event.modifiers() & Qt.ControlModifier and key in (Qt.Key_Plus, Qt.Key_Equal, Qt.Key_Minus):
            self.screen.scale(1 / 1.2 if key == Qt.Key_Minus else 1.2)
        elif item and step:
            self.screen.move_table(item, max(0, item.x() + step[0]), max(0, item.y() + step[1]))
            self.screen.fit()
            self.ensureVisible(item, 20, 20)
        elif item and key in (Qt.Key_Return, Qt.Key_Enter):
            self.screen.app.open_table(item.table.name)
        elif item and key == Qt.Key_Escape:
            self.screen.set_current(None)
        else:
            super().keyPressEvent(event)


class Diagram(Tab):
    needs_room = True

    def __init__(self, window):
        super().__init__(window)
        self.title = T('Diagram')
        self.places = {}                                    # {table: [x, y]}, set when the user moves a table
        self.zoom, self.tables, self.items, self.relations, self.fresh = 1, [], {}, [], True
        self.scene = Scene(self)
        self.view = View(self, self.scene)
        self.empty = column(label(T('There is no table yet.')), row(button(T('Create Table'), lambda: (window.show_tab('structure'), window.tabs['structure'].table_dialog()), icon='plus'), 'stretch'), gap=10, margins=20, stretch=True)
        self.tools = toolbar(button(T('Zoom in'), lambda: self.scale(1.2), 'quiet', 'Ctrl++', icon='plus'), button(T('Zoom out'), lambda: self.scale(1 / 1.2), 'quiet', 'Ctrl+-', icon='minus'), button(T('Arrange'), self.arrange, 'quiet', icon='arrange'),
                             button(T('Print'), self.print, 'quiet', icon='print'), menu_button(T('Save'), [(T('Save as SVG'), lambda: self.save('svg')), (T('Save as PNG'), lambda: self.save('png'))], icon='save'))
        self.tools.setAccessibleName(T('Diagram'))
        self.picture_buttons = self.tools.children_
        foot = QWidget()
        foot.setObjectName('foot')
        foot.setAttribute(Qt.WA_StyledBackground)
        line = QVBoxLayout(foot)
        line.setContentsMargins(12, 6, 12, 6)
        line.addWidget(label(T('Move tables by their title, double-click opens them. Drag from a column to a column of another table to create a foreign key.'), 'hint'))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.tools)
        layout.addWidget(self.view, 1)
        layout.addWidget(self.empty, 1)
        layout.addWidget(foot)

    # ---------------------------------------------------------------- the drawing

    def refresh(self, schema=True):
        if schema:
            self.tables = analysis.model(self.app.db)
            self.draw()

    def reset(self):
        self.places, self.fresh = {}, True
        self.scene.current = None

    def state(self):
        return {name: list(at) for name, at in self.places.items()}

    def restore(self, state):
        self.places = {name: [float(at[0]), float(at[1])] for name, at in state.items()
                       if isinstance(at, (list, tuple)) and len(at) == 2 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in at)} if isinstance(state, dict) else {}

    def draw(self):
        self.scene.clear()
        automatic, self.items, self.relations = arrange(self.tables), {}, []
        for t in self.tables:
            item = self.items[t.name] = TableItem(self, t)
            item.setPos(*self.places.get(t.name, automatic[t.name]))
            self.scene.addItem(item)
        for t in self.tables:
            for k in t.links:
                if k.table in self.items:
                    self.relations.append(Relation(self.items[t.name], k, self.items[k.table]))
                    self.scene.addItem(self.relations[-1])
        self.view.setVisible(bool(self.tables))
        self.empty.setVisible(not self.tables)
        for b in self.picture_buttons:
            b.setEnabled(bool(self.tables))
        self.fit()
        self.view.viewport().update()
        if self.fresh:                                      # another database is shown from its upper left corner
            self.fresh = False
            QTimer.singleShot(0, self, lambda: [bar.setValue(0) for bar in (self.view.horizontalScrollBar(), self.view.verticalScrollBar())])

    def fit(self):
        """The drawing is as large as its tables."""
        items = self.items.values()
        self.scene.setSceneRect(0, 0, max((i.x() for i in items), default=0) + WIDTH + 60, max((i.y() + height(i.table) for i in items), default=0) + 40)

    def move_table(self, item, x, y):
        self.places[item.table.name] = [x, y]
        item.setPos(x, y)
        for r in self.relations:
            if item in (r.child, r.parent_):
                r.route()
        if self.app.session:
            self.app.session.touch()                        # the places are a part of the saved session

    def set_current(self, name):
        self.scene.current = name
        self.view.setAccessibleDescription(name or '')
        self.scene.update()

    def arrange(self):
        self.places = {}
        self.draw()

    def scale(self, factor):
        self.zoom = min(2.5, max(.3, self.zoom * factor))
        self.view.resetTransform()
        self.view.scale(self.zoom, self.zoom)

    def at(self, p):
        """(table item, column) at a point of the scene."""
        item = next((i for i in self.items.values() if i.sceneBoundingRect().contains(p)), None)
        return item, item and item.column_at(item.mapFromScene(p))

    # ---------------------------------------------------------------- a new foreign key

    def can_link(self, table):
        return not self.app.db.read_only and not re.match(r'CREATE\s+VIRTUAL', table.sql, re.I)

    def link_dialog(self, table, source, target, column):
        """table.source will refer to target.column."""
        db = self.app.db
        action = select([('', T('Refuse to delete it')), ('ON DELETE CASCADE', T('Delete the referring rows too')), ('ON DELETE SET NULL', T('Set the reference to NULL'))], '', name='onDelete')

        def create():
            key = [c.name for c in target.columns if c.pk] == [column.name]
            if not key and not db.query('SELECT 1 FROM pragma_index_list(?) l WHERE l."unique" AND NOT l.partial AND (SELECT group_concat(name) FROM pragma_index_info(l.name)) = ?', [target.name, column.name], log=False).rows:
                raise ValueError(T('{0}.{1} must be a primary key or unique.', target.name, column.name))
            new = ddl.parse(table.sql)
            for f in new.fields:
                f.original = f.name
                if f.name.lower() == source.name.lower():
                    f.fk = ddl.Reference(target.name, column.name, action.currentData())
            db.alter_table(table.name, new)
        text = label(T('{0}.{1} will refer to {2}.{3}.', table.name, source.name, target.name, column.name))
        if Dialog(self.app, T('Create foreign key'), text, field(T('When the referred row is deleted'), action), ok=T('Create'), on_ok=create).ask():
            self.app.changed(True)

    # ---------------------------------------------------------------- pictures

    def _render(self, painter, area=QRectF()):
        for item in self.items.values():
            item.set_hover(None)
        self.scene.render(painter, area, self.scene.sceneRect())

    def picture(self, kind):
        """The whole drawing as the bytes of an SVG or PNG file, in the colors of the screen."""
        size, data = self.scene.sceneRect().size().toSize(), QByteArray()
        buffer = QBuffer(data)
        buffer.open(QBuffer.WriteOnly)
        if kind == 'svg':
            target = QSvgGenerator()
            target.setOutputDevice(buffer)
            target.setSize(size)
            target.setViewBox(self.scene.sceneRect())
            target.setTitle(self.app.db.name)
            target.setResolution(96)
        else:
            sharp = min(2, 16000 / max(size.width(), size.height()))
            target = QImage(QSize(int(size.width() * sharp), int(size.height() * sharp)), QImage.Format_ARGB32_Premultiplied)
            if target.isNull():
                raise ValueError(T('The picture could not be made. Try SVG.'))
        painter = QPainter(target)
        area = QRectF(0, 0, size.width(), size.height()) if kind == 'svg' else QRectF(target.rect())
        painter.fillRect(area, theme.color('panel'))
        self._render(painter, area)
        painter.end()
        if kind == 'png':
            target.save(buffer, 'PNG')
        buffer.close()
        return data.data()

    def save(self, kind):
        path, _ = QFileDialog.getSaveFileName(self, T('Save as SVG') if kind == 'svg' else T('Save as PNG'), f'diagram.{kind}', f'{kind.upper()} (*.{kind})')
        if path:
            def run():
                write_file(path, self.picture(kind))
                self.app.toast(T('Saved to {0}.', path.replace('\\', '/').rsplit('/', 1)[-1]))
            self.app.attempt(run)

    def print(self):
        """In light colors, as large as the page allows but not larger than on the screen."""
        size = self.scene.sceneRect().size()
        printer = ask_printer(self.app, size.width() > size.height())
        if not printer:
            return
        painter, page = QPainter(printer), printer.pageRect(printer.Unit.DevicePixel)
        factor = min(page.width() / size.width(), page.height() / size.height(), printer.resolution() / 96)
        self.scene.colors = theme.LIGHT
        try:
            self._render(painter, QRectF(0, 0, size.width() * factor, size.height() * factor))
        finally:
            self.scene.colors = None
            painter.end()
