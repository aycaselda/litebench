# LiteBench in Python

The same program as in the folder above, written again in Python with Qt (PySide6). There is no JavaScript in it.
It opens the same files: databases, encrypted databases, projects (`.lbproj`), exercise sets (`.lbset`) and results.

## Start

```
cd python
pip install -r requirements.txt
python -m litebench                 or:  python -m litebench file.db
```

Python 3.11 or newer. `python build.py` makes a Windows program that needs neither Python nor an installation
(`pip install pyinstaller` first): a zip with `LiteBench.exe` in its folder.

## What is different from the JavaScript version

| | JavaScript | Python |
|---|---|---|
| Runs in | the browser, and Electron | its own window (Windows; Linux and macOS not tried) |
| SQLite | sql.js, compiled for the web | the one in Python: **FTS5 and R-Tree work here** |
| Own SQL functions | written in JavaScript | written in Python |
| Stop a query | not while changes are pending | reading queries always |
| After a restart | the link to the file is lost | *Write Changes* still writes to the file |
| First page | the structure of the database | **Home**: tables with their sizes, how they are connected, problems in the data, recent files |
| Ways around | a row of tabs, tools in a second list | one menu at the left with everything; it can shrink to icons |
| Learning SQL | exercises | exercises, and **How a query works** plays a `SELECT` clause by clause with the real rows |
| Results | a table | a table or, with one click, a chart |
| Help with SQL | hints for errors | the same, and **Ask**: a question in plain words becomes SQL ([server/README.md](server/README.md)) |
| Size | 1.7 MB page, or Electron | PySide6 |

The website cannot show this version, because a browser does not run Python.

## How it is built

```
 litebench/core/     the model, nothing here uses the screen
   database.py       every operation on a database: pending changes as savepoints, undo, browse, import, dump
   ddl.py  sqltext.py  csvtext.py  xlsx.py  cipher.py      CREATE TABLE, SQL, CSV, Excel and the SQLCipher file format
   analysis.py       compare, data quality, search, index advice, sample rows, documentation, explained errors
   steps.py          what each clause of a SELECT does to the rows
   assistant.py      sends a question and the structure of the database to the ask service, never rows
   session.py        records pending actions, so that they can run again after a restart
   practice.py  practiceset.py  templates.py  summary.py  recordform.py  palette.py  i18n.py
 litebench/ui/       the screens, one file per tab or window
   app.py            the window: opening, saving, encrypting, long queries
   grid.py  widgets.py  theme.py  prefs.py                 data table, building blocks, colors, settings
 litebench/data/     sample database, templates, exercises, Turkish texts, typeface
 server/             the ask service: holds the API key and answers all copies of the program
 tests/              python -m pytest tests
```

Decisions worth knowing:

1. **The database is held in memory** and written with *Write Changes*, through a temporary file that is then renamed. A crash cannot leave half a file.
2. **Pending changes are savepoints.** Undo is `ROLLBACK TO`, *Write Changes* releases them.
3. **A long query keeps the window alive** through SQLite's progress handler, which also lets *Stop* work. SQLite takes all pending changes
   back when a writing statement is stopped, so such a statement runs to its end when older changes are pending.
4. **Another page size needs a new connection.** Loading such a file into the old one can crash SQLite.
5. **Values are bound as parameters**, names are quoted, and text from a database is never read as HTML.

## Tests

`python -m pytest tests` runs the model and the real screens without showing a window. Where Node is installed, results are also compared with
the JavaScript version: SQL dumps, encrypted files, exercise sets, column summaries and the search of the palette are the same.
The real SQLCipher was not tried: files were exchanged with the JavaScript version only.

## Third-party parts

PySide6 (LGPL), cryptography (Apache/BSD), Schibsted Grotesk typeface (SIL Open Font License, in `litebench/data`).
