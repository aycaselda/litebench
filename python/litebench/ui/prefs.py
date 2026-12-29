"""Settings that LiteBench remembers, and SQL functions written by the user."""
import json
import os
import re
from pathlib import Path

from PySide6.QtCore import QStandardPaths
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QColorDialog, QFileDialog, QPlainTextEdit, QPushButton, QSpinBox

from ..core import i18n
from ..core.i18n import T
from ..core.sqltext import split_statements
from . import theme
from .widgets import Dialog, Flow, button, check, field, label, line_edit, select, separator

DEFAULTS = dict(theme='', nullText='NULL', symbolLimit=300, pageSize=200, filterDelay=250, wrapCells=False, images=False, gridSize=14, editorSize=14, tabSize=4, spaces=False,
                complete=True, upperKeywords=True, foreignKeys=True, sqlOnOpen='', functions=[], language='en', recentFiles=10, fieldType='TEXT', wrapSql=False, sqlBeside=False, blobText='',
                nullColor='', nullBack='', blobColor='', blobBack='', textColor='', textBack='', keywordColor='', stringColor='', numberColor='', commentColor='',
                sidePanel=False, rail=True, recent=[], commands=[], welcomed=False)


def home():
    """The folder for settings, the saved session and exercise sets. LITEBENCH_HOME names another one, for tests."""
    folder = Path(os.environ.get('LITEBENCH_HOME') or QStandardPaths.writableLocation(QStandardPaths.AppDataLocation))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def write_file(path, data):
    """Writes next to the file and renames: a crash in the middle then leaves the old file, not half of the new one."""
    path = Path(path)
    temp = path.with_name(f'{path.name}.litebench-{os.getpid()}.tmp')
    try:
        temp.write_bytes(data)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class Prefs(dict):
    def __init__(self):
        super().__init__(DEFAULTS)
        self.path = home() / 'settings.json'
        try:
            self.take(json.loads(self.path.read_text(encoding='utf-8')))
        except (OSError, ValueError):
            pass                                            # first start, or a damaged file

    def take(self, values):
        """Only known settings of the right type are taken over."""
        for k, v in values.items() if isinstance(values, dict) else ():
            if k in DEFAULTS and type(v) is type(DEFAULTS[k]):
                self[k] = v

    def save(self):
        try:
            write_file(self.path, json.dumps(self, ensure_ascii=False, indent=1).encode('utf-8'))
        except OSError:
            pass                                            # the settings then hold for this time only

    def set_up(self, window, db):
        """Prepares a database that was just opened."""
        if not self['foreignKeys']:
            db.run('PRAGMA foreign_keys = OFF')
        for f in self['functions']:
            window.attempt(lambda f=f: add_function(db, f['name'], f['code']))
        if self['sqlOnOpen'].strip():
            window.attempt(lambda: [db.execute(s) for s in split_statements(self['sqlOnOpen'])])


def add_function(db, name, code):
    """Makes a Python expression like  lambda a, b: a + b  usable in SQL. The user wrote it, so it may do what Python may do."""
    if not re.fullmatch(r'[A-Za-z_]\w*', name, re.A):
        raise ValueError(T('Use letters, digits and _ in the name.'))
    try:
        fn = eval(code, {'__builtins__': __builtins__, 're': re, 'math': __import__('math'), 'datetime': __import__('datetime')})    # noqa: S307
    except Exception as e:
        raise ValueError(T('{0}: {1}', name, e)) from e
    if not callable(fn):
        raise ValueError(T('{0} is not a function. Write for example: lambda a, b: a + b', name))
    db.add_function(name, fn, code)


class ColorChoice:
    """A color with a tick: without the tick the color of the theme is used."""

    def __init__(self, text, value):
        self.color = value or '#1b1b1b'
        self.use = check(text, bool(value))
        self.pick = QPushButton()
        self.pick.setFixedSize(36, 26)
        self.pick.setAccessibleName(text)
        self.pick.clicked.connect(self.choose)
        self.paint()

    @property
    def widgets(self):
        return self.use, self.pick

    def paint(self):
        self.pick.setStyleSheet(f"background: {self.color}; border: 1px solid {theme.colors['mute']}; min-height: 22px;")

    def choose(self):
        chosen = QColorDialog.getColor(QColor(self.color), self.pick, self.use.text())
        if chosen.isValid():
            self.color = chosen.name()
            self.use.setChecked(True)
            self.paint()

    def get(self):
        return self.color if self.use.isChecked() else ''


def colors():
    return [('nullColor', T('NULL, text')), ('nullBack', T('NULL, background')), ('blobColor', T('BLOB, text')), ('blobBack', T('BLOB, background')), ('textColor', T('Other values, text')),
            ('textBack', T('Other values, background')), ('keywordColor', T('SQL keywords')), ('stringColor', T('SQL text')), ('numberColor', T('SQL numbers')), ('commentColor', T('SQL comments'))]


