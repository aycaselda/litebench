"""How a query works: takes a SELECT apart and runs it clause by clause, in the order in which SQL thinks about it.

    FROM, each JOIN, WHERE, GROUP BY, HAVING, SELECT, DISTINCT, ORDER BY, LIMIT

Every stage is a real query on the open database, so what is shown is what SQLite answers. Nothing is written.
"""
import re
from dataclasses import dataclass, field

from .ddl import unquote
from .i18n import T
from .sqltext import ident, tokenize

SHOWN = 200                                                 # rows of a stage that are read; the numbers count all of them
AGGREGATES = frozenset('COUNT SUM AVG TOTAL GROUP_CONCAT STRING_AGG JSON_GROUP_ARRAY JSON_GROUP_OBJECT MIN MAX'.split())
JOIN_WORDS = frozenset('NATURAL LEFT RIGHT FULL OUTER INNER CROSS JOIN'.split())


@dataclass
class Stage:
    kind: str                   # from, join, where, group, having, select, distinct, order, limit
    title: str                  # the clause: 'JOIN books'
    span: tuple                 # its place in the text of the query
    text: str                   # what happens here
    columns: list
    rows: list
    total: int                  # rows after this stage
    before: int = None          # rows before it
    kept: list = None           # where, having: for each row whether it stays
    groups: list = None         # group: for each row the number of its group
    fresh: list = field(default_factory=list)       # positions of columns that are new in this stage


@dataclass
class Source:
    text: str                   # as written, without the join words
    name: str                   # how the query calls it, or ''
    sql: str                    # everything of FROM up to here
    joined: str                 # '', 'JOIN', 'LEFT JOIN', ','
    condition: str
    span: tuple


@dataclass
class Query:
    prefix: str                 # WITH ...
    distinct: bool
    items: list                 # [(expression, name)]
    clauses: dict               # {'WHERE': (text, span)}
    sources: list


def _tokens(sql):
    """[(kind, WORD, start, end, depth)] without spaces and comments"""
    out, depth = [], 0
    for t in tokenize(sql):
        if t.kind in ('space', 'comment'):
            continue
        if t.text == ')':
            depth -= 1
        out.append((t.kind, t.text.upper() if t.kind in ('keyword', 'word') else t.text, t.start, t.start + len(t.text), depth))
        if t.text == '(':
            depth += 1
    return out


def _split(tokens, is_break):
    parts, now = [], []
    for t in tokens:
        if t[4] == 0 and is_break(t):
            parts.append(now)
            now = []
        else:
            now.append(t)
    return [*parts, now]


def parse(sql):
    """Takes one SELECT apart. ValueError when it is something else, or a form that cannot be shown."""
    tokens = _tokens(sql)
    if tokens and tokens[-1][1] == ';':
        tokens.pop()
    main = next((i for i, t in enumerate(tokens) if t[4] == 0 and t[1] in ('SELECT', 'INSERT', 'UPDATE', 'DELETE', 'REPLACE', 'VALUES')), None)
    if main is None or tokens[main][1] != 'SELECT' or tokens[0][1] not in ('SELECT', 'WITH'):
        raise ValueError(T('Only a SELECT can be shown step by step.'))
    prefix, body = sql[:tokens[main][2]] if main else '', tokens[main + 1:]
    end = tokens[-1][3]
    if any(t[4] == 0 and t[1] in ('UNION', 'EXCEPT', 'INTERSECT') for t in body):
        raise ValueError(T('This query joins several SELECTs with UNION, EXCEPT or INTERSECT. Run one of them alone to see its steps.'))
    if any(t[1] in ('?', ':', '@', '$') for t in body):
        raise ValueError(T('A query with parameters cannot be shown step by step.'))
    marks = []                                              # [(clause, index of its first token, index of the first token after its name)]
    for i, t in enumerate(body):
        if t[4] or t[0] != 'keyword':
            continue
        if t[1] == 'FROM' and not (i and body[i - 1][1] == 'DISTINCT' and i > 1):      # a IS DISTINCT FROM b
            marks.append(('FROM', i, i + 1))
        elif t[1] in ('WHERE', 'HAVING', 'WINDOW', 'LIMIT'):
            marks.append((t[1], i, i + 1))
        elif t[1] in ('GROUP', 'ORDER') and i + 1 < len(body) and body[i + 1][1] == 'BY':
            marks.append((t[1], i, i + 2))
    first = marks[0][1] if marks else len(body)
    chosen = body[:first]
    distinct = bool(chosen) and chosen[0][1] == 'DISTINCT'
    if chosen and chosen[0][1] in ('DISTINCT', 'ALL'):
        chosen = chosen[1:]
    if not chosen:
        raise ValueError(T('The query is not complete.'))
    clauses, tokens_of = {'SELECT': (sql[chosen[0][2]:chosen[-1][3]], (tokens[main][2], chosen[-1][3]))}, {}
    for n, (name, at, inside) in enumerate(marks):
        stop = marks[n + 1][1] if n + 1 < len(marks) else len(body)
        part = body[inside:stop]
        if not part:
            raise ValueError(T('The query is not complete.'))
        clauses[name], tokens_of[name] = (sql[part[0][2]:part[-1][3]], (body[at][2], part[-1][3])), part
    if 'FROM' not in clauses:
        raise ValueError(T('This query reads no table, so there are no steps to show.'))
    items = [_item(sql, p) for p in _split(chosen, lambda t: t[1] == ',') if p]
    clauses['ALL'] = (sql[tokens[main][2]:end], (tokens[main][2], end))
    return Query(prefix, distinct, items, clauses, _sources(sql, tokens_of['FROM'], clauses['FROM'][1][0]))


