"""Questions in plain words: sends them with the structure of the database to the ask service (server/litebench_ask.py) and returns its answer.

Only names, types and the SQL of tables and views leave the computer, never rows. The address stands in assistant.json, which is not part of the source code:
{"address": "https://…/ask", "password": "…"}. The password only keeps strangers out of the service; the API key is on the server alone.
"""
import json
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path

from . import i18n
from .i18n import T

FILE = 'assistant.json'
LARGEST = 150_000                                           # characters; the service takes a little more


class AskError(ValueError):
    pass


def settings(*folders):
    """Address and password from the first folder that has the file, or None: the settings folder first, then the one inside the program."""
    for folder in (*folders, Path(__file__).resolve().parent.parent / 'data'):
        try:
            found = json.loads((Path(folder) / FILE).read_text(encoding='utf-8'))
            if str(found['address']).startswith(('https://', 'http://127.0.0.1', 'http://localhost')) and found['password']:
                return found
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def structure(db):
    """The CREATE statements of all tables and views. They hold no rows."""
    text = '\n\n'.join(f'{o.sql};' for o in db.objects() if o.type in ('table', 'view') and o.kind != 'shadow' and o.sql)
    if len(text) > LARGEST:
        raise AskError(T('The structure of this database is too large to send.'))
    return text


def _reason(code):
    return {'minute': T('Too many questions at once. Wait a minute.'), 'day': T('The questions for today are used up. Try again tomorrow.'), 'busy': T('The service is busy. Try again in a moment.'),
            'large': T('The question is too long.'), 'refused': T('There is no answer to this question.'), 'password': T('The service does not accept this version of LiteBench.')}.get(code, T('The service could not answer. Try again later.'))


def ask(place, kind, schema, question='', sql='', error=''):
    """kind: write, explain or fix. Returns (sql, text), or raises AskError. It waits for the network, so call it from a thread."""
    data = json.dumps(dict(kind=kind, question=question, schema=schema, sql=sql, error=error, language=i18n.current)).encode()
    request = urllib.request.Request(place['address'], data, {'Content-Type': 'application/json', 'X-LiteBench': place['password'], 'User-Agent': 'LiteBench'})
    try:
        with urllib.request.urlopen(request, timeout=100) as reply:
            found = json.loads(reply.read(1_000_000))
        return str(found['sql']).strip(), str(found['text']).strip()
    except urllib.error.HTTPError as e:
        try:
            code = json.loads(e.read(10_000)).get('error')
        except (ValueError, AttributeError, OSError):
            code = ''
        raise AskError(_reason(code)) from e
    except OSError as e:
        raise AskError(T('The service cannot be reached. Check the internet connection.')) from e
    except (ValueError, KeyError, TypeError) as e:
        raise AskError(_reason('')) from e


def problem(db, sql):
    """What SQLite says against a statement without running it, or ''."""
    try:
        for _ in db.con.execute('EXPLAIN ' + sql):
            break
        return ''
    except (sqlite3.Error, sqlite3.Warning) as e:
        return str(e)
