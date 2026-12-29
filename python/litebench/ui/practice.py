"""SQL practice inside Tools. Three pages: the exercises (built in, or a set made by a teacher), making a set, and the results of a class.

The rules are in core/practice.py and core/practiceset.py. Desk holds what is open and stored, Practice draws it. The exercises run on
databases of their own, so the database that is open in the window is never changed here.
"""
import html
import re
import time
from contextlib import suppress
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QEventLoop, QObject, Qt, QTimer
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication, QCompleter, QFileDialog, QFrame, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from ..core import analysis, i18n, practice
from ..core import practiceset as core
from ..core.database import Database
from ..core.i18n import T
from ..core.sqltext import format_sql, ident, split_statements
from . import theme
from .prefs import home, write_file
from .widgets import ERRORS, Dialog, Flow, Shortcut, SqlColors, ask, button, check, column, confirm, copy_text, field, label, later, line_edit, plain_table, replace_children, row, scroll, select, separator, set_kind, sql_block

DATABASES = '*.db *.sqlite *.sqlite3 *.db3 *.s3db *.sl3'
SECONDS = 5                             # a solution that runs longer is refused, because students would wait for it with every answer


# ---------------------------------------------------------------- small building blocks

def bold(text):
    return f'<b>{html.escape(str(text))}</b>'


def rich(text):
    """A label with bold parts. Every part passes through html.escape."""
    out = label('')
    out.setTextFormat(Qt.RichText)
    out.setText(text)
    return out


def limited(widget, width):
    """Lines of text are easier to read when they are not as wide as the window."""
    widget.setMaximumWidth(width)
    out = row(widget, 'stretch', gap=0)
    out.layout().setStretch(0, 1)
    out.layout().setStretch(1, 0)                           # gets only what the widget does not take
    return out


def paragraph(text, role=''):
    return limited(label(text, role), 680)


def text_area(text, lines, name='', colors=None):
    """A field for several lines. Tab leaves it, because nobody should be caught in it with the keyboard. colors: prefs, for SQL."""
    e = QPlainTextEdit(text)
    e.setObjectName(name)
    e.setTabChangesFocus(True)
    if colors is not None:
        e.setFont(theme.mono(colors['editorSize']))
        e.colors_ = SqlColors(e.document(), colors)
    e.setFixedHeight(lines * QFontMetrics(e.font()).lineSpacing() + 22)
    return e


def sentence(error, db=None):
    """An error with a full stop and, when there is one, a hint. The names in the hint come from db, not from the open database."""
    text = str(error).rstrip('.') + '.'
    hint = ''
    if db:
        with suppress(*ERRORS):
            hint = analysis.explain(db, str(error)) or ''
    return ' '.join(filter(None, [text, hint]))


def file_name(text):
    return re.sub(r'[\W_]+', '-', text).strip('-')[:80] or 'practice'


class Fold(QWidget):
    """A title that opens and closes. make() draws the content when it is opened for the first time."""

    def __init__(self, title, make, about=''):
        super().__init__()
        self.make, self.content = make, None
        self.button = button(title, self.toggle, 'fold', icon='right', checkable=True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        text = label(about, 'hint') if about else None
        head = row(self.button, text, None if about else 'stretch')
        if about:
            head.layout().setStretch(1, 1)
        layout.addWidget(head)

    def toggle(self):
        if self.content is None:
            self.content = self.make()
            self.content.layout().setContentsMargins(22, 0, 0, 0)
            self.layout().addWidget(self.content)
        self.content.setVisible(self.button.isChecked())
        self.paint_icon()

    def paint_icon(self):
        self.button.setIcon(theme.icon('chevron' if self.button.isChecked() else 'right'))


class Watch:
    """Several databases watched as one while statements run on them. Window.working() takes it in place of a database.
    seconds: a statement is stopped after this time, counted from restart()."""

    def __init__(self, *dbs, seconds=None):
        self.dbs, self.seconds, self.handler, self.every = list(dbs), seconds, None, 5000
        self.restart()

    def restart(self):
        self.end = time.monotonic() + self.seconds if self.seconds else None

    def set_progress(self, handler, every=5000):
        self.handler, self.every = handler, every
        for db in self.dbs:
            db.set_progress(self.tick if handler else None, every)

    def tick(self):
        stopped = self.handler() if self.handler else False
        return bool(stopped) or (self.end is not None and time.monotonic() > self.end)

    def add(self, db):
        self.dbs.append(db)
        db.set_progress(self.tick if self.handler else None, self.every)

    def close(self):
        for db in self.dbs:
            db.close()
        self.dbs = []


class StopHere(QObject):
    """While a query runs the window takes no input except for its own Stop button. This lets a second one work too."""

    def __init__(self, stop_button, stop):
        super().__init__()
        self.button, self.stop = stop_button, stop

    def eventFilter(self, watched, event):
        kind = event.type()
        if watched is self.button and (kind == QEvent.MouseButtonPress or kind == QEvent.KeyPress and event.key() in (Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter)):
            self.stop()
            return True
        return False


class Halt(Exception):
    """Stop was pressed while the second database was being made."""


# ---------------------------------------------------------------- what is open and stored

class Course:
    """Exercises as a student works on them: the built-in ones, or a set. trial: a teacher tries the set, nothing is stored."""

    def __init__(self, storage, s=None, trial=False):
        self.set, self.trial, self.id = s, trial, s.id if s else storage.LIBRARY
        self.progress = core.Progress() if trial else storage.progress(self.id)
        self._databases = self._exercises = None

    @property
    def databases(self):
        """Opened when they are needed for the first time."""
        if self._databases is None:
            if self.set:
                watch = Watch()
                try:
                    for data in self.set.databases:
                        watch.add(core.open_database(data, self.set.name))
                except Exception:
                    watch.close()
                    raise
                self._databases = watch.dbs
            else:
                self._databases = practice.databases()
        return self._databases

    @property
    def exercises(self):
        if self._exercises is None:
            self._exercises = [core.ready(e, self.databases[0]) for e in self.set.exercises] if self.set else practice.exercises()
        return self._exercises

    @property
    def solutions(self):
        return self.set is None or self.set.solutions

    def close(self):
        Watch(*self._databases or ()).close()
        self._databases = self._exercises = None


class Desk:
    """Everything of the practice page that outlives its drawing. One per window, see desk()."""

    def __init__(self, window):
        self.window, self.view = window, None
        self.storage = core.Storage(home() / 'practice')
        self.library = Course(self.storage)
        self.courses = [Course(self.storage, s) for s in self.storage.sets()]
        active = self.storage.recall('active')
        self.course = next((c for c in self.courses if c.id == active), self.library)
        self.page = 'student'                               # or make, results
        self.draft, self.checks, self.halted = self.storage.draft(), None, False
        self.reports, self.group = [], None
        self.waiting = {}                                   # what is written to the disk after a short pause in typing
        self.timer = QTimer(window)
        self.timer.setSingleShot(True)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.flush)

    # A folder that cannot be written to is no reason to stop working: everything then lasts until the program is closed.

    def later(self, name, write):
        self.waiting[name] = write
        self.timer.start()

    def flush(self):
        self.timer.stop()
        waiting, self.waiting = self.waiting, {}
        for write in waiting.values():
            with suppress(*ERRORS):
                write()

    def keep(self, course=None):
        course = course or self.course
        if not course.trial:
            self.later(course.id, lambda: self.storage.keep(course.progress, course.id))

    def keep_draft(self):
        draft = self.draft
        self.later('draft', lambda: self.storage.save_draft(draft))

    def remember(self, name, value):
        with suppress(OSError):
            self.storage.remember(name, value)

    def show(self, page='student', focus=''):
        self.page = page
        if self.view:
            self.view.build(focus)

    def choose(self, course=None, page='student', focus=''):
        """course: None for the built-in exercises"""
        self.flush()
        course = course or self.library
        if self.course.trial and self.course is not course:
            self.course.close()
        self.course = course
        if not course.trial:
            self.remember('active', course.id)
        self.show(page, focus)

    def add(self, data):
        """Takes over a set file. Returns the text of the message."""
        s = core.parse(data)
        self.flush()
        course, old = Course(self.storage, s), next((c for c in self.courses if c.id == s.id), None)
        if old:
            course.progress = old.progress
            old.close()
            self.courses[self.courses.index(old)] = course
            if self.course is old:
                self.course = course
        else:
            self.courses.append(course)
        kept = True
        try:
            self.storage.put(s)
        except OSError:
            kept = False
        self.choose(course)
        return T('{0} was {1}.{2}', s.title, T('loaded again, your progress is kept') if old else T('added'), '' if kept else T(' It could not be stored on this computer, so load it again next time.'))

    def add_report(self, data):
        report = core.parse_result(data)
        self.reports, self.group = core.add_result(self.reports, report), report.set_id
        self.show('results')

    def remove(self, course):
        self.flush()
        self.courses.remove(course)
        with suppress(OSError):
            self.storage.remove(course.id)
        self.choose()
        course.close()


