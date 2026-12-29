"""How a query works: the stages of a SELECT."""
import pytest

from litebench.core import practice, steps
from litebench.core.sqltext import split_statements

BIG = """-- a comment
SELECT b.title, a.name AS author, count(*) AS loans
FROM loans l JOIN books b ON b.id = l.book_id
LEFT JOIN authors a ON a.id = b.author_id
WHERE b.year > 1900 GROUP BY b.id HAVING loans > 2 ORDER BY loans DESC, b.title LIMIT 3;"""


def kinds(found):
    return [s.kind for s in found]


def test_every_clause_is_a_stage_and_the_last_one_is_the_result(library):
    found = steps.explain(library, BIG)
    assert kinds(found) == ['from', 'join', 'join', 'where', 'group', 'having', 'select', 'order', 'limit']
    assert found[-1].rows == library.query(BIG).rows and found[-1].total == 3
    start, join, _, where, group, having, select, _, limit = found
    assert start.total == library.value('SELECT count(*) FROM loans') and BIG[slice(*start.span)] == 'FROM loans l'
    assert BIG[slice(*join.span)] == 'JOIN books b ON b.id = l.book_id' and join.columns[join.fresh[0]] == 'b.id' and join.before == start.total
    assert where.total == library.value('SELECT count(*) FROM loans l JOIN books b ON b.id = l.book_id WHERE b.year > 1900') and len(where.kept) == steps.SHOWN
    year = where.columns.index('b.year')
    assert all((r[year] > 1900) == k for r, k in zip(where.rows, where.kept))
    book = group.columns.index('b.id')
    assert len({r[book] for r in group.rows}) == max(group.groups) <= group.total == having.before
    assert having.total == having.kept.count(True) == select.total == limit.before


@pytest.mark.parametrize('sql, expected', [
    ('SELECT * FROM books', ['from', 'select']),
    ('SELECT count(*) FROM books WHERE year > 3000', ['from', 'where', 'group', 'select']),
    ('SELECT DISTINCT genre FROM books ORDER BY 1', ['from', 'select', 'distinct', 'order']),
    ('SELECT title t, year / 10 * 10 AS decade FROM books WHERE decade = 1990', ['from', 'where', 'select']),
    ('SELECT year / 100 AS c, count(*) FROM books GROUP BY 1', ['from', 'group', 'select']),
    ('SELECT year / 100 AS c, count(*) FROM books GROUP BY c HAVING count(*) > 1', ['from', 'group', 'having', 'select']),
    ('SELECT title, rank() OVER (ORDER BY year) FROM books', ['from', 'select']),
    ('SELECT title, sum(copies) OVER w FROM books WINDOW w AS (ORDER BY id) LIMIT 2 OFFSET 1', ['from', 'select', 'limit']),
    ('SELECT title FROM books, authors WHERE authors.id = author_id', ['from', 'join', 'where', 'select']),
    ('SELECT title FROM (SELECT * FROM books WHERE id < 5) JOIN authors a ON a.id = author_id', ['from', 'join', 'select']),
    ('WITH old AS (SELECT * FROM books WHERE year < 1900) SELECT count(*) AS n FROM old', ['from', 'group', 'select']),
    ('SELECT title, (SELECT count(*) FROM loans WHERE book_id = books.id) n FROM books WHERE n > 1', ['from', 'where', 'select']),
    ('SELECT max(id, year) FROM books WHERE genre IS NOT DISTINCT FROM \'Novel\'', ['from', 'where', 'select']),
    ('SELECT value FROM json_each(\'[1,2,3]\') WHERE value > 1', ['from', 'where', 'select']),
    ('SELECT x.value FROM json_each(\'[1,2,3]\') AS x', ['from', 'select']),
    ('SELECT "b"."title" FROM main.books AS "b" CROSS JOIN members', ['from', 'join', 'select']),
    ('SELECT title FROM books JOIN loans ON book_id = books.id AND fine BETWEEN 1 AND 5', ['from', 'join', 'select'])])
def test_forms_of_select(library, sql, expected):
    found = steps.explain(library, sql)
    assert kinds(found) == expected
    assert found[-1].rows == library.query(sql, limit=steps.SHOWN).rows
    assert found[-1].total == len(library.query(sql).rows)
    assert all(len(r) == len(s.columns) for s in found for r in s.rows)


@pytest.mark.parametrize('sql', ['DELETE FROM books', 'WITH x AS (SELECT 1) INSERT INTO authors(name) SELECT 1', 'SELECT 1', 'SELECT 1 FROM books UNION SELECT 2', 'SELECT FROM books', 'SELECT * FROM', 'VALUES (1)', '',
                                 'SELECT * FROM books WHERE id = ?'])
def test_other_statements_are_refused_and_change_nothing(library, sql):
    before = library.fingerprint()
    with pytest.raises(ValueError):
        steps.explain(library, sql)
    assert library.fingerprint() == before and not library.pending


def test_all_exercises_can_be_shown(library):
    """The solutions of the exercises are a good collection of real queries."""
    shown = 0
    for e in practice.exercises():
        for s in split_statements(e.solution):
            try:
                found = steps.explain(library, s.sql)
            except ValueError:
                continue
            assert found[-1].rows == library.query(s.sql, limit=steps.SHOWN).rows, s.sql
            shown += 1
    assert shown >= 12
