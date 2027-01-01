"""pipeline/db.py: the SQLite schema (SRS 11.2) and every write to it.

Functions that write do not commit. The caller wraps them in `with conn:`, which
makes one transaction: all of a snapshot is stored, or none of it (FR-PIP-04).
"""

import sqlite3
from pathlib import Path

from pipeline import config

# Copied from SRS 11.2.
SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
  id INTEGER PRIMARY KEY, airport TEXT NOT NULL, source TEXT NOT NULL,  -- adsblol | opensky | synthetic
  ts REAL NOT NULL,                                                     -- unix seconds, UTC
  raw_count INTEGER NOT NULL, kept_count INTEGER NOT NULL, ground_count INTEGER NOT NULL DEFAULT 0,
  dropped_no_pos INTEGER NOT NULL DEFAULT 0, dropped_stale INTEGER NOT NULL DEFAULT 0,
  dropped_invalid INTEGER NOT NULL DEFAULT 0, dropped_dup INTEGER NOT NULL DEFAULT 0,
  dropped_range INTEGER NOT NULL DEFAULT 0, latency_ms INTEGER, synthetic INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_snap_airport_ts ON snapshots(airport, ts);

CREATE TABLE IF NOT EXISTS positions (
  snapshot_id INTEGER NOT NULL REFERENCES snapshots(id), ts REAL NOT NULL, airport TEXT NOT NULL,
  icao24 TEXT NOT NULL, callsign TEXT, airline TEXT, lat REAL, lon REAL, x_nm REAL, y_nm REAL,
  alt_ft REAL, gs_kt REAL, track REAL, vs_fpm REAL, on_ground INTEGER NOT NULL DEFAULT 0, type TEXT
);
CREATE INDEX IF NOT EXISTS ix_pos_airport_ts ON positions(airport, ts);
CREATE INDEX IF NOT EXISTS ix_pos_icao_ts ON positions(icao24, ts);