def desk(window):
    """The desk of a window, made when it is needed: reading the stored sets would only delay the start of the program."""
    if not hasattr(window, 'practice_desk'):
        window.practice_desk = Desk(window)
    return window.practice_desk


def open_page(window):
    """Shows Tools, SQL practice."""
    tools = window.tabs.get('tools')
    window.show_tab('tools')
    if hasattr(tools, 'open'):
        tools.open('practice')


def load(window, path):
    """Opens a set file (.lbset) or a result file (.lbresult) and shows the page."""
    path = Path(path)
    try:
        if path.stat().st_size > core.MAX_FILE:             # do not read a film to find out that it is no set
            raise ValueError(T('The file is larger than {0} MB.', core.MAX_FILE // core.MB))
        message = (desk(window).add_report if path.suffix.lower() == '.lbresult' else desk(window).add)(path.read_bytes())
    except ERRORS as e:
        window.toast(f'{path.name}: {e}', True)
        return False
    open_page(window)
    if message:
        window.toast(message)
    return True


def pick(window):
    """Asks for a set file and loads it."""
    path, _ = QFileDialog.getOpenFileName(window, T('Load a set file'), '', 'LiteBench (*.lbset)')
    if path:
        load(window, path)


# ---------------------------------------------------------------- the page

class Practice(QWidget):
    def __init__(self, window):
        super().__init__()
        self.app, self.desk, self.dark, self.drawn = window, None, None, False
        self.busy = self.stale = False                      # statements run; something changed meanwhile
        self.setObjectName('page')
        self.body = column(gap=12, margins=(0, 0, 14, 14))
        self.area = scroll(limited(self.body, 960))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.area)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.examine)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def hideEvent(self, event):
        super().hideEvent(event)
        if self.desk:
            self.desk.flush()

    def refresh(self, schema=True):
        """Draws the page once. Later only the colors can have changed, since the page does not depend on the open database."""
        if self.busy:
            self.stale = True
            return
        if not self.desk:
            self.desk = desk(self.app)
            self.desk.view = self
        painted, self.dark = self.dark, theme.dark
        if painted != self.dark:
            self._colors()
        if not self.drawn or (painted != self.dark and self.desk.page == 'results'):
            self.build()
        elif painted != self.dark and self.desk.page == 'make':
            self.draw()

    def _colors(self):
        c = theme.colors
        self.setStyleSheet(f'''
            QLabel[role=exercise] {{ font-size: 18px; font-weight: 700; }}
            QPushButton[state=selected] {{ border: 2px solid {c['brick']}; padding: 0 10px; min-height: 28px; font-weight: 700; }}
            QPushButton[state=solved] {{ color: {c['leaf']}; }}
            QPushButton[state=selected]:focus {{ border-color: {c['ink']}; }}
            QPushButton[kind=fold], QPushButton[kind=fold]:checked {{ background: transparent; border: 2px solid transparent; padding: 0 8px 0 2px; min-height: 26px; text-align: left; font-weight: 700; }}
            QPushButton[kind=fold]:hover {{ background: {c['soft']}; }}
            QPushButton[kind=fold]:focus {{ border-color: {c['brick']}; }}
            #trial {{ background: {c['pick']}; border-radius: 5px; }}''')
        for fold in self.findChildren(Fold):
            fold.paint_icon()
        for e in self.findChildren(QPlainTextEdit):
            if hasattr(e, 'colors_'):
                e.colors_.rehighlight()

    def build(self, focus=''):
        """Draws the page anew. focus: object name of the widget that gets the keyboard."""
        self.drawn, at = True, self.area.verticalScrollBar().value()
        try:
            children = getattr(self, self.desk.page)()
        except ERRORS as e:                                 # a stored set that does not open: go on with the built-in exercises
            self.app.toast(e, True)
            self.desk.page, self.desk.course = 'student', self.desk.library
            children = self.student()
        same, self.last = getattr(self, 'last', None) == self.desk.page, self.desk.page
        closed = [c for c in children if c is not None and c.isHidden() and c.testAttribute(Qt.WA_WState_ExplicitShowHide)]
        replace_children(self.body, label(T('SQL practice'), 'h2'), *children, 'stretch')
        for c in closed:                                    # replace_children shows everything
            c.hide()

        def settle():
            self.area.verticalScrollBar().setValue(at if same else 0)
            target = self.findChild(QWidget, focus) if focus else None
            if target:
                target.setFocus()
                self.area.ensureWidgetVisible(target, 0, 80)
        later(self, settle)

    def go(self, number):
        """Shows a built-in exercise. number: its place in practice.exercises(), from 0. The command palette uses this."""
        self.refresh()
        if self.busy:
            return
        self.desk.library.progress.current = self.desk.library.exercises[number].id
        self.desk.keep(self.desk.library)
        self.desk.choose(focus='answer')

    def save_file(self, title, name, kind, data):
        """Asks where to save, and saves. data: bytes"""
        path, _ = QFileDialog.getSaveFileName(self.app, title, name, kind)
        if path and self.app.attempt(lambda: write_file(path, data)):
            self.app.toast(T('Saved to {0}.', Path(path).name))

    # ------------------------------------------------------------ the student

    def student(self):
        desk, course = self.desk, self.desk.course
        s, p, everything = course.set, course.progress, course.exercises
        at = next((i for i, e in enumerate(everything) if e.id == p.current), 0)
        exercise = everything[at]

        def move(n):
            p.current = everything[n].id
            desk.keep()
            self.build('answer')

        def typed():
            if self.input.toPlainText() == p.answers.get(exercise.id, ''):
                return                                      # coloring counts as a change of the text too
            p.answers[exercise.id] = self.input.toPlainText()
            over.setEnabled(True)
            desk.keep()

        def saw():                                          # a teacher wants to know whether an answer was written before or after looking
            if s and exercise.id not in p.first:
                p.shown[exercise.id] = True
                desk.keep()

        def start_over():
            if confirm(self.app, T('Start over?'), T('Your answers and your progress are deleted.'), T('Delete')):
                course.progress = core.Progress()
                desk.keep()
                self.build()

        def reveal(text, content, seen=None):
            def toggle():
                content.setVisible(b.isChecked())
                if seen:
                    seen()
            b = button(text, toggle, checkable=True)
            content.hide()
            return b

        self.input = text_area(p.answers.get(exercise.id, ''), 6, 'answer', self.app.prefs)
        self.input.setAccessibleName(T('Your answer'))
        self.input.textChanged.connect(typed)
        Shortcut(self.input, ['Ctrl+Return', 'Ctrl+Enter'], self.check)
        self.message, self.out = label(''), column(gap=8)
        self.message.hide()
        self.stop_button = button(T('Stop'), self.app.stop, 'danger')
        self.count, self.list = label(''), column(gap=10)
        self.mark = lambda: self._numbers(everything, p, at, move)
        self.mark()
        hint = paragraph(exercise.hint, 'notice') if exercise.hint else None
        solution = column(sql_block(format_sql(exercise.solution), self.app.prefs), label(T('One way to do it. Other queries with the same result are right too.'), 'hint')) if course.solutions else None
        back, onward = button(T('Previous'), lambda: move(at - 1)), button(T('Next'), lambda: move(at + 1))
        back.setEnabled(at > 0)
        onward.setEnabled(at < len(everything) - 1)
        over = button(T('Start over'), start_over)
        over.setEnabled(bool(p.solved or p.answers))
        about = T('{0} about {1}, checked automatically. They use their own copy of the data, so the database you have open is never changed.{2}',
                  T('{0}: questions', s.title) if s else T('Questions'), s.name if s else T('the sample library'),
                  T(' This set has one database, so answers are not tried on other rows.') if s and len(s.databases) < 2 else '')
        buttons = Flow(button(T('Check answer'), self.check, 'primary', 'Ctrl+Enter'), self.stop_button, reveal(T('Hint'), hint) if hint else None,
                       reveal(T('Solution'), solution, saw) if solution else None, button(T('Step by Step'), self.steps, tip=T('Shows what each clause of your answer does')), back, onward, over)
        self.stop_button.hide()
        return [self._bar(), paragraph(about), self.count, self.list, separator(), label(f'{at + 1}. {exercise.title}', 'exercise'), paragraph(exercise.task),
                rich(html.escape(T('Columns to show: ')) + bold(', '.join(exercise.columns))) if exercise.columns else None,
                self._data(course) if s else Fold(T('Tables and columns'), lambda: column(*(rich(f'{bold(t)}: {html.escape(columns)}') for t, columns in practice.TABLES.items()), gap=4)),
                self.input, buttons, hint, solution, self.message, self.out, self._hand_in(course) if s and not course.trial else None]

    def steps(self):
        """Plays the answer, right or wrong, on the data of the exercise."""
        found = split_statements(self.input.toPlainText())
        if found:
            self.app.tabs['steps'].open(found[0].sql, self.desk.course.databases[0])
        else:
            self.say(T('Write an answer first.'), 'error')

    def _numbers(self, everything, p, at, move):
        """The count and one button for each exercise, grouped by level."""
        solved, n = sum(e.id in p.solved for e in everything), len(everything)
        self.count.setText(T('All {0} exercises solved.', n) if solved == n else T('{0} of {1} exercises solved.', solved, n))
        levels = {}
        for i, e in enumerate(everything):
            done = e.id in p.solved
            b = button(f"{i + 1}{' ✓' if done else ''}", lambda i=i: move(i))
            b.setToolTip(html.escape(e.title))
            b.setAccessibleName(T('Exercise {0}, {1}{2}', i + 1, e.title, T(', solved') if done else ''))
            b.setMinimumWidth(46)
            b.setProperty('state', 'selected' if i == at else 'solved' if done else '')
            levels.setdefault(e.level, []).append(b)
        if all(len(buttons) <= 10 and len(level) <= 30 for level, buttons in levels.items()):
            replace_children(self.list, Flow(*(column(label(level, 'h3', wrap=False), row(*buttons, 'stretch', gap=6), gap=6) for level, buttons in levels.items()), gap=22))
        else:                                               # long lists need the whole width, to continue on the next line
            replace_children(self.list, *(column(label(level, 'h3'), Flow(*buttons), gap=6) for level, buttons in levels.items()))

    def say(self, text, role=''):
        self.message.setText(text)
        self.message.setVisible(bool(text))
        set_kind(self.message, role=role)

    def _rows(self, columns, rows):
        return [plain_table(columns, rows[:20], null='NULL'), label(T('{0} more rows.', len(rows) - 20), 'hint') if len(rows) > 20 else None]

    def check(self):
        """Checks the answer in the box."""
        if self.busy or self.app.running:
            return
        course, text = self.desk.course, self.input.toPlainText()
        p = course.progress
        exercise = next((e for e in course.exercises if e.id == p.current), course.exercises[0])

        def slow():
            self.stop_button.show()
            self.say(T('Running …'))
        wait, app = QTimer(self), QApplication.instance()
        wait.setSingleShot(True)
        wait.timeout.connect(slow)
        stopper = StopHere(self.stop_button, self.app.stop)
        replace_children(self.out)
        self.say('')
        self.busy = True
        try:
            with self.app.working(Watch(*course.databases)):
                wait.start(200)
                app.installEventFilter(stopper)
                r = practice.check(course.databases, exercise, text)
        except ERRORS as e:
            stopped = practice.is_stopped(e)
            if course.set and not stopped:
                core.note(p, exercise.id, text, False)
                self.desk.keep()
            self.say(T('The query was stopped.') if stopped else sentence(e, course.databases[0]), 'error')
        else:
            if course.set:
                core.note(p, exercise.id, text, r.ok)
            if r.ok and exercise.id not in p.solved:
                p.solved.append(exercise.id)
                self.mark()
            self.desk.keep()
            self.say(r.message, 'good' if r.ok else 'error')
            n = len(r.result.rows) if r.result else 0
            mine = [label(T('Your result, {0} {1}', n, T('row') if n == 1 else T('rows')), 'h3'), *self._rows(r.result.columns, r.result.rows)] if r.result else []
            expected = Fold(T('Show the expected result'), lambda: column(*self._rows(exercise.columns, r.expected))) if not r.ok and r.expected is not None else None
            replace_children(self.out, *mine, expected)
        finally:
            wait.stop()
            wait.deleteLater()
            app.removeEventFilter(stopper)
            self.stop_button.hide()
            self.busy = False
        later(self, lambda: self.area.ensureWidgetVisible(self.message, 0, 120))
        self._catch_up()

    def _catch_up(self):
        if self.stale:
            self.stale = False
            self.refresh()

    def _bar(self):
        """The row above the exercises."""
        desk, course = self.desk, self.desk.course
        if course.trial:
            def back():
                desk.choose(page='make')
            out = QFrame()
            out.setObjectName('trial')
            layout = QVBoxLayout(out)
            layout.setContentsMargins(12, 8, 12, 8)
            layout.addWidget(Flow(label(T('You are trying the set as a student. Nothing is saved.'), wrap=False), button(T('Back to editing'), back), gap=12))
            return out

        def chosen(set_id):
            desk.choose(next((c for c in desk.courses if c.id == set_id), None), focus='practiceSet')

        def remove():
            if confirm(self.app, T('Remove {0}?', course.set.title), T('The set, your answers and your progress in it are deleted from this computer. The file stays where it is.'), T('Remove')):
                desk.remove(course)
        sets = select([('', T('Built-in library exercises')), *((c.id, c.set.title) for c in desk.courses)], course.id if course.set else '', chosen, 'practiceSet')
        sets.setAccessibleName(T('Set ').strip())
        sets.setMaximumWidth(360)
        return Flow(label(T('Set ').strip(), wrap=False), sets, button(T('Load a set file'), lambda: pick(self.app)), button(T('Make a set'), self.start_draft),
                    button(T('Class results'), lambda: desk.show('results')), button(T('Remove this set'), remove, 'plain') if course.set else None)

    def _data(self, course):
        """Tables of the set with their first rows: the open database is another one, so this is where students see the data."""
        def first_rows(t, n):
            db = course.databases[0]
            r = db.query(f'SELECT * FROM {ident(t)} LIMIT 10', log=False)
            return column(label(T('The first 10 of {0} rows.', n) if n > 10 else practice.count_rows(n) + '.', 'hint'), plain_table(r.columns, r.rows, null='NULL'))

        def tables():
            db, out = course.databases[0], []
            for t in core.tables_of(db):
                n = db.value(f'SELECT count(*) FROM {ident(t)}')
                out.append(Fold(t, lambda t=t, n=n: first_rows(t, n), ', '.join(c.name for c in db.describe(t).columns)))
            copy = button(T('Open a copy of this database'), lambda: self.app.replace(lambda: Database(course.set.databases[0], course.set.name)), tip=T('Takes the place of the database you have open'))
            return column(*out, row(copy, 'stretch'))
        return Fold(T('Tables and rows'), tables)

    def _hand_in(self, course):
        """Name, result file and summary, below the exercises of a set."""
        saved = self.desk.storage.recall('student')
        saved = saved if isinstance(saved, dict) else {}
        student = {'id': saved['id'] if isinstance(saved.get('id'), str) else core.new_id('p'), 'name': saved['name'] if isinstance(saved.get('name'), str) else ''}

        def typed(text):
            student['name'] = text.strip()
            self.desk.later('student', lambda: self.desk.storage.remember('student', student))
        name = line_edit(student['name'], on_change=typed, name='studentName')
        name.setMaxLength(80)
        name.setAccessibleName(T('Your name ').strip())
        name.setFixedWidth(240)

        def send(action):
            def run():
                if student['name']:
                    action(core.result(course.set, course.progress, student['id'], student['name']))
                else:
                    self.app.toast(T('Enter your name first.'), True)
                    name.setFocus()
            return run

        def save(r):
            self.save_file(T('Save result file'), f"{file_name(course.set.title + ' ' + student['name'])}.lbresult", 'LiteBench (*.lbresult)', core.pack_result(r).encode())
        return column(separator(), label(T('For your teacher'), 'h3'), paragraph(T('The result lists each exercise with your attempts, the time of the first right answer and that answer.'), 'hint'),
                      Flow(label(T('Your name ').strip(), wrap=False), name, button(T('Save result file'), send(save)), button(T('Copy summary'), send(lambda r: copy_text(self.app, core.summary(r))))), gap=10)

    # ------------------------------------------------------------ the teacher makes a set

    def snapshot(self):
        """A copy of the open database for the draft."""
        if self.app.password:
            raise ValueError(T('An encrypted database is not put into a set, because everybody could read it there.'))
        data = core.clean(self.app.db.to_bytes())
        if len(data) > core.MAX_DATABASE:
            raise ValueError(T('The database is larger than {0} MB.', core.MAX_DATABASE // core.MB))
        return data

    def start_draft(self):
        def run():
            if not self.desk.draft:
                self.set_draft(core.Draft(core.new_id('s'), self.app.db.name, self.snapshot()))
            self.desk.show('make')
        return self.app.attempt(run)

    def set_draft(self, draft):
        self.desk.draft, self.desk.checks = draft, None
        self.desk.keep_draft()

    def update_draft(self, **changes):
        """Changes the draft and checks it again."""
        for name, value in changes.items():
            setattr(self.desk.draft, name, value)
        self.desk.checks = None
        self.desk.keep_draft()
        self.draw()
        self.timer.start(0)

    def make(self):
        """The page on which a teacher writes a set."""
        desk, d = self.desk, self.desk.draft
        title = line_edit(d.title, name='setTitle')
        title.setMaxLength(core.MAX_TITLE)

        def titled(text):
            d.title = text
            desk.keep_draft()
        title.textChanged.connect(titled)

        def shown(value):
            d.solutions = value
            desk.keep_draft()

        def new():
            if confirm(self.app, T('Start a new set?'), T('The exercises on this page are deleted. A saved set file stays.'), T('Start new')):
                def run():
                    self.set_draft(core.Draft(core.new_id('s'), self.app.db.name, self.snapshot()))
                    desk.show('make')
                self.app.attempt(run)

        def copy_again():
            def run():
                d.data, d.name = self.snapshot(), self.app.db.name
                if d.mode != 'file':
                    d.second = None
                self.set_draft(d)
                self.app.toast(T('The set now uses {0}.', d.name))
                desk.show('make')
            self.app.attempt(run)

        def try_it():
            def run():
                s = self.finished()
                s.title = d.title.strip() or T('Your set')
                desk.choose(Course(desk.storage, s, trial=True))
            self.app.attempt(run)

        def save():
            def run():
                s = self.finished()
                data = core.pack(s).encode()
                self.save_file(T('Save set file'), f'{file_name(s.title)}.lbset', 'LiteBench (*.lbset)', data)
            self.app.attempt(run)
        self.mode = select([('auto', T('Make it from this database')), ('file', T('My own file: {0}', d.second_name) if d.mode == 'file' else T('My own file …')), ('none', T('Do without'))], d.mode, self._other_rows, 'secondMode')
        self.mode.setAccessibleName(T('Other rows ').strip())
        self.mode.setMaximumWidth(420)
        self.exercise_list, self.about = column(gap=10), label('')
        self.draw()
        if desk.checks is None:
            self.timer.start(0)
        return [Flow(button(T('Back to the exercises'), lambda: desk.show()), button(T('New set'), new), button(T('Edit a set file'), self.edit_file)),
                paragraph(T('Write your own exercises. Students get one file with the exercises and a copy of the database, and every query with the right result is accepted.')),
                field(T('Title of the set'), title),
                rich(html.escape(T('Database: ')) + bold(d.name) + html.escape(T(', copied into the set.'))), Flow(button(T('Copy the open database again'), copy_again)),
                label(T('Exercises'), 'h3'), self.exercise_list, Flow(button(T('Add exercise'), lambda: self.edit(None), 'primary'), button(T('Try as a student'), try_it)),
                label(T('Second database'), 'h3'), Flow(label(T('Other rows ').strip(), wrap=False), self.mode), limited(self.about, 680),
                paragraph(T('Answers are also tried on a second database with other rows. This catches values that were typed in from the screen. Made automatically, it leaves out some rows and moves values between rows, and the keys and rules of the tables still hold. Use your own file, with the same tables, if your data follow a rule that the tables do not state, such as a total that repeats a sum. There you can also add rows that only just fit a condition, or only just do not.'), 'hint'),
                label(T('File'), 'h3'), check(T('Students may look at the solutions'), d.solutions, shown),
                paragraph(T('The file contains the solutions, because answers are checked without a server. They are not visible at a glance, but a determined student can read them. It also contains the whole database, so leave out rows that students must not see.'), 'notice'),
                Flow(button(T('Save set file'), save, 'primary'))]

    def draw(self, focus=''):
        """The list of exercises with what the check found. focus: accessible name of the button that gets the keyboard."""
        d, checks, mute = self.desk.draft, self.desk.checks, theme.colors['mute']

        def move(i, by):
            a = d.exercises
            for items in (a, checks) if checks else (a,):
                items[i], items[i + by] = items[i + by], items[i]
            self.desk.keep_draft()
            up, down = T('Move {0} up', a[i + by].title), T('Move {0} down', a[i + by].title)
            first, second = (up, down) if by < 0 else (down, up)
            self.draw(first if 0 < i + by < len(a) - 1 else second)

        def delete(e):
            if confirm(self.app, T('Delete {0}?', e.title), T('The exercise is removed from the set.'), T('Delete')):
                self.update_draft(exercises=[x for x in d.exercises if x is not e])

        def named(b, name, enabled=True):
            b.setAccessibleName(name)
            b.setEnabled(enabled)
            return b

        def card(i, e):
            r = checks[i] if checks else None
            level = f"{e.level}{T(', changes data') if e.change else ''}{T(', in this order') if e.ordered else ''}"
            found = []
            if r and r.error:
                found = [label(r.error, 'error')]
            elif r:
                found = [label(w, 'notice') for w in r.warnings] or [label(T('Works on both databases, and typed-in answers fail.') if r.tells else T('Works.'), 'good')]
            out = QFrame()
            out.setProperty('role', 'card')
            layout = QVBoxLayout(out)
            layout.setContentsMargins(12, 10, 12, 12)
            layout.setSpacing(8)
            for w in (rich(f"{bold(f'{i + 1}. {e.title}')} &nbsp;<small style=\"color: {mute}\">{html.escape(level)}</small>"), *found,
                      Flow(named(button(T('Edit'), lambda: self.edit(e)), T('Edit {0}', e.title)), named(button(T('Up'), lambda: move(i, -1)), T('Move {0} up', e.title), i > 0),
                           named(button(T('Down'), lambda: move(i, 1)), T('Move {0} down', e.title), i < len(d.exercises) - 1), named(button(T('Delete'), lambda: delete(e)), T('Delete {0}', e.title)))):
                layout.addWidget(w)
            return out
        cards = [card(i, e) for i, e in enumerate(d.exercises)]
        replace_children(self.exercise_list, *cards)
        self.exercise_list.setVisible(bool(cards))
        if not d.exercises:
            text = T('The second database is made after the first exercise.') if d.mode == 'auto' else ''
        elif checks is None:
            text = T('Checking the exercises …')
        elif d.mode == 'none':
            text = T('The set has one database, so an answer with typed-in values is accepted.')
        elif d.second:
            text = T('The second database is ready. It catches typed-in answers in {0} of {1} exercises.', sum(bool(c.tells) for c in checks), len(checks))
        elif self.desk.halted:
            text = T('Stopped before a second database was made. Change an exercise to try again.')
        else:
            text = T('No second database could be made from these rows. The set works with one, but an answer with typed-in values is accepted.')
        self.about.setText(text)
        self.about.setVisible(bool(text))
        for b in self.exercise_list.findChildren(QPushButton) if focus else ():
            if b.accessibleName() == focus:
                later(b, b.setFocus)         # it is on the screen then

    def examine(self):
        """Runs all solutions on both databases, after making the second one if it is missing or could be better."""
        desk, d = self.desk, self.desk.draft
        if d is None or desk.page != 'make' or desk.checks is not None:
            return
        if self.busy or self.app.running:
            self.timer.start(200)
            return
        watch, self.busy, desk.halted = Watch(seconds=SECONDS), True, False

        def reopen():
            watch.close()
            for data in (d.data, d.second):
                if data:
                    watch.add(core.open_database(data))

        def advice(e):
            watch.restart()
            found = core.examine(watch.dbs, e) if not self.app.stopped else None
            return core.Advice(error=T('The query was stopped.')) if self.app.stopped else found

        def pause():
            watch.restart()
            if watch.tick():
                raise Halt
        try:
            with self.app.working(watch):
                try:
                    reopen()
                    checks = [advice(e) for e in d.exercises]
                    if d.mode == 'auto' and checks and not self.app.stopped and (not d.second or any(c.error or not c.tells for c in checks)):
                        try:
                            d.second = core.second(d.data, d.exercises, pause)
                            desk.keep_draft()
                            reopen()
                            checks = [advice(e) for e in d.exercises]
                        except Halt:
                            desk.halted = True
                finally:
                    watch.close()
        except ERRORS as e:
            checks = [core.Advice(error=str(e)) for _ in d.exercises]
            self.app.toast(e, True)
        finally:
            self.busy = False
        desk.checks = checks
        self.draw()
        self._catch_up()

    def finished(self):
        """The draft as a set, when everything in it works."""
        d, checks = self.desk.draft, self.desk.checks
        if not d.exercises:
            raise ValueError(T('Add an exercise first.'))
        if checks is None:
            raise ValueError(T('The exercises are still being checked. Try again in a moment.'))
        bad = next((i for i, c in enumerate(checks, 1) if c.error), None)
        if bad:
            raise ValueError(T('Exercise {0} does not work yet.', bad))
        return core.ExerciseSet(d.set_id, d.title, d.name, list(d.exercises), [x for x in (d.data, d.second) if x], d.solutions, d.mode == 'auto')

    def _other_rows(self, mode):
        d = self.desk.draft
        if mode != 'file':
            self.update_draft(mode=mode, second=None)
            return
        self.mode.blockSignals(True)
        self.mode.setCurrentIndex(self.mode.findData(d.mode))
        self.mode.blockSignals(False)
        path, _ = QFileDialog.getOpenFileName(self.app, T('My own file …'), '', f"{T('SQLite databases')} ({DATABASES});;{T('All files')} (*)")
        if not path:
            return

        def run():
            found = self.app.read(path)
            if not found:
                return
            watch = Watch(found[0])
            try:
                second = core.clean(found[0].to_bytes())
                for data in (d.data, second):
                    watch.add(core.open_database(data))
                core.same_tables(*watch.dbs[1:])
            finally:
                watch.close()
            d.mode, d.second, d.second_name = 'file', second, Path(path).name
            self.set_draft(d)
            self.desk.show('make')
        self.app.attempt(run)

    def edit_file(self):
        path, _ = QFileDialog.getOpenFileName(self.app, T('Edit a set file'), '', 'LiteBench (*.lbset)')
        if not path:
            return

        def run():
            s = core.parse(Path(path).read_bytes())
            if self.desk.draft.exercises and not confirm(self.app, T('Replace the exercises on this page?'), T('The set in the file takes their place.'), T('Replace')):
                return
            data, second = (*s.databases, None)[:2]
            self.set_draft(core.Draft(s.id, s.name, data, s.title, second, 'none' if not second else 'auto' if s.derived else 'file', T('from the set file'), s.solutions, s.exercises))
            self.desk.show('make')
        self.app.attempt(run)

    def edit(self, e):
        """The form for one exercise. e: None for a new one"""
        def run():
            d = self.desk.draft
            form = ExerciseDialog(self.app, d, e)
            try:
                if form.ask():
                    self.update_draft(exercises=[form.made if x is e else x for x in d.exercises] if e else [*d.exercises, form.made])
            finally:
                form.close_database()
                form.deleteLater()
        self.app.attempt(run)

    # ------------------------------------------------------------ the results of a class

    def results(self):
        desk = self.desk
        groups = {r.set_id: r.set_title for r in desk.reports}
        if desk.group not in groups:
            desk.group = next(iter(groups), None)
        mine = [r for r in desk.reports if r.set_id == desk.group]
        table = core.table(mine)

        def load_results():
            paths, _ = QFileDialog.getOpenFileNames(self.app, T('Load result files'), '', 'LiteBench (*.lbresult)')
            for path in paths:
                load(self.app, path)

        def clear():
            desk.reports = []
            desk.show('results')

        def group(value):
            desk.group = value
            self.build('resultSet')

        def export():
            self.save_file(T('Export as CSV'), f'{file_name(groups[desk.group])}-results.csv', 'CSV (*.csv)', core.to_csv(mine).encode('utf-8-sig'))
        csv, empty = button(T('Export as CSV'), export), button(T('Clear the table'), clear)
        csv.setEnabled(bool(mine))
        empty.setEnabled(bool(mine))
        sets = select(list(groups.items()), desk.group, group, 'resultSet') if len(groups) > 1 else None
        if sets:
            sets.setAccessibleName(T('Set ').strip())
            sets.setMaximumWidth(360)
        return [Flow(button(T('Back to the exercises'), lambda: desk.show())), paragraph(T('Load the result files of your students to see them in one table.')),
                paragraph(T('Students save these files themselves and can edit them. Read them as a report by the student, not as proof.'), 'notice'),
                Flow(button(T('Load result files'), load_results, 'primary'), csv, empty, label(T('Set ').strip(), wrap=False) if sets else None, sets),
                *((label(groups[desk.group], 'h3'), self._class_table(table),
                   paragraph(T('✓ solved, ✗ not solved, with the number of attempts up to the first right answer. Click a cell to see the answer. A second file of the same student replaces an older one. The table is gone when LiteBench is closed.'), 'hint')) if mine else ())]

    def _class_table(self, table):
        """One line per student. A click or Enter on a cell shows the answer."""
        titles = [title for _, title in table.exercises]

        def mark(e):
            return f"{'✓' if e.solved else '✗'} {e.tries}" if e and (e.tries or e.solved) else '–'
        t = plain_table([T('Student'), T('Solved'), *(f'{i}. {title}' for i, title in enumerate(titles, 1))],
                        [[r.student_name, T('{0} of {1}', r.solved, len(titles)), *map(mark, answers)] for r, answers in table.students], max_rows=15)
        t.setObjectName('results')
        for line, (r, answers) in enumerate(table.students):
            for i, e in enumerate(answers):
                item = t.item(line, i + 2)
                item.setData(Qt.AccessibleTextRole, f'{r.student_name}, {titles[i]}: {core.cell(e)}')
                if e and (e.tries or e.solved):
                    item.setForeground(theme.color('leaf' if e.solved else 'brick'))

        def look(line, i):
            r, answers = table.students[line]
            e = answers[i - 2] if i > 1 else None
            if not e or not (e.tries or e.solved):
                return
            first = T(', first right answer on {0}', datetime.fromisoformat(e.first).astimezone().strftime('%d/%m/%Y, %H:%M:%S')) if e.first else ''
            text = core.cell(e) + first + '.'
            ask(self.app, f'{r.student_name}, {titles[i - 2]}', label(capital(text)), label(T('The solution was shown.')) if e.solution_shown else None,
                sql_block(e.answer, self.app.prefs, 360) if e.answer else None, ok=T('Done'), cancel=False)
        t.cellClicked.connect(look)
        Shortcut(t, ['Return', 'Enter'], lambda: look(t.currentRow(), t.currentColumn()))
        return t


def capital(text):
    """The first letter as a capital, in Turkish too, where i becomes İ."""
    first = 'İ' if i18n.current == 'tr' and text[:1] == 'i' else text[:1].upper()
    return first + text[1:]


# ---------------------------------------------------------------- the form for one exercise

class ExerciseDialog(Dialog):
    """The solution runs while it is typed, and its result is shown. After OK, `made` is the exercise.

    Window.working() would lock the keyboard and offer a Stop button that a dialog covers. So the form watches its queries itself:
    typing goes on, and every change of the solution stops the query of the old one."""

    def __init__(self, window, draft, e):
        x = e or practice.Exercise('', '', '', '', level=draft.exercises[-1].level if draft.exercises else '')

        def line(value, name):
            out = line_edit(value, name=name)
            out.setMaxLength(core.MAX_TITLE)
            return out
        title, level = line(x.title, 'exTitle'), line(x.level, 'exLevel')
        task, hint = text_area(x.task, 3, 'exTask'), text_area(x.hint, 2, 'exHint')
        solution = text_area(x.solution, 6, 'exSolution', window.prefs)
        ordered, ids = check(T('Rows must be in this order'), x.ordered), check(T('The number (id) of a new row must be the same too'), x.ids)
        shown, names = column(gap=8), Flow(gap=12)
        head = row(field(T('Title'), title), field(T('Level'), level, T('Exercises with the same level stand together.')), gap=12)
        for i in range(2):
            head.layout().setStretch(i, 1)
            head.layout().setAlignment(head.layout().itemAt(i).widget(), Qt.AlignTop)
        db = core.open_database(draft.data)
        super().__init__(window, T('Edit {0}', e.title) if e else T('New exercise'), head, field(T('Task'), task),
                         field(T('Solution'), solution, T('One SELECT, INSERT, UPDATE or DELETE that is right.')), shown, ordered, ids, names, field(T('Hint (optional)'), hint),
                         ok=T('Save exercise'), on_ok=self.save, wide=True)
        self.title, self.level, self.task, self.hint, self.solution, self.ordered, self.ids, self.shown, self.names = title, level, task, hint, solution, ordered, ids, shown, names
        self.draft, self.old, self.db, self.made = draft, e, db, None
        self.columns, self.inputs, self.labels = [], [], list(x.columns or ())
        self.is_change, self.turn, self.running, self.seen, self.typed = x.change, 0, False, None, x.solution
        ordered.setVisible(not x.change)
        ids.setVisible(x.change)
        levels = QCompleter(list(dict.fromkeys(o.level for o in draft.exercises)), level)
        levels.setCaseSensitivity(Qt.CaseInsensitive)
        level.setCompleter(levels)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.preview)
        solution.textChanged.connect(self._typed)
        self.finished.connect(self._leave)
        self.resize(self.width(), min(760, window.screen().availableGeometry().height() - 90))
        title.setFocus()
        self.timer.start(0)

    def close_database(self):
        self._leave()
        self.db.close()

    def _leave(self, *_):
        self.turn += 1
        self.timer.stop()

    def _typed(self):
        if self.solution.toPlainText() != self.typed:       # coloring counts as a change of the text too
            self.typed = self.solution.toPlainText()
            self.turn += 1
            self.timer.start(400)

    def accept(self):
        if self.running:                                    # stop the preview and save as soon as it has ended
            self.turn += 1
            later(self, self.accept, 50)
            return
        super().accept()

    def watched(self, fn, typing):
        """Runs fn for at most SECONDS. typing: input is handled meanwhile and stops it, otherwise input waits."""
        turn, last = self.turn, [time.monotonic()]

        def beat():
            if time.monotonic() - last[0] > .03:
                last[0] = time.monotonic()
                QApplication.processEvents(QEventLoop.AllEvents if typing else QEventLoop.ExcludeUserInputEvents, 5)
            return typing and turn != self.turn
        watch, self.running = Watch(self.db, seconds=SECONDS), True
        watch.set_progress(beat)
        try:
            return fn()
        finally:
            watch.set_progress(None)
            self.running = False

    def preview(self, typing=True):
        """Shows what the solution gives."""
        if self.running:
            self.timer.start(50)
            return
        self.timer.stop()
        sql, turn = self.solution.toPlainText().strip(), self.turn
        if sql == self.seen:
            return
        if not sql:
            self.seen, self.columns = sql, []
            self._name([])
            replace_children(self.shown, label(T('The result of the solution appears here.'), 'hint'))
            return
        try:
            change = core.changes(sql)
        except ValueError as error:
            self._fail(sql, capital(str(error)))
            return
        try:
            found = self.watched(lambda: core.outcome(self.db, practice.Exercise('', '', '', sql, change=change)), typing)
        except ERRORS as error:
            if turn == self.turn:
                self._fail(sql, T('The solution takes too long.') if practice.is_stopped(error) else sentence(error, self.db))
            return
        if turn != self.turn:
            return
        self.seen, self.is_change = sql, change
        self.ordered.setVisible(not change)
        self.ids.setVisible(change)
        self._name(found.columns)
        if change:
            rows = [[t.name, len(t.touched) - t.removed, len(t.added), t.removed] for t in found.tables if t.touched or t.added]
            replace_children(self.shown, label(T('What the solution changes'), 'h3'), plain_table([T('Table'), T('Changed'), T('Added'), T('Removed')], rows) if rows else label(T('Nothing.')),
                             label(T('Afterwards all rows of all tables are compared, in any order. The number that SQLite gives to a new row may differ.'), 'hint'))
        else:
            n = len(found.rows)
            replace_children(self.shown, label(T('Expected result, {0} {1}', n, T('row') if n == 1 else T('rows')), 'h3'), plain_table(found.columns, found.rows[:10]),
                             label(T('{0} more rows.', n - 10), 'hint') if n > 10 else None)

    def _fail(self, sql, text):
        self.seen = sql
        replace_children(self.shown, label(text, 'error'))

    def _name(self, columns):
        """One field for the name of each column. Names that were typed stay with columns that are still there."""
        if columns == self.columns:
            return
        typed, before, self.inputs = [i.text() for i in self.inputs], self.columns, []
        for i, c in enumerate(columns):
            known = typed[before.index(c)] if c in before else self.labels[i] if not before and i < len(self.labels) else ''
            e = line_edit((known or c)[:core.MAX_TITLE], name=f'exColumn{i}')
            e.setMaxLength(core.MAX_TITLE)
            e.setFixedWidth(230)
            self.inputs.append(e)
        self.columns = list(columns)
        self.names.set_children([field(T('Column {0}', i), e) for i, e in enumerate(self.inputs, 1)])
        self.names.setVisible(bool(columns))

    def save(self):
        self.preview(typing=False)
        d, e, sql = self.draft, self.old, self.solution.toPlainText().strip()
        made = core.exercise({'id': e.id if e and e.solution == sql else core.new_id('e'), 'title': self.title.text(), 'level': self.level.text(), 'task': self.task.toPlainText(),
                              'solution': sql, 'hint': self.hint.toPlainText(), 'ordered': self.ordered.isChecked() and not self.is_change, 'ids': self.ids.isChecked() and self.is_change,
                              'columns': [i.text().strip() for i in self.inputs] or ['?']}, d.exercises.index(e) + 1 if e else len(d.exercises) + 1)
        found = self.watched(lambda: core.examine([self.db], made), typing=False)
        if found.error:
            raise ValueError(found.error)
        self.made = made
