"""MQTT auto-triage bridge (VIGILIA -> AETHER) and MWO event publisher."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any

from dotenv import load_dotenv

from engine.db import cmms_session
from engine.fmea_engine import classify_symptoms, match_fmea_rule

load_dotenv()
logger = logging.getLogger("aether.mqtt")

try:
    import paho.mqtt.client as mqtt

    HAS_PAHO = True
except ImportError:
    mqtt = None
    HAS_PAHO = False

TOPIC_ANOMALY = "uns/viraldi_stamping/ml/anomaly/+"
TOPIC_DDEATH = "spBv1.0/viraldi_stamping/DDEATH/+/+"
TOPIC_DDATA = "spBv1.0/viraldi_stamping/DDATA/+/+"
TOPIC_MWO_OUT = "uns/viraldi_stamping/aether/mwo/{asset_id}"
TOPIC_LOW_STOCK_OUT = "uns/viraldi_stamping/aether/inventory/low_stock"

DEFAULT_COOLDOWN_SECONDS = int(os.getenv("MQTT_COOLDOWN_SECONDS", "300"))
ANOMALY_SCORE_THRESHOLD = 80.0


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _utc_iso(dt: datetime | None = None) -> str:
    return (dt or _utc_now()).replace(microsecond=0).isoformat().replace("+00:00", "Z")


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


def _priority_from_event(source: str, anomaly_score: float | None, rpn: int | None) -> str:
    if source == "VIGILIA_FAULT":
        return "CRITICAL"
    if (anomaly_score is not None and anomaly_score >= 88.0) or (rpn is not None and rpn >= 200):
        return "CRITICAL"
    if (anomaly_score is not None and anomaly_score >= 80.0) or (rpn is not None and rpn >= 120):
        return "HIGH"
    return "MEDIUM"


class CooldownTracker:
    """Thread-safe deduplication cache keyed by (asset_id, symptom_signature)."""

    def __init__(self, cooldown_seconds: int = DEFAULT_COOLDOWN_SECONDS) -> None:
        self.cooldown_seconds = cooldown_seconds
        self._last_seen: dict[tuple[str, str], float] = {}
        self._lock = threading.Lock()

    def allow(self, asset_id: str, signature: str, *, force: bool = False) -> bool:
        key = (asset_id, signature.upper())
        now = time.monotonic()
        with self._lock:
            last = self._last_seen.get(key)
            if not force and last is not None and (now - last) < self.cooldown_seconds:
                return False
            self._last_seen[key] = now
            return True

    def clear(self, asset_id: str, signature: str | None = None) -> None:
        """Clear cooldown for an asset (and optional signature) after an MWO is closed."""
        with self._lock:
            if signature is not None:
                self._last_seen.pop((asset_id, signature.upper()), None)
            else:
                keys = [k for k in self._last_seen if k[0] == asset_id]
                for k in keys:
                    self._last_seen.pop(k, None)

    def reset(self) -> None:
        with self._lock:
            self._last_seen.clear()


_DEFAULT_COOLDOWN = CooldownTracker()


def triage_event(
    *,
    asset_id: str,
    source: str = "VIGILIA_ML",
    symptom_signature: str | None = None,
    anomaly_score: float | None = None,
    temp: float | None = None,
    vib: float | None = None,
    cycle_dev: float | None = None,
    network_ok: bool = True,
    db_path: str | None = None,
    cooldown: CooldownTracker | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Process an anomaly or fault event, deduplicate it, match FMEA, and open an MWO."""
    if source == "VIGILIA_ML" and anomaly_score is not None and anomaly_score < ANOMALY_SCORE_THRESHOLD:
        return {"created": False, "reason": "below_threshold", "anomaly_score": anomaly_score}

    sig = (
        symptom_signature.strip().upper()
        if symptom_signature
        else classify_symptoms(temp=temp, vib=vib, cycle_dev=cycle_dev, network_ok=network_ok)
    )

    tracker = cooldown or _DEFAULT_COOLDOWN
    if not tracker.allow(asset_id, sig, force=force):
        return {
            "created": False,
            "reason": "cooldown_active",
            "asset_id": asset_id,
            "symptom_signature": sig,
        }

    rule = match_fmea_rule(sig, asset_id=asset_id, db_path=db_path)
    priority = _priority_from_event(source, anomaly_score, rule["rpn"] if rule else None)
    now_iso = _utc_iso()

    with cmms_session(db_path) as conn:
        asset = conn.execute("SELECT asset_id FROM assets WHERE asset_id = ?", (asset_id,)).fetchone()
        if asset is None:
            return {"created": False, "reason": "unknown_asset", "asset_id": asset_id}

        mwo_id = _next_mwo_id(conn)
        conn.execute(
            """
            INSERT INTO maintenance_orders (
                mwo_id, asset_id, source, priority, status, symptom_signature,
                matched_rule_id, anomaly_score, assigned_to, opened_at
            ) VALUES (?, ?, ?, ?, 'OPEN', ?, ?, ?, NULL, ?)
            """,
            (
                mwo_id,
                asset_id,
                source,
                priority,
                sig,
                rule["rule_id"] if rule else None,
                anomaly_score,
                now_iso,
            ),
        )

    payload = {
        "timestamp": now_iso,
        "source": "AETHER_CMMS_v1",
        "mwo_id": mwo_id,
        "asset_id": asset_id,
        "priority": priority,
        "status": "OPEN",
        "symptom_signature": sig,
        "matched_rule_id": rule["rule_id"] if rule else None,
        "rpn": rule["rpn"] if rule else None,
        "anomaly_score": anomaly_score,
    }
    return {"created": True, "payload": payload}


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while pos < len(buf):
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not (b & 0x80):
            return result, pos
        shift += 7
    raise ValueError("Truncated varint in Sparkplug B payload")


