"""The window of the program: black bar, menu on the left, side panel and status line; opening, saving and encrypting files.

The other screens talk to it through these members: db, prefs, attempt(), toast(), changed(), show_tab(), open_table(), replace(),
working() for long queries, dock for the side panel, and tabs['browse'] and the like for each other.
"""
import contextlib
import importlib
import os
import re
import sys
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QEventLoop, QObject, QPoint, QProcess, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication, QFileDialog, QHBoxLayout, QLineEdit, QPlainTextEdit, QSpinBox, QSplitter, QStackedWidget, QTextEdit, QToolButton, QVBoxLayout, QWidget

from ..core import cipher, i18n
from ..core.database import Database
from ..core.i18n import DATA, T
from . import prefs as preferences
from . import theme
from .prefs import Prefs, write_file
from .widgets import ERRORS, Dialog, Toast, ask, button, column, confirm, field, label, later, line_edit, menu_button, plain_table, row, scroll, select, set_kind

DATABASES = '*.db *.sqlite *.sqlite3 *.db3 *.s3db *.sl3'


class Tab(QWidget):
    """A tab of the program. id and title are set by each class; needs_room hides the side panel, takes_focus: it puts the
    focus somewhere itself when it is shown."""
    id, title, needs_room, takes_focus = '', '', False, False

    def __init__(self, window):
        super().__init__()
        self.app = window

    def refresh(self, schema=True):
        """Shows the current state. Called when the tab is opened and after every change; schema: tables may have changed too."""

    def reset(self):
        """Another database was opened."""

    def state(self):
        """What a project file and the saved session remember (plain data for JSON)."""
        return None

    def restore(self, state):
        pass


class Header(QWidget):
    """The black bar is the title bar: it moves the window and holds the window buttons."""

    def __init__(self, window):
        super().__init__(window)
        self.setObjectName('header')
        self.setAttribute(Qt.WA_StyledBackground)
        self.setFixedHeight(50)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.window().windowHandle():
            self.window().windowHandle().startSystemMove()

    def mouseDoubleClickEvent(self, event):
        self.window().toggle_maximized()


class Quiet(QObject):
    """While a query runs the window stays alive, but takes no input except for the Stop button."""

    def __init__(self, allowed):
        super().__init__()
        self.allowed = allowed

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick, QEvent.KeyPress, QEvent.KeyRelease, QEvent.ShortcutOverride, QEvent.Shortcut, QEvent.Wheel, QEvent.Drop, QEvent.Close):
            return watched is not self.allowed and not (isinstance(watched, QObject) and watched.isWindowType() and event.type() != QEvent.Close)
        return False