def _item(sql, part):
    """(expression, name) of one entry of the SELECT list"""
    top = [t for t in part if t[4] == 0]
    if len(part) > 2 and part[-2][1] == 'AS' and part[-2][4] == 0:
        return sql[part[0][2]:part[-3][3]], unquote(sql[part[-1][2]:part[-1][3]])
    if len(top) > 1 and part[-1][0] in ('word', 'name') and part[-1][4] == 0 and part[-2][1] not in ('.', '+', '-', '*', '/', '%', '|', '=', '<', '>', '&', '~') and part[-2][0] != 'keyword':
        return sql[part[0][2]:part[-2][3]], unquote(sql[part[-1][2]:part[-1][3]])
    return sql[part[0][2]:part[-1][3]], ''


def _sources(sql, part, start):
    out, i, begin = [], 0, part[0][2]
    while i < len(part):
        first, words = i, []
        if out:
            if part[i][1] == ',':
                words, i = [','], i + 1
            else:
                while i < len(part) and part[i][1] in JOIN_WORDS:
                    words.append(part[i][1])
                    i += 1
        body = i
        while i < len(part) and not (part[i][4] == 0 and (part[i][1] == ',' or part[i][1] in JOIN_WORDS and part[i][0] == 'keyword')):
            i += 1
        if i == body or (out and not words):
            raise ValueError(T('The query is not complete.'))
        piece = part[body:i]
        on = next((n for n, t in enumerate(piece) if t[4] == 0 and t[1] in ('ON', 'USING')), None)
        table = piece[:on] if on is not None else piece
        if not table:
            raise ValueError(T('The query is not complete.'))
        out.append(Source(sql[table[0][2]:table[-1][3]], _called(sql, table), sql[begin:piece[-1][3]], ' '.join(words), sql[piece[on][2]:piece[-1][3]] if on is not None else '',
                          (start if not out else part[first][2], piece[-1][3])))
    return out


def _called(sql, table):
    """The name by which the query addresses a table: its alias or its own name. '' for a bracket without a name."""
    top = [t for t in table if t[4] == 0]
    cut = next((i for i, t in enumerate(top) if t[1] in ('INDEXED', 'NOT') and i), len(top))
    last = top[:cut][-1]
    return unquote(sql[last[2]:last[3]]) if last[0] in ('word', 'name', 'string') or (last[0] == 'keyword' and len(top) == 1) else _function(sql, top) if last[1] == ')' else ''


def _function(sql, top):
    """json_each(x) is called json_each"""
    return unquote(sql[top[0][2]:top[0][3]]) if top[0][0] == 'word' else ''


def is_total(expression):
    """Does it use count(), sum() and the like over all rows of a group? count(*) OVER (...) does not."""
    tokens = _tokens(expression)
    for i, t in enumerate(tokens[:-1]):
        if t[1] in AGGREGATES and t[0] in ('word', 'keyword') and tokens[i + 1][1] == '(':
            inner = tokens[i + 2:]
            close = next((n for n, x in enumerate(inner) if x[1] == ')' and x[4] == t[4]), len(inner))
            if t[1] in ('MIN', 'MAX') and any(x[1] == ',' and x[4] == t[4] + 1 for x in inner[:close]):
                continue                                    # min(a, b) of one row
            after = [x[1] for x in inner[close + 1:] if x[4] == t[4]]
            if after[:1] == ['FILTER']:
                after = after[3:]
            if after[:1] != ['OVER'] and not _inside_select(tokens, i):
                return True
    return False


