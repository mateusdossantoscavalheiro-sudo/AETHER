"""Unit tests for AETHER Reliability KPI calculator."""

from pathlib import Path
import pytest

from engine.reliability_calc import (
    compute_inherent_availability,
    compute_mtbf_hours,
    compute_mttr_hours,
    get_asset_reliability,
    get_reliability_overview,
)
from engine.seed_demo import seed_demo


@pytest.fixture()
def seeded_db(tmp_path: Path) -> str:
    db_file = str(tmp_path / "cmms.db")
    seed_demo(db_file)
    return db_file


def test_reliability_formulas():
    assert compute_mtbf_hours(400.0, 2) == 200.0
    assert compute_mtbf_hours(400.0, 0) is None
    assert compute_mttr_hours(120.0, 2) == 1.0
    assert compute_mttr_hours(90.0, 0) == 0.0
    assert compute_inherent_availability(None, 0.0) == 100.0
    assert compute_inherent_availability(198.0, 2.0) == 99.0


def test_get_asset_reliability_with_and_without_failures(seeded_db: str):
    press = get_asset_reliability("press_01", db_path=seeded_db)
    assert press is not None
    assert press["failure_count"] == 1
    assert press["mtbf_hours"] == 420.0
    assert press["mttr_hours"] == 1.25
    assert press["availability_pct"] > 99.0
    assert press["meets_target"] is True

    robot = get_asset_reliability("robot_01", db_path=seeded_db)
    assert robot is not None
    assert robot["failure_count"] == 0
    assert robot["open_mwos"] == 1
    assert robot["mtbf_hours"] is None
    assert robot["mttr_hours"] == 0.0
    assert robot["availability_pct"] == 100.0

    assert get_asset_reliability("does_not_exist", db_path=seeded_db) is None


def test_get_reliability_overview(seeded_db: str):
    overview = get_reliability_overview(db_path=seeded_db)
    assert overview["summary"]["total_assets"] == 4
    assert overview["summary"]["open_mwos"] == 2
    assert overview["summary"]["low_stock_count"] >= 1
    skus = [a["part_sku"] for a in overview["low_stock_alerts"]]
    assert "BLT-DRV-HTD" in skus
