<div align="center">

# AETHER — Industrial CMMS, Root-Cause FMEA Engine & Reliability Suite

> **Origin:** Greek *aithḗr* ("upper air", "clear sky", "light").  
> **Role in Ecosystem:** **Maintenance & Reliability Layer (CMMS / EAM)** closing the feedback loop from **VIGILIA** (UNS / Sparkplug B & Predictive ML) and **PRAXIS** (MES Breakdowns) into prioritized **Maintenance Work Orders (`MWOs`)**, **Root-Cause FMEA Diagnostics**, **Spare Parts Control**, and **Reliability KPIs (`MTBF`, `MTTR`, Inherent Availability)**.

<br />

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-WAL_Mode-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![MQTT Sparkplug B](https://img.shields.io/badge/MQTT-Sparkplug_B_3.0-660066?style=for-the-badge&logo=eclipsemosquitto&logoColor=white)
![Argon2id](https://img.shields.io/badge/Security-Argon2id_%2B_RBAC-1F2937?style=for-the-badge&logo=shield&logoColor=38BDF8)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?style=for-the-badge&logo=docker&logoColor=white)
![i18n](https://img.shields.io/badge/i18n-EN_%7C_PT--BR_%7C_DE_%7C_ES-0EA5E9?style=for-the-badge)
![License](https://img.shields.io/badge/License-MIT-22C55E?style=for-the-badge)

</div>

---

## 1. Project Overview & Language Standard

**AETHER** is a lightweight, software-only **Computerized Maintenance Management System (CMMS)** designed to turn raw industrial alerts into structured maintenance workflows. Instead of letting anomalies sit silently on a telemetry screen, **AETHER** listens for `anomaly_score >= 80`, Sparkplug B `FAULT` frames, and `DDEATH` disconnect certificates from **VIGILIA**, opens prioritized Maintenance Work Orders (`MWOs`), runs a **signature-based FMEA / Fault Tree diagnostic engine**, tracks **spare parts inventory** with minimum-stock alerts, and calculates real-time **MTBF**, **MTTR**, and **Inherent Availability ($A_i$)**.

### Code & Internationalization (`i18n`) Standard

- **Core Language (Strict English):** All variables, functions, classes, SQL table/column names, API routes, MQTT topics, comments, Git commits, and docs are written in English.
- **Frontend `i18n` Switcher (HUD Topbar):**
  - **Default:** `EN` (English)
  - **Supported:** `PT-BR` (Português), `DE` (Deutsch), `ES` (Español)
  - Zero hardcoded UI strings inside HTML/JS components; labels live in `dashboard/static/i18n/{en,pt-BR,de,es}.json` and switch dynamically without reload (persisted in `localStorage`).

---

## 2. Objectives & Acceptance Criteria

1. **Automated Work Order Triage:** Subscribe to **VIGILIA** anomaly (`anomaly_score >= 80`), `DDATA` `FAULT`, and `DDEATH` topics and automatically open prioritized `MWOs` (`CRITICAL`, `HIGH`, `MEDIUM`, `LOW`) with idempotent **cooldown deduplication**.
2. **FMEA & Diagnostic Fault Tree:** Match live symptom signatures (`HIGH_VIB_HIGH_TEMP`, `HIGH_VIB_NORMAL_TEMP`, `NETWORK_LOSS`, `CYCLE_DRIFT`) against a structured knowledge base returning **probable root cause, `RPN` score ($S \times O \times D$), and an interactive technician checklist**.
3. **Reliability Engineering KPIs:** Compute rolling **`MTBF`**, **`MTTR`**, and **Inherent Availability ($A_i$)** per asset (`press_01`, `cnc_01`, `conveyor_01`, `robot_01`) against a `98.0%` target.
4. **Spare Parts Inventory:** Track critical parts (`BRG-6205-2RS`, `VLV-SOL-24V`, `SNS-IND-M12`, `BLT-DRV-HTD`), deduct quantities automatically on MWO transition, and raise `LOW_STOCK` alerts.
5. **Cybersecurity & Auditability:** Isolated `aether_auth.db`, `Argon2id` (with `PBKDF2-HMAC-SHA256` fallback), atomic `BEGIN IMMEDIATE` initial admin setup, opaque `HttpOnly` sessions, RBAC, rate limiting, `audit_logs`, strict security headers, and Mosquitto ACLs.

---

## 3. Ecosystem Architecture & Data Flow

```mermaid
flowchart LR
    subgraph ECO["Ecosystem Triggers"]
        VIG["VIGILIA (UNS / SCADA / ML)\nSparkplug B DDATA · DDEATH · Anomaly ≥ 80"]
        PRX["PRAXIS (MES)\nStation Breakdown"]
    end

    subgraph UNS["Unified Namespace (MQTT Broker + ACL)"]
        MQ["spBv1.0/viraldi_stamping/DDATA/+/+\nspBv1.0/viraldi_stamping/DDEATH/+/+\nuns/viraldi_stamping/ml/anomaly/+\nuns/viraldi_stamping/aether/#"]
    end

    subgraph AETHER["AETHER — CMMS & Reliability Engine"]
        TRI["engine/mqtt_bridge.py\nAuto-Triage · Cooldown · Dedup"]
        FMEA["engine/fmea_engine.py\nSignature Classifier · RPN · Checklists"]
        REL["engine/reliability_calc.py\nMTBF · MTTR · Ai Calculator"]
        CDB[("data/aether_cmms.db\nSQLite WAL")]
        ADB[("data/aether_auth.db\nArgon2id · RBAC · Audit")]
        UI["dashboard/app.py + index.html\nFastAPI Dark HUD · Kanban · i18n"]
    end

    VIG --> MQ
    PRX --> MQ
    MQ --> TRI
    TRI --> FMEA --> CDB
    CDB --> REL --> UI
    UI -->|"MWO Status & Low Stock Events"| MQ
    ADB <-->|"Sessions · RBAC · audit_logs"| UI
```

### MWO Lifecycle State Machine

```mermaid
stateDiagram-v2
    [*] --> OPEN : Auto-Triage (VIGILIA) / Manual / Demo Fault
    OPEN --> IN_PROGRESS : Technician starts inspection
    IN_PROGRESS --> WAITING_PARTS : Spare part below stock / awaited
    WAITING_PARTS --> IN_PROGRESS : Part restocked
    IN_PROGRESS --> CLOSED : Checklist done · repair_minutes & parts deducted
    CLOSED --> [*]
```

---

## 4. Core Reliability & FMEA Mathematical Models

### 4.1. Mean Time Between Failures (`MTBF`)

$$
\text{MTBF} = \frac{\sum T_{\text{operating}}}{N_{\text{failures}}} \quad [\text{hours}]
$$

### 4.2. Mean Time To Repair (`MTTR`)

$$
\text{MTTR} = \frac{\sum T_{\text{repair}}}{N_{\text{failures}}} \quad [\text{hours}]
$$

### 4.3. Inherent Availability ($A_i$)

$$
A_i = \frac{\text{MTBF}}{\text{MTBF} + \text{MTTR}} \times 100\%
$$

### 4.4. FMEA Risk Priority Number (`RPN`)

$$
\text{RPN} = S \times O \times D
$$

Where **Severity ($S$)**, **Occurrence ($O$)**, and **Detection ($D$)** each range from `1` to `10` ($\text{RPN} \in [1, 1000]$). Failure modes with $\text{RPN} \ge 120$ are highlighted as high-priority inspection targets.

---

## 5. Technology Stack

| Layer | Technology | Role |
| :--- | :--- | :--- |
| **Backend API** | Python 3.11+ · `FastAPI` · `Uvicorn` | Async REST API aligned with `VIGILIA`, `NEXUS`, `VECTIS`, and `DROMOS`. |
| **Persistence** | SQLite (`WAL` mode) | Zero external DB overhead for MWOs, FMEA rules, parts, and auth DB. |
| **Messaging** | `paho-mqtt` · Sparkplug B 3.0 (Protobuf) | Decodes live `VIGILIA` frames and publishes MWO & inventory alerts. |
| **Frontend HUD** | HTML5 · CSS3 · Vanilla JS (SVG Gauges) | Minimalist Dark Mode Kanban HUD, instant `i18n`, zero heavy bundles. |
| **Security** | `argon2-cffi` · `HttpOnly` cookies · `audit_logs` | Hardened defense-in-depth consistent across the portfolio. |
| **Deployment** | `Docker` (non-root) & `Docker Compose` | Reproducible build with healthcheck and persistent volume. |

---

## 6. How to Connect AETHER (CMMS) to VIGILIA (UNS / SCADA)

### 6.1. Connection Architecture

VIGILIA publishes real-time machine telemetry and connection certificates as **binary MQTT Sparkplug B 3.0 (Protobuf)** payloads over the Unified Namespace (UNS). AETHER subscribes to the same MQTT broker, decodes the Sparkplug B frames, and automatically opens Maintenance Work Orders (`MWOs`) on `FAULT` or `DDEATH` events.

- **Exact Asset IDs (shared across both projects):** `press_01`, `cnc_01`, `conveyor_01`, `robot_01`
- **Inbound MQTT Topics subscribed by AETHER:**
  - `spBv1.0/viraldi_stamping/DDATA/+/+` (detects `status == "FAULT"` and reads `temperature_c`, `vibration_mm_s`, `cycle_time_ms`)
  - `spBv1.0/viraldi_stamping/DDEATH/+/+` (detects machine disconnect / offline)
  - `uns/viraldi_stamping/ml/anomaly/+` (ML anomaly events with `anomaly_score >= 80`)
- **Outbound MQTT Topics (AETHER):**
  - `uns/viraldi_stamping/aether/mwo/{asset_id}`
  - `uns/viraldi_stamping/aether/inventory/low_stock`

### 6.2. Mode A — Native / Local (No Docker, Verified Live)

VIGILIA's native mode publishes to `broker.hivemq.com:1883` without authentication or TLS.

Configure AETHER's `.env`:

```env
MQTT_ENABLED=true
MQTT_BROKER_HOST=broker.hivemq.com
MQTT_BROKER_PORT=1883
MQTT_USERNAME=
MQTT_PASSWORD=
```

How to run both live:

1. Open **VIGILIA** in VS Code → `Ctrl+Shift+P` → `Tasks: Run Task` → **`VIGILIA: Start Minimal Mode (4 Terminals)`** (or `Start Full Plant (8 Terminals)`).
2. In another window, start **AETHER**.
3. Wait for a simulated `FAULT` (~3% chance every 2s per machine, ~1/min for `press_01`) or press `Ctrl+C` in a VIGILIA simulator to trigger `DDEATH` in ~2–4 seconds.
4. AETHER captures the event and opens a `CRITICAL` MWO automatically:
   - `FAULT` validated live: `press_01` → `MWO-2026-0007`, `HIGH_VIB_NORMAL_TEMP`, `RPN 140`
   - `DDEATH` validated live: `press_01` → `MWO-2026-0008`, `NETWORK_LOSS`, `RPN 72`

### 6.3. Mode B — Private Mosquitto (Docker Compose with ACLs)

When running VIGILIA via `docker compose up --build`, the broker is available on `127.0.0.1:1883` with `allow_anonymous false`.

Configure AETHER's `.env`:

```env
MQTT_ENABLED=true
MQTT_BROKER_HOST=127.0.0.1
MQTT_BROKER_PORT=1883
MQTT_USERNAME=aether_cmms
MQTT_PASSWORD=<your_mosquitto_password>
```

Required Mosquitto ACL permissions for `aether_cmms`:

- `read spBv1.0/viraldi_stamping/DDEATH/+/+`
- `read spBv1.0/viraldi_stamping/DDATA/+/+`
- `read uns/viraldi_stamping/ml/anomaly/+`
- `write uns/viraldi_stamping/aether/#`

---

## 7. Live Integration Validation (`VIGILIA → AETHER`)

End-to-end tests were executed live with **VIGILIA** and **AETHER** running side by side over MQTT Sparkplug B (`broker.hivemq.com:1883`).

### 7.1. AETHER Baseline (Before Live Events)

Initial reliability scorecard with **0 open MWOs**, **99.0% average availability**, and **2 low-stock alerts**.

<img src="docs/images/01_aether_baseline.png" alt="AETHER Baseline Scorecard before live VIGILIA events" width="100%" />

### 7.2. VIGILIA Historical `FAULT` Log (Transparency Note)

> [!NOTE]
> **Transparency:** Before connecting **AETHER** to **VIGILIA**, `press_01` **already had pre-existing `FAULT` records stored in VIGILIA's database** (the 4 rows below: `19:59:03`, `20:01:55`, `20:04:40`, and `20:06:06 UTC`). Those historical records were not re-ingested retroactively by AETHER — only **new live events** emitted after the bridge connected triggered automatic MWO creation below.

<img src="docs/images/02_vigilia_preexisting_faults.png" alt="VIGILIA pre-existing historical FAULT records for press_01" width="100%" />

### 7.3. Live `FAULT` Event → Automatic `MWO-2026-0007` (`RPN 140`)

When **VIGILIA** emitted a new live `FAULT` (`BREAKDOWN`) on `press_01` at `20:11:44 UTC`, **AETHER** decoded the Sparkplug B `DDATA` payload immediately and auto-opened **`MWO-2026-0007`** (`CRITICAL` · `HIGH_VIB_NORMAL_TEMP` · `RPN 140`).

<img src="docs/images/03_live_fault_to_mwo.png" alt="Live VIGILIA FAULT on press_01 automatically opening MWO-2026-0007 in AETHER" width="100%" />

### 7.4. Live `DDEATH` Disconnect → Automatic `MWO-2026-0008` (`RPN 72`)

Stopping the `press_01` simulator triggered a Sparkplug B **`DDEATH`** certificate (`OFFLINE` at `20:15:18 UTC`) visible on VIGILIA's waveform and state log. **AETHER** captured the frame immediately, opened **`MWO-2026-0008`** (`CRITICAL` · `NETWORK_LOSS` · `RPN 72`), and updated `press_01`'s availability ring (`77%`, `4 Failures`).

<img src="docs/images/04_live_ddeath_to_mwo.png" alt="Live VIGILIA DDEATH on press_01 automatically opening MWO-2026-0008 in AETHER" width="100%" />

### 7.5. Live 3-System Ecosystem Validation (`VIGILIA + VECTIS + AETHER`)

All three layers of the Viraldi industrial suite running **live and synchronized simultaneously** across all four assets (`press_01`, `cnc_01`, `conveyor_01`, `robot_01`):

- **VIGILIA (UNS / SCADA):** publishes real-time OPC UA → Sparkplug B 3.0 frames (`DDATA` / `DDEATH`).
- **VECTIS (EMS):** reads the live historian state (`VIGILIA: SYNC ON`) and drops power draw automatically when an asset enters `FAULT`.
- **AETHER (CMMS):** subscribes to Sparkplug B, opens `CRITICAL` MWOs in real time across every asset, clears the `(asset_id, signature)` cooldown automatically on `CLOSED`, and refreshes the HUD every **2 seconds**.

**`cnc_01` live `FAULT` → VECTIS `0.9 kW` → AETHER `MWO-2026-0022` (`HIGH_VIB_NORMAL_TEMP`, `RPN 140`):**

<img src="docs/images/05_ecosystem_live_cnc_fault.jpg" alt="VIGILIA, VECTIS, and AETHER running live together on cnc_01 FAULT opening MWO-2026-0022" width="100%" />

**`conveyor_01` live `FAULT` → VECTIS `0.3 kW` → AETHER `MWO-2026-0023` (`HIGH_VIB_NORMAL_TEMP`, `RPN 140`):**

<img src="docs/images/06_ecosystem_live_conveyor_fault.jpg" alt="VIGILIA, VECTIS, and AETHER running live together on conveyor_01 FAULT opening MWO-2026-0023" width="100%" />

---

## 8. Database Schema (`aether_cmms.db`)

Initialized with `PRAGMA journal_mode=WAL;` and `PRAGMA busy_timeout=5000;`.

```sql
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
```

---

## 9. MQTT Topic Tree & Outbound Payload Contract

```text
# Inbound to AETHER (from VIGILIA)
spBv1.0/viraldi_stamping/DDATA/+/+
spBv1.0/viraldi_stamping/DDEATH/+/+
uns/viraldi_stamping/ml/anomaly/+

# Outbound from AETHER (to NEXUS / VIGILIA / Dashboard)
uns/viraldi_stamping/aether/mwo/{asset_id}
uns/viraldi_stamping/aether/inventory/low_stock
```

Example outbound payload (`uns/viraldi_stamping/aether/mwo/press_01`):

```json
{
  "timestamp": "2026-12-28T18:50:00Z",
  "source": "AETHER_CMMS_v1",
  "mwo_id": "MWO-2026-0004",
  "asset_id": "press_01",
  "priority": "CRITICAL",
  "status": "OPEN",
  "symptom_signature": "HIGH_VIB_HIGH_TEMP",
  "matched_rule_id": "FMEA-BRG-01",
  "rpn": 252,
  "anomaly_score": 87.4
}
```

---

## 10. API Endpoints (`dashboard/app.py`)

| Method | Endpoint | Auth / Role | Purpose |
| :--- | :--- | :--- | :--- |
| `GET` | `/health` | Public | Liveness probe (`{"status": "ok"}`). |
| `GET` | `/api/v1/auth/status` | Public | Setup / session status. |
| `POST` | `/api/v1/auth/setup` | Public (once) | Atomic initial `admin` creation (`BEGIN IMMEDIATE`). |
| `POST` | `/api/v1/auth/login` | Public (rate-limited) | Argon2id verification + opaque `HttpOnly` cookie (5/min per IP+user). |
| `POST` | `/api/v1/auth/logout` | Cookie | Revokes session hash and clears cookie. |
| `GET` | `/api/v1/reliability/overview` | `require_auth` | `MTBF`, `MTTR`, $A_i$, open MWOs, and low-stock alerts per asset. |
| `GET` | `/api/v1/mwo` | `require_auth` | Lists MWOs (filterable by `status`, `asset_id`, `priority`). |
| `POST` | `/api/v1/mwo` | `admin` / `engineer` / `technician` | Opens an MWO, matches FMEA rule, logs to `audit_logs`. |
| `POST` | `/api/v1/mwo/{mwo_id}/transition` | `admin` / `engineer` / `technician` | Transitions MWO status, computes `repair_minutes`, deducts spare parts. |
| `GET` | `/api/v1/fmea` | `require_auth` | FMEA knowledge base sorted by `RPN` descending. |
| `POST` | `/api/v1/fmea/diagnose` | `require_auth` | Evaluates raw symptom values or signature key. |
| `GET` | `/api/v1/parts` | `require_auth` | Spare parts inventory and `LOW_STOCK` flags. |
| `POST` | `/api/v1/parts/{part_sku}/restock` | `admin` / `engineer` | Restocks part and records entry in `audit_logs`. |
| `POST` | `/api/v1/demo/simulate-bearing-fault` | `admin` / `engineer` / `technician` | Injects `HIGH_VIB_HIGH_TEMP` demo fault (`89.2`) on `press_01`. |

---

## 11. Cybersecurity Baseline

1. **Isolated Auth DB (`aether_auth.db`):** `auth_users` (`admin`, `engineer`, `technician`, `viewer`), `auth_sessions` (SHA-256 token hash only), and `audit_logs`.
2. **Hardened Auth Flow:** `argon2-cffi` (with `PBKDF2-HMAC-SHA256` fallback), atomic `BEGIN IMMEDIATE` setup, opaque `HttpOnly` + `SameSite="lax"` + `Secure` (env-controlled) cookies.
3. **RBAC on Maintenance & Inventory:** `viewer` is read-only. Only `admin` / `engineer` / `technician` can open/transition MWOs and consume spare parts; only `admin` / `engineer` can restock parts (`403 Forbidden` otherwise).
4. **Rate Limiting & Security Headers:** 5 attempts/min per `(client_ip, username)`, proxy-aware `CF-Connecting-IP`, `nosniff`, `DENY`, `Referrer-Policy`, and strict `CSP`.
5. **MQTT Least Privilege:** Dedicated Mosquitto ACL user (`aether_cmms`) restricted to reading `VIGILIA` topics and writing only under `uns/viraldi_stamping/aether/#`.

---

## 12. Standout Features

- **MWO Kanban Board (`OPEN` · `IN_PROGRESS` · `WAITING_PARTS` · `CLOSED`):** Dark Mode columns with color-coded priority strips and live counters.
- **Interactive FMEA Diagnostic Drawer:** Matched failure mode, `RPN` badge ($S \times O \times D$), probable cause, and checkable technician inspection steps.
- **One-Click "Simulate Bearing Fault":** Injects a realistic `HIGH_VIB_HIGH_TEMP` anomaly (`89.2`) on `press_01` through the exact same `triage_event()` pipeline used by MQTT.
- **Asset Reliability Scorecard:** SVG availability gauges (`MTBF`, `MTTR`, Failures) compared against the `98.0%` target.
- **`i18n` Topbar Switcher (`EN | PT-BR | DE | ES`):** Zero-reload language switch persisted in `localStorage`.

---

## 13. Quick Start

### Option 1 — Local Python

```bash
cp .env.example .env
pip install -r requirements.txt
python -m engine.seed_demo
uvicorn dashboard.app:app --reload --port 8040
```

Open `http://localhost:8040`, complete the one-time **Initial Admin Setup**, and explore the Kanban board.

### Option 2 — Docker Compose (Non-Root Image + Healthcheck)

```bash
cp .env.example .env
docker compose up --build
```

The container builds from `Dockerfile`, runs as the non-root `aether` user, persists SQLite databases inside the `aether_data` volume, and exposes a healthcheck on `/health`.

---

## 14. Running Tests

```bash
pytest -v
```

---

## 15. Folder Structure

```text
AETHER/
├── .dockerignore
├── .env.example
├── .gitignore
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
├── README.md
├── LICENSE
├── docs/
│   └── images/
│       ├── 01_aether_baseline.png
│       ├── 02_vigilia_preexisting_faults.png
│       ├── 03_live_fault_to_mwo.png
│       ├── 04_live_ddeath_to_mwo.png
│       ├── 05_ecosystem_live_cnc_fault.jpg
│       └── 06_ecosystem_live_conveyor_fault.jpg
├── engine/
│   ├── db.py                  # SQLite WAL schema & connection helpers
│   ├── fmea_engine.py         # Signature classifier, RPN calc & checklists
│   ├── reliability_calc.py    # MTBF, MTTR & inherent availability calculator
│   ├── mqtt_bridge.py         # Auto-triage listener (VIGILIA) & MWO publisher
│   └── seed_demo.py           # Idempotent demo seed script
├── dashboard/
│   ├── auth.py                # Argon2id/PBKDF2, opaque sessions, RBAC, audit_logs
│   ├── app.py                 # FastAPI backend & protected endpoints
│   └── static/
│       ├── index.html         # Dark Mode CMMS Kanban HUD + i18n switcher
│       └── i18n/              # en.json, pt-BR.json, de.json, es.json
└── tests/
    ├── test_fmea_engine.py
    ├── test_reliability_calc.py
    └── test_auth.py
```

---

## License

See [LICENSE](LICENSE).
