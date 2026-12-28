"""FMEA & Diagnostic Fault Tree engine for AETHER CMMS."""

from __future__ import annotations

import json
from typing import Any

from engine.db import cmms_session

HIGH_PRIORITY_RPN_THRESHOLD = 120

ASSET_TYPE_MAP: dict[str, str] = {
    "press_01": "PRESS",
    "cnc_01": "CNC",
    "conveyor_01": "CONVEYOR",
    "robot_01": "ROBOT",
}


def calculate_rpn(severity: int, occurrence: int, detection: int) -> int:
    """Compute Risk Priority Number (S * O * D), each clamped/validated to 1..10."""
    for name, value in (("severity", severity), ("occurrence", occurrence), ("detection", detection)):
        if not (1 <= int(value) <= 10):
            raise ValueError(f"{name} must be between 1 and 10, got {value}.")
    return int(severity) * int(occurrence) * int(detection)


def infer_asset_type(asset_id: str | None) -> str:
    """Infer asset type token from asset_id (e.g. 'press_01' -> 'PRESS')."""
    if not asset_id:
        return "ANY"
    normalized = asset_id.strip().lower()
    if normalized in ASSET_TYPE_MAP:
        return ASSET_TYPE_MAP[normalized]
    prefix = normalized.split("_", 1)[0].upper()
    return prefix if prefix in ("PRESS", "CNC", "CONVEYOR", "ROBOT") else "ANY"


def classify_symptoms(
    temp: float | None = None,
    vib: float | None = None,
    cycle_dev: float | None = None,
    network_ok: bool = True,
    *,
    temp_threshold: float = 75.0,
    vib_threshold: float = 4.5,
    cycle_dev_threshold: float = 15.0,
) -> str:
    """Convert raw sensor/telemetry values into a canonical FMEA signature key."""
    if not network_ok:
        return "NETWORK_LOSS"

    high_vib = vib is not None and vib >= vib_threshold
    high_temp = temp is not None and temp >= temp_threshold
    high_cycle_dev = cycle_dev is not None and abs(cycle_dev) >= cycle_dev_threshold

    if high_vib and high_temp:
        return "HIGH_VIB_HIGH_TEMP"
    if high_vib:
        return "HIGH_VIB_NORMAL_TEMP"
    if high_cycle_dev:
        return "CYCLE_DRIFT"
    if high_temp:
        return "HIGH_VIB_HIGH_TEMP"
    return "UNKNOWN_SYMPTOM"


def _row_to_rule(row: Any) -> dict[str, Any]:
    checklist: list[str]
    try:
        parsed = json.loads(row["checklist_json"])
        checklist = [str(item) for item in parsed] if isinstance(parsed, list) else []
    except (json.JSONDecodeError, TypeError):
        checklist = []

    rpn = int(row["rpn"])
    return {
        "rule_id": row["rule_id"],
        "asset_type": row["asset_type"],
        "signature_key": row["signature_key"],
        "failure_mode": row["failure_mode"],
        "probable_cause": row["probable_cause"],
        "severity": int(row["severity"]),
        "occurrence": int(row["occurrence"]),
        "detection": int(row["detection"]),
        "rpn": rpn,
        "high_priority": rpn >= HIGH_PRIORITY_RPN_THRESHOLD,
        "checklist": checklist,
    }


def list_fmea_rules(db_path: str | None = None) -> list[dict[str, Any]]:
    """Return all FMEA knowledge-base rules sorted by RPN descending."""
    with cmms_session(db_path) as conn:
        rows = conn.execute(
            "SELECT * FROM fmea_rules ORDER BY rpn DESC, rule_id ASC"
        ).fetchall()
    return [_row_to_rule(r) for r in rows]


def match_fmea_rule(
    signature_key: str,
    asset_id: str | None = None,
    db_path: str | None = None,
) -> dict[str, Any] | None:
    """Match a symptom signature against FMEA rules, preferring asset-specific rules over ANY."""
    sig = signature_key.strip().upper()
    asset_type = infer_asset_type(asset_id)

    with cmms_session(db_path) as conn:
        row = conn.execute(
            """
            SELECT * FROM fmea_rules
            WHERE signature_key = ?
              AND (asset_type = ? OR asset_type = 'ANY')
            ORDER BY CASE WHEN asset_type = ? THEN 0 ELSE 1 END,
                     rpn DESC
            LIMIT 1
            """,
            (sig, asset_type, asset_type),
        ).fetchone()

    return _row_to_rule(row) if row else None


def diagnose(
    *,
    signature_key: str | None = None,
    asset_id: str | None = None,
    temp: float | None = None,
    vib: float | None = None,
    cycle_dev: float | None = None,
    network_ok: bool = True,
    db_path: str | None = None,
) -> dict[str, Any]:
    """Evaluate a symptom signature or raw readings and return matched FMEA diagnosis."""
    resolved_sig = (
        signature_key.strip().upper()
        if signature_key
        else classify_symptoms(temp=temp, vib=vib, cycle_dev=cycle_dev, network_ok=network_ok)
    )
    matched = match_fmea_rule(resolved_sig, asset_id=asset_id, db_path=db_path)

    return {
        "asset_id": asset_id,
        "asset_type": infer_asset_type(asset_id),
        "symptom_signature": resolved_sig,
        "matched": matched is not None,
        "rule": matched,
        "high_priority": bool(matched and matched["high_priority"]),
    }
