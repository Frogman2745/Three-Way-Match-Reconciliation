"""Run a .sql file (or an inline query) against the audit database and print the result.

    python tools/runsql.py audit/01_something.sql
    python tools/runsql.py -q "SELECT COUNT(*) FROM receipts"
    python tools/runsql.py audit/01_something.sql --limit 50 --csv out.csv

Statements before the last one (e.g. INSERT INTO exceptions ...) are executed and
committed; the last statement's rows are printed.
"""
import argparse
import csv
import sqlite3
import sys
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "data" / "raw" / "retardant_ops.db"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file", nargs="?")
    ap.add_argument("-q", "--query")
    ap.add_argument("--limit", type=int, default=30)
    ap.add_argument("--csv")
    a = ap.parse_args()
    sql = a.query or Path(a.file).read_text(encoding="utf-8")
    con = sqlite3.connect(DB)
    con.execute("PRAGMA foreign_keys = ON")
    statements = [s for s in sqlite3_split(sql) if has_sql(s)]
    if not statements:
        sys.exit("no SQL found")
    for s in statements[:-1]:
        con.execute(s)
    con.commit()
    cur = con.execute(statements[-1])
    con.commit()
    if cur.description is None:
        print(f"OK ({con.total_changes} row changes)")
        return
    cols = [d[0] for d in cur.description]
    rows = cur.fetchall()
    if a.csv:
        with open(a.csv, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerows([cols] + rows)
    shown = [[fmt(v) for v in r] for r in rows[: a.limit]]
    widths = [max([len(c)] + [len(r[i]) for r in shown]) for i, c in enumerate(cols)]
    print(" | ".join(c.ljust(w) for c, w in zip(cols, widths)))
    print("-+-".join("-" * w for w in widths))
    for r in shown:
        print(" | ".join(v.ljust(w) for v, w in zip(r, widths)))
    print(f"\n{len(rows)} row(s){'' if len(rows) <= a.limit else f', first {a.limit} shown'}")


def has_sql(stmt):
    """True if the chunk contains anything besides blank lines and -- comments."""
    return any(l.strip() and not l.strip().startswith("--") for l in stmt.splitlines())


def fmt(v):
    # repr() for strings so trailing spaces and odd casing are visible
    return repr(v) if isinstance(v, str) else str(v)


def sqlite3_split(sql):
    out, buf = [], ""
    for line in sql.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            out.append(buf)
            buf = ""
    if buf.strip():
        out.append(buf)
    return out


if __name__ == "__main__":
    main()
