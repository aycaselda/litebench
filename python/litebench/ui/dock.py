"""The side panel: Edit Cell, Plot, SQL Log, Schema, History and Summary.

Members for the other screens: set_cell(cell), set_data(columns, rows, all), show(id), add_log(entry), refresh(), reset(), set_summary(widget),
plot (what the chart shows, plain data for project files). save_picture() saves any drawing as SVG or PNG.
"""
import atexit
import json
import math
import re
import shutil
import tempfile
from html import escape
from pathlib import Path
from xml.parsers import expat

import shiboken6
from PySide6.QtCore import QBuffer, QMimeData, QPointF, QRectF, QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QFont, QImage, QPainter, QPainterPath, QPen, QPixmap, QTextCursor
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import QAbstractItemView, QApplication, QFileDialog, QFrame, QHeaderView, QLabel, QPlainTextEdit, QSizePolicy, QToolButton, QToolTip, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget

from ..core.database import Database, text_of
from ..core.i18n import T
from ..core.sqltext import from_hex
from . import theme
from .execute import Colors, plain_name, print_text, raw_text, save_as
from .grid import image_type
from .widgets import ERRORS, Dialog, Flow, Shortcut, button, check, column, copy_text, field, label, row, scroll, select

SHOWN = 200_000                                             # longer values show only their beginning: Qt lays out every line at once
SERIES = ['brick', 'blue', 'ochre', 'leaf', 'plum']
_every = all                                                # set_data has an argument of that name


# ---------------------------------------------------------------- values

def parse_json(text):
    def no(name):
        raise ValueError(T('{0} is not allowed in JSON.', name))
    try:
        return json.loads(text, parse_constant=no)
    except RecursionError:
        raise ValueError(T('This JSON is nested too deeply.')) from None


def write_json(value, pretty=False):
    try:
        out = json.dumps(value, ensure_ascii=False, indent=2) if pretty else json.dumps(value, ensure_ascii=False, separators=(',', ':'))
        out.encode('utf-8')
        return out
    except UnicodeEncodeError:                              # half of an emoji can only be written as \ud83d
        return json.dumps(value, indent=2) if pretty else json.dumps(value, separators=(',', ':'))
    except RecursionError:
        raise ValueError(T('This JSON is nested too deeply.')) from None


def check_xml(text):
    try:
        expat.ParserCreate().Parse(text, True)
    except expat.ExpatError as e:
        raise ValueError(T('Not valid XML: ') + str(e)) from None


def format_xml(text, indent=True):
    """One element per line, or with indent=False without the spaces between elements."""
    check_xml(text)
    flat, depth, out = re.sub(r'>\s+<', '><', text).strip(), 0, []
    if not indent:
        return flat
    for line in flat.replace('><', '>\n<').split('\n'):
        if line.startswith('</'):
            depth -= 1
        out.append('  ' * max(0, depth) + line)
        if re.match(r'<[^!?/]', line) and not re.search(r'/>$|</', line) and line.endswith('>'):
            depth += 1
    return '\n'.join(out)


def mode_of(v):
    """Which editor fits a value: text, json, xml, hex or image."""
    if isinstance(v, bytes):
        return 'image' if image_type(v) else 'hex'
    if isinstance(v, str) and re.match(r'\s*[\[{]', v):
        try:
            parse_json(v)
            return 'json'
        except ValueError:
            pass                                            # only looks like JSON
    if isinstance(v, str) and re.match(r'\s*<[?!a-zA-Z]', v):
        try:
            check_xml(v)
            return 'xml'
        except ValueError:
            pass
    return 'text'


def hex_dump(data):
    """Sixteen bytes per line: position, hexadecimal, text."""
    parts = ((at, data[at:at + 16]) for at in range(0, len(data), 16))
    return '\n'.join(f"{at:08x}  {part.hex(' '):<47}  {''.join(chr(b) if 31 < b < 127 else '.' for b in part)}" for at, part in parts)


def file_name(v, mode='text'):
    """A name for a file with this value."""
    if isinstance(v, bytes):
        return 'value.' + (image_type(v) or ('pdf' if v[:4] == b'%PDF' else 'bin'))
    return 'value.' + (mode if mode in ('json', 'xml') else 'txt')


# ---------------------------------------------------------------- a value in another program

# Only kinds of files that cannot run as a program are allowed: a database from somebody else could contain anything.
CELL_TYPES = ('txt', 'json', 'xml', 'png', 'jpeg', 'gif', 'webp', 'bmp', 'pdf')
_folders = []


def write_cell(name, data):
    """Writes a value to a folder of its own that only this user can read. The folder is deleted when LiteBench ends."""
    kind = Path(name).suffix[1:].lower()
    if kind not in CELL_TYPES:
        raise ValueError(T('This kind of value cannot be opened in another program. Save it as a file instead.'))
    folder = Path(tempfile.mkdtemp(prefix='litebench-'))
    _folders.append(folder)
    path = folder / f'value.{kind}'
    path.write_bytes(data)
    return path


