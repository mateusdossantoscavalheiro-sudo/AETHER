"""AETHER CMMS SQLite database initialization and connection helpers."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Iterator
from contextlib import contextmanager

DEFAULT_CMMS_DB = os.getenv("AETHER_CMMS_DB", "data/aether_cmms.db")


def get_cmms_db_path(db_path: str | None = None) -> Path:
    """Resolve and ensure parent directory exists for the CMMS SQLite database."""
    target = Path(db_path or os.getenv("AETHER_CMMS_DB", DEFAULT_CMMS_DB))
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def connect_cmms(db_path: str | None = None) -> sqlite3.Connection:
    """Open a SQLite connection configured with WAL mode and foreign keys."""
    path = get_cmms_db_path(db_path)
    conn = sqlite3.connect(str(path), timeout=5.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


@contextmanager
def cmms_session(db_path: str | None = None) -> Iterator[sqlite3.Connection]:
    """Context manager that commits on success and rolls back on failure."""
    conn = connect_cmms(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS assets (
    asset_id TEXT PRIMARY KEY,              -- 'press_01', 'cnc_01', 'conveyor_01', 'robot_01'
    name TEXT NOT NULL,
    criticality TEXT NOT NULL,              -- 'A' (Critical), 'B' (High), 'C' (Standard)
    operating_hours REAL NOT NULL DEFAULT 0.0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS fmea_rules (
    rule_id TEXT PRIMARY KEY,               -- 'FMEA-BRG-01'
    asset_type TEXT NOT NULL,               -- 'PRESS', 'CNC', 'CONVEYOR', 'ROBOT', 'ANY'
    signature_key TEXT NOT NULL,            -- 'HIGH_VIB_HIGH_TEMP', 'HIGH_VIB_NORMAL_TEMP', 'NETWORK_LOSS', 'CYCLE_DRIFT'
    failure_mode TEXT NOT NULL,
    probable_cause TEXT NOT NULL,
    severity INTEGER NOT NULL,              -- 1..10
    occurrence INTEGER NOT NULL,            -- 1..10
    detection INTEGER NOT NULL,             -- 1..10
    rpn INTEGER NOT NULL,                   -- S * O * D
    checklist_json TEXT NOT NULL            -- JSON array of inspection steps
);

CREATE TABLE IF NOT EXISTS maintenance_orders (
    mwo_id TEXT PRIMARY KEY,                -- 'MWO-2026-0001'
    asset_id TEXT NOT NULL,
    source TEXT NOT NULL,                   -- 'VIGILIA_ML', 'VIGILIA_FAULT', 'MANUAL'
    priority TEXT NOT NULL,                 -- 'CRITICAL', 'HIGH', 'MEDIUM', 'LOW'
    status TEXT NOT NULL DEFAULT 'OPEN',    -- 'OPEN', 'IN_PROGRESS', 'WAITING_PARTS', 'CLOSED'
    symptom_signature TEXT NOT NULL,
    matched_rule_id TEXT,
    anomaly_score REAL,
    assigned_to TEXT,
    opened_at TEXT NOT NULL,
    started_at TEXT,
    closed_at TEXT,
    repair_minutes REAL,
    resolution_notes TEXT,
    FOREIGN KEY (asset_id) REFERENCES assets(asset_id),
    FOREIGN KEY (matched_rule_id) REFERENCES fmea_rules(rule_id)
);

CREATE TABLE IF NOT EXISTS spare_parts (
    part_sku TEXT PRIMARY KEY,              -- 'BRG-6205-2RS'
    name TEXT NOT NULL,
    qty_on_hand INTEGER NOT NULL DEFAULT 0,
    min_stock INTEGER NOT NULL DEFAULT 2,
    unit_cost_usd REAL NOT NULL DEFAULT 0.0
);

CREATE TABLE IF NOT EXISTS mwo_parts_used (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mwo_id TEXT NOT NULL,
    part_sku TEXT NOT NULL,
    qty_used INTEGER NOT NULL,
    recorded_at TEXT NOT NULL,
    FOREIGN KEY (mwo_id) REFERENCES maintenance_orders(mwo_id),
    FOREIGN KEY (part_sku) REFERENCES spare_parts(part_sku)
);

CREATE INDEX IF NOT EXISTS idx_mwo_asset_status
    ON maintenance_orders (asset_id, status);

CREATE INDEX IF NOT EXISTS idx_mwo_opened_at
    ON maintenance_orders (opened_at);

CREATE INDEX IF NOT EXISTS idx_fmea_signature
    ON fmea_rules (signature_key, asset_type);
"""


def init_cmms_db(db_path: str | None = None) -> Path:
    """Create all AETHER CMMS tables and indexes if they do not exist."""
    path = get_cmms_db_path(db_path)
    with cmms_session(str(path)) as conn:
        conn.executescript(SCHEMA_SQL)
    return path
