"""AETHER CMMS & Reliability Suite — FastAPI backend."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

load_dotenv()

from dashboard import auth
from engine.db import cmms_session, init_cmms_db
from engine.fmea_engine import diagnose, list_fmea_rules, match_fmea_rule
from engine.mqtt_bridge import AetherMqttBridge, triage_event
from engine.reliability_calc import get_reliability_overview
from engine.seed_demo import seed_demo

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

MAINT_ROLES = ("admin", "engineer", "technician")
RESTOCK_ROLES = ("admin", "engineer")
VALID_PRIORITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW")
VALID_STATUSES = ("OPEN", "IN_PROGRESS", "WAITING_PARTS", "CLOSED")

app = FastAPI(title="AETHER CMMS & Reliability Engine", version="1.0.0")
rate_limiter = auth.LoginRateLimiter()
mqtt_bridge = AetherMqttBridge()


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None


def _next_mwo_id(conn: Any) -> str:
    year = _utc_now().year
    prefix = f"MWO-{year}-"
    row = conn.execute(
        "SELECT mwo_id FROM maintenance_orders WHERE mwo_id LIKE ? ORDER BY mwo_id DESC LIMIT 1",
        (f"{prefix}%",),
    ).fetchone()
    if row is None:
        return f"{prefix}0001"
    try:
        seq = int(str(row["mwo_id"]).split("-")[-1]) + 1
    except ValueError:
        seq = 1
    return f"{prefix}{seq:04d}"


@app.on_event("startup")
def _startup() -> None:
    init_cmms_db()
    auth.init_auth_db()
    seed_demo()
    mqtt_bridge.start()


@app.on_event("shutdown")
def _shutdown() -> None:
    mqtt_bridge.stop()


@app.middleware("http")
async def add_security_headers(request: Request, call_next: Any) -> Response:
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        "connect-src 'self';"
    )
    return response


# ---------------------------------------------------------------------------
# Auth Dependencies & Schemas
# ---------------------------------------------------------------------------

def require_auth(request: Request) -> dict[str, str]:
    token = request.cookies.get(auth.COOKIE_NAME)
    sess = auth.get_session(token)
    if sess is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return sess


def require_roles(allowed: tuple[str, ...]):
    def _dep(user: dict[str, str] = Depends(require_auth)) -> dict[str, str]:
        if not auth.has_role(user["role"], allowed):
            raise HTTPException(status_code=403, detail="Insufficient permissions.")
        return user

    return _dep


class AuthCredentials(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class CreateMWORequest(BaseModel):
    asset_id: str
    priority: str = "HIGH"
    symptom_signature: str
    source: str = "MANUAL"
    anomaly_score: float | None = None
    assigned_to: str | None = None


class TransitionMWORequest(BaseModel):
    status: str
    resolution_notes: str | None = None
    part_sku: str | None = None
    qty_used: int = Field(default=1, ge=1, le=100)


class DiagnoseRequest(BaseModel):
    asset_id: str | None = None
    signature_key: str | None = None
    temp: float | None = None
    vib: float | None = None
    cycle_dev: float | None = None
    network_ok: bool = True


class RestockRequest(BaseModel):
    qty_add: int = Field(..., ge=1, le=10000)


# ---------------------------------------------------------------------------
# Static Frontend & Health
# ---------------------------------------------------------------------------

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Auth Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/v1/auth/status")
def auth_status(request: Request) -> dict[str, Any]:
    needs_setup = auth.needs_initial_setup()
    token = request.cookies.get(auth.COOKIE_NAME)
    sess = auth.get_session(token)
    if sess is None:
        return {
            "needs_setup": needs_setup,
            "authenticated": False,
            "username": None,
            "role": None,
        }
    return {
        "needs_setup": needs_setup,
        "authenticated": True,
        "username": sess["username"],
        "role": sess["role"],
    }


@app.post("/api/v1/auth/setup")
def auth_setup(payload: AuthCredentials, request: Request, response: Response) -> dict[str, Any]:
    client_ip = auth.get_client_ip(request.headers, request.client.host if request.client else None)
    try:
        created = auth.setup_initial_admin(payload.username, payload.password, client_ip=client_ip)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not created:
        raise HTTPException(status_code=409, detail="Initial setup already completed.")

    token, _ = auth.create_session(payload.username.strip(), "admin")
    response.set_cookie(
        key=auth.COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=auth.COOKIE_SECURE,
        max_age=auth.SESSION_TTL_HOURS * 3600,
    )
    return {"authenticated": True, "username": payload.username.strip(), "role": "admin"}


@app.post("/api/v1/auth/login")
def auth_login(payload: AuthCredentials, request: Request, response: Response) -> dict[str, Any]:
    client_ip = auth.get_client_ip(request.headers, request.client.host if request.client else None)
    if not rate_limiter.is_allowed(client_ip, payload.username):
        auth.write_audit_log(
            actor=payload.username.strip(),
            action="LOGIN_RATE_LIMITED",
            target=payload.username.strip(),
            client_ip=client_ip,
        )
        raise HTTPException(status_code=429, detail="Too many login attempts. Try again later.")

    user = auth.authenticate_user(payload.username, payload.password)
    if user is None:
        auth.write_audit_log(
            actor=payload.username.strip(),
            action="LOGIN_FAILED",
            target=payload.username.strip(),
            client_ip=client_ip,
        )
        raise HTTPException(status_code=401, detail="Invalid credentials.")

    rate_limiter.reset(client_ip, payload.username)
    token, _ = auth.create_session(user["username"], user["role"])
    auth.write_audit_log(
        actor=user["username"],
        role=user["role"],
        action="LOGIN_SUCCESS",
        target=user["username"],
        client_ip=client_ip,
    )
    response.set_cookie(
        key=auth.COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=auth.COOKIE_SECURE,
        max_age=auth.SESSION_TTL_HOURS * 3600,
    )
    return {"authenticated": True, "username": user["username"], "role": user["role"]}


@app.post("/api/v1/auth/logout")
def auth_logout(request: Request, response: Response) -> dict[str, bool]:
    token = request.cookies.get(auth.COOKIE_NAME)
    sess = auth.get_session(token)
    if token:
        auth.revoke_session(token)
    if sess:
        client_ip = auth.get_client_ip(request.headers, request.client.host if request.client else None)
        auth.write_audit_log(
            actor=sess["username"],
            role=sess["role"],
            action="LOGOUT",
            target=sess["username"],
            client_ip=client_ip,
        )
    response.delete_cookie(key=auth.COOKIE_NAME)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Reliability Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/v1/reliability/overview")
def reliability_overview(user: dict[str, str] = Depends(require_auth)) -> dict[str, Any]:
    return get_reliability_overview()


# ---------------------------------------------------------------------------
# MWO Endpoints
# ---------------------------------------------------------------------------

def _serialize_mwo(row: Any) -> dict[str, Any]:
    checklist: list[str] = []
    if row["checklist_json"]:
        try:
            parsed = json.loads(row["checklist_json"])
            checklist = [str(item) for item in parsed] if isinstance(parsed, list) else []
        except (json.JSONDecodeError, TypeError):
            checklist = []
    return {
        "mwo_id": row["mwo_id"],
        "asset_id": row["asset_id"],
        "asset_name": row["asset_name"],
        "source": row["source"],
        "priority": row["priority"],
        "status": row["status"],
        "symptom_signature": row["symptom_signature"],
        "matched_rule_id": row["matched_rule_id"],
        "anomaly_score": row["anomaly_score"],
        "assigned_to": row["assigned_to"],
        "opened_at": row["opened_at"],
        "started_at": row["started_at"],
        "closed_at": row["closed_at"],
        "repair_minutes": row["repair_minutes"],
        "resolution_notes": row["resolution_notes"],
        "fmea": {
            "rule_id": row["matched_rule_id"],
            "failure_mode": row["failure_mode"],
            "probable_cause": row["probable_cause"],
            "rpn": row["rpn"],
            "checklist": checklist,
        }
        if row["matched_rule_id"]
        else None,
    }


@app.get("/api/v1/mwo")
def list_mwos(
    status: str | None = Query(default=None),
    asset_id: str | None = Query(default=None),
    priority: str | None = Query(default=None),
    user: dict[str, str] = Depends(require_auth),
) -> dict[str, Any]:
    clauses: list[str] = []
    params: list[Any] = []
    if status:
        clauses.append("m.status = ?")
        params.append(status.upper())
    if asset_id:
        clauses.append("m.asset_id = ?")
        params.append(asset_id)
    if priority:
        clauses.append("m.priority = ?")
        params.append(priority.upper())

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"""
        SELECT
            m.*,
            a.name AS asset_name,
            f.failure_mode,
            f.probable_cause,
            f.rpn,
            f.checklist_json
        FROM maintenance_orders m
        JOIN assets a ON a.asset_id = m.asset_id
        LEFT JOIN fmea_rules f ON f.rule_id = m.matched_rule_id
        {where_sql}
        ORDER BY m.opened_at DESC
    """
    with cmms_session() as conn:
        rows = conn.execute(sql, params).fetchall()
    return {"items": [_serialize_mwo(r) for r in rows]}


@app.post("/api/v1/mwo")
def create_mwo(
    payload: CreateMWORequest,
    request: Request,
    user: dict[str, str] = Depends(require_roles(MAINT_ROLES)),
) -> dict[str, Any]:
    priority = payload.priority.upper()
    if priority not in VALID_PRIORITIES:
        raise HTTPException(status_code=400, detail=f"Invalid priority. Must be one of {VALID_PRIORITIES}.")

    sig = payload.symptom_signature.strip().upper()
    rule = match_fmea_rule(sig, asset_id=payload.asset_id)
    now_iso = _utc_iso()

    with cmms_session() as conn:
        asset = conn.execute("SELECT asset_id FROM assets WHERE asset_id = ?", (payload.asset_id,)).fetchone()
        if asset is None:
            raise HTTPException(status_code=404, detail=f"Asset '{payload.asset_id}' not found.")

        mwo_id = _next_mwo_id(conn)
        conn.execute(
            """
            INSERT INTO maintenance_orders (
                mwo_id, asset_id, source, priority, status, symptom_signature,
                matched_rule_id, anomaly_score, assigned_to, opened_at
            ) VALUES (?, ?, ?, ?, 'OPEN', ?, ?, ?, ?, ?)
            """,
            (
                mwo_id,
                payload.asset_id,
                payload.source.upper(),
                priority,
                sig,
                rule["rule_id"] if rule else None,
                payload.anomaly_score,
                payload.assigned_to or user["username"],
                now_iso,
            ),
        )

    client_ip = auth.get_client_ip(request.headers, request.client.host if request.client else None)
    auth.write_audit_log(
        actor=user["username"],
        role=user["role"],
        action="MWO_CREATED",
        target=mwo_id,
        details=f"asset={payload.asset_id}, priority={priority}, sig={sig}",
        client_ip=client_ip,
    )
    return {
        "mwo_id": mwo_id,
        "status": "OPEN",
        "matched_rule_id": rule["rule_id"] if rule else None,
        "rpn": rule["rpn"] if rule else None,
    }


@app.post("/api/v1/mwo/{mwo_id}/transition")
def transition_mwo(
    mwo_id: str,
    payload: TransitionMWORequest,
    request: Request,
    user: dict[str, str] = Depends(require_roles(MAINT_ROLES)),
) -> dict[str, Any]:
    new_status = payload.status.upper()
    if new_status not in VALID_STATUSES:
        raise HTTPException(status_code=400, detail=f"Invalid status. Must be one of {VALID_STATUSES}.")

    now = _utc_now()
    now_iso = _utc_iso(now)
    low_stock_alert = None

    with cmms_session() as conn:
        mwo = conn.execute(
            "SELECT * FROM maintenance_orders WHERE mwo_id = ?",
            (mwo_id,),
        ).fetchone()
        if mwo is None:
            raise HTTPException(status_code=404, detail=f"MWO '{mwo_id}' not found.")

        started_at = mwo["started_at"]
        closed_at = mwo["closed_at"]
        repair_minutes = mwo["repair_minutes"]

        if new_status == "IN_PROGRESS" and not started_at:
            started_at = now_iso

        if new_status == "CLOSED":
            if not started_at:
                started_at = mwo["opened_at"]
            closed_at = now_iso
            start_dt = _parse_iso(started_at) or now
            repair_minutes = round(max(1.0, (now - start_dt).total_seconds() / 60.0), 2)

        notes = payload.resolution_notes if payload.resolution_notes is not None else mwo["resolution_notes"]

        conn.execute(
            """
            UPDATE maintenance_orders
            SET status = ?,
                started_at = ?,
                closed_at = ?,
                repair_minutes = ?,
                resolution_notes = ?,
                assigned_to = COALESCE(assigned_to, ?)
            WHERE mwo_id = ?
            """,
            (new_status, started_at, closed_at, repair_minutes, notes, user["username"], mwo_id),
        )

        if payload.part_sku:
            part = conn.execute(
                "SELECT part_sku, name, qty_on_hand, min_stock FROM spare_parts WHERE part_sku = ?",
                (payload.part_sku,),
            ).fetchone()
            if part is None:
                raise HTTPException(status_code=404, detail=f"Spare part '{payload.part_sku}' not found.")
            if int(part["qty_on_hand"]) < payload.qty_used:
                raise HTTPException(
                    status_code=400,
                    detail=f"Insufficient stock for '{payload.part_sku}'. On hand: {part['qty_on_hand']}.",
                )
            new_qty = int(part["qty_on_hand"]) - payload.qty_used
            conn.execute(
                "UPDATE spare_parts SET qty_on_hand = ? WHERE part_sku = ?",
                (new_qty, payload.part_sku),
            )
            conn.execute(
                """
                INSERT INTO mwo_parts_used (mwo_id, part_sku, qty_used, recorded_at)
                VALUES (?, ?, ?, ?)
                """,
                (mwo_id, payload.part_sku, payload.qty_used, now_iso),
            )
            if new_qty <= int(part["min_stock"]):
                low_stock_alert = {
                    "part_sku": part["part_sku"],
                    "qty_on_hand": new_qty,
                    "min_stock": int(part["min_stock"]),
                }

    if new_status == "CLOSED":
        mqtt_bridge.cooldown.clear(mwo["asset_id"], mwo["symptom_signature"])

    client_ip = auth.get_client_ip(request.headers, request.client.host if request.client else None)
    auth.write_audit_log(
        actor=user["username"],
        role=user["role"],
        action="MWO_TRANSITION",
        target=mwo_id,
        details=f"status={new_status}, part={payload.part_sku or 'none'}, qty={payload.qty_used if payload.part_sku else 0}",
        client_ip=client_ip,
    )
    return {
        "mwo_id": mwo_id,
        "status": new_status,
        "repair_minutes": repair_minutes,
        "low_stock_alert": low_stock_alert,
    }


# ---------------------------------------------------------------------------
# FMEA Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/v1/fmea")
def get_fmea(user: dict[str, str] = Depends(require_auth)) -> dict[str, Any]:
    return {"items": list_fmea_rules()}


@app.post("/api/v1/fmea/diagnose")
def post_diagnose(
    payload: DiagnoseRequest,
    user: dict[str, str] = Depends(require_auth),
) -> dict[str, Any]:
    return diagnose(
        signature_key=payload.signature_key,
        asset_id=payload.asset_id,
        temp=payload.temp,
        vib=payload.vib,
        cycle_dev=payload.cycle_dev,
        network_ok=payload.network_ok,
    )


# ---------------------------------------------------------------------------
# Spare Parts Endpoints
# ---------------------------------------------------------------------------

@app.get("/api/v1/parts")
def list_parts(user: dict[str, str] = Depends(require_auth)) -> dict[str, Any]:
    with cmms_session() as conn:
        rows = conn.execute("SELECT * FROM spare_parts ORDER BY part_sku ASC").fetchall()
    return {
        "items": [
            {
                "part_sku": r["part_sku"],
                "name": r["name"],
                "qty_on_hand": int(r["qty_on_hand"]),
                "min_stock": int(r["min_stock"]),
                "unit_cost_usd": float(r["unit_cost_usd"]),
                "low_stock": int(r["qty_on_hand"]) <= int(r["min_stock"]),
            }
            for r in rows
        ]
    }


@app.post("/api/v1/parts/{part_sku}/restock")
def restock_part(
    part_sku: str,
    payload: RestockRequest,
    request: Request,
    user: dict[str, str] = Depends(require_roles(RESTOCK_ROLES)),
) -> dict[str, Any]:
    with cmms_session() as conn:
        part = conn.execute(
            "SELECT * FROM spare_parts WHERE part_sku = ?",
            (part_sku,),
        ).fetchone()
        if part is None:
            raise HTTPException(status_code=404, detail=f"Spare part '{part_sku}' not found.")
        new_qty = int(part["qty_on_hand"]) + payload.qty_add
        conn.execute(
            "UPDATE spare_parts SET qty_on_hand = ? WHERE part_sku = ?",
            (new_qty, part_sku),
        )

    client_ip = auth.get_client_ip(request.headers, request.client.host if request.client else None)
    auth.write_audit_log(
        actor=user["username"],
        role=user["role"],
        action="PART_RESTOCKED",
        target=part_sku,
        details=f"added={payload.qty_add}, new_qty={new_qty}",
        client_ip=client_ip,
    )
    return {
        "part_sku": part_sku,
        "qty_on_hand": new_qty,
        "low_stock": new_qty <= int(part["min_stock"]),
    }


# ---------------------------------------------------------------------------
# Demo Fault Injection Endpoint
# ---------------------------------------------------------------------------

@app.post("/api/v1/demo/simulate-bearing-fault")
def simulate_bearing_fault(
    request: Request,
    user: dict[str, str] = Depends(require_roles(MAINT_ROLES)),
) -> dict[str, Any]:
    """Inject a realistic HIGH_VIB_HIGH_TEMP anomaly (score 89.2) on press_01."""
    result = triage_event(
        asset_id="press_01",
        source="VIGILIA_ML",
        symptom_signature="HIGH_VIB_HIGH_TEMP",
        anomaly_score=89.2,
        temp=92.4,
        vib=7.8,
        force=True,
    )
    if result.get("created"):
        mqtt_bridge.publish_mwo(result["payload"])
        client_ip = auth.get_client_ip(request.headers, request.client.host if request.client else None)
        auth.write_audit_log(
            actor=user["username"],
            role=user["role"],
            action="DEMO_FAULT_SIMULATED",
            target=result["payload"]["mwo_id"],
            details="asset=press_01, sig=HIGH_VIB_HIGH_TEMP, anomaly_score=89.2",
            client_ip=client_ip,
        )
    return result
