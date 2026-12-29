"""The Ask line, with a small server on this computer in place of the real service."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import ui

from litebench.core import assistant, i18n
from litebench.core.database import Database


class Service:
    def __init__(self):
        self.asked, self.reply, self.wait = [], (200, {'sql': '', 'text': ''}), 0
        service = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                service.asked.append((self.headers, json.loads(self.rfile.read(int(self.headers['Content-Length'])))))
                time.sleep(service.wait)
                status, data = service.reply
                body = data if isinstance(data, bytes) else json.dumps(data).encode()
                try:
                    self.send_response(status)
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

            def log_message(self, *args):
                pass
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.place = {'address': f'http://127.0.0.1:{self.server.server_port}/ask', 'password': 'pass-for-tests'}
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def service(monkeypatch):
    s = Service()
    monkeypatch.setattr(assistant, 'settings', lambda *folders: s.place)
    yield s
    s.server.shutdown()
    s.server.server_close()


@pytest.fixture
def window():
    w = ui.open_window(start='execute', sidePanel=False)
    yield w
    ui.close_window(w)


def finish(bar):
    for _ in range(200):
        if not bar.job:
            return
        ui.wait(20)
    raise AssertionError('no answer')


def ask(window, question):
    ui.click(window.tab, 'Ask')
    bar = window.tab.asking
    bar.question.setText(question)
    ui.click(bar, 'Write the SQL')
    return bar


def test_a_question_becomes_selected_sql_and_does_not_run(window, service):
    service.reply = 200, {'sql': 'SELECT name\nFROM authors;', 'text': 'All names.'}
    before, service.wait = window.tab.editor.text, .3
    bar = ask(window, 'who wrote?')
    assert bar.stop_button.isVisible() and not bar.write_button.isEnabled()
    finish(bar)
    tab = window.tab
    a, b = tab.input.selection()
    assert tab.editor.text.startswith(before.rstrip()) and tab.editor.text[a:b] == 'SELECT name\nFROM authors;'
    assert 'All names.' in bar.text.text() and tab.editor.result is None
    headers, sent = service.asked[0]
    assert headers['X-LiteBench'] == 'pass-for-tests' and sent['question'] == 'who wrote?' and sent['kind'] == 'write' and sent['language'] == 'en'
    assert 'CREATE TABLE' in sent['schema'] and 'Huzur' not in json.dumps(sent, ensure_ascii=False)       # names and types, no rows
    ui.shot(window, 'ask')
    tab.run()
    assert tab.editor.result.columns == ['name']


def test_changes_and_mistakes_are_named(window, service):
    service.reply = 200, {'sql': 'DELETE FROM loans;', 'text': ''}
    bar = ask(window, 'remove')
    finish(bar)
    assert 'changes data' in bar.text.text() and window.db.value('SELECT count(*) FROM loans') == 420
    service.reply = 200, {'sql': 'SELECT nam FROM authors;', 'text': ''}
    bar.write()
    finish(bar)
    assert 'does not accept it yet: no such column: nam.' in bar.text.text()


def test_a_failed_statement_can_be_fixed(window, service):
    tab = window.tab
    assert not tab.fix_button.isVisible()
    tab.set_text('SELECT 1;\nSELECT titel FROM books;\nSELECT 2;')
    tab.run()
    service.reply = 200, {'sql': 'SELECT title FROM books;', 'text': 'The column is title.'}
    ui.click(tab, 'Suggest a fix')
    finish(tab.asking)
    sent = service.asked[0][1]
    assert sent['kind'] == 'fix' and sent['sql'] == 'SELECT titel FROM books' and 'titel' in sent['error']
    assert tab.editor.text == 'SELECT 1;\nSELECT title FROM books;\nSELECT 2;'
    tab.run()
    assert not tab.fix_button.isVisible() and len(tab.editor.result.rows) == 31


def test_explain_changes_nothing(window, service):
    service.reply = 200, {'sql': '', 'text': 'It counts.'}
    ui.click(window.tab, 'Ask')
    before = window.tab.editor.text
    ui.click(window.tab, 'Explain my SQL')
    finish(window.tab.asking)
    assert window.tab.asking.text.text() == 'It counts.' and window.tab.editor.text == before and service.asked[0][1]['sql'].startswith('SELECT')


def test_cancel_and_closing_the_editor(window, service):
    service.reply, service.wait = (200, {'sql': 'SELECT 1;', 'text': ''}), .3
    before = window.tab.editor.text
    bar = ask(window, 'slow')
    ui.click(bar, 'Cancel')
    ui.wait(500)
    assert window.tab.editor.text == before and bar.write_button.isEnabled() and not bar.busy.isVisible()
    window.tab.new()
    bar.write()
    window.tab.close_editor(1)
    finish(bar)
    assert 'was closed' in bar.text.text()
    assert window.tab.editor.text == before and not bar.job
    ui.click(bar, 'Close')
    assert not bar.isVisible()


@pytest.mark.parametrize('reply, text', [((429, {'error': 'minute'}), 'Wait a minute'), ((429, {'error': 'day'}), 'used up'), ((502, {'error': 'key'}), 'could not answer'), ((403, {'error': 'password'}), 'this version'),
                                         ((502, b'<html>'), 'could not answer'), ((200, b'[]'), 'could not answer'), ((502, b'[]'), 'could not answer')])
def test_errors_are_explained(window, service, reply, text):
    service.reply = reply
    bar = ask(window, 'x')
    finish(bar)
    assert text in bar.text.text() and bar.write_button.isEnabled()


def test_without_a_service_or_a_connection(window, monkeypatch):
    monkeypatch.setattr(assistant, 'settings', lambda *folders: None)
    bar = ask(window, 'x')
    assert 'no ask service' in bar.text.text() and not bar.job
    monkeypatch.setattr(assistant, 'settings', lambda *folders: {'address': 'http://127.0.0.1:9/ask', 'password': 'x'})
    bar.write()
    finish(bar)
    assert 'cannot be reached' in bar.text.text()


def test_settings_only_take_a_safe_address(tmp_path):
    file = tmp_path / 'assistant.json'
    for text, good in (('{"address": "http://example.org/ask", "password": "p"}', False), ('{', False), ('{"address": "https://example.org/ask", "password": "p"}', True)):
        file.write_text(text, encoding='utf-8')
        assert (assistant.settings(tmp_path) or {}).get('address') == ('https://example.org/ask' if good else (assistant.settings() or {}).get('address'))


def test_a_huge_structure_is_not_cut(monkeypatch):
    monkeypatch.setattr(assistant, 'LARGEST', 20)
    db = Database()
    db.con.execute('CREATE TABLE a_table_with_a_name(x INTEGER)')
    with pytest.raises(assistant.AskError):
        assistant.structure(db)
    assert i18n.current in ('en', 'tr')
