"""The ask service with a stand-in for the model."""
import json
import threading
import urllib.error
import urllib.request
from types import SimpleNamespace as Fake

import anthropic
import httpx2
import litebench_ask as ask
import pytest

GOOD = {'kind': 'write', 'question': 'names?', 'schema': 'CREATE TABLE a(b);', 'language': 'tr'}


class Model:
    def __init__(self):
        self.calls, self.stop, self.text, self.error = [], 'end_turn', '{"sql": " SELECT 1; ", "text": "Bir."}', None
        self.beta = Fake(messages=Fake(create=self.create))

    def create(self, **call):
        self.calls.append(call)
        if self.error:
            raise self.error
        return Fake(stop_reason=self.stop, content=[Fake(type='thinking', thinking=''), Fake(type='text', text=self.text)])


@pytest.fixture
def running():
    model = Model()
    server = ask.service(model, 'a password for tests', ask.Limits(3, 5), 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def post(data, password='a password for tests', path='/ask', address='1.1.1.1'):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(f'http://127.0.0.1:{server.server_port}{path}', body, {'X-LiteBench': password, 'X-Forwarded-For': address})) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
    yield model, post
    server.shutdown()
    server.server_close()


def test_a_question_is_answered(running):
    model, post = running
    assert post(GOOD) == (200, {'sql': 'SELECT 1;', 'text': 'Bir.'})
    call = model.calls[0]
    assert 'Turkish' in call['system'] and '<structure>\nCREATE TABLE a(b);' in call['messages'][0]['content'] and '<error>' not in call['messages'][0]['content']


def test_strangers_and_wrong_requests_never_reach_the_model(running):
    model, post = running
    assert post(GOOD, 'wrong') == (403, {'error': 'password'})
    assert post(GOOD, path='/other')[0] == 404
    for body in (b'{', b'[]', {**GOOD, 'kind': 'chat'}, {**GOOD, 'question': ' '}, {'kind': 'fix', 'question': 'x'}):
        assert post(body) == (400, {'error': 'request'})
    assert post(b'x' * (ask.LARGEST + 1))[0] == 413
    assert not model.calls


def test_limits(running):
    model, post = running
    assert [post(GOOD)[0] for _ in range(4)] == [200, 200, 200, 429]
    assert [post(GOOD, address='2.2.2.2')[1].get('error') for _ in range(3)] == [None, None, 'day'] and len(model.calls) == 5


def test_limits_open_again():
    now = [0]
    limits = ask.Limits(1, 2, lambda: now[0])
    limits.take('a')
    with pytest.raises(ask.Refused):
        limits.take('a')
    now[0] = 61
    limits.take('a')
    now[0] = 86401
    limits.take('a')


@pytest.mark.parametrize('stop, text, code', [('refusal', '', 'refused'), ('max_tokens', '{"sql', 'model'), ('schema_enforcement_failed', '{}', 'model'), ('end_turn', '{}', 'model')])
def test_unusable_answers(running, stop, text, code):
    model, post = running
    model.stop, model.text = stop, text
    assert post(GOOD) == (502, {'error': code})


@pytest.mark.parametrize('kind, status, code', [(anthropic.AuthenticationError, 401, 'key'), (anthropic.RateLimitError, 429, 'busy'), (anthropic.InternalServerError, 500, 'model')])
def test_errors_of_the_api(running, kind, status, code):
    model, post = running
    model.error = kind('no', response=httpx2.Response(status, request=httpx2.Request('POST', 'https://example.org')), body=None)
    assert post(GOOD)[1] == {'error': code}