@atexit.register
def forget_cells():
    while _folders:
        shutil.rmtree(_folders.pop(), ignore_errors=True)   # a file may still be open in the other program


# ---------------------------------------------------------------- pictures

def save_picture(window, paint, width, height, name, kind):
    """Saves a drawing. paint(painter) draws it in width x height; kind is svg or png (twice as large, so that it stays sharp)."""
    def svg():
        buffer, out = QBuffer(), QSvgGenerator()
        buffer.open(QBuffer.WriteOnly)
        out.setOutputDevice(buffer)
        out.setSize(QSize(width, height))
        out.setViewBox(QRectF(0, 0, width, height))
        out.setTitle(name)
        draw(out)
        return bytes(buffer.data())

    def png():
        image, buffer = QImage(width * 2, height * 2, QImage.Format_ARGB32_Premultiplied), QBuffer()
        if image.isNull():
            raise ValueError(T('The picture could not be made. Try SVG.'))
        image.setDevicePixelRatio(2)
        draw(image)
        buffer.open(QBuffer.WriteOnly)
        image.save(buffer, 'PNG')
        return bytes(buffer.data())

    def draw(device):
        painter = QPainter(device)
        painter.fillRect(QRectF(0, 0, width, height), theme.color('panel'))
        paint(painter)
        painter.end()
    return save_as(window, f'{name}.{kind}', {'svg': svg, 'png': png}[kind])


def ticks(lo, hi):
    """Round axis values that enclose lo and hi."""
    if not (math.isfinite(lo) and math.isfinite(hi)):
        return [0, 1]
    if lo == hi:
        spread = max(1, abs(lo) * 1e-6)                     # 1 alone would get lost beside a very large number
        lo, hi = lo - spread, hi + spread
    raw = hi / 4 - lo / 4
    power = 10.0 ** math.floor(math.log10(raw))
    step = next((f for f in (1, 2, 5) if f * power >= raw), 10) * power
    return [i * step for i in range(math.floor(lo / step), math.ceil(hi / step) + 1)]


def short_number(v):
    if abs(v) >= 1e6 or (v and abs(v) < 1e-3):
        return re.sub(r'e([+-])0*(?=\d)', r'e\1', f'{v:.1e}')
    return (f'{v:.6f}'.rstrip('0').rstrip('.') or '0').replace('-0', '0') if abs(v) < 1e-9 else f'{v:.6f}'.rstrip('0').rstrip('.')