def dialog(window):
    prefs = window.prefs

    def spin(key, low, high):
        s = QSpinBox()
        s.setRange(low, high)
        s.setValue(prefs[key])
        return s
    inputs = {'language': select(i18n.LANGUAGES, i18n.current, name='language'), 'theme': select([('', T('Same as system')), ('light', T('Light')), ('dark', T('Dark'))], prefs['theme'], name='theme'),
              'recentFiles': spin('recentFiles', 1, 50), 'fieldType': line_edit(prefs['fieldType']), 'nullText': line_edit(prefs['nullText']), 'blobText': line_edit(prefs['blobText'], T('BLOB, n bytes')),
              'pageSize': spin('pageSize', 10, 5000), 'symbolLimit': spin('symbolLimit', 10, 100000), 'filterDelay': spin('filterDelay', 0, 5000), 'gridSize': spin('gridSize', 9, 24),
              'editorSize': spin('editorSize', 9, 28), 'tabSize': spin('tabSize', 1, 8)}
    ticks = {k: check(text, prefs[k]) for k, text in [
        ('foreignKeys', T('Check foreign keys in opened files')), ('wrapCells', T('Wrap long text in cells')), ('images', T('Show pictures in cells')), ('spaces', T('Indent with spaces')), ('complete', T('Suggest words while typing')),
        ('upperKeywords', T('Suggest keywords in capitals')), ('wrapSql', T('Wrap long lines')), ('sqlBeside', T('Show the result beside the SQL'))]}
    choices = {k: ColorChoice(text, prefs[k]) for k, text in colors()}
    on_open = QPlainTextEdit(prefs['sqlOnOpen'])
    on_open.setFont(theme.mono(13))
    on_open.setFixedHeight(56)

    def f(text, key):
        w = field(text, inputs[key])
        w.setMinimumWidth(170)
        return w

    def done():
        prefs.save()
        d.reject()
        window.prefs_changed()

    def import_settings():
        path, _ = QFileDialog.getOpenFileName(d, T('Import settings'), '', 'JSON (*.json)')
        if path:
            def read():
                values = json.loads(Path(path).read_text(encoding='utf-8'))
                values.pop('functions', None)               # code from a file is not taken over
                prefs.take(values)
            if window.attempt(read):
                window.toast(T('Settings imported.'))
                done()

    def export_settings():
        path, _ = QFileDialog.getSaveFileName(d, T('Export settings'), 'litebench-settings.json', 'JSON (*.json)')
        if path:
            window.attempt(lambda: write_file(path, json.dumps({k: prefs[k] for k in DEFAULTS if k not in ('functions', 'recent', 'commands', 'welcomed')}, ensure_ascii=False, indent=2).encode('utf-8')))

    def restore():
        prefs.update({k: v for k, v in DEFAULTS.items() if k not in ('functions', 'recent', 'commands', 'welcomed', 'language')})
        done()

    def save():
        for k, w in inputs.items():
            if k != 'language':
                prefs[k] = w.value() if isinstance(w, QSpinBox) else w.text() if hasattr(w, 'text') else w.currentData()
        prefs.update({k: w.isChecked() for k, w in ticks.items()})
        prefs.update({k: c.get() for k, c in choices.items()})
        prefs['sqlOnOpen'] = on_open.toPlainText()
        prefs.save()

    d = Dialog(window, T('Preferences'), label(T('General'), 'h3'), Flow(f(T('Language'), 'language'), f(T('Theme'), 'theme'), f(T('Recent files in the list'), 'recentFiles'), f(T('Type of a new column'), 'fieldType'), gap=12),
               ticks['foreignKeys'], field(T('SQL to run after opening a file'), on_open), separator(),
               label(T('Browse Data'), 'h3'), Flow(f(T('Text for NULL'), 'nullText'), f(T('Text for BLOB'), 'blobText'), f(T('Rows per page'), 'pageSize'), f(T('Characters per cell'), 'symbolLimit'), f(T('Filter delay (ms)'), 'filterDelay'), f(T('Font size'), 'gridSize'), gap=12),
               Flow(ticks['wrapCells'], ticks['images'], gap=22), separator(),
               label(T('Execute SQL'), 'h3'), Flow(f(T('Font size'), 'editorSize'), f(T('Tab size'), 'tabSize'), gap=12), Flow(*(ticks[k] for k in ('spaces', 'complete', 'upperKeywords', 'wrapSql', 'sqlBeside')), gap=22), separator(),
               label(T('Colors'), 'h3'), label(T('Without a tick the color of the theme is used.'), 'hint'), Flow(*(w for c in choices.values() for w in c.widgets), gap=8), separator(),
               Flow(button(T('Export settings'), export_settings), button(T('Import settings'), import_settings), button(T('Restore defaults'), restore)), ok=T('Save'), on_ok=save, wide=True)
    if d.ask():
        window.prefs_changed()
        window.set_language(inputs['language'].currentData())
