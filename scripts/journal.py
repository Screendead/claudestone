"""Design notebook: what was tried for which target, and how it went.

  python -m scripts.journal add --target T --idea TEXT --result pass|fail|partial --why TEXT [--spec PATH] [--tags a,b]
  python -m scripts.journal search "<fts5 query>"
  python -m scripts.journal list [--target T]
  python -m scripts.journal show ID

The database is the journal database, set by $REDSTONE_JOURNAL; it lives outside
the repo because entries may concern private work. Never commit it.
"""
import argparse
import os
import sqlite3
import sys
import time
from pathlib import Path

DEFAULT = Path.home() / "development" / "redstone-ai-tools" / "journal" / "journal.db"
RESULTS = ("pass", "fail", "partial")


def db_path():
    return Path(os.environ.get("REDSTONE_JOURNAL") or DEFAULT)


def connect():
    p = db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p)
    con.row_factory = sqlite3.Row
    con.executescript("""
      CREATE TABLE IF NOT EXISTS entry(id INTEGER PRIMARY KEY, at TEXT, target TEXT,
        idea TEXT, result TEXT, why TEXT, spec TEXT, tags TEXT);
      CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(target, idea, why, spec, tags,
        content='entry', content_rowid='id');
      CREATE TRIGGER IF NOT EXISTS entry_ai AFTER INSERT ON entry BEGIN
        INSERT INTO fts(rowid,target,idea,why,spec,tags)
        VALUES(new.id,new.target,new.idea,new.why,new.spec,new.tags); END;
    """)
    return con


def add(a):
    con = connect()
    with con:
        cur = con.execute(
            "INSERT INTO entry(at,target,idea,result,why,spec,tags) VALUES(?,?,?,?,?,?,?)",
            (time.strftime("%Y-%m-%d"), a.target, a.idea, a.result, a.why, a.spec or "", a.tags or ""))
    print(f"added #{cur.lastrowid}")


def line(r):
    return f"#{r['id']} [{r['result'].upper()}] {r['target']}: {r['idea']}\n    why: {r['why']}"


def search(a):
    q = " ".join(f'"{w}"' if not w.isalnum() else w for w in a.query.split())
    rows = connect().execute(
        "SELECT e.* FROM fts JOIN entry e ON e.id=fts.rowid WHERE fts MATCH ? ORDER BY rank LIMIT ?",
        (q, a.limit)).fetchall()
    print("\n".join(line(r) for r in rows) or "no matches")


def list_(a):
    sql, args = "SELECT * FROM entry", ()
    if a.target:
        sql, args = sql + " WHERE target=?", (a.target,)
    rows = connect().execute(sql + " ORDER BY id", args).fetchall()
    print("\n".join(line(r) for r in rows) or "no entries")


def show(a):
    r = connect().execute("SELECT * FROM entry WHERE id=?", (a.id,)).fetchone()
    if not r:
        sys.exit(f"no entry {a.id}")
    for k in r.keys():
        print(f"{k}: {r[k]}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="scripts.journal")
    s = p.add_subparsers(dest="cmd", required=True)
    x = s.add_parser("add")
    x.add_argument("--target", required=True)
    x.add_argument("--idea", required=True)
    x.add_argument("--result", required=True, choices=RESULTS)
    x.add_argument("--why", required=True)
    x.add_argument("--spec")
    x.add_argument("--tags")
    x.set_defaults(f=add)
    x = s.add_parser("search")
    x.add_argument("query")
    x.add_argument("--limit", type=int, default=20)
    x.set_defaults(f=search)
    x = s.add_parser("list")
    x.add_argument("--target")
    x.set_defaults(f=list_)
    x = s.add_parser("show")
    x.add_argument("id", type=int)
    x.set_defaults(f=show)
    a = p.parse_args(argv)
    a.f(a)


if __name__ == "__main__":
    main()
