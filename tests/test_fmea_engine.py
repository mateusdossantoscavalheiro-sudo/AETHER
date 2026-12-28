"""Unit tests for AETHER FMEA & Diagnostic Fault Tree engine."""

from pathlib import Path
import pytest

from engine.fmea_engine import (
    calculate_rpn,
    classify_symptoms,
    diagnose,
    infer_asset_type,
    list_fmea_rules,
    match_fmea_rule,
)
from engine.seed_demo import seed_demo


@pytest.fixture()
def seeded_db(tmp_path: Path) -> str:
    db_file = str(tmp_path / "cmms.db")
    seed_demo(db_file)
    return db_file


def test_calculate_rpn_valid_and_bounds():
    assert calculate_rpn(9, 4, 7) == 252
    assert calculate_rpn(1, 1, 1) == 1
    assert calculate_rpn(10, 10, 10) == 1000
    with pytest.raises(ValueError):
        calculate_rpn(0, 5, 5)
    with pytest.raises(ValueError):
        calculate_rpn(5, 11, 5)


def test_infer_asset_type():
    assert infer_asset_type("press_01") == "PRESS"
    assert infer_asset_type("cnc_01") == "CNC"
    assert infer_asset_type("conveyor_01") == "CONVEYOR"
    assert infer_asset_type("robot_01") == "ROBOT"
    assert infer_asset_type("unknown_machine") == "ANY"
    assert infer_asset_type(None) == "ANY"


def test_classify_symptoms():
    assert classify_symptoms(network_ok=False) == "NETWORK_LOSS"
    assert classify_symptoms(temp=85.0, vib=6.2) == "HIGH_VIB_HIGH_TEMP"
    assert classify_symptoms(temp=45.0, vib=6.2) == "HIGH_VIB_NORMAL_TEMP"
    assert classify_symptoms(temp=40.0, vib=1.2, cycle_dev=22.0) == "CYCLE_DRIFT"
    assert classify_symptoms(temp=40.0, vib=1.2, cycle_dev=2.0) == "UNKNOWN_SYMPTOM"


def test_match_fmea_rule_prefers_specific_asset(seeded_db: str):
    press_rule = match_fmea_rule("HIGH_VIB_HIGH_TEMP", asset_id="press_01", db_path=seeded_db)
    assert press_rule is not None
    assert press_rule["rule_id"] == "FMEA-BRG-01"
    assert press_rule["rpn"] == 252
    assert press_rule["high_priority"] is True
    assert len(press_rule["checklist"]) >= 3

    cnc_drift = match_fmea_rule("CYCLE_DRIFT", asset_id="cnc_01", db_path=seeded_db)
    assert cnc_drift is not None
    assert cnc_drift["rule_id"] == "FMEA-CYC-04"

    conveyor_drift = match_fmea_rule("CYCLE_DRIFT", asset_id="conveyor_01", db_path=seeded_db)
    assert conveyor_drift is not None
    assert conveyor_drift["rule_id"] == "FMEA-GEN-05"


def test_match_fmea_rule_fallback_to_any_and_unknown(seeded_db: str):
    net_rule = match_fmea_rule("NETWORK_LOSS", asset_id="robot_01", db_path=seeded_db)
    assert net_rule is not None
    assert net_rule["rule_id"] == "FMEA-NET-03"

    assert match_fmea_rule("NON_EXISTENT_SIG", asset_id="press_01", db_path=seeded_db) is None


def test_list_fmea_rules_sorted_by_rpn(seeded_db: str):
    rules = list_fmea_rules(db_path=seeded_db)
    assert len(rules) == 5
    rpns = [r["rpn"] for r in rules]
    assert rpns == sorted(rpns, reverse=True)


def test_diagnose_from_raw_telemetry(seeded_db: str):
    result = diagnose(asset_id="press_01", temp=88.0, vib=7.1, db_path=seeded_db)
    assert result["matched"] is True
    assert result["symptom_signature"] == "HIGH_VIB_HIGH_TEMP"
    assert result["rule"]["rule_id"] == "FMEA-BRG-01"
    assert result["high_priority"] is True