CREATE TABLE IF NOT EXISTS encounters (
  id INTEGER PRIMARY KEY, airport TEXT NOT NULL, ac1 TEXT NOT NULL, ac2 TEXT NOT NULL, cs1 TEXT, cs2 TEXT,
  first_ts REAL NOT NULL, last_ts REAL NOT NULL, kind TEXT NOT NULL,     -- LOS | PREDICTED
  min_dist_nm REAL NOT NULL, dalt_ft REAL, alt_ft REAL, x_nm REAL, y_nm REAL, lat REAL, lon REAL,
  snapshots INTEGER NOT NULL DEFAULT 1, open INTEGER NOT NULL DEFAULT 1, synthetic INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_enc_airport_ts ON encounters(airport, first_ts);

CREATE TABLE IF NOT EXISTS command_log (
  id INTEGER PRIMARY KEY, ts REAL NOT NULL, text TEXT NOT NULL, normalized TEXT,
  source TEXT NOT NULL,              -- gemini | rules
  model TEXT, prompt_version TEXT, output_mode TEXT,   -- responseFormat | legacy | prompt
  raw_output TEXT,                   -- parser JSON before validation
  status TEXT NOT NULL,              -- ok | clarify | rejected | error
  callsign TEXT, readback TEXT, issues TEXT, latency_ms INTEGER,
  fallback_reason TEXT,              -- no_key | rate_limited | timeout | error | daily_limit | NULL
  executed INTEGER NOT NULL DEFAULT 0, safety_warning INTEGER NOT NULL DEFAULT 0,
  session TEXT                       -- public mode only: the browser's random id (FR-PUB-07)
);
CREATE INDEX IF NOT EXISTS ix_cmd_ts ON command_log(ts);
"""

SNAPSHOT_COLUMNS = (
    "airport", "source", "ts", "raw_count", "kept_count", "ground_count", "dropped_no_pos", "dropped_stale",
    "dropped_invalid", "dropped_dup", "dropped_range", "latency_ms", "synthetic",
)
ROW_COLUMNS = (
    "icao24", "callsign", "airline", "lat", "lon", "x_nm", "y_nm", "alt_ft", "gs_kt", "track", "vs_fpm", "on_ground", "type",
)
POSITION_COLUMNS = ("snapshot_id", "ts", "airport", *ROW_COLUMNS)
ENCOUNTER_COLUMNS = (
    "airport", "ac1", "ac2", "cs1", "cs2", "first_ts", "last_ts", "kind", "min_dist_nm", "dalt_ft", "alt_ft",
    "x_nm", "y_nm", "lat", "lon", "snapshots", "open", "synthetic",
)

COMMAND_COLUMNS = (
    "ts", "text", "normalized", "source", "model", "prompt_version", "output_mode", "raw_output", "status", "callsign",
    "readback", "issues", "latency_ms", "fallback_reason",
)


def insert_sql(table, columns):
    return f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join(':' + c for c in columns)})"


INSERT_SNAPSHOT = insert_sql("snapshots", SNAPSHOT_COLUMNS)
INSERT_POSITION = f"INSERT INTO positions ({', '.join(POSITION_COLUMNS)}) VALUES ({', '.join('?' * len(POSITION_COLUMNS))})"
INSERT_ENCOUNTER = insert_sql("encounters", ENCOUNTER_COLUMNS)
INSERT_COMMAND = insert_sql("command_log", COMMAND_COLUMNS)
INSERT_PUBLIC_COMMAND = insert_sql("command_log", (*COMMAND_COLUMNS, "session"))
UPDATE_ENCOUNTER = f"UPDATE encounters SET {', '.join(f'{c} = :{c}' for c in ENCOUNTER_COLUMNS)} WHERE id = :id"


def connect(path=None):
    """Open the database, creating it on first use. Use each connection in one thread."""
    path = Path(path or config.db_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=config.DB_TIMEOUT_S)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")  # FR-PIP-10: readers do not wait for the writer
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.executescript(SCHEMA)
    return conn


def save_snapshot(conn, *, airport, source, ts, raw_count, rows, drops, latency_ms=None, synthetic=False):
    """FR-PIP-04: one snapshots row, and one positions row per kept aircraft."""
    snapshot_id = conn.execute(INSERT_SNAPSHOT, {
        "airport": airport, "source": source, "ts": ts, "raw_count": raw_count, "kept_count": len(rows),
        "ground_count": sum(r["on_ground"] for r in rows), **drops, "latency_ms": latency_ms, "synthetic": int(synthetic),
    }).lastrowid
    conn.executemany(INSERT_POSITION, [(snapshot_id, ts, airport, *(r[c] for c in ROW_COLUMNS)) for r in rows])
    return snapshot_id


def save_encounters(conn, airport, encounters, synthetic=False):
    """Insert new encounters, setting their id, and update the others (FR-PIP-06)."""
    for e in encounters:
        values = {**e, "airport": airport, "synthetic": int(synthetic)}
        if e["id"] is None:
            e["id"] = conn.execute(INSERT_ENCOUNTER, values).lastrowid
        else:
            conn.execute(UPDATE_ENCOUNTER, values)


def close_open_encounters(conn):
    """FR-PIP-06: nothing stays open after a restart. Returns how many were closed."""
    return conn.execute("UPDATE encounters SET open = 0 WHERE open = 1").rowcount


def save_command(conn, values):
    """FR-AI-17: one row for one command. Returns its id."""
    # Without a session the column is not named, so a database made before it was added still works.
    return conn.execute(INSERT_PUBLIC_COMMAND if values.get("session") else INSERT_COMMAND, values).lastrowid


def save_outcome(conn, command_id, executed, safety_warning, session=None):
    """Record what happened to a command (SRS 10.2). False if there is no such command, or if it
    could not have run, or if it came from another session (FR-PUB-07)."""
    sql = "UPDATE command_log SET executed = :ran, safety_warning = :warned WHERE id = :id AND (status = 'ok' OR NOT (:ran OR :warned))"
    if session:
        sql += " AND session = :session"
    values = {"ran": int(executed), "warned": int(safety_warning), "id": command_id, "session": session}
    return conn.execute(sql, values).rowcount == 1


def count_commands(conn, since):
    return conn.execute("SELECT COUNT(*) FROM command_log WHERE ts >= ?", (since,)).fetchone()[0]


def delete_synthetic(conn, airport):
    """Remove an airport's synthetic history, leaving recorded traffic alone."""
    snapshots = "SELECT id FROM snapshots WHERE airport = ? AND synthetic = 1"
    conn.execute(f"DELETE FROM positions WHERE airport = ? AND snapshot_id IN ({snapshots})", (airport, airport))
    conn.execute("DELETE FROM snapshots WHERE airport = ? AND synthetic = 1", (airport,))
    conn.execute("DELETE FROM encounters WHERE airport = ? AND synthetic = 1", (airport,))