class Window(QWidget):
    TABS = [('home', 'Home'), ('structure', 'Structure'), ('browse', 'Browse'), ('execute', 'Execute'), ('diagram', 'Diagram'), ('steps', 'Steps'), ('pragmas', 'Pragmas'), ('tools', 'Tools')]

    def __init__(self, files=()):
        super().__init__()
        self.setObjectName('root')
        self.prefs = Prefs()
        self.path = None                                    # the file that Write Changes writes to
        self.password, self.cipher = '', cipher.VERSIONS[4]
        self.running, self.stopped, self.restarting, self.tab = False, False, False, None
        self.toasts = []
        self.db = None
        self.session = self._optional('session', 'SessionKeeper')
        restored = self.session.restore() if self.session else None
        if restored:
            self.db = restored
        else:
            self.db = self.sample()
            self.prefs.set_up(self, self.db)
        self._frame()
        self._build()
        self._keys()
        self.setAcceptDrops(True)
        self._attached()
        self.show_tab('home')
        self.view.setFocus()
        QApplication.instance().styleHints().colorSchemeChanged.connect(lambda *_: self.prefs['theme'] or self._theme_changed())
        if self.session:
            self.session.show_notice(bool(restored))
        for f in files:
            later(self, lambda f=f: self.open_any(f))
        welcome = self._module('welcome')
        if welcome and not files:
            later(self, lambda: welcome.maybe_show(self, bool(restored)), 300)

    # ---------------------------------------------------------------- building the window

    @staticmethod
    def _module(name):
        try:
            return importlib.import_module(f'litebench.ui.{name}')
        except ModuleNotFoundError as e:
            if e.name != f'litebench.ui.{name}':
                raise
            return None

    def _optional(self, module, cls):
        found = self._module(module)
        return getattr(found, cls)(self) if found else None

    def _frame(self):
        """No frame of Windows, but its shadow, snapping and resizing. Needs Qt 6.9; older versions show the normal frame."""
        self.own_buttons = hasattr(Qt, 'ExpandedClientAreaHint') and sys.platform == 'win32'
        if self.own_buttons:
            self.setWindowFlags(Qt.Window | Qt.CustomizeWindowHint | Qt.ExpandedClientAreaHint | Qt.NoTitleBarBackgroundHint)
            self.setAttribute(Qt.WA_ContentsMarginsRespectsSafeArea, False)
        self.setMinimumSize(1060, 540)
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1360, screen.width() - 40), min(860, screen.height() - 40))

    def _build(self):
        w = self
        self.header = Header(self)
        logo = label('LiteBench', wrap=False)
        logo.setObjectName('logo')
        logo.setMinimumWidth(100)
        self.file_name = label('', wrap=False)
        self.search = button('', self.open_palette, name='search')
        self.search.setAccessibleName(T('Search commands'))
        self.database_menu = menu_button(T('Database'), self._database_menu, '')
        files = self._module('files')
        imports = [(T('CSV, Excel or JSON file'), lambda: files.import_table(w)), (T('Rows from clipboard'), lambda: files.import_clipboard(w)), (T('SQL file'), lambda: files.import_sql(w))] if files else []
        exports = [(T('Database file (.db)'), self.export_database)] + ([(T('Database as SQL'), lambda: files.export_sql(w)), (T('Tables as CSV'), lambda: files.export_tables(w, 'csv')), (T('Tables as Excel'), lambda: files.export_tables(w, 'xlsx')), (T('Tables as JSON'), lambda: files.export_tables(w, 'json'))] if files else [])
        self.undo_button = button('', self.undo, name='undo')
        self.redo_button = button('', self.redo, name='redo')
        self.revert_button = button(T('Revert Changes'), self.revert, name='revert')
        self.write_button = button(T('Write Changes'), self.write, name='write', tip='Ctrl+S')
        self.theme_button = button('', self.toggle_theme, name='theme')
        self.panel_button = button('', lambda: self.show_panel(not self.prefs['sidePanel']), name='panel', tip=T('Show or hide the side panel'))
        self.undo_button.setAccessibleName(T('Undo'))
        self.redo_button.setAccessibleName(T('Redo'))
        self.panel_button.setAccessibleName(T('Side panel'))
        bar = QHBoxLayout(self.header)
        bar.setContentsMargins(16, 0, 0 if self.own_buttons else 12, 0)
        bar.setSpacing(2)
        for item in (logo, 10, self.file_name, 'stretch', self.search, 6, self.database_menu, button(T('Open'), self.open_dialog, name='open'), menu_button(T('Import'), imports, ''), menu_button(T('Export'), exports, ''),
                     16, self.undo_button, self.redo_button, self.revert_button, self.write_button, 14, self.theme_button, self.panel_button):
            if item == 'stretch':
                bar.addStretch(1)
            elif isinstance(item, int):
                bar.addSpacing(item)
            else:
                bar.addWidget(item)
                if isinstance(item, QToolButton):           # a menu without its whole name helps nobody
                    item.ensurePolished()
                    item.setMinimumWidth(item.sizeHint().width())
        if self.own_buttons:
            bar.addSpacing(8)
            self.window_buttons = [button('', fn, 'window', tip, name) for fn, tip, name in ((self.showMinimized, T('Minimize'), 'minimizeWindow'), (self.toggle_maximized, T('Maximize'), 'maximizeWindow'), (self.close, T('Close'), 'closeWindow'))]
            for b in self.window_buttons:
                b.setFocusPolicy(Qt.NoFocus)
                bar.addWidget(b)

        self.view = QStackedWidget()
        self.view.setObjectName('view')
        self.tabs = {}
        for name, cls in self.TABS:
            module = self._module(name)
            page = getattr(module, cls)(self) if module else Tab(self)
            page.id = name
            self.tabs[name] = page
            self.view.addWidget(page)
        self._rail()

        self.dock = importlib.import_module('litebench.ui.dock').Dock(self)
        self.dock.setObjectName('dock')
        self.body = QSplitter()
        self.body.setObjectName('body')
        self.body.addWidget(self.view)
        self.body.addWidget(self.dock)
        self.body.setHandleWidth(10)
        self.body.setSizes([1000, 330])
        self.body.setStretchFactor(0, 1)
        self.body.setStretchFactor(1, 0)
        self.body.setCollapsible(0, False)
        self.dock.setMinimumWidth(330)

        footer = QWidget()
        footer.setObjectName('footer')
        footer.setAttribute(Qt.WA_StyledBackground)
        self.state_label = label('', wrap=False)
        self.state_label.setObjectName('state')
        self.facts = label('', wrap=False)
        self.busy_label = label(T('Running …'), wrap=False)
        self.stop_button = button(T('Stop'), self.stop, 'danger', name='stop')
        line = QHBoxLayout(footer)
        line.setContentsMargins(14, 4, 14, 5)
        for item in (self.state_label, self.busy_label, self.stop_button):
            line.addWidget(item)
        line.addStretch(1)
        line.addWidget(self.facts)
        self.busy_label.hide()
        self.stop_button.hide()

        middle = QWidget()
        around = QHBoxLayout(middle)
        around.setContentsMargins(0, 0, 0, 0)
        around.setSpacing(0)
        around.addWidget(self.tab_bar)
        around.addWidget(column(self.body, margins=(0, 12, 0, 0)), 1)
        around.addWidget(self.dock.bar)
        around.addSpacing(8)
        self.notices = QVBoxLayout()                        # the session notice stands here
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.header)
        layout.addLayout(self.notices)
        layout.addWidget(middle, 1)
        layout.addWidget(footer)
        self._icons()

    def _rail(self):
        """The menu on the left. The pages of Tools stand in it like the tabs, because most of them are what the original program lacks."""
        tools, self.tab_buttons = self.tabs['tools'], {}
        icons = dict(home='home', structure='structure', browse='table', execute='sql', diagram='diagram', steps='steps', pragmas='settings')

        def entry(name):
            if name in tools.buttons:
                b = tools.buttons[name]
                theme.set_icon(b, {'search': 'search'}.get(name, name))
            else:
                b = self.tab_buttons[name] = button(self.tabs[name].title, lambda: self.show_tab(name), 'nav', name=f'tab-{name}', checkable=True)
                theme.set_icon(b, icons[name])
            b.whole = b.accessibleName()
            return b
        groups = [('', ['home']), (T('Data'), ['structure', 'browse', 'execute', 'diagram']), (T('Check'), ['review', 'quality', 'search', 'compare']), (T('Learn SQL'), ['steps', 'practice']),
                  (T('More'), ['builder', 'samples', 'docs', 'functions', 'pragmas'])]
        parts, self.rail_titles = [], []
        for title, names in groups:
            if title:
                self.rail_titles.append(label(title, wrap=False))
                parts += [6, self.rail_titles[-1]]
            parts += [entry(n) for n in names if n in self.tabs or n in tools.buttons]
        inside = QWidget()
        inside.setObjectName('railList')
        lines = QVBoxLayout(inside)
        lines.setContentsMargins(8, 12, 8, 8)
        lines.setSpacing(1)
        for p in parts:
            lines.addSpacing(p) if isinstance(p, int) else lines.addWidget(p)
        lines.addStretch(1)
        self.rail_button = button('', lambda: self.show_rail(not self.prefs['rail']), 'nav', name='railSize')
        self.tab_bar = QWidget()
        self.tab_bar.setObjectName('rail')
        self.tab_bar.setAttribute(Qt.WA_StyledBackground)
        self.tab_bar.setAccessibleName(T('Menu'))
        self.rail_area = scroll(inside)
        self.rail_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        whole = QVBoxLayout(self.tab_bar)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.setSpacing(0)
        whole.addWidget(self.rail_area, 1)
        whole.addWidget(row(self.rail_button, margins=(8, 2, 8, 2)))
        self.show_rail(self.prefs['rail'])

    def show_rail(self, large):
        """Icons with their names, or only the icons."""
        if large != self.prefs['rail']:
            self.prefs['rail'] = large
            self.prefs.save()
        set_kind(self.tab_bar, small=not large)
        for t in self.rail_titles:
            t.setText(t.text() if large else '')
            t.setVisible(large)
        everything = [*self.tab_buttons.values(), *self.tabs['tools'].buttons.values()]
        for b in everything:
            b.setText(b.whole if large else '')
            b.setToolTip('' if large else b.whole)
            theme.set_icon(b, b.property('iconName'), b.property('iconTint'))
            set_kind(b)
        self.rail_button.setText(T('Smaller menu') if large else '')
        self.rail_button.setToolTip('' if large else T('Larger menu'))
        self.rail_button.setAccessibleName(T('Smaller menu') if large else T('Larger menu'))
        theme.set_icon(self.rail_button, 'left' if large else 'right', 'mute')
        set_kind(self.rail_button)
        self.tab_bar.setFixedWidth(max(180, max(b.fontMetrics().horizontalAdvance(b.whole) for b in everything) + 88) if large else 58)

    def mark_rail(self):
        tools = self.tabs['tools']
        for n, b in [*self.tab_buttons.items(), *tools.buttons.items()]:
            on = tools.current == n if self.tab is tools and n in tools.buttons else self.tab is self.tabs.get(n)
            b.setChecked(on)
            theme.set_icon(b, b.property('iconName'), 'brick' if on else 'ink')

    def _database_menu(self):
        def screen(module, fn, *args):
            found = self._module(module)
            return (lambda: getattr(found, fn)(self, *args)) if found else None
        items = [(T('New database'), screen('templates', 'dialog') or (lambda: self.replace(Database))), (T('Sample library database'), lambda: self.replace(self.sample)), (T('Open read-only'), lambda: self.open_dialog(True)), (T('Recent files'), self.recent_dialog),
                 (T('Save As'), self.save_as), None, (T('Attach database'), self.attach_dialog), (T('Detach database'), self.detach_dialog, bool(self.db.attached)), (T('Encryption'), self.encryption_dialog), (T('Compact'), self.compact), None,
                 (T('Open project'), screen('files', 'open_project')), (T('Save project'), screen('files', 'save_project')), (T('Load exercise set'), screen('practice', 'pick')), None, (T('Preferences'), lambda: preferences.dialog(self)),
                 (T('Forget saved session'), self.session.forget if self.session else None), None, (T('Keyboard shortcuts'), self.help), (T('Welcome'), screen('welcome', 'dialog')), (T('Take the tour'), screen('welcome', 'tour'))]
        return [i for i in items if i is None or i[1]]

    def _icons(self):
        self.search.setIcon(theme.icon('search', theme.BAR_MUTE))
        for b, name in ((self.undo_button, 'undo'), (self.redo_button, 'redo'), (self.theme_button, 'sun' if theme.dark else 'moon'), (self.panel_button, 'panel')):
            b.setIcon(theme.icon(name, theme.BAR_INK))
        text = T('Light mode') if theme.dark else T('Dark mode')
        self.theme_button.setToolTip(text)
        self.theme_button.setAccessibleName(text)
        if self.own_buttons:
            for b, name in zip(self.window_buttons, ('minimize', 'restore' if self.isMaximized() else 'maximize', 'close')):
                b.setIcon(theme.icon(name, theme.BAR_INK))

    def _keys(self):
        def key(keys, fn):
            s = QShortcut(QKeySequence(keys), self)
            s.activated.connect(fn)
        key('Ctrl+S', lambda: self.dirty and self.write())
        key('Ctrl+O', self.open_dialog)
        key('Ctrl+Shift+S', self.save_as)
        key('Ctrl+Z', lambda: self.typing() or self.undo())
        key('Ctrl+Y', lambda: self.typing() or self.redo())
        key('Ctrl+Shift+Z', lambda: self.typing() or self.redo())
        key('Ctrl+K', self.open_palette)
        key('F11', lambda: self.showNormal() if self.isFullScreen() else self.showFullScreen())
        for i, (name, _) in enumerate(self.TABS, 1):
            key(f'Alt+{i}', lambda name=name: self.show_tab(name))

    @staticmethod
    def typing():
        """Text fields have an undo of their own."""
        w = QApplication.focusWidget()
        return isinstance(w, (QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox)) and not (hasattr(w, 'isReadOnly') and w.isReadOnly())

    def open_palette(self):
        palette = self._module('palette')
        if palette:
            palette.open(self)

    # ---------------------------------------------------------------- state of the window

    def toggle_maximized(self):
        self.showNormal() if self.isMaximized() else self.showMaximized()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.WindowStateChange and hasattr(self, 'window_buttons'):
            self._icons()

    def toggle_theme(self):
        self.prefs['theme'] = 'light' if theme.dark else 'dark'
        self.prefs.save()
        self._theme_changed()

    def _theme_changed(self):
        theme.apply(QApplication.instance(), self.prefs['theme'], self.prefs)
        self._icons()
        theme.retint(self)
        self.mark_rail()
        self.changed(True)

    def show_panel(self, visible):
        self.prefs['sidePanel'] = visible
        self.prefs.save()
        self._panel()

    def _panel(self):
        room = self.tab is not None and self.tab.needs_room
        self.dock.setVisible(self.prefs['sidePanel'] and not room)
        self.dock.bar.setVisible(not room)
        self.dock.mark()
        self.panel_button.setEnabled(not room)

    def show_tab(self, name):
        self.tab = self.tabs[name]
        self.mark_rail()
        self.view.setCurrentWidget(self.tab)
        if not self.tab.takes_focus:
            self.tab.setFocus()                             # otherwise Qt puts it on the first button
        self._panel()
        if name not in ('browse', 'execute'):
            self.dock.set_cell(None)
        self.tab.refresh()

    def open_table(self, name, filters=None):
        self.tabs['browse'].open_table(name, filters or {})
        self.show_tab('browse')

    def prefs_changed(self):
        self._theme_changed()

    def set_language(self, language):
        """The words on the screen are chosen while the program starts, so another language needs a new start."""
        if language == i18n.current:
            return
        if self.dirty and not confirm(self, T('Restart LiteBench?'), T('The language changes when LiteBench starts again. The open database and its pending changes are restored, but save your work first if it is important.'), T('Restart'), False):
            return
        self.prefs['language'] = language
        self.prefs.save()
        self.restart()

    def restart(self):
        self.restarting = True
        if self.session:
            self.session.save_now()
        self.close()
        if getattr(sys, 'frozen', False):
            QProcess.startDetached(sys.executable, [])
        else:
            QProcess.startDetached(sys.executable, ['-m', 'litebench'], str(Path(__file__).resolve().parents[2]))

    # ---------------------------------------------------------------- messages, errors, long queries

    def explain(self, message):
        """A hint for an error message of SQLite, or ''."""
        from ..core import analysis
        try:
            return analysis.explain(self.db, message) or ''
        except ERRORS:
            return ''

    def toast(self, text, error=False):
        text = str(text)
        if error:
            text = ' '.join(filter(None, [text, self.explain(text)]))
        t = Toast(self, text, error)
        t.destroyed.connect(lambda *_, t=t: self._drop_toast(t))
        self.toasts.append(t)
        for old in self.toasts[:-2]:                        # at most two at a time
            old.close()
        t.show()
        self._place_toasts()

    def _drop_toast(self, t):
        if t in self.toasts:
            self.toasts.remove(t)
        with contextlib.suppress(RuntimeError):             # the window itself may be gone
            self._place_toasts()

    def _place_toasts(self):
        y = self.height() - 44
        for t in reversed(self.toasts):
            y -= t.height() + 8
            t.move(QPoint(self.width() - t.width() - 16, y))
            t.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        wide = self.width() >= 1470                         # otherwise only the icon, so that the bar keeps one line
        self.search.setText(T('Search commands') + '    Ctrl K' if wide else '')
        self.search.setToolTip('' if wide else T('Search commands') + ' (Ctrl+K)')
        narrow = self.width() < 1240
        self.revert_button.setText(T('Revert') if narrow else T('Revert Changes'))
        self.write_button.setText(T('Write') if narrow else T('Write Changes'))
        self.file_name.setVisible(self.width() >= 1130)
        self._place_toasts()

    def attempt(self, fn):
        """Runs fn and shows its error, if any. True when it worked."""
        try:
            fn()
            return True
        except ERRORS as e:
            self.toast(e, True)
            return False

    @contextlib.contextmanager
    def working(self, db=None):
        """For statements that may take long: the window is painted meanwhile, and after a moment a Stop button appears.
        A stopped statement raises sqlite3.OperationalError 'interrupted', and window.stopped is True."""
        if self.running:
            raise ValueError(T('Another query is still running. Stop it first.'))
        db, start, quiet, app = db or self.db, time.monotonic(), Quiet(self.stop_button), QApplication.instance()
        self.running, self.stopped, shown, last = True, False, False, [0.0]

        def beat():
            nonlocal shown
            now = time.monotonic()
            if now - last[0] > .03:
                last[0] = now
                if not shown and now - start > .2:
                    shown = True
                    self.busy_label.show()
                    self.stop_button.show()
                    self.state_label.hide()
                app.processEvents(QEventLoop.AllEvents, 5)
            return self.stopped

        app.installEventFilter(quiet)
        db.set_progress(beat, 5000)
        try:
            yield beat                                      # to be called between many short statements
        finally:
            db.set_progress(None)
            app.removeEventFilter(quiet)
            self.running = False
            self.busy_label.hide()
            self.stop_button.hide()
            self.state_label.show()

    def stop(self):
        self.stopped = True

    # ---------------------------------------------------------------- changes

    @property
    def dirty(self):
        return self.db.pending or self.db.unsaved

    def changed(self, schema=False):
        """Called after every change: updates the buttons, the status line, the visible tab and the side panel."""
        self.status()
        self.tab.refresh(schema)
        if hasattr(self.dock, 'refresh'):
            self.dock.refresh()

    def status(self):
        db = self.db
        if self.session:
            self.session.touch()
        self.write_button.setEnabled(self.dirty and not db.read_only)
        set_kind(self.write_button, accent=self.dirty and not db.read_only)
        self.revert_button.setEnabled(db.pending)
        self.undo_button.setEnabled(bool(db.steps))
        self.redo_button.setEnabled(bool(db.undone))
        self.undo_button.setToolTip(T('Undo: {0}', db.steps[-1].label) if db.steps else 'Ctrl+Z')
        self.redo_button.setToolTip(T('Redo: {0}', db.undone[-1].label) if db.undone else 'Ctrl+Y')
        self.file_name.setText(db.name + (T(' (read-only)') if db.read_only else ''))
        self.file_name.setToolTip(str(self.path or ''))
        self.setWindowTitle(f"{'• ' if self.dirty else ''}{db.name} - LiteBench")
        self.state_label.setText(T('Changes pending ({0}{1})', T('more than ') if db.merged else '', len(db.steps)) if db.pending else T('Not saved to a file yet') if db.unsaved else T('No pending changes'))
        n = sum(o.type == 'table' and o.kind != 'shadow' for o in db.objects())
        facts = [f"{n} {T('table') if n == 1 else T('tables')}"]
        if db.attached:
            facts.append(T('Attached: {0}', ', '.join(a.schema for a in db.attached)))
        if self.password:
            facts.append(T('Encrypted'))
        facts += [T('Foreign keys {0}', T('on') if db.pragma('foreign_keys') else T('off')), db.pragma('encoding'), f"SQLite {db.value('SELECT sqlite_version()')}"]
        self.facts.setText('      '.join(facts))

    def undo(self, n=1):
        if self.db.steps and self.attempt(lambda: self.db.undo(n)):
            self.changed(True)

    def redo(self, n=1):
        if self.db.undone:
            self.attempt(lambda: [self.db.redo() for _ in range(n)])
            self.changed(True)

    def revert(self):
        if confirm(self, T('Revert changes?'), T('Everything since the last Write Changes is undone.'), T('Revert')):
            self.attempt(self.db.revert)
            self.changed(True)

    # ---------------------------------------------------------------- database files

    @staticmethod
    def sample():
        db = Database(name='library.db')
        db.import_sql((DATA / 'sample.sql').read_text(encoding='utf-8'))
        db.commit()
        db.unsaved = False
        db.log.clear()
        db.untouched = db.fingerprint()
        return db

    def _attached(self):
        """The window follows the new database."""
        if self.session:
            self.session.linked()
        self.db.on_log = self.dock.add_log
        self.status()

    def replace(self, make, path=None, password='', settings=None):
        """Opens another database. make() may raise, in which case the current one stays open. True when it worked."""
        if self.dirty and not confirm(self, T('Discard changes?'), T('{0} has changes that are not saved to a file.', self.db.name), T('Discard')):
            return False

        def run():
            new = make()
            self.db.close()
            self.db, self.path, self.password, self.cipher = new, path, password, settings or cipher.VERSIONS[4]
            self.prefs.set_up(self, new)
            for t in self.tabs.values():
                t.reset()
            if hasattr(self.dock, 'reset'):
                self.dock.reset()
            self._attached()
            self.show_tab(self.tab.id)
        return self.attempt(run)

    def read(self, path, read_only=False):
        """Reads a database file. Asks for the password when it is encrypted. (database, password, settings), or None after Cancel."""
        data, name = Path(path).read_bytes(), Path(path).name
        if not data or cipher.is_plain(data):
            return Database(data or None, name, read_only), '', None
        if len(data) < 512 or len(data) % 512:
            raise ValueError(T('{0} is not an SQLite database.', name))
        password, form, found = line_edit(name='password', password=True), CipherFields(None, [('auto', T('Find out automatically')), ('custom', T('Custom settings'))]), []

        def unlock():
            QApplication.setOverrideCursor(Qt.WaitCursor)
            try:
                found[:] = cipher.decrypt(data, password.text(), form.get())
            finally:
                QApplication.restoreOverrideCursor()
        if not ask(self, T('Open {0}', name), label(T('This file is not a plain SQLite database. If it was encrypted with SQLCipher, enter its password.')), field(T('Password'), password), form.widget, ok=T('Open'), on_ok=unlock):
            return None
        return Database(found[0], name, read_only), password.text(), found[1]

    def open_dialog(self, read_only=False):
        path, _ = QFileDialog.getOpenFileName(self, T('Open database'), str(self.path.parent) if self.path else '', f"{T('SQLite databases')} ({DATABASES});;{T('All files')} (*)")
        if path:
            self.open_file(path, read_only)

    def open_file(self, path, read_only=False):
        path = Path(path).resolve()

        def run():
            found = self.read(path, read_only)
            if found and self.replace(lambda: found[0], None if read_only else path, found[1], found[2]):
                self.add_recent(path)
        return self.attempt(run)

    def open_any(self, path):
        """A file that was dropped on the window, double-clicked or named on the command line."""
        kind, files, practice = Path(path).suffix.lower(), self._module('files'), self._module('practice')
        if kind in ('.csv', '.tsv', '.xlsx', '.json') and files:
            files.import_file(self, path)
        elif kind == '.sql' and files:
            files.run_sql_file(self, path)
        elif kind == '.lbproj' and files:
            files.open_project(self, path)
        elif kind in ('.lbset', '.lbresult') and practice:
            practice.load(self, path)
        else:
            self.open_file(path)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and not self.running:
            event.acceptProposedAction()

    def dropEvent(self, event):
        for url in event.mimeData().urls():
            if url.isLocalFile():
                self.open_any(url.toLocalFile())

    def file_bytes(self):
        """The database as it is written to a file, encrypted if there is a password."""
        if not self.password:
            return self.db.to_bytes()
        return cipher.encrypt(self.db.with_reserve(self.cipher.reserve, self.cipher.page_size), self.password, self.cipher)

    def write(self):
        if self.db.read_only:
            return
        if not self.path:
            self.save_as()
            return
        if not self.attempt(self.db.commit):
            return
        self.changed(True)
        try:
            write_file(self.path, self.file_bytes())
            self.db.unsaved = False
            if self.session:
                self.session.linked()
            self.toast(T('Saved to {0}.', self.db.name))
            for a in self.db.attached:                      # attached files are written only if they really changed
                data = self.db.attached_bytes(a.schema)
                if data != a.saved and a.path:
                    write_file(a.path, data)
                    a.saved = data
                    self.toast(T('Saved to {0}.', a.name))
        except ERRORS as e:
            self.toast(T('The changes are kept here, but the file was not saved: ') + str(e), True)
        self.status()

    def save_as(self):
        path, _ = QFileDialog.getSaveFileName(self, T('Save database as'), str(self.path or self.db.name), f"{T('SQLite databases')} ({DATABASES});;{T('All files')} (*)")
        if not path:                                        # cancelled: the pending changes and their Undo stay
            return
        if self.attempt(self.db.commit):
            def run():
                write_file(path, self.file_bytes())
                self.path, self.db.name, self.db.unsaved = Path(path).resolve(), Path(path).name, False
                if self.session:
                    self.session.linked()
                self.add_recent(self.path)
                self.toast(T('Saved to {0}.', self.db.name))
            self.attempt(run)
        self.changed(True)

    def export_database(self):
        def run():
            data = self.file_bytes()
            path, _ = QFileDialog.getSaveFileName(self, T('Database file (.db)'), self.db.name)
            if path:
                write_file(path, data)
                self.toast(T('Saved to {0}.', Path(path).name))
        self.attempt(run)

    def add_recent(self, path):
        path = str(path)
        self.prefs['recent'] = ([path] + [p for p in self.prefs['recent'] if p != path])[:50]
        self.prefs.save()

    def recent_dialog(self):
        files = [p for p in self.prefs['recent'] if os.path.exists(p)][:self.prefs['recentFiles']]
        if not files:
            self.toast(T('No recent files.'))
            return

        def pick(path):
            d.reject()
            self.open_file(path)
        d = Dialog(self, T('Recent files'), column(*(button(f'{Path(p).name}   —   {Path(p).parent}', lambda p=p: pick(p), 'choice') for p in files), gap=6), ok=T('Done'), cancel=False)
        d.ask()

    def compact(self):
        def run():
            if self.db.pending:
                raise ValueError(T('Write or revert the pending changes first.'))
            before = len(self.db.to_bytes())
            self.db.query('VACUUM')
            self.db.baseline, self.db.unsaved = None, True
            self.toast(T('Compacted from {0} to {1} bytes.', f'{before:,}', f'{len(self.db.to_bytes()):,}'))
        self.attempt(run)
        self.changed(True)

    # ---------------------------------------------------------------- attach, encryption, help

    def attach_dialog(self):
        if self.db.pending:
            self.toast(T('Write or revert the pending changes first.'), True)
            return
        path, _ = QFileDialog.getOpenFileName(self, T('Attach database'), '', f"{T('SQLite databases')} ({DATABASES});;{T('All files')} (*)")
        if not path:
            return

        def run():
            found = self.read(path)
            if not found:
                return
            data = found[0].to_bytes()
            found[0].close()
            name = line_edit(re.sub(r'^(\d)', r'_\1', re.sub(r'\W', '_', Path(path).stem, flags=re.A)) or 'other')
            keep = None if found[1] else path               # an encrypted file is never written back unencrypted
            if ask(self, T('Attach {0}', Path(path).name), field(T('Short name'), name, T('Its tables are then written as name.table in SQL.')), ok=T('Attach'), on_ok=lambda: self.db.attach(name.text().strip(), Path(path).name, data, keep)):
                self.changed(True)
                self.toast(T('Attached as {0}.', name.text().strip()))
        self.attempt(run)

    def detach_dialog(self):
        chosen = select([(a.schema, f'{a.schema} ({a.name})') for a in self.db.attached])
        if self.db.attached and ask(self, T('Detach database'), field(T('Database'), chosen), ok=T('Detach'), on_ok=lambda: self.db.detach(chosen.currentData())):
            self.changed(True)

    def encryption_dialog(self):
        if self.db.pending:
            self.toast(T('Write or revert the pending changes first.'), True)
            return
        a, b = line_edit(password=True), line_edit(password=True)
        form = CipherFields(self.cipher, [(4, T('SQLCipher 4 (recommended)')), (3, 'SQLCipher 3'), (2, 'SQLCipher 2'), ('custom', T('Custom settings'))])

        def save():
            if a.text() != b.text():
                raise ValueError(T('The passwords differ.'))
            if not a.text() and not self.password:
                raise ValueError(T('Enter a password.'))
            if a.text():
                chosen = form.get()
                if chosen.header and not re.fullmatch(r"x'[0-9a-f]{96}'", a.text(), re.I):
                    raise ValueError(T("With a plaintext header the file cannot store the salt. Use a key with a salt instead of a password: x'96 hex digits'."))
                self.cipher = chosen
            self.password, self.db.unsaved = a.text(), True
        text = T('This database is encrypted. Enter a new password to change it, or leave both fields empty to remove the encryption.') if self.password else T('The file is encrypted when it is saved, in the format of SQLCipher. Without the password nobody can open it, not even you.')
        if ask(self, T('Encryption'), label(text), field(T('Password'), a), field(T('Repeat password'), b), form.widget, ok=T('Set'), on_ok=save):
            self.changed(True)
            self.toast(T('The next Write Changes saves an encrypted file.') if self.password else T('The next Write Changes saves a plain file.'))

    def help(self):
        keys = [('Ctrl+K', T('Search commands, tables and exercises')), ('Ctrl+S', T('Write changes')), ('Ctrl+Z, Ctrl+Y', T('Undo, redo (outside text fields)')), ('Alt+1 to Alt+8', T('Change tab')), ('Ctrl+Enter, F5', T('Execute SQL')), ('Shift+F5', T('Execute the current statement')),
                ('Ctrl+Space', T('Suggest words')), ('Ctrl+/', T('Comment or uncomment lines')), ('Ctrl+F, F3', T('Find, find next')), (T('Arrows, Shift+arrows'), T('Move, select cells')), (T('Enter or typing'), T('Edit the cell')), ('F4', T('Edit the record in a form')),
                (T('Delete'), T('Set cells to NULL')), ('Ctrl+C, Ctrl+V', T('Copy and paste cells, also from Excel')), (T('Ctrl+click on a foreign key'), T('Go to the row it refers to')), (T('Ctrl+click on a title'), T('Sort by several columns')), ('Ctrl+O', T('Open a database')), ('Ctrl+Shift+S', T('Save as')), ('F11', T('Full screen'))]
        ask(self, T('Keyboard shortcuts'), plain_table([T('Keys'), T('Action')], keys), ok=T('Done'), cancel=False)

    def closeEvent(self, event):
        if self.running:
            event.ignore()
            return
        if self.dirty and not self.restarting:
            kept = self.session is not None and self.session.keeps()
            text = T('There are changes that are not saved to a file.') + (' ' + T('LiteBench keeps them for the next start.') if kept else '')
            if not confirm(self, T('Close without saving?'), text, T('Close anyway')):
                event.ignore()
                return
        if self.session:
            self.session.save_now()
            self.session.close()
        event.accept()


