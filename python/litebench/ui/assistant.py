"""The Ask line of Execute SQL: a question in plain words becomes SQL in the editor. Nothing runs by itself. The network part is core/assistant.py."""
import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QProgressBar, QSizePolicy, QVBoxLayout

from ..core import assistant
from ..core.i18n import T
from .prefs import home
from .widgets import ERRORS, Shortcut, button, label, line_edit, row, set_kind


class AskBar(QFrame):
    answered = Signal(int, str, str, str)                   # number of the question, SQL, text, error: sent by the thread

    def __init__(self, tab):
        super().__init__()
        self.tab, self.number, self.job = tab, 0, None
        self.setObjectName('findBar')
        self.question = line_edit(placeholder=T('For example: which members have never borrowed a book?'))
        self.question.setAccessibleName(T('Question in plain words'))
        self.question.setMaxLength(2000)
        self.question.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.question.returnPressed.connect(self.write)
        self.write_button = button(T('Write the SQL'), self.write, 'primary', icon='ask')
        self.explain_button = button(T('Explain my SQL'), self.explain, tip=T('Explains the statement at the cursor'))
        self.stop_button = button(T('Cancel'), self.cancel)
        self.busy = QProgressBar()
        self.busy.setRange(0, 0)
        self.busy.setTextVisible(False)
        self.busy.setFixedHeight(3)
        self.text = label('')
        self.text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.note = label(T('A language model on the internet writes the answer, so check it. It gets your question, your SQL and the names of tables and columns, never the rows.'), 'hint')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(6)
        for w in (self.question, row(self.write_button, self.explain_button, self.stop_button, button(T('Close'), self.close_bar, 'plain'), 'stretch', gap=8), self.busy, self.text, self.note):
            layout.addWidget(w)
        self.answered.connect(self._show)
        Shortcut(self, 'Esc', self.close_bar)
        self._waiting(False)
        self.hide()

    def open(self):
        self.show()
        self.question.setFocus()
        self.question.selectAll()

    def close_bar(self):
        self.cancel()
        self.hide()
        self.tab.input.setFocus()

    def _waiting(self, on):
        self.busy.setVisible(on)
        self.stop_button.setVisible(on)
        self.write_button.setEnabled(not on)
        self.explain_button.setEnabled(not on)

    def say(self, text, error=False):
        set_kind(self.text, role='error' if error else '')
        self.text.setText(text)
        self.text.setVisible(bool(text))

    # ---------------------------------------------------------------- the three questions

    def write(self):
        text = self.question.text().strip()
        if text:
            self._ask('write', question=text)
        else:
            self.say(T('Write a question first.'))
            self.question.setFocus()

    def explain(self):
        s = self.tab.current_statement()
        if s:
            self._ask('explain', sql=s.sql)
        else:
            self.say(T('There is no SQL in the editor.'))

    def fix(self):
        """For the statement that failed in the last run."""
        e = self.tab.editor
        if e.failed:
            self.show()
            self._ask('fix', sql=e.failed[0], error=e.failed[1])

    def _ask(self, kind, **parts):
        if self.job:
            return
        place = assistant.settings(home())
        if not place:
            self.say(T('This copy of LiteBench has no ask service. README.md says how to set one up.'), True)
            return
        try:
            schema = assistant.structure(self.tab.app.db)
        except ERRORS as e:
            self.say(str(e), True)
            return
        self.number += 1
        number, self.job = self.number, (kind, self.tab.editor, parts.get('sql', ''))
        self.say(T('Thinking …'))
        self._waiting(True)

        def run():
            try:
                found = (*assistant.ask(place, kind, schema, **parts), '')
            except assistant.AskError as e:
                found = ('', '', str(e))
            try:
                self.answered.emit(number, *found)
            except RuntimeError:                            # the window was closed meanwhile
                pass
        threading.Thread(target=run, daemon=True).start()

    def cancel(self):
        if self.job:
            self.number += 1                                # the answer that still comes belongs to no question
            self.job = None
            self._waiting(False)
            self.say('')

    def _show(self, number, sql, text, error):
        if number != self.number or not self.job:
            return
        (kind, editor, old), self.job = self.job, None
        self._waiting(False)
        if error or not sql:
            self.say(error or text or T('There is no answer to this question.'), bool(error))
            return
        tab, db = self.tab, self.tab.app.db
        if editor not in tab.editors:
            self.say(T('The editor of this question was closed.'))
            return
        tab.open(tab.editors.index(editor))
        whole = editor.edit.text()
        at = whole.find(old) if kind == 'fix' else -1
        if at >= 0:
            end = at + len(old)
            if sql.endswith(';') and whole[end:end + 1] == ';':
                end += 1
            editor.edit.splice(at, end, sql)
        else:
            gap = '\n\n' if whole.strip() else ''
            at = len(whole.rstrip()) + len(gap)
            editor.edit.splice(len(whole.rstrip()), len(whole), gap + sql + '\n')
        editor.edit.select(at, at + len(sql))
        wrong = assistant.problem(db, sql)
        parts = [text, T('SQLite does not accept it yet: {0}.', wrong.rstrip('.')) if wrong else T('This statement changes data. Read it before you run it.') if tab.writes(db, sql) else T('Execute All now runs only this selected statement.')]
        self.say(' '.join(filter(None, parts)), bool(wrong))
        editor.edit.setFocus()