def decode_sparkplug_metrics(data: bytes) -> dict[str, Any]:
    """Minimal pure-Python decoder for Sparkplug B 3.0 Payload.metrics (no protobuf dep needed)."""
    import struct

    metrics: dict[str, Any] = {}
    pos = 0
    end = len(data)
    while pos < end:
        tag, pos = _read_varint(data, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if field_num == 2 and wire_type == 2:  # repeated Metric
            length, pos = _read_varint(data, pos)
            m_end = pos + length
            name = None
            val: Any = None
            while pos < m_end:
                m_tag, pos = _read_varint(data, pos)
                mf = m_tag >> 3
                mw = m_tag & 0x07
                if mf == 1 and mw == 2:  # name (string)
                    slen, pos = _read_varint(data, pos)
                    name = data[pos : pos + slen].decode("utf-8", errors="ignore")
                    pos += slen
                elif mf == 10 and mw == 0:  # int_value
                    val, pos = _read_varint(data, pos)
                elif mf == 11 and mw == 0:  # long_value
                    val, pos = _read_varint(data, pos)
                elif mf == 12 and mw == 5:  # float_value
                    val = struct.unpack_from("<f", data, pos)[0]
                    pos += 4
                elif mf == 13 and mw == 1:  # double_value
                    val = struct.unpack_from("<d", data, pos)[0]
                    pos += 8
                elif mf == 14 and mw == 0:  # boolean_value
                    raw_b, pos = _read_varint(data, pos)
                    val = bool(raw_b)
                elif mf == 15 and mw == 2:  # string_value
                    slen, pos = _read_varint(data, pos)
                    val = data[pos : pos + slen].decode("utf-8", errors="ignore")
                    pos += slen
                elif mw == 0:
                    _, pos = _read_varint(data, pos)
                elif mw == 1:
                    pos += 8
                elif mw == 2:
                    slen, pos = _read_varint(data, pos)
                    pos += slen
                elif mw == 5:
                    pos += 4
                else:
                    break
            if name is not None:
                metrics[name] = val
        elif wire_type == 0:
            _, pos = _read_varint(data, pos)
        elif wire_type == 1:
            pos += 8
        elif wire_type == 2:
            length, pos = _read_varint(data, pos)
            pos += length
        elif wire_type == 5:
            pos += 4
        else:
            break
    return metrics


class AetherMqttBridge:
    """Optional live Eclipse Mosquitto subscriber/publisher for VIGILIA integration."""

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path
        self.enabled = os.getenv("MQTT_ENABLED", "false").lower() in ("1", "true", "yes")
        self.host = os.getenv("MQTT_BROKER_HOST", "localhost")
        self.port = int(os.getenv("MQTT_BROKER_PORT", "1883"))
        self.username = os.getenv("MQTT_USERNAME")
        self.password = os.getenv("MQTT_PASSWORD")
        self.tls_enabled = os.getenv("MQTT_TLS_ENABLED", "false").lower() in ("1", "true", "yes")
        self.ca_cert = os.getenv("MQTT_CA_CERT")
        self.client_id = os.getenv("MQTT_CLIENT_ID", "aether_cmms_v1")
        cooldown_sec = int(os.getenv("MQTT_COOLDOWN_SECONDS", str(DEFAULT_COOLDOWN_SECONDS)))
        self._client: Any = None
        self.cooldown = CooldownTracker(cooldown_seconds=cooldown_sec)

    def start(self) -> bool:
        if not self.enabled or not HAS_PAHO:
            return False
        client = mqtt.Client(client_id=self.client_id)
        if self.username:
            client.username_pw_set(self.username, self.password or None)
        if self.tls_enabled:
            client.tls_set(ca_certs=self.ca_cert or None)
        client.on_connect = self._on_connect
        client.on_message = self._on_message
        client.connect_async(self.host, self.port, keepalive=60)
        client.loop_start()
        self._client = client
        return True

    def stop(self) -> None:
        if self._client is not None:
            self._client.loop_stop()
            self._client.disconnect()
            self._client = None

    def publish_mwo(self, payload: dict[str, Any]) -> None:
        if self._client is None:
            return
        topic = TOPIC_MWO_OUT.format(asset_id=payload["asset_id"])
        self._client.publish(topic, json.dumps(payload), qos=1)

    def publish_low_stock(self, alert: dict[str, Any]) -> None:
        if self._client is None:
            return
        self._client.publish(TOPIC_LOW_STOCK_OUT, json.dumps(alert), qos=1)

    def _on_connect(self, client: Any, userdata: Any, flags: Any, rc: int) -> None:
        if rc == 0:
            client.subscribe(TOPIC_ANOMALY, qos=1)
            client.subscribe(TOPIC_DDEATH, qos=1)
            client.subscribe(TOPIC_DDATA, qos=1)
            logger.info(
                "MQTT connected to %s:%s | subscribed: %s, %s, %s",
                self.host,
                self.port,
                TOPIC_ANOMALY,
                TOPIC_DDEATH,
                TOPIC_DDATA,
            )
        else:
            logger.warning("MQTT connection failed with rc=%s (%s:%s)", rc, self.host, self.port)

    def _on_message(self, client: Any, userdata: Any, msg: Any) -> None:
        topic = str(msg.topic)
        raw = msg.payload or b""

        # Sparkplug B DDEATH (offline / fault)
        if "/DDEATH/" in topic:
            asset_id = topic.split("/")[-1]
            result = triage_event(
                asset_id=asset_id,
                source="VIGILIA_FAULT",
                symptom_signature="NETWORK_LOSS",
                network_ok=False,
                db_path=self.db_path,
                cooldown=self.cooldown,
            )
            if result.get("created"):
                logger.info("DDEATH -> created %s for %s", result["payload"]["mwo_id"], asset_id)
                self.publish_mwo(result["payload"])
            else:
                logger.debug("DDEATH skipped for %s: %s", asset_id, result.get("reason"))
            return

        # Sparkplug B DDATA (Protobuf binary telemetry; trigger only on status == FAULT)
        if "/DDATA/" in topic:
            asset_id = topic.split("/")[-1]
            try:
                metrics = decode_sparkplug_metrics(raw)
            except ValueError:
                return
            if str(metrics.get("status", "")).upper() != "FAULT":
                return
            result = triage_event(
                asset_id=asset_id,
                source="VIGILIA_FAULT",
                temp=metrics.get("temperature_c"),
                vib=metrics.get("vibration_mm_s"),
                db_path=self.db_path,
                cooldown=self.cooldown,
            )
            if result.get("created"):
                logger.info(
                    "DDATA FAULT -> created %s for %s (%s)",
                    result["payload"]["mwo_id"],
                    asset_id,
                    result["payload"]["symptom_signature"],
                )
                self.publish_mwo(result["payload"])
            else:
                logger.debug("DDATA FAULT skipped for %s: %s", asset_id, result.get("reason"))
            return

        # JSON ML anomaly payload (supports VIGILIA's exact GET /api/v1/ml/anomaly schema)
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except (json.JSONDecodeError, UnicodeDecodeError):
            body = {}

        features = body.get("latest_features") if isinstance(body.get("latest_features"), dict) else {}
        asset_id = str(body.get("device_id") or body.get("asset_id") or topic.split("/")[-1])
        result = triage_event(
            asset_id=asset_id,
            source="VIGILIA_ML",
            symptom_signature=body.get("symptom_signature"),
            anomaly_score=body.get("anomaly_score"),
            temp=body.get("temp") if body.get("temp") is not None else features.get("temperature_c"),
            vib=body.get("vib") if body.get("vib") is not None else features.get("vibration_mm_s"),
            cycle_dev=body.get("cycle_dev") if body.get("cycle_dev") is not None else features.get("cycle_dev_pct"),
            db_path=self.db_path,
            cooldown=self.cooldown,
        )

        if result.get("created"):
            self.publish_mwo(result["payload"])
