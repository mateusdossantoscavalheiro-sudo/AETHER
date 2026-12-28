"""Idempotent demo seed script for AETHER CMMS (assets, FMEA rules, parts, sample MWOs)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from engine.db import cmms_session, init_cmms_db


def _utc_iso(dt: datetime) -> str:
    return dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")


DEMO_ASSETS = [
    ("press_01", "Hydraulic Stamping Press 01", "A", 420.0),
    ("cnc_01", "CNC Machining Center 01", "A", 385.0),
    ("conveyor_01", "Infeed Transfer Conveyor 01", "B", 510.0),
    ("robot_01", "6-Axis Handling Robot 01", "A", 460.0),
]

DEMO_FMEA_RULES = [
    {
        "rule_id": "FMEA-BRG-01",
        "asset_type": "PRESS",
        "signature_key": "HIGH_VIB_HIGH_TEMP",
        "failure_mode": "Main bearing seizure / lubrication starvation",
        "probable_cause": "Degraded bearing grease, excessive radial load, or spalled raceway.",
        "severity": 9,
        "occurrence": 4,
        "detection": 7,
        "checklist": [
            "Lock out and tag out (LOTO) press main disconnect.",
            "Measure bearing housing temperature with IR thermometer.",
            "Inspect grease lines and central lubrication pump pressure.",
            "Check shaft axial/radial play and replace BRG-6205-2RS if pitted.",
            "Verify baseline vibration RMS after test run.",
        ],
    },
    {
        "rule_id": "FMEA-MNT-02",
        "asset_type": "ANY",
        "signature_key": "HIGH_VIB_NORMAL_TEMP",
        "failure_mode": "Mechanical looseness or shaft misalignment",
        "probable_cause": "Loose anchor bolts, worn coupling elastomer, or unbalanced rotor.",
        "severity": 7,
        "occurrence": 5,
        "detection": 4,
        "checklist": [
            "Isolate equipment energy sources (LOTO).",
            "Torque-check baseplate and motor mounting bolts.",
            "Inspect flexible coupling insert for wear or cracking.",
            "Verify laser shaft alignment within OEM tolerance.",
        ],
    },
    {
        "rule_id": "FMEA-NET-03",
        "asset_type": "ANY",
        "signature_key": "NETWORK_LOSS",
        "failure_mode": "Fieldbus / Sparkplug B communication loss",
        "probable_cause": "Damaged M12 Ethernet cable, powered-down edge gateway, or switch fault.",
        "severity": 8,
        "occurrence": 3,
        "detection": 3,
        "checklist": [
            "Check PLC and edge gateway link/activity LEDs.",
            "Inspect M12 inductive sensor and Ethernet connectors for moisture.",
            "Ping edge gateway IP and confirm Mosquitto broker reachability.",
            "Review Sparkplug B NBIRTH/DBIRTH reconnection logs.",
        ],
    },
    {
        "rule_id": "FMEA-CYC-04",
        "asset_type": "CNC",
        "signature_key": "CYCLE_DRIFT",
        "failure_mode": "Cycle time drift / actuator slowdown",
        "probable_cause": "Sticking 24V solenoid valve, air pressure drop, or worn drive belt.",
        "severity": 6,
        "occurrence": 5,
        "detection": 5,
        "checklist": [
            "Confirm regulated pneumatic supply pressure meets specification.",
            "Test 24V solenoid valve coil resistance and spool response.",
            "Inspect HTD drive belt tension and tooth wear.",
            "Compare actual axis feedrate against baseline NC program.",
        ],
    },
    {
        "rule_id": "FMEA-GEN-05",
        "asset_type": "CONVEYOR",
        "signature_key": "CYCLE_DRIFT",
        "failure_mode": "Belt slip / drive transmission wear",
        "probable_cause": "Stretched HTD drive belt or fouled tensioner roller.",
        "severity": 6,
        "occurrence": 4,
        "detection": 4,
        "checklist": [
            "LOTO conveyor drive before removing guards.",
            "Inspect drive belt for glazing, cracking, or missing teeth.",
            "Check tensioner alignment and clean debris from rollers.",
            "Replace DRIVE-BELT-HTD if slack exceeds OEM limit.",
        ],
    },
]

DEMO_SPARE_PARTS = [
    ("BRG-6205-2RS", "Deep Groove Ball Bearing 6205-2RS", 2, 2, 18.50),
    ("VLV-SOL-24V", "Pneumatic Solenoid Valve 24VDC 5/2", 4, 2, 64.00),
    ("SNS-IND-M12", "Inductive Proximity Sensor M12 PNP", 5, 3, 29.75),
    ("BLT-DRV-HTD", "HTD Timing Drive Belt 8M-720", 1, 2, 42.00),
]


def seed_demo(db_path: str | None = None) -> dict[str, int]:
    """Initialize schema and insert idempotent demo data into aether_cmms.db."""
    init_cmms_db(db_path)
    now = datetime.now(timezone.utc)
    now_iso = _utc_iso(now)

    counts = {
        "assets": 0,
        "fmea_rules": 0,
        "spare_parts": 0,
        "maintenance_orders": 0,
        "mwo_parts_used": 0,
    }

    with cmms_session(db_path) as conn:
        for asset_id, name, criticality, hours in DEMO_ASSETS:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO assets (asset_id, name, criticality, operating_hours, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (asset_id, name, criticality, hours, now_iso),
            )
            counts["assets"] += cur.rowcount

        for rule in DEMO_FMEA_RULES:
            rpn = rule["severity"] * rule["occurrence"] * rule["detection"]
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO fmea_rules (
                    rule_id, asset_type, signature_key, failure_mode, probable_cause,
                    severity, occurrence, detection, rpn, checklist_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rule["rule_id"],
                    rule["asset_type"],
                    rule["signature_key"],
                    rule["failure_mode"],
                    rule["probable_cause"],
                    rule["severity"],
                    rule["occurrence"],
                    rule["detection"],
                    rpn,
                    json.dumps(rule["checklist"]),
                ),
            )
            counts["fmea_rules"] += cur.rowcount

        for sku, name, qty, min_stock, cost in DEMO_SPARE_PARTS:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO spare_parts (part_sku, name, qty_on_hand, min_stock, unit_cost_usd)
                VALUES (?, ?, ?, ?, ?)
                """,
                (sku, name, qty, min_stock, cost),
            )
            counts["spare_parts"] += cur.rowcount

        sample_mwos = [
            (
                "MWO-2026-0001",
                "press_01",
                "VIGILIA_ML",
                "CRITICAL",
                "CLOSED",
                "HIGH_VIB_HIGH_TEMP",
                "FMEA-BRG-01",
                86.5,
                "tech_alex",
                _utc_iso(now - timedelta(days=5, hours=3)),
                _utc_iso(now - timedelta(days=5, hours=2, minutes=45)),
                _utc_iso(now - timedelta(days=5, hours=1, minutes=30)),
                75.0,
                "Replaced worn 6205 bearing and purged grease manifold.",
            ),
            (
                "MWO-2026-0002",
                "cnc_01",
                "VIGILIA_ML",
                "HIGH",
                "CLOSED",
                "CYCLE_DRIFT",
                "FMEA-CYC-04",
                81.2,
                "tech_alex",
                _utc_iso(now - timedelta(days=3, hours=6)),
                _utc_iso(now - timedelta(days=3, hours=5, minutes=40)),
                _utc_iso(now - timedelta(days=3, hours=4, minutes=55)),
                45.0,
                "Replaced sticking 24V solenoid valve; cycle time restored.",
            ),
            (
                "MWO-2026-0003",
                "conveyor_01",
                "MANUAL",
                "MEDIUM",
                "WAITING_PARTS",
                "CYCLE_DRIFT",
                "FMEA-GEN-05",
                None,
                "tech_maria",
                _utc_iso(now - timedelta(hours=18)),
                _utc_iso(now - timedelta(hours=17)),
                None,
                None,
                "Awaiting replacement HTD drive belt (low stock).",
            ),
            (
                "MWO-2026-0004",
                "robot_01",
                "VIGILIA_FAULT",
                "HIGH",
                "OPEN",
                "NETWORK_LOSS",
                "FMEA-NET-03",
                None,
                None,
                _utc_iso(now - timedelta(hours=2)),
                None,
                None,
                None,
                None,
            ),
        ]

        for row in sample_mwos:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO maintenance_orders (
                    mwo_id, asset_id, source, priority, status, symptom_signature,
                    matched_rule_id, anomaly_score, assigned_to, opened_at,
                    started_at, closed_at, repair_minutes, resolution_notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                row,
            )
            counts["maintenance_orders"] += cur.rowcount

        existing_parts_used = conn.execute(
            "SELECT COUNT(*) AS cnt FROM mwo_parts_used"
        ).fetchone()["cnt"]
        if existing_parts_used == 0:
            usage_rows = [
                ("MWO-2026-0001", "BRG-6205-2RS", 1, _utc_iso(now - timedelta(days=5, hours=1, minutes=30))),
                ("MWO-2026-0002", "VLV-SOL-24V", 1, _utc_iso(now - timedelta(days=3, hours=4, minutes=55))),
            ]
            conn.executemany(
                """
                INSERT INTO mwo_parts_used (mwo_id, part_sku, qty_used, recorded_at)
                VALUES (?, ?, ?, ?)
                """,
                usage_rows,
            )
            counts["mwo_parts_used"] = len(usage_rows)

    return counts


if __name__ == "__main__":
    inserted = seed_demo()
    print(f"AETHER CMMS database seeded: {inserted}")
