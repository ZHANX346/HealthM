"""Read only SQLite schema metadata. Never create a missing HealthM store."""
from contextlib import closing
import os
import secrets
import sqlite3
import tempfile

import healthm as hm


def connect(path, *, write=False):
    mode = "rw" if write else "ro"
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=5)
    try:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA trusted_schema = OFF")
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if db.execute("PRAGMA user_version").fetchone()[0] != hm.SCHEMA_VERSION or not {
                "profile", "meals", "body", "favorites"} <= tables:
            raise ValueError("HealthM 数据库结构不匹配，请在 Mac 核对版本。")
        return db
    except Exception:
        db.close()
        raise


def probe(path=hm.DB):
    with closing(connect(path)):
        receipt = "HM-MAC-" + secrets.token_hex(8).upper()
    folder = path.parent.parent / ".bridge"
    folder.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=folder, delete=False) as tmp:
        tmp.write(receipt + "\n")
    os.replace(tmp.name, folder / "last-check")
    return receipt


if __name__ == "__main__":
    print(probe())