def _inside_select(tokens, i):
    """A subquery has groups of its own."""
    depth = tokens[i][4]
    for t in reversed(tokens[:i]):
        if t[4] < depth:
            depth = t[4]
        elif t[4] == depth and t[1] == 'SELECT' and depth > 0:
            return True
    return False


def _with_names(expression, items):
    """Puts the expression of the SELECT list in place of its name:  loans > 3  ->  (count(*)) > 3"""
    known, tokens, out, at = {name.lower(): e for e, name in items if name}, _tokens(expression), '', 0
    for i, t in enumerate(tokens):
        word = unquote(expression[t[2]:t[3]]).lower() if t[0] in ('word', 'name') else ''
        if word in known and not (i and tokens[i - 1][1] == '.') and not (i + 1 < len(tokens) and tokens[i + 1][1] in ('.', '(')):
            out += expression[at:t[2]] + f'({known[word]})'
            at = t[3]
    return out + expression[at:]


def explain(db, sql, beat=None):
    """[Stage] for a SELECT. beat() is called between the queries. Errors of SQLite are passed on."""
    q = parse(sql)
    stages, C = [], q.clauses

    def ask(text, limit=SHOWN):
        if beat:
            beat()
        return db.query(q.prefix + text, limit=limit, log=False)

    def count(text):
        return ask(f'SELECT count(*) FROM ({text})').rows[0][0]

    def either(make, *expressions):
        """SQLite accepts names of the SELECT list in WHERE, GROUP BY and HAVING, but not in the queries made here."""
        try:
            return make(*expressions)
        except Exception as e:
            if 'no such column' not in str(e) and 'misuse' not in str(e):
                raise
            return make(*(_with_names(x, q.items) for x in expressions))

    # the whole query first: if it is wrong, its own message is the clearest one
    final = ask(C['ALL'][0])

    # ---- FROM and JOIN
    wide, before = [], None
    for n, s in enumerate(q.sources):
        old = len(wide)
        if all(x.name for x in q.sources[:n + 1]):
            star, wide = ', '.join(f'{ident(x.name)}.*' for x in q.sources[:n + 1]), []
            for x in q.sources[:n + 1]:
                found = ask(f'SELECT {ident(x.name)}.* FROM {s.sql} LIMIT 0').columns
                wide += [c if len(q.sources) == 1 else f'{x.name}.{c}' for c in found]
        else:
            star, wide = '*', ask(f'SELECT * FROM {s.sql} LIMIT 0').columns
        rows, total = ask(f'SELECT {star} FROM {s.sql}').rows, count(f'SELECT 1 FROM {s.sql}')
        name = re.sub(r'\s+', ' ', s.text)
        name = name if len(name) <= 40 else name[:39] + '…'
        if not n:
            text = T('SQL starts with the table, not with SELECT: every row of {0} is taken.', s.name or name)
            stages.append(Stage('from', f'FROM {name}', s.span, text, wide, rows, total))
        else:
            words = s.joined if s.joined != ',' else 'CROSS JOIN'
            if not s.condition and 'NATURAL' not in words:
                text = T('Every row so far is combined with every row of {0}, because there is no condition.', s.name or name)
            elif 'LEFT' in words or 'FULL' in words:
                text = T('Each row gets the matching rows of {0}. A row without a match stays, with NULL in the new columns.', s.name or name)
            else:
                text = T('Each row gets the matching rows of {0}. A row without a match disappears.', s.name or name)
            stages.append(Stage('join', f'{words} {name}', s.span, text, wide, rows, total, before, fresh=list(range(old, len(wide)))))
        before = total
    source = q.sources[-1].sql

    # ---- WHERE
    where = ''
    if 'WHERE' in C:
        text, span = C['WHERE']

        def filtered(condition):
            found = ask(f'SELECT ({condition}) IS TRUE, {star} FROM {source}').rows
            return condition, found, count(f'SELECT 1 FROM {source} WHERE {condition}')
        condition, rows, total = either(filtered, text)
        where = f' WHERE {condition}'
        stages.append(Stage('where', 'WHERE', span, T('The condition is checked for each row alone. {0} of {1} rows pass.', f'{total:,}', f'{before:,}'), wide, [r[1:] for r in rows], total, before, [bool(r[0]) for r in rows]))
        before = total

    # ---- GROUP BY and HAVING
    grouped, having = '', ''
    totals = any(is_total(e) for e, _ in q.items) or 'HAVING' in C and is_total(C['HAVING'][0]) or 'ORDER' in C and is_total(C['ORDER'][0])
    if 'GROUP' in C or totals:
        if 'GROUP' in C:
            text, span = C['GROUP']
            terms = [text[p[0][2]:p[-1][3]] for p in _split(_tokens(text), lambda t: t[1] == ',') if p]
            terms = [q.items[int(t) - 1][0] if t.isdigit() and 0 < int(t) <= len(q.items) else t for t in terms]

            def groups(*by):
                by = ', '.join(by)
                found = ask(f'SELECT dense_rank() OVER (ORDER BY {by}) AS "group number", {star} FROM {source}{where} ORDER BY 1').rows
                return by, found, count(f'SELECT 1 FROM {source}{where} GROUP BY {by}')
            by, rows, total = either(groups, *terms)
            grouped = f' GROUP BY {by}'
            stages.append(Stage('group', 'GROUP BY', span, T('Rows with the same {0} form one group. {1} rows become {2} groups, and each group will be one row of the result.', ', '.join(terms), f'{before:,}', f'{total:,}'),
                                wide, [r[1:] for r in rows], total, before, groups=[r[0] for r in rows]))
        else:
            rows, total = ask(f'SELECT {star} FROM {source}{where}').rows, 1
            stages.append(Stage('group', T('One group'), C['SELECT'][1], T('There is no GROUP BY, but a function such as count() or sum(): all {0} rows form one single group.', f'{before:,}'), wide, rows, total, before, groups=[1] * len(rows)))
        before = total
        if 'HAVING' in C:
            text, span = C['HAVING']

            def chosen(condition):
                found = ask(f'SELECT ({condition}) IS TRUE, {C["SELECT"][0]} FROM {source}{where}{grouped}')
                return condition, found, count(f'SELECT 1 FROM {source}{where}{grouped} HAVING {condition}')
            condition, found, total = either(chosen, text)
            having = f' HAVING {condition}'
            stages.append(Stage('having', 'HAVING', span, T('Like WHERE, but for whole groups. {0} of {1} groups pass.', f'{total:,}', f'{before:,}'), found.columns[1:], [r[1:] for r in found.rows], total, before, [bool(r[0]) for r in found.rows]))
            before = total

    # ---- SELECT and DISTINCT
    window = f" WINDOW {C['WINDOW'][0]}" if 'WINDOW' in C else ''
    result = f'{source}{where}{grouped}{having}{window}'
    found = ask(f"SELECT {C['SELECT'][0]} FROM {result}")
    text = T('Only now the columns are chosen and calculated, one row for each group.') if 'GROUP' in C or totals else T('Only now the columns are chosen and calculated.')
    stages.append(Stage('select', 'SELECT', C['SELECT'][1], text, found.columns, found.rows, before, before))
    if q.distinct:
        found, total = ask(f"SELECT DISTINCT {C['SELECT'][0]} FROM {result}"), count(f"SELECT DISTINCT {C['SELECT'][0]} FROM {result}")
        at = C['SELECT'][1][0]
        stages.append(Stage('distinct', 'DISTINCT', (at, sql.upper().index('DISTINCT', at) + 8), T('Rows that are the same in every column are kept only once.'), found.columns, found.rows, total, before))
        before = total

    # ---- ORDER BY and LIMIT
    if 'ORDER' in C:
        found = ask(f"SELECT {'DISTINCT ' if q.distinct else ''}{C['SELECT'][0]} FROM {result} ORDER BY {C['ORDER'][0]}")
        stages.append(Stage('order', 'ORDER BY', C['ORDER'][1], T('The rows are sorted by {0}. Without ORDER BY their order would be left to chance.', re.sub(r'\s+', ' ', C['ORDER'][0])), found.columns, found.rows, before, before))
    if 'LIMIT' in C:
        total = count(C['ALL'][0])
        stages.append(Stage('limit', 'LIMIT', C['LIMIT'][1], T('Only this part of the rows is returned: {0} of {1}.', f'{total:,}', f'{before:,}'), final.columns, final.rows, total, before))
    return stages