class Chart(QWidget):
    """Bars, lines, steps or points. Text on the X axis is spaced evenly, numbers are placed by value."""
    LEFT, RIGHT, TOP, BOTTOM = 52, 10, 12, 34

    def __init__(self, columns, rows, plot):
        super().__init__()
        self.columns, self.rows, self.plot, self.marks, self.picture, self.key = columns, rows, plot, [], None, None
        self.setFixedHeight(260)                           # Execute SQL lets it grow
        self.setMinimumWidth(240)
        self.setMouseTracking(True)
        self.setAccessibleName(T('{0} by {1}', ', '.join(plot['ys']), plot['x']))
        xi, kind = columns.index(plot['x']), plot['type']
        self.by_value = kind != 'bar' and bool(rows) and all(isinstance(r[xi], (int, float)) and math.isfinite(r[xi]) for r in rows)
        self.labels, self.series = [text_of(r[xi]) for r in rows], []
        for y in plot['ys']:
            yi = columns.index(y)
            points = [(float(r[xi]) if self.by_value else i, float(r[yi]), i) for i, r in enumerate(rows) if r[yi] is not None and math.isfinite(r[yi])]
            self.series.append((y, sorted(points, key=lambda p: p[0]) if self.by_value and kind != 'point' else points))

    def draw(self, painter, width):
        """Paints everything and returns [(rectangle, series, row)] for the explanations under the mouse."""
        kind, shape, height, marks = self.plot['type'], self.plot['shape'], self.height(), []
        L, R, B, top = self.LEFT, self.RIGHT, self.BOTTOM, self.TOP
        ys, xs = [p[1] for _, ps in self.series for p in ps], [p[0] for _, ps in self.series for p in ps]
        lo, hi = min(ys, default=math.inf), max(ys, default=-math.inf)
        lines = ticks(min(0, lo), max(0, hi)) if kind == 'bar' and ys else ticks(lo, hi)
        y0, y1, pad = lines[0], lines[-1], 0 if self.by_value else .5
        x0, x1 = min(xs, default=0) - pad, max(xs, default=0) + pad

        def X(v):
            return L + ((v - x0) / (x1 - x0) if x1 != x0 else .5) * (width - L - R)

        def Y(v):
            return height - B - (v / (y1 - y0) - y0 / (y1 - y0)) * (height - top - B)
        painter.setRenderHint(QPainter.Antialiasing)
        font = QFont(theme.FAMILY)
        font.setPixelSize(12)
        painter.setFont(font)
        for t in lines:
            painter.setPen(QPen(theme.color('line'), 1))
            painter.drawLine(QPointF(L, Y(t)), QPointF(width - R, Y(t)))
            painter.setPen(theme.color('mute'))
            painter.drawText(QRectF(0, Y(t) - 10, L - 6, 20), Qt.AlignRight | Qt.AlignVCenter, short_number(t))
        if self.by_value:
            labels = [(x0, short_number(x0), Qt.AlignLeft), ((x0 + x1) / 2, short_number((x0 + x1) / 2), Qt.AlignHCenter), (x1, short_number(x1), Qt.AlignRight)] if x1 != x0 else [(x0, short_number(x0), Qt.AlignHCenter)]
        else:
            every = math.ceil(len(self.rows) / max(1, (width - L) // 90)) or 1
            labels = [(i, self.labels[i].replace('\n', ' '), Qt.AlignHCenter) for i in range(0, len(self.rows), every) if x0 <= i <= x1]
        for x, text, side in labels:
            left = X(x) - {Qt.AlignLeft: 0, Qt.AlignHCenter: 60, Qt.AlignRight: 120}[side]
            area = QRectF(min(max(0, left), width - 120), height - B + 6, 120, 18) if side == Qt.AlignHCenter and len(labels) < 3 else QRectF(left, height - B + 6, 120, 18)
            painter.drawText(area, side | Qt.AlignVCenter, text[:11] + '…' if len(text) > 12 else text)
        slot = (width - L - R) / max(1, len(self.rows))
        group = min(40 * len(self.series), slot - 2) if slot > 4 else slot
        bar = group / max(1, len(self.series))
        for k, (_, points) in enumerate(self.series):
            color, size = theme.color(SERIES[k]), 1.5 if kind != 'point' and len(points) > 60 else 3.5
            if kind in ('line', 'step') and points:
                path = QPainterPath(QPointF(X(points[0][0]), Y(points[0][1])))
                for x, y, _ in points[1:]:
                    if kind == 'step':
                        path.lineTo(X(x), path.currentPosition().y())
                    path.lineTo(X(x), Y(y))
                painter.setBrush(Qt.NoBrush)
                painter.setPen(QPen(color, 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                painter.drawPath(path)
            painter.setPen(Qt.NoPen)
            painter.setBrush(color)
            for x, y, i in points:
                if kind == 'bar':
                    area = QRectF(X(x) - group / 2 + k * bar, min(Y(y), Y(0)), max(.5, bar), abs(Y(y) - Y(0)))
                    painter.drawRect(area)
                else:
                    area = QRectF(X(x) - size, Y(y) - size, 2 * size, 2 * size)
                    if shape == 'square':
                        painter.drawRect(area)
                    elif shape == 'circle':
                        painter.drawEllipse(area)
                marks.append((area, k, i))
        return marks

    def paintEvent(self, event):
        """The drawing is kept as a picture: with very many points painting takes a moment."""
        key = self.width(), theme.dark, self.devicePixelRatioF(), self.height()
        if key != self.key:
            self.key, self.picture = key, QPixmap(self.size() * key[2])
            self.picture.setDevicePixelRatio(key[2])
            self.picture.fill(Qt.transparent)
            painter = QPainter(self.picture)
            self.marks = self.draw(painter, self.width())
            painter.end()
        QPainter(self).drawPixmap(0, 0, self.picture)

    def explain(self, point):
        """The text for a place on the chart, or ''. The last one drawn lies on top."""
        for area, k, i in reversed(self.marks):
            if area.adjusted(-2, -2, 2, 2).contains(point):
                name, r = self.series[k][0], self.rows[i]
                return f"{self.plot['x']}: {self.labels[i]}\n{name}: {text_of(r[self.columns.index(name)])}"
        return ''

    def mouseMoveEvent(self, event):
        text = self.explain(event.position())
        if text:
            QToolTip.showText(event.globalPosition().toPoint(), f"<qt>{escape(text).replace(chr(10), '<br>')}</qt>", self)
        else:
            QToolTip.hideText()


# ---------------------------------------------------------------- lists of the panel

class LogColors(Colors):
    """A line with only a time starts a new entry, so that a statement cut in the middle of a text does not color the next one."""

    def highlightBlock(self, text):
        if re.fullmatch(r'\d\d:\d\d:\d\d', text):
            self.setFormat(0, len(text), self.format_of('comment'))
            self.setCurrentBlockState(0)
        else:
            super().highlightBlock(text)


class Names(QTreeWidget):
    """Tables and columns. text_for(table, column) is what a drag or a double-click writes."""

    def __init__(self, text_for, insert):
        super().__init__()
        self.text_for = text_for
        self.setColumnCount(2)
        self.setHeaderHidden(True)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragOnly)
        self.setExpandsOnDoubleClick(False)
        self.setIndentation(16)
        self.header().setStretchLastSection(False)
        self.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.setAccessibleName(T('Schema'))
        self.itemActivated.connect(lambda item, _: insert(self.text_of(item)))      # a double-click or Enter

    def text_of(self, item):
        return self.text_for(*item.data(0, Qt.UserRole))

    def mimeData(self, items):
        data = QMimeData()
        data.setText(', '.join(map(self.text_of, items)))
        return data


class Dock(QFrame):
    TABS = [('cell', 'Edit Cell'), ('plot', 'Plot'), ('log', 'SQL Log'), ('schema', 'Schema'), ('history', 'History'), ('summary', 'Summary')]

    def __init__(self, window):
        super().__init__()
        self.app, self.prefs = window, window.prefs
        self.current, self.cell, self.data = 'cell', None, ([], [], None)
        self.mode, self.wrap, self.pretty = 'auto', True, True
        self.plot = {'x': '', 'ys': [], 'type': 'bar', 'shape': 'circle'}
        self.log_filter, self.insert_as, self.unfolded, self.summary, self.log_view, self.stale = 'all', 'name', set(), None, None, True
        self.bar = QWidget()                                # stands at the right edge of the window, also while the panel is closed
        self.bar.setObjectName('dockTabs')
        self.bar.setAttribute(Qt.WA_StyledBackground)
        self.bar.setAccessibleName(T('Side panel'))
        tabs = QVBoxLayout(self.bar)
        tabs.setContentsMargins(6, 12, 0, 0)
        tabs.setSpacing(2)
        self.tabs = {}
        short = dict(cell=T('Cell'), plot=T('Plot'), log=T('Log'), schema=T('Schema'), history=T('History'), summary=T('Summary'))
        icons = dict(cell='cell', plot='chart', log='log', schema='structure', history='history', summary='summary')
        for name, text in self.TABS:
            b = self.tabs[name] = QToolButton()
            b.setText(short[name])
            b.setAccessibleName(T(text))
            b.setToolTip(T(text) if T(text) != short[name] else '')
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.StrongFocus)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.clicked.connect(lambda *_, name=name: self.toggle(name))
            theme.set_icon(b, icons[name], 'mute', 18)
            tabs.addWidget(b)
        tabs.addStretch(1)
        self.bar.setFixedWidth(max(66, max(b.fontMetrics().horizontalAdvance(b.text()) for b in self.tabs.values()) + 16))
        self.heading = label('', 'h3', wrap=False)
        self.close_button = button('', lambda: window.show_panel(False), 'plain', T('Close the side panel'), 'closePanel', 'close')
        self.body = column(gap=10, margins=12)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(row(self.heading, 'stretch', self.close_button, margins=(12, 8, 6, 0)))
        layout.addWidget(scroll(self.body), 1)
        self.mark()

    # ---------------------------------------------------------------- what the other screens call

    def show(self, name=None):
        """Opens a tab of the panel, and the panel itself. Without a name it is the show() of every widget."""
        if name is None:
            super().show()
            return
        self.current = name
        self.mark()
        if not self.prefs['sidePanel']:
            self.app.show_panel(True)
        self._draw()

    def toggle(self, name):
        """A click at the edge: opens that page, or closes the panel when it is already there."""
        if self.prefs['sidePanel'] and self.current == name:
            self.app.show_panel(False)
        else:
            self.show(name)

    def set_cell(self, cell):
        """cell: None, or an object or dictionary with value, label and apply (None for a value that cannot be changed)"""
        self.cell = cell if cell is None or isinstance(cell, dict) else {k: getattr(cell, k) for k in ('value', 'label', 'apply')}
        if self.current == 'cell':
            self._draw()

    def set_data(self, columns, rows, all=None):
        """What Plot draws: the rows of the visible grid. all() reads every row, for "Plot all rows"."""
        self.data = list(columns), rows, all
        if self.current == 'plot':
            self._draw()

    def set_summary(self, widget):
        """The content of the tab Summary; None shows how to open one. The caller keeps the widget and fills it."""
        old, self.summary = self.summary, widget
        if old is not None and old is not widget and shiboken6.isValid(old):
            old.hide()
            old.setParent(None)
        if self.current == 'summary':
            self._draw()

    def refresh(self):
        """After every change of the database, and when the theme or the preferences changed."""
        if self.current in ('plot', 'schema', 'history') or (self.current == 'summary' and self.summary is None):
            self._draw()
        elif self.current == 'log' and self.log_view:
            self.log_view.colors_.rehighlight()

    def reset(self):
        """Another database was opened."""
        self.cell, self.data, self.unfolded = None, ([], [], None), set()
        self._draw()

    # ---------------------------------------------------------------- building a tab

    def mark(self):
        for n, b in self.tabs.items():
            b.setChecked(n == self.current and self.prefs['sidePanel'])
            theme.set_icon(b, b.property('iconName'), 'brick' if b.isChecked() else 'mute', 18)
        self.heading.setText(T(dict(self.TABS)[self.current]))

    def showEvent(self, event):
        super().showEvent(event)
        if self.stale:
            self._draw()

    def _draw(self):
        """Builds the open tab again. A hidden panel waits until it is shown. The keyboard stays where it was."""
        self.stale = not self.isVisible()
        if self.stale:
            return
        focus, layout = QApplication.focusWidget(), self.body.layout()
        name = focus.objectName() if focus is not None and self.body.isAncestorOf(focus) else ''
        self.log_view = None
        while layout.count():
            w = layout.takeAt(0).widget()
            if w is None:
                continue
            w.hide()
            if w is self.summary:
                w.setParent(None)
            else:
                w.deleteLater()
                w.setObjectName('')
        parts = {'cell': self._cell, 'plot': self._plot, 'log': self._log, 'schema': self._schema, 'history': self._history, 'summary': self._summary}[self.current]()
        fills = False
        for part in filter(None, parts):
            grows = part.sizePolicy().verticalPolicy() == QSizePolicy.Expanding
            layout.addWidget(part, 1 if grows else 0)
            part.show()
            fills = fills or grows
        if not fills:
            layout.addStretch(1)
        if name:
            again = next((w for part in filter(None, parts) for w in [part, *part.findChildren(QWidget)] if w.objectName() == name), None)
            if again and again.isEnabled():
                again.setFocus()

    def _again(self, name, value):
        setattr(self, name, value)
        self._draw()

    @staticmethod
    def _fill(widget, height=150):
        widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        widget.setMinimumHeight(height)
        return widget

    # ---------------------------------------------------------------- Edit Cell

    def _shown_text(self, v, mode):
        """(text of the field, problem) for a value"""
        if v is None or mode == 'sql':
            return '', ''
        text = v.decode('utf-8', 'replace') if isinstance(v, bytes) else text_of(v)
        try:
            if mode in ('hex', 'image'):
                return (v if isinstance(v, bytes) else text.encode('utf-8', 'surrogatepass')).hex(' ').upper(), ''
            if mode == 'json' and self.pretty:
                return write_json(parse_json(text), True), ''
            if mode == 'xml' and self.pretty:
                return format_xml(text), ''
        except ValueError as e:
            return text, str(e)
        return text, ''

    def _read(self, text, mode, v):
        """The value that the text of the field stands for."""
        if mode in ('hex', 'image'):
            return from_hex(text)
        if mode == 'json':
            return write_json(parse_json(text))
        if mode == 'xml':
            return format_xml(text, False)
        if mode == 'sql':
            try:
                with self.app.working():
                    rows = self.app.db.query(f'SELECT {text}', limit=1, who='user').rows
            except ERRORS:
                if self.app.stopped:
                    raise ValueError(T('The query was stopped.')) from None
                raise
            if not rows:
                raise ValueError(T('The expression gives no value.'))
            return rows[0][0]
        if isinstance(v, str) and '\r\n' in v and not re.search(r'(?<!\r)\n', v):
            return text.replace('\n', '\r\n')               # Qt shows only \n; the line ends of Windows are put back
        return text

    def _cell(self):
        c = self.cell
        if not c:
            return [label(T('Select a cell to see its full value here.'), 'hint')]
        v, apply, app = c['value'], c['apply'], self.app
        kind = 'NULL' if v is None else 'BLOB' if isinstance(v, bytes) else 'INTEGER' if isinstance(v, int) else 'REAL' if isinstance(v, float) else 'TEXT'
        size = T('{0} bytes', f'{len(v):,}') if kind == 'BLOB' else T('{0} characters', f'{len(v):,}') if kind == 'TEXT' else ''
        fits = mode_of(v)
        mode = fits if self.mode == 'auto' else self.mode
        whole, problem = self._shown_text(v, mode)
        cut = len(whole) > SHOWN
        edit = QPlainTextEdit()
        edit.setObjectName('cellText')
        edit.setAccessibleName(T('Cell value'))
        edit.setReadOnly(not apply or cut)
        endless = re.search(r'\S{20000}', whole[:SHOWN])     # Qt needs seconds to wrap such a word (base64, for example)
        edit.setLineWrapMode(QPlainTextEdit.WidgetWidth if self.wrap and not endless else QPlainTextEdit.NoWrap)
        edit.setTabChangesFocus(not apply)
        edit.setPlaceholderText(T("An SQL expression, for example: upper('abc') or 2 * 21") if mode == 'sql' else self.prefs['nullText'] if v is None else '')
        if mode != 'text':
            edit.setFont(theme.mono(13))
        edit.setPlainText(whole[:SHOWN])

        def save(value):
            app.attempt(lambda: apply(value()))

        def load():
            path, _ = QFileDialog.getOpenFileName(app, T('Load file'))
            if path:
                def read():
                    data = Path(path).read_bytes()
                    return data.decode('utf-8-sig') if re.search(r'\.(txt|json|xml|csv|sql|md|html?)$', path, re.I) else data
                save(read)

        def current():
            return whole if cut else raw_text(edit)
        toggles = [('cellWrap', T('Wrap'), 'wrap')] + ([('cellPretty', T('Pretty'), 'pretty')] if mode in ('json', 'xml') else [])
        buttons = []
        for name, text, member in toggles:
            b = button(text, lambda member=member: self._again(member, not getattr(self, member)), name=name, checkable=True)
            b.setChecked(getattr(self, member))
            buttons.append(b)
        modes = [('auto', T('Automatic ({0})', fits)), ('text', T('Text')), ('json', 'JSON'), ('xml', 'XML'), ('hex', T('Binary (hex)')), ('image', T('Picture')), ('sql', T('SQL expression'))]
        choice = select(modes, self.mode, lambda m: self._again('mode', m), name='cellMode')
        choice.setAccessibleName(T('Mode'))
        data = v if isinstance(v, bytes) else b'' if v is None else text_of(v).encode('utf-8', 'surrogatepass')
        if apply and not cut:
            Shortcut(edit, ['Ctrl+Return', 'Ctrl+Enter'], lambda: save(lambda: self._read(raw_text(edit), mode, v)))
        actions = Flow(None if cut else button(T('Apply'), lambda: save(lambda: self._read(raw_text(edit), mode, v)), 'primary', tip='Ctrl+Enter', name='cellApply'),
                       button(T('Set NULL'), lambda: save(lambda: None), name='cellNull'), button(T('Load file'), load, name='cellLoad')) if apply else label(T('This value is read-only.'), 'hint')
        more = None if v is None else Flow(
            button(T('Save value as file'), lambda: save_as(app, file_name(v, mode), data), name='cellSave'), button(T('Copy'), lambda: copy_text(app, current()), name='cellCopy'),
            button(T('Copy hex and text'), lambda: copy_text(app, hex_dump(data)), name='cellDump') if mode == 'hex' else None,
            button(T('Open in another program'), lambda: self.open_cell(c, file_name(v, mode), data), name='cellOpen'), button(T('Print'), lambda: print_text(app, c['label'], current()), name='cellPrint'))
        return [column(label(c['label'], 'h3'), label(', '.join(filter(None, [kind, size])), 'hint'), gap=2), Flow(choice, *buttons),
                self._image(v) if isinstance(v, bytes) else None, label(problem, 'error') if problem else None, self._fill(edit),
                label(T('Only the beginning is shown. Save the value as a file to see all of it.'), 'hint') if cut else None,
                self._ascii(v) if isinstance(v, bytes) and mode == 'hex' else None, actions, more]

    @staticmethod
    def _ascii(data):
        """The bytes that are letters, as a help for reading."""
        out = QPlainTextEdit(''.join(chr(b) if 31 < b < 127 else '·' for b in data[:2000]))
        out.setReadOnly(True)
        out.setFont(theme.mono(13))
        out.setFixedHeight(76)
        out.setTabChangesFocus(True)
        out.setAccessibleName(T('Text'))
        return out

    @staticmethod
    def _image(data):
        image = QImage.fromData(data) if image_type(data) else QImage()
        if image.isNull():
            return None
        size = image.size().scaled(QSize(270, 200), Qt.KeepAspectRatio)
        if image.width() <= size.width():                   # small pictures grow to 96 pixels at most and stay sharp
            size = image.size().scaled(QSize(max(96, image.width()), 200), Qt.KeepAspectRatio)
        out = QLabel()
        out.setPixmap(QPixmap.fromImage(image.scaled(size, Qt.KeepAspectRatio, Qt.FastTransformation if image.width() < size.width() else Qt.SmoothTransformation)))
        out.setAccessibleName(T('Picture stored in this cell'))
        return out

    def open_cell(self, cell, name, data):
        """Opens a value in the program that the system uses for this kind of file. A change saved there can be taken over."""
        app, made = self.app, []

        def run():
            path = write_cell(name, data)
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                raise ValueError(T('No program was found for this kind of file.'))
            made.append(path)
        if not app.attempt(run):
            return
        if not cell['apply']:
            app.toast(T('The value was opened in another program. It is read-only here.'))
            return

        def take():
            changed = made[0].read_bytes()
            if changed != data:
                cell['apply'](changed if isinstance(cell['value'], bytes) else changed.decode('utf-8-sig'))
        Dialog(app, T('Opened in another program'), label(T('Change the value there and save it there. Then come back and take over the change.')), ok=T('Use the changed value'), on_ok=take).ask()

    # ---------------------------------------------------------------- Plot

    def _plot(self):
        (columns, rows, all), P = self.data, self.plot
        numeric = [n for i, n in enumerate(columns) if columns.index(n) == i and any(r[i] is not None for r in rows) and _every(r[i] is None or isinstance(r[i], (int, float)) for r in rows)]
        if not numeric:
            return [label(T('Open a table or run a query that has a number column to plot it.'), 'hint')]
        if P['x'] not in columns:
            P['x'] = columns[0]
        P['ys'] = [y for y in P['ys'] if y in numeric][:len(SERIES)] or [next((n for n in numeric if n != P['x']), numeric[0])]

        def set_(key):
            def change(value):
                P[key] = value
                self._draw()
            return change

        def toggle(name, on):
            P['ys'] = ([*P['ys'], name][-len(SERIES):]) if on else [y for y in P['ys'] if y != name]
            self._draw()
        boxes = []
        for i, n in enumerate(numeric):
            c = check(n.replace('&', '&&'), n in P['ys'], lambda on, n=n: toggle(n, on))
            c.setObjectName(f'plotY{i}')
            c.setMaximumWidth(270)
            if n in P['ys']:                                # the tick has the color of the series
                color = theme.colors[SERIES[P['ys'].index(n)]]
                c.setStyleSheet(f'QCheckBox::indicator:checked {{ background: {color}; border-color: {color}; }}')
            boxes.append(c)
        chart = self.chart = Chart(columns, rows, dict(P))

        def every():
            with self.app.working():
                found = all()
            self.set_data(columns, found)

        def save(kind):
            save_picture(self.app, lambda painter: chart.draw(painter, chart.width()), chart.width(), chart.height(), 'plot', kind)

        def choice(options, key, name):
            out = select(options, P[key], set_(key), name=name)
            out.setMaximumWidth(150)
            return out
        names = [(n, n) for n in dict.fromkeys(columns)]
        return [Flow(field(T('X axis'), choice(names, 'x', 'plotX')), field(T('Type'), choice([('bar', T('Bars')), ('line', T('Line')), ('step', T('Steps')), ('point', T('Points'))], 'type', 'plotType')),
                     None if P['type'] == 'bar' else field(T('Points'), choice([('circle', T('Circles')), ('square', T('Squares')), ('none', T('None'))], 'shape', 'plotShape')), gap=10),
                column(label(T('Y axis (up to five)'), 'label'), Flow(*boxes, gap=12), gap=2), chart, label(T('Shows {0} rows.', f'{len(rows):,}'), 'hint'),
                Flow(button(T('Plot all rows'), lambda: self.app.attempt(every), name='plotAll') if all else None, button(T('Save as PNG'), lambda: save('png'), name='plotPng'), button(T('Save as SVG'), lambda: save('svg'), name='plotSvg'))]

    # ---------------------------------------------------------------- SQL Log

    def _wanted(self, entry):
        return self.log_filter in ('all', entry.who)

    @staticmethod
    def _entry(entry):
        return f'{entry.time:%H:%M:%S}\n{entry.sql}\n\n'

    def _log(self):
        db = self.app.db
        view = QPlainTextEdit(''.join(self._entry(e) for e in reversed(db.log) if self._wanted(e)))
        view.setReadOnly(True)
        view.setFont(theme.mono(12))
        view.setTabChangesFocus(True)
        view.setAccessibleName(T('SQL Log'))
        view.colors_ = LogColors(view.document(), self.prefs)
        view.count = len(db.log)
        self.log_view = view

        def clear():
            db.log.clear()
            self._draw()

        def text():
            return '\n'.join(f'-- {e.time.isoformat()} {e.who}\n{e.sql};\n' for e in db.log)
        choice = select([('all', T('All SQL')), ('user', T('Typed by you')), ('app', T('Sent by LiteBench')), ('error', T('Errors'))], self.log_filter, lambda f: self._again('log_filter', f), name='logFilter')
        choice.setAccessibleName(T('Show'))
        return [Flow(choice, button(T('Clear'), clear, name='logClear'), button(T('Save'), lambda: save_as(self.app, 'log.sql', text), name='logSave')), self._fill(view)]

    def add_log(self, entry):
        """The newest entry stands on top."""
        view = self.log_view
        if view is None or not self._wanted(entry):
            return
        view.count += 1
        if view.count > 1000:                               # the database keeps the last 500
            self._draw()
            return
        cursor = QTextCursor(view.document())
        cursor.insertText(self._entry(entry))

    # ---------------------------------------------------------------- Schema

    def _name_text(self, table, name):
        """What a table (name None) or a column writes into the SQL editor."""
        db, t = self.app.db, Database.table(table)
        if self.insert_as in ('select', 'insert'):
            names = [plain_name(n) for n in ([name] if name else [c.name for c in db.describe(table).columns if not c.generated])]
            if self.insert_as == 'select':
                return f"SELECT {', '.join(names)}\nFROM {t};\n"
            return f"INSERT INTO {t} ({', '.join(names)})\nVALUES ({', '.join('?' * len(names))});\n"
        schema, short = Database.split(table)
        full = ('' if schema == 'main' else plain_name(schema) + '.') + plain_name(short)
        return full if not name else f'{full}.{plain_name(name)}' if self.insert_as == 'full' else plain_name(name)

    def _insert(self, text):
        if self.app.tab is not self.app.tabs['execute']:
            self.app.show_tab('execute')
        self.app.tabs['execute'].insert(text)

    def _schema(self):
        db, tree = self.app.db, Names(self._name_text, self._insert)
        tree.setObjectName('schemaNames')

        def fill(item):
            table = item.data(0, Qt.UserRole)[0]
            self.unfolded.add(table)
            if item.childCount():
                return
            try:
                columns = db.describe(table).columns
            except ERRORS:
                columns = []                                # a broken view
            for c in columns:
                child = QTreeWidgetItem(item, [c.name, c.type])
                child.setData(0, Qt.UserRole, (table, c.name))
                child.setForeground(1, theme.color('mute'))
        for t in db.table_names():
            item = QTreeWidgetItem(tree, [Database.label(t), ''])
            item.setData(0, Qt.UserRole, (t, None))
            item.setChildIndicatorPolicy(QTreeWidgetItem.ShowIndicator)
            if t in self.unfolded:
                fill(item)
                item.setExpanded(True)
        tree.itemExpanded.connect(fill)
        tree.itemCollapsed.connect(lambda item: self.unfolded.discard(item.data(0, Qt.UserRole)[0]))
        how = select([('name', T('Name')), ('full', T('table.column')), ('select', T('SELECT statement')), ('insert', T('INSERT statement'))], self.insert_as, lambda v: setattr(self, 'insert_as', v), name='insertAs')
        return [field(T('Double-click or drag inserts'), how), self._fill(tree)]

    # ---------------------------------------------------------------- History

    def _history(self):
        db, app = self.app.db, self.app

        def b(text, fn, enabled):
            out = button(text, fn)
            out.setEnabled(bool(enabled))
            return out

        def review():
            app.show_tab('tools')
            if hasattr(app.tabs['tools'], 'open'):
                app.tabs['tools'].open('review')
        top = Flow(b(T('Undo'), app.undo, db.steps), b(T('Redo'), app.redo, db.undone), b(T('Review Changes'), review, db.pending))
        if not db.steps and not db.undone and not db.merged:
            return [top, label(T('All changes are written in memory. Save the file to keep them.') if db.unsaved else T('Nothing has been changed since the last Write Changes.'), 'hint')]
        tree = QTreeWidget()
        tree.setObjectName('historySteps')
        tree.setAccessibleName(T('History'))
        tree.setColumnCount(2)
        tree.setHeaderHidden(True)
        tree.setRootIsDecorated(False)
        tree.header().setStretchLastSection(False)
        tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)

        def add(text, when, go):
            item = QTreeWidgetItem(tree, [text.replace('\n', ' '), when])
            item.setToolTip(0, f'<qt>{escape(text)}</qt>')
            item.setForeground(1, theme.color('mute'))
            item.setData(0, Qt.UserRole, go)
            return item
        for i, s in enumerate(db.undone):                   # the last one undone is the next to come back
            add(s.label, T('undone'), ('redo', len(db.undone) - i)).setForeground(0, theme.color('mute'))
        for i, s in reversed(list(enumerate(db.steps))):
            item = add(s.label, f'{s.time:%H:%M:%S}', ('undo', len(db.steps) - 1 - i))
            if i == len(db.steps) - 1:
                font = QFont(tree.font())
                font.setBold(True)
                item.setFont(0, font)
                tree.setCurrentItem(item)
        if db.merged:
            add(T('Older steps can only be reverted together.'), '', None).setFlags(Qt.ItemIsEnabled)

        def go(item, _=0):
            kind, n = item.data(0, Qt.UserRole) or (None, 0)
            if n and self.app.db is db and tree.isVisible():        # the second click of a double-click meets a tree that is gone
                getattr(app, kind)(n)
        tree.itemClicked.connect(go)
        Shortcut(tree, ['Return', 'Enter'], lambda: tree.currentItem() and go(tree.currentItem()))
        return [top, label(T('Click a step to go back to that point.'), 'hint'), self._fill(tree)]

    # ---------------------------------------------------------------- Summary

    def _summary(self):
        if self.summary is not None and shiboken6.isValid(self.summary):
            return [self.summary]
        browse = self.app.tab is not None and self.app.tab is self.app.tabs['browse']
        return [label(T('Press the small chart in a column title to see what the column contains.') if browse else T('Open a table in Browse Data to see what its columns contain.'), 'hint')]
