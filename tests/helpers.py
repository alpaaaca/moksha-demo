"""What the tests share: data versions made of files, as the server commits them."""

import hashlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import moksha as mk  # noqa: E402


def data_version(files: dict[str, str | bytes], name: str = "dv") -> mk.DataVersion:
    """A data version holding these files (path → content): the files under
    data/ and a manifest listing them, in a temporary directory. SQL steps
    and dbt models called directly read their inputs from such versions."""
    root = Path(tempfile.mkdtemp(prefix=f"{name}-"))
    data = root / "data"
    listed = []
    for path, content in files.items():
        p = data / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content.encode() if isinstance(content, str) else content)
        listed.append({"path": path, "size": p.stat().st_size, "sha256": hashlib.sha256(p.read_bytes()).hexdigest()})
    (root / "manifest.json").write_text(json.dumps({"data": data.as_uri() + "/", "files": listed}))
    return mk.DataVersion(id=name, location=(root / "manifest.json").as_uri())


def frame_version(frame, name: str = "frame") -> mk.DataVersion:
    """What a SQL step or dbt model returned (called directly: a query on
    a DuckDB that may write nothing), as the data version the worker would
    write (data.parquet), for the next one to read."""
    import duckdb

    out = Path(tempfile.mkdtemp(prefix=f"{name}-")) / "data.parquet"
    con = duckdb.connect()
    cols = ", ".join(f'"{c}" {t}' for c, t in zip(frame.columns, frame.types))
    con.execute(f"create table t ({cols})")
    rows = frame.fetchall()
    if rows:
        con.executemany(f"insert into t values ({', '.join('?' * len(frame.columns))})", rows)
    con.execute(f"copy t to '{out}' (format parquet)")
    return data_version({"data.parquet": out.read_bytes()}, name)
