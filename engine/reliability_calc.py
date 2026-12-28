"""Reliability KPI calculator (MTBF, MTTR, Inherent Availability) for AETHER CMMS."""

from __future__ import annotations

from typing import Any

from engine.db import cmms_session

TARGET_AVAILABILITY_PCT = 98.0


def compute_mtbf_hours(operating_hours: float, failure_count: int) -> float | None:
    """Compute MTBF = sum(T_operating) / N_failures in hours.

    Returns None when failure_count is 0 (no recorded failures).
    """
    if failure_count <= 0:
        return None
    return round(max(0.0, float(operating_hours)) / int(failure_count), 2)


def compute_mttr_hours(total_repair_minutes: float, failure_count: int) -> float:
    """Compute MTTR = sum(T_repair) / N_failures in hours."""
    if failure_count <= 0:
        return 0.0
    total_hours = max(0.0, float(total_repair_minutes)) / 60.0
    return round(total_hours / int(failure_count), 2)


def compute_inherent_availability(mtbf_hours: float | None, mttr_hours: float) -> float:
    """Compute Inherent Availability Ai = MTBF / (MTBF + MTTR) * 100%."""
    if mtbf_hours is None:
        return 100.0
    denom = float(mtbf_hours) + float(mttr_hours)
    if denom <= 0.0:
        return 0.0
    return round((float(mtbf_hours) / denom) * 100.0, 2)


def get_asset_reliability(asset_id: str, db_path: str | None = None) -> dict[str, Any] | None:
    """Compute reliability KPIs for a single asset."""
    with cmms_session(db_path) as conn:
        asset = conn.execute(
            "SELECT * FROM assets WHERE asset_id = ?",
            (asset_id,),
        ).fetchone()
        if asset is None:
            return None

        stats = conn.execute(
            """
            SELECT
                COUNT(*) AS closed_failures,
                COALESCE(SUM(COALESCE(repair_minutes, 0.0)), 0.0) AS total_repair_minutes
            FROM maintenance_orders
            WHERE asset_id = ? AND status = 'CLOSED'
            """,
            (asset_id,),
        ).fetchone()

        open_count = conn.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM maintenance_orders
            WHERE asset_id = ? AND status != 'CLOSED'
            """,
            (asset_id,),
        ).fetchone()["cnt"]

    failures = int(stats["closed_failures"])
    total_repair_min = float(stats["total_repair_minutes"])
    operating_hours = float(asset["operating_hours"])

    mtbf = compute_mtbf_hours(operating_hours, failures)
    mttr = compute_mttr_hours(total_repair_min, failures)
    availability = compute_inherent_availability(mtbf, mttr)

    return {
        "asset_id": asset["asset_id"],
        "name": asset["name"],
        "criticality": asset["criticality"],
        "operating_hours": round(operating_hours, 2),
        "failure_count": failures,
        "open_mwos": int(open_count),
        "mtbf_hours": mtbf,
        "mttr_hours": mttr,
        "availability_pct": availability,
        "target_availability_pct": TARGET_AVAILABILITY_PCT,
        "meets_target": availability >= TARGET_AVAILABILITY_PCT,
    }


def get_reliability_overview(db_path: str | None = None) -> dict[str, Any]:
    """Return reliability scorecard for all assets, open MWOs count, and low-stock alerts."""
    with cmms_session(db_path) as conn:
        asset_ids = [
            row["asset_id"]
            for row in conn.execute("SELECT asset_id FROM assets ORDER BY criticality ASC, asset_id ASC").fetchall()
        ]
        open_mwos_total = conn.execute(
            "SELECT COUNT(*) AS cnt FROM maintenance_orders WHERE status != 'CLOSED'"
        ).fetchone()["cnt"]
        low_stock_rows = conn.execute(
            """
            SELECT part_sku, name, qty_on_hand, min_stock
            FROM spare_parts
            WHERE qty_on_hand <= min_stock
            ORDER BY (qty_on_hand - min_stock) ASC, part_sku ASC
            """
        ).fetchall()

    assets = []
    for aid in asset_ids:
        item = get_asset_reliability(aid, db_path=db_path)
        if item is not None:
            assets.append(item)

    avg_availability = (
        round(sum(a["availability_pct"] for a in assets) / len(assets), 2)
        if assets
        else 100.0
    )

    return {
        "assets": assets,
        "summary": {
            "total_assets": len(assets),
            "open_mwos": int(open_mwos_total),
            "low_stock_count": len(low_stock_rows),
            "avg_availability_pct": avg_availability,
            "target_availability_pct": TARGET_AVAILABILITY_PCT,
        },
        "low_stock_alerts": [
            {
                "part_sku": r["part_sku"],
                "name": r["name"],
                "qty_on_hand": int(r["qty_on_hand"]),
                "min_stock": int(r["min_stock"]),
            }
            for r in low_stock_rows
        ],
    }
