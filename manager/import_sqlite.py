"""One-time, offline import. The running manager never opens the old database."""

import sqlite3
from contextlib import closing
from pathlib import Path

from manager.state import Store
from sdk.contract import Refusal, loads, require


def import_journal(root):
    path = Path(root).resolve()
    source = path / "manager.sqlite"
    require(source.is_file() and (path / "site.json").is_file(), "legacy_site_missing")
    require(not (path / "site.id").exists(), "site_already_initialized")
    try:
        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as old:
            old.execute("BEGIN")
            require(old.execute("PRAGMA quick_check").fetchone() == ("ok",), "invalid_journal")
            count = old.execute("SELECT count(*) FROM docs").fetchone()[0]
            rows = old.execute("SELECT kind,id,data FROM docs ORDER BY rowid")
            records = ((kind, key, loads(raw)) for kind, key, raw in rows)
            with closing(Store(path, _import=records)) as store:
                return dict(site_id=str(store.site_id), imported=count)
    except (sqlite3.Error, ValueError, TypeError, OSError):
        raise Refusal("invalid_journal") from None
