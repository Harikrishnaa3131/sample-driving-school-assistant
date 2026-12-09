# Sample Driving School — Grounded AI Business Analyst Assistant

A read-only, grounded command-line AI assistant for **Sample Driving School** management. It answers plain-English operational, financial, and policy compliance questions by pairing **deterministic SQL queries** over `data/assignment-data.xlsx` (via an in-memory read-only SQLite warehouse by default, or Google BigQuery Sandbox) with **section-cited retrieval** over `data/student-handbook.pdf`.

---

## Table of Contents
1. [Architecture & Engineering Trade-offs](#architecture--engineering-trade-offs)
2. [Unique Capabilities & Edge Cases Handled](#unique-capabilities--edge-cases-handled)
3. [Repository Structure](#repository-structure)
4. [Fresh Laptop Setup Guide (Windows, macOS & Linux)](#fresh-laptop-setup-guide-windows-macos--linux)
5. [Running the Assistant (All Modes)](#running-the-assistant-all-modes)
6. [Optional: Google BigQuery Sandbox Setup & Ingestion](#optional-google-bigquery-sandbox-setup--ingestion)
7. [End-to-End Testing Guide (Offline SQLite & GCP BigQuery)](#end-to-end-testing-guide-offline-sqlite--gcp-bigquery)
8. [Summary of Verified Findings (Reference Date: 30 November 2026)](#summary-of-verified-findings-reference-date-30-november-2026)
9. [Known Limitations & Security Governance](#known-limitations--security-governance)
10. [Future Roadmap](#future-roadmap)
11. [Troubleshooting Guide](#troubleshooting-guide)
12. [License](#license)

---

## Architecture & Engineering Trade-offs

```text
+-------------------------------------------------------------------------+
|                        CLI Entrypoint (src/cli.py)                      |
|   Flags: --run-all | -q "..." | --backend [sqlite|bigquery] | --offline |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+
|               Grounded Gemini Agent (src/assistant.py)                  |
|  - Automatic Function Calling (AFC) over verified analytical tools      |
|  - Out-of-scope refusal & missing-schema disclosure                     |
|  - Deterministic --offline fallback (works without GEMINI_API_KEY)      |
+-----------------+-----------------------------------+-------------------+
                  |                                   |
                  v                                   v
+-----------------------------------+ +-----------------------------------+
|  Verified Analytics Engine        | |  Section-Cited Policy Retriever   |
|  (src/analytics.py)               | |  (src/ingestion.py)               |
|  - Q1: Branch cash collections    | |  - Parses student-handbook.pdf    |
|  - Q2: MoM student registrations  | |    into numbered clauses (1.1-7.x)|
|  - Q3: 3-lens company revenue     | |  - Returns exact section IDs,     |
|  - Q4: Top cancellation audit     | |    page numbers & verbatim rules  |
|  - Q5: +-12% pricing compliance   | +-----------------------------------+
+-----------------+-----------------------------------+
                  |
                  v
+-------------------------------------------------------------------------+
|              Dual Read-Only Warehouse Layer (src/ingestion.py)          |
|                                                                         |
|  [Default] ReadOnlyDataWarehouse (SQLite)   BigQueryReadOnlyWarehouse   |
|  - Loads 6 Excel sheets into :memory:       - Connects to GCP BigQuery  |
|  - Enforces PRAGMA query_only = ON          - Translates SQLite idioms  |
|  - Zero cloud credentials required            to BigQuery Standard SQL  |
+-------------------------------------------------------------------------+
```

### Key Design Decisions
- **Deterministic Tool Layer over Free-Form Text-to-SQL:** Rather than letting the LLM write arbitrary unverified SQL for core KPIs, critical management metrics (`Q1`–`Q5`) are backed by audited SQL queries and Python business logic, reducing join errors and misapplied tax/refund rules.
- **Reviewer Portability + Cloud Parity:** SQLite runs in memory directly from `data/assignment-data.xlsx` with no external services required, while `--backend bigquery` executes against Google BigQuery Sandbox with automatic dialect translation (`strftime` to `FORMAT_DATE`, table qualification).
- **Pure-Python Dependency Stack:** Uses `openpyxl`, `pypdf`, `sqlite3`, and pure-Python `protobuf`—avoiding compiled `.pyd` C-extension blocks on Python 3.13–3.15 and locked-down Windows enterprise environments (Smart App Control / Device Guard).

---

## Unique Capabilities & Edge Cases Handled

1. **Dynamic Relative-Date Anchoring (`about` Sheet `Today = 30 November 2026`):**
   - Avoids hardcoding system wall-clock time. Relative terms like *"last month"* and *"the month before"* automatically resolve to **October 2026** (`2026-10-01` to `2026-10-31`) and **September 2026** (`2026-09-01` to `2026-09-30`) from the workbook's `about` table.
2. **Three-Lens Accounting Reconciliation for Revenue (Question 3):**
   - Computes and reconciles **cash-basis collections** (`payments`: gross `AED 105,934.41`, net `AED 102,242.59`), **accrual-basis invoicing** (`invoices`: `AED 101,305.28` excl. VAT / `AED 106,370.57` incl. 5% UAE VAT per Section 6.1), and **earned service delivery** (`bookings`: `AED 107,776.84` across 411 completed sessions).
3. **Incomplete Enrolment Filtering (Question 2):**
   - Identifies and excludes **120 incomplete student records** where `registration_completed_date` is `NULL` so monthly registration counts reflect verified completed enrolments (`90` in September 2026 vs. `93` in October 2026).
4. **Honest Schema-Gap Disclosure + Quantitative Decomposition (Question 4):**
   - Explicitly reports that the schema (`bookings`, `payments`, `invoices`, `students`) **contains no cancellation reason column or cancellation timestamp**, preventing unsupported explanations while providing branch, service-type, instructor, refund-status, and Handbook Section `2.3` / `3.1–3.5` breakdowns.
5. **Cross-Source Policy Compliance Audit (Question 5):**
   - Evaluates all **9,470 bookings** against the 2026 list prices in **Handbook Section 6.6** and the **Section 6.2 `±12%` adjustment ceiling**, flagging **221 out-of-policy bookings (2.33%)** across all 5 branches (`134` above max, `87` below min).
6. **Out-of-Scope Refusal & SQL Mutation Blocking:**
   - Refuses non-business external queries and blocks DML/DDL keywords (`INSERT`, `UPDATE`, `DELETE`, `DROP`, `ALTER`, `CREATE`, `PRAGMA`, `ATTACH`) and stacked `;` queries.

---

## Repository Structure

```text
sample_driving_school_assistant/
├── data/
│   ├── assignment-data.xlsx          # 6-sheet operational & financial workbook (28,388 data rows)
│   └── student-handbook.pdf          # Official 2026 branch & student policy handbook
├── outputs/
│   └── five_questions_output.txt     # Verified transcript for all 5 management questions
├── src/
│   ├── __init__.py
│   ├── ingestion.py                  # ReadOnlyDataWarehouse (SQLite), BigQueryReadOnlyWarehouse & PDF parser
│   ├── bigquery_loader.py            # CLI utility to ingest assignment-data.xlsx into BigQuery Sandbox
│   ├── analytics.py                  # Deterministic SQL analytics for Q1–Q5 + policy compliance audit
│   ├── assistant.py                  # Grounded Gemini tool-calling agent + deterministic offline engine
│   └── cli.py                        # CLI entrypoint (--run-all, -q, --backend, --offline, interactive)
├── tests/
│   └── test_verified_answers.py      # Independent openpyxl verification & read-only SQL security tests
├── .env.example                      # Safe environment variable template (no secrets)
├── .gitignore                        # Excludes .env, *.json keys, .venv, __pycache__, .pytest_cache
├── requirements.txt                  # Pinned Python dependencies
└── README.md                         # Complete setup, architecture, testing, and roadmap guide
```

---

## Fresh Laptop Setup Guide (Windows, macOS & Linux)

Follow these steps to set up and run the project from scratch on a brand-new machine.

### Prerequisites
- **Python 3.10+** (`python --version` or `python3 --version`)
- **Git** (`git --version`)
- *(Optional)* A **Gemini API Key** from [Google AI Studio](https://aistudio.google.com/) (not required for `--offline` mode or `pytest`).

### Step 1: Clone the Repository
```bash
git clone <YOUR_PRIVATE_GITHUB_REPO_URL>
cd sample_driving_school_assistant
```

### Step 2: Create & Activate a Virtual Environment

**Windows (PowerShell):**
```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

**Windows (Command Prompt / `cmd.exe`):**
```bat
python -m venv .venv
.venv\Scripts\activate.bat
```

**macOS / Linux (`bash` / `zsh`):**
```bash
python3 -m venv .venv
source .venv/bin/activate
```

### Step 3: Install Required Libraries

**Standard Installation (Recommended):**
```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

**Explicit Package Installation (Core Offline + Gemini CLI):**
```bash
python -m pip install openpyxl==3.1.5 pypdf==7.3.1 google-genai==3.8.0 python-dotenv==1.2.4 pytest==9.2.0
```

**Optional BigQuery Sandbox Libraries (Pure-Python Compatible):**
```bash
python -m pip install --no-deps google-cloud-bigquery==3.47.1 google-cloud-core==2.9.0 google-api-core==2.46.0 google-resumable-media==2.11.0 google-auth==2.63.3 googleapis-common-protos==1.63.0 proto-plus==1.29.0 protobuf==4.25.8 pyasn1==0.6.5 pyasn1-modules==0.4.2 rsa==4.9.1 cachetools==8.0.5 packaging==26.4 python-dateutil==4.0.0 requests==2.34.2 urllib3==2.8.0 certifi==2026.11.20 charset-normalizer==3.5.3 idna==3.21
```
*(Note: If running on Python 3.15 on Windows, remove any compiled `.pyd` binary inside `.venv\Lib\site-packages\google\_upb\` so `protobuf` uses its built-in pure-Python implementation cleanly.)*

### Step 4: Configure `.env`
**Windows:**
```powershell
copy .env.example .env
```
**macOS / Linux:**
```bash
cp .env.example .env
```
Open `.env` in any editor and paste your Gemini API key:
```env
GEMINI_API_KEY=your_actual_google_ai_studio_key
GEMINI_MODEL=gemini-3.5-flash-lite
WAREHOUSE_BACKEND=sqlite
```

### Step 5: Verify Setup Immediately (Local Smoke Test)
Run the automated test suite and offline report generator to confirm everything works on the new machine:
```bash
python -m pytest -v
python -m src.cli --run-all --offline
```

---

## Running the Assistant (All Modes)

### 1. Run All 5 Assignment Questions & Save Report
```bash
# Default local SQLite backend with grounded Gemini tool calling
python -m src.cli --run-all --save-output outputs/five_questions_output.txt

# Deterministic offline mode (no Gemini API key or internet required)
python -m src.cli --run-all --offline --save-output outputs/five_questions_output.txt
```

### 2. Ask a Single Plain-English Question
```bash
python -m src.cli -q "How much revenue did each branch collect last month?"
python -m src.cli -q "Are branches pricing their sessions within the range our policy allows?"
```

### 3. Launch Interactive Manager CLI
```bash
python -m src.cli
```
Inside the prompt (`Manager >`), type any business or policy question, or enter `exit` to quit.

---

## Optional: Google BigQuery Sandbox Setup & Ingestion

If you want to run queries against a live **Google BigQuery Sandbox** dataset instead of local SQLite:

### 1. Create a GCP Project & Service Account (Free Sandbox — No Credit Card Required)
1. Create a project in Google Cloud Console (e.g., `sample-driving-school-bi`) and enable the **BigQuery API**.
2. Create a Service Account with **BigQuery Data Editor** and **BigQuery Job User** roles, download its JSON key as `gcp-sa-key.json` in the project root (automatically ignored by `.gitignore`).

### 2. Load All 6 Excel Sheets into BigQuery
**Windows (PowerShell):**
```powershell
$env:GOOGLE_APPLICATION_CREDENTIALS = "gcp-sa-key.json"
python -m src.bigquery_loader --excel data/assignment-data.xlsx --project sample-driving-school-bi --dataset driving_school
```
**macOS / Linux:**
```bash
export GOOGLE_APPLICATION_CREDENTIALS="gcp-sa-key.json"
python -m src.bigquery_loader --excel data/assignment-data.xlsx --project sample-driving-school-bi --dataset driving_school
```
Expected ingestion output:
- `about` -> `3 rows`
- `branches` -> `5 rows`
- `students` -> `2,000 rows`
- `bookings` -> `9,470 rows`
- `payments` -> `7,783 rows`
- `invoices` -> `7,127 rows`

---

## End-to-End Testing Guide (Offline SQLite & GCP BigQuery)

### Part A: Testing on Local Offline Data (`--backend sqlite`)

1. **Automated Verification & Guardrail Suite (`pytest`):**
   ```bash
   python -m pytest -v
   ```
   | Test Case | What It Independently Verifies |
   | :--- | :--- |
   | `test_q1_branch_revenue_matches_independent_openpyxl` | Parses raw `assignment-data.xlsx` cells directly with `openpyxl` (bypassing SQLite/SQL) and asserts exact fils-level parity with `q1_branch_revenue_last_month()`. |
   | `test_q2_branch_registrations_matches_independent_openpyxl` | Independently counts September 2026 and October 2026 `registration_completed_date` values in raw Excel and asserts exact match with `q2_branch_registrations_comparison()`. |
   | `test_read_only_sql_blocks_mutations` | Confirms `DELETE`, `DROP`, `UPDATE`, `INSERT`, `ALTER`, `PRAGMA`, and stacked `;` SQL injections raise `PermissionError`. |
   | `test_assistant_refuses_out_of_scope_questions` | Verifies that non-business / external queries trigger a grounded refusal instead of fabricating answers. |

2. **Offline CLI Execution (No Network / No API Key):**
   ```bash
   python -m src.cli --backend sqlite --run-all --offline
   ```

3. **Grounded Gemini Execution on Local SQLite:**
   ```bash
   python -m src.cli --backend sqlite --run-all --save-output outputs/five_questions_output.txt
   ```

---

### Part B: Testing on Google BigQuery Sandbox (`--backend bigquery`)

1. **Verify Live Table Row Counts in BigQuery:**
   ```bash
   python -c "from google.cloud import bigquery; c = bigquery.Client(project='sample-driving-school-bi'); print({t.table_id: c.get_table(t.reference).num_rows for t in c.list_tables('sample-driving-school-bi.driving_school')})"
   ```

2. **Run All 5 Management Questions Against Live BigQuery:**
   ```bash
   python -m src.cli --backend bigquery --project sample-driving-school-bi --dataset driving_school --run-all --save-output outputs/five_questions_output.txt
   ```

3. **Run Single-Question Smoke Test Against BigQuery:**
   ```bash
   python -m src.cli --backend bigquery --project sample-driving-school-bi --dataset driving_school -q "How much revenue did each branch collect last month?"
   ```

4. **Assert Programmatic Parity Between Local SQLite and Live BigQuery:**
   ```bash
   python -c "from src.ingestion import create_warehouse; from src.analytics import DrivingSchoolAnalytics; sq = DrivingSchoolAnalytics(create_warehouse(backend='sqlite')); bq = DrivingSchoolAnalytics(create_warehouse(backend='bigquery', project_id='sample-driving-school-bi', dataset_id='driving_school')); assert sq.q1_branch_revenue_last_month() == bq.q1_branch_revenue_last_month(); assert sq.q2_branch_registrations_comparison() == bq.q2_branch_registrations_comparison(); assert sq.q3_total_revenue_last_month() == bq.q3_total_revenue_last_month(); assert sq.q4_cancellation_root_cause() == bq.q4_cancellation_root_cause(); print('SQLITE == BIGQUERY PARITY VERIFIED')"
   ```

---

## Summary of Verified Findings (Reference Date: 30 November 2026)

| Question | Key Verified Result |
| :--- | :--- |
| **1. Branch Revenue (Oct 2026)** | **Gross Collected:** Deira (`DXB02`) AED 26,060.38, Dubai Marina (`DXB01`) AED 25,532.18, Khalifa City (`AUH01`) AED 22,906.32, Al Nahda (`SHJ01`) AED 19,066.96, Al Rashidiya (`AJM01`) AED 12,368.57. **Net Collected** (after AED 3,691.82 refunds across 15 txns) led by Dubai Marina at **AED 25,204.05**. |
| **2. Registrations (Oct vs. Sep 2026)** | Completed registrations grew **+3.33%** company-wide (**90 -> 93**, excluding 120 `NULL` incomplete records): Dubai Marina (`21 -> 30`, +42.86%), Al Rashidiya (`7 -> 11`, +57.14%), Deira (`23 -> 21`, -8.70%), Al Nahda (`19 -> 16`, -15.79%), Khalifa City (`20 -> 15`, -25.00%). |
| **3. Total Revenue (Oct 2026)** | **Cash Gross:** AED 105,934.41 (**Net:** AED 102,242.59) \| **Invoiced:** AED 101,305.28 excl. VAT / **AED 106,370.57** incl. 5% VAT (Section 6.1) \| **Completed Sessions:** AED 107,776.84 across 411 bookings. |
| **4. Top Cancellation Branch** | **Dubai Marina (`DXB01`)** leads cancellation volume (**311 / 2,737 bookings, 11.36%**). The schema lacks a cancellation reason column; quantitatively, cancellations concentrate in Simulator (`12.66%`), Theory (`12.48%`), and instructor James Clark (`14.10%`), governed by Handbook Sections `2.3` and `3.1–3.5`. |
| **5. Pricing Policy Compliance** | **No** — **221 of 9,470 bookings (2.33%)** across all 5 branches fall outside the `±12%` range permitted by Handbook Sections `6.2` & `6.6`: **134 above max** (`131` Practical, `3` Road Test) and **87 below min** (`53` Simulator, `29` Theory, `5` Road Test). |

---

## Known Limitations & Security Governance

- **Strictly Read-Only Execution:** By design, the assistant cannot write back to Excel workbooks, SQLite tables, or BigQuery datasets.
- **Cancellation Reason Data Gap:** `bookings` records `status = 'cancelled'` without qualitative cancellation reason codes or `cancelled_at` timestamps (required to automate Section `3.1–3.3` >48h / 24–48h / <24h refund tier audits).
- **Secret & Credential Hygiene:** `.env` and `*.json` service account keys are excluded via `.gitignore`; only sanitized `.env.example` templates are committed.

---

## Future Roadmap

1. **Schema Enrichment for Cancellation & Refund SLA Audits:**
   - Add `cancellation_reason_code`, `cancellation_notes`, and `cancelled_at` timestamps to `bookings` so the assistant can automatically classify cancellations against **Handbook Sections 3.1–3.3** (>48h full refund, 24–48h 50% refund, <24h no refund) and audit the **21-business-day refund SLA** (Section 3.4).
2. **Real-Time Pricing Guardrail Webhook / Pre-Booking Validator:**
   - Expose the Section `6.2` & `6.6` `±12%` pricing check as a FastAPI validation endpoint so branch booking systems block unauthorized discounts or surcharges unless a `regional_approval_id` is attached.
3. **Automated Package Proration & Refund Calculator:**
   - Implement a dedicated tool for **Section 3.5** pro-rata package refunds (deducting unused session value minus the 10% administration fee) to reduce manual branch calculation errors.
4. **Hybrid Vector + Section-Graph Policy Retrieval:**
   - Augment keyword section matching with semantic embeddings for multi-clause policy queries (e.g., cross-referencing complaints/appeals under Section 7 with refund rules under Section 3).
5. **Executive Web Dashboard & Scheduled Anomaly Alerts:**
   - Add a lightweight web UI (Streamlit or React) with scheduled Slack/email alerts whenever monthly branch cancellation rates exceed 12% or out-of-policy bookings occur.

---

## Troubleshooting Guide

- **Python 3.15+ / Windows Device Guard `protobuf` Error (`TypeError: Metaclasses with custom tp_new` or blocked `.pyd`):**
  - `src/ingestion.py` and `src/bigquery_loader.py` automatically set `PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION=python`. If installing manually on Python 3.15, pin `protobuf==4.25.8` and `googleapis-common-protos==1.63.0` and remove any compiled `.pyd` files inside `.venv/Lib/site-packages/google/_upb/`.
- **PowerShell `Activate.ps1` Execution Policy Block:**
  - Run commands directly via `.venv\Scripts\python.exe -m ...` without needing `Activate.ps1`.
- **Missing `GEMINI_API_KEY` or Offline Evaluation:**
  - Append `--offline` to any CLI command (`python -m src.cli --run-all --offline`) to run the deterministic analytics engine with no network calls.

---

## License

Provided for evaluation and internal business analytics demonstration purposes.