class CipherFields:
    """The choice of the encryption format, with the fields for settings of the user. get() returns None for "automatic"."""
    HASHES = [('sha512', 'SHA512'), ('sha256', 'SHA256'), ('sha1', 'SHA1')]

    def __init__(self, settings, options):
        now = settings or cipher.VERSIONS[4]
        self.page = select(list(cipher.PAGE_SIZES), now.page_size)
        self.iterations = QSpinBox()
        self.iterations.setRange(1, 10_000_000)
        self.iterations.setValue(now.iterations)
        self.mac, self.kdf, self.header = select(self.HASHES, now.mac), select(self.HASHES, now.hash), select([0, 16, 32, 48, 64, 80, 96], now.header)
        self.version = select(options, settings.version if settings else 'auto', self._show)
        self.own = column(row(field(T('Page size'), self.page), field(T('KDF iterations'), self.iterations), field(T('HMAC algorithm'), self.mac)), row(field(T('KDF algorithm'), self.kdf), field(T('Plaintext header size'), self.header), 'stretch'))
        self.widget = column(field(T('Format'), self.version), self.own)
        self._show(self.version.currentData())

    def _show(self, version):
        self.own.setVisible(version == 'custom')

    def get(self):
        version = self.version.currentData()
        if version == 'auto':
            return None
        if version != 'custom':
            return cipher.VERSIONS[version]
        return cipher.custom(self.page.currentData(), self.iterations.value(), self.kdf.currentData(), self.mac.currentData(), self.header.currentData())


def create(argv, files=()):
    """The application and its window. The tests use this too."""
    app = QApplication.instance()
    if app is None:                                         # once only: changing the style under existing windows can crash Qt
        app = QApplication(argv)
        app.setApplicationName('LiteBench')
        app.setStyle('Fusion')
        theme.load_fonts()
        app.setWindowIcon(theme.app_icon())
    prefs = Prefs()
    i18n.use(prefs['language'])
    theme.apply(app, prefs['theme'], prefs)
    return app, Window(files)


def main():
    app, window = create(sys.argv, [a for a in sys.argv[1:] if not a.startswith('-') and os.path.exists(a)])
    window.show()
    return app.exec()
