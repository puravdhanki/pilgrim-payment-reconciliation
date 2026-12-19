# Payment Reconciliation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A web app that tells finance, for any month, what money was expected, what arrived, what is in transit, and every exception with its reason.

**Architecture:** File uploads, signed webhooks and the Razorpay API all feed one normalised database. A pure Python engine (no database or web code) turns those records into exceptions and totals. FastAPI serves a JSON API and server-rendered pages on top.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2, Postgres (Neon free tier; SQLite for local tests), Jinja2, httpx, pytest. Hosted on Render.

**Spec:** `02-pack/02-payment-reconciliation/brief.md`, `02-pack/02-payment-reconciliation/data/README.md`, `00-READ-ME-FIRST.md`

## Global Constraints

- Deadline: Monday 21 December 2026, 11:59 pm IST.
- All money is stored and computed as integer paise. Never floats.
- All timestamps are stored in UTC; months and dates are decided in IST (UTC+5:30).
- No order ID, date, month or amount from this dataset is hardcoded outside tests.
- `exceptions.csv` header is exactly `issue_type,order_id,payment_id,amount,explanation`; amounts are positive rupees.
- A payment counts as received only when a matching bank credit exists.
- Unverified webhooks are rejected with 401 and change nothing.
- Secrets come only from environment variables: `DATABASE_URL`, `WEBHOOK_SECRET`, `APP_PASSWORD`, `SESSION_SECRET`, `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`. Commit `.env.example`, never `.env`.
- Commit at the end of every task. Do not squash.

## Decisions

| Question | Choice | Reason |
|---|---|---|
| Matching key | IDs only, never amount alone | Many customers pay the same amount |
| AI in matching | None | Money rules must be repeatable and explainable |
| Database host | Neon, not Supabase | Supabase free projects pause when idle, which could break the link during review. Confirm current free-tier terms at signup |
| "As of" date | Latest date in the bank statement | A month must give the same answer whenever it is run |
| COD overdue | More than 10 calendar days after delivery, as of that date | Courier agreement in the data README |
| Gateway overdue | More than 3 calendar days after capture | Observed lag is Razorpay 2, Cashfree 1; one day of slack |
| Refunded double charge | Not an exception | The customer already has the money back |
| Chargebacks | Flag only those deducted from a settlement | Won disputes cost nothing; disputes opened after the as-of date are shown as information |
| Payment missing from the export | Fill from webhooks, else show as an export gap | The Razorpay export is a UTC month, so it misses the first 5.5 hours IST |

## Issue types and expected November result

| issue_type | Count | Rupees | `payment_id` column |
|---|---|---|---|
| `SETTLEMENT_NOT_IN_BANK` | 1 | 79,720.43 | settlement ID |
| `SETTLEMENT_SHORT_IN_BANK` | 1 | 250.00 | settlement ID |
| `COD_NOT_REMITTED` | 10 | 10,131.55 | empty (no AWB exists in the files) |
| `PAYMENT_NOT_SETTLED` | 7 | 6,518.85 | payment ID |
| `DUPLICATE_PAYMENT` | 4 | 6,262.60 | the later payment ID |
| `PAYMENT_WITHOUT_ORDER` | 6 | 4,293.00 | payment ID |
| `PAID_ORDER_PAYMENT_FAILED` | 5 | 4,109.85 | failed payment ID |
| `CHARGEBACK_DEDUCTED` | 3 | 3,421.00 | disputed payment ID |
| `REFUND_FAILED` | 4 | 2,693.70 | payment ID |
| `AMOUNT_MISMATCH` | 5 | 650.00 | payment ID |
| `COD_SHORT_REMITTED` | 5 | 550.00 | AWB |

Total: 51. These come from our own analysis, not Pilgrim's answer key.

### Tie-out (verified on the data, difference is 0 paise)

```
expected   = order totals 5,480,521.05 - gateway fees and GST 85,685.56
             - refunds owed on real orders 32,685.63            = 5,362,149.86
received   = matched bank credits                                = 5,084,720.13
in transit = COD still within 10 days                            =   185,327.35
shortfalls = failed, unsettled, underpaid, bank, COD, chargeback =   105,351.68
excess     = open duplicates, orphan payments, failed refunds    =    13,249.30

expected = received + in transit + shortfalls - excess
```

Excess is money in our bank that belongs to someone else, so it is subtracted. "Refunds owed" includes failed refunds and excludes refunds of duplicate charges, which cancel out.

## File Structure

```
app/
  main.py            app creation, routers, health check
  config.py          environment settings
  db.py  models.py   engine, session, tables
  auth.py            single-password login, signed cookie
  ingest/parsers.py  each file format -> normalised rows
  ingest/service.py  detect file type, upsert, report row errors
  webhooks.py        verify, store, apply events
  recon/types.py     dataclasses used by the engine
  recon/rules.py     one function per issue type
  recon/engine.py    run rules, compute totals
  recon/service.py   load from database, save runs
  razorpay_client.py test-mode API client with retries
  api.py  pages.py   JSON API and HTML pages
  templates/  static/
scripts/export_exceptions.py
tests/
output/exceptions.csv
BUILD_LOG.md  README.md  render.yaml  .env.example  .gitignore
```

## Review Focus

- The webhook replay is run again with a different `--seed`, giving new event IDs for the same payments: nothing is double counted. (Task 3)
- The same file is uploaded twice, or a corrected version is uploaded: rows update, totals do not double. (Task 2)
- Next month's files arrive while November is loaded: each month reconciles separately, and late November settlements still match. (Task 5)
- A file is missing, or the wrong file or a renamed column is uploaded: a clear message names the problem and no partial data is saved. (Task 2)
- Webhooks arrive but files have not: payments show as awaiting settlement, never as received. (Task 5)

---

### Task 1: Project skeleton, models and parsers

**Files:** Create `app/config.py`, `app/db.py`, `app/models.py`, `app/ingest/parsers.py`, `requirements.txt`, `.env.example`, `.gitignore`; Test `tests/test_parsers.py`

**Interfaces:**
- Produces tables: `orders`, `payments` (unique `gateway, payment_id`), `refunds`, `chargebacks`, `settlement_items` (unique `gateway, settlement_id, entity_id`), `cod_remittances` (unique `awb`), `bank_lines`, `webhook_events` (unique `event_id`), `uploads`, `recon_runs`, `exceptions`.
- `payments` has `source` (`file`, `webhook`, `api`) and `status` (`captured`, `failed`).
- Produces `detect_kind(header: list[str]) -> str`, `parse_file(text: str) -> ParsedFile(kind: str, rows: list[dict])`, `to_paise(s: str) -> int` (uses `Decimal`), and `ParseError(line: int, column: str, message: str)`.

- [ ] **Step 1:** Run `git init`, then commit the brief and data pack.
- [ ] **Step 2:** Write failing tests: `to_paise("3237.30") == 323730`; Razorpay amount `64900` stays `64900`; Razorpay `1793489711` becomes `2026-10-31T23:35:11Z`; Cashfree `01-11-2026 00:23:16` becomes `2026-10-31T18:53:16Z`; Cashfree settlement `02/11/2026` becomes 2 November; every one of the nine CSV headers is detected; an unknown header raises `ParseError`.
- [ ] **Step 3:** Run `pytest tests/test_parsers.py`. Expected: FAIL.
- [ ] **Step 4:** Implement models and parsers with the signatures above.
- [ ] **Step 5:** Run again. Expected: PASS. Commit `feat: normalise all nine source files`.

### Task 2: Upload service

**Files:** Create `app/ingest/service.py`; Test `tests/test_ingest.py`

**Interfaces:**
- Consumes `parse_file`.
- Produces `ingest(session, filename: str, data: bytes) -> UploadResult(kind, inserted, updated, unchanged)`. One transaction per file. File values override webhook values for the same payment.
- Bank lines have no ID, so their key is date, narration, credit, debit and balance.

- [ ] **Step 1:** Write failing tests: loading all files gives 5,000 orders and 3,547 payments; loading them twice leaves the counts the same; a corrected amount updates its row; a bad row on line 3 saves nothing and the error names line 3 and the column; a renamed column is rejected by name.
- [ ] **Step 2:** Confirm FAIL, implement with bulk upserts, confirm PASS.
- [ ] **Step 3:** Commit `feat: idempotent file ingestion`.

### Task 3: Webhook endpoint

**Files:** Create `app/webhooks.py`, `app/main.py`; Test `tests/test_webhooks.py`

**Interfaces:**
- `POST /webhooks/payments`. Signature is hex HMAC-SHA256 of the raw body, compared with `hmac.compare_digest`.
- Produces `apply_event(session, event: dict) -> None`.
- Responses: 200 for new and repeated events, 401 for a bad or missing signature, 400 for invalid JSON, 500 if the database fails so that the gateway retries.

- [ ] **Step 1:** Write failing tests: a valid event is stored; the same event twice gives one payment; a forged signature returns 401 and stores nothing; `failed` arriving after `captured` for the same payment leaves it `captured`; `refund.processed` arriving before its payment is kept; the same payment under a new event ID gives one payment; a webhook never overwrites a payment loaded from a file.
- [ ] **Step 2:** Confirm FAIL, implement, confirm PASS.
- [ ] **Step 3:** Run the real `webhook_emitter.py` against a local server. Expected: 3,372 captured payments, 199 failed, 48 refunds, no `pay_FORGED000000001`, and exactly one non-2xx response.
- [ ] **Step 4:** Commit `feat: signed, idempotent webhooks`.

### Task 4: Reconciliation rules

**Files:** Create `app/recon/types.py`, `app/recon/rules.py`; Test `tests/test_rules.py`

**Interfaces:**
- Produces `Dataset` (lists of orders, payments, refunds, chargebacks, settlement items, remittances, bank lines), `Period(start: date, end: date, as_of: date)`, `Issue(issue_type, order_id, payment_id, amount_paise, explanation)`, and one `find_<issue_type lowercase>(ds: Dataset, p: Period) -> list[Issue]` per type.

- [ ] **Step 1:** For each issue type write two failing tests with small handmade data: one that must be flagged and one lookalike that must not. Lookalikes: a refunded duplicate; a failed attempt followed by a capture; a ₹0 replacement order; COD delivered exactly 10 days ago; a won chargeback; a payment captured 2 days before the as-of date; a payment dated in the next month in IST; an order whose payment is missing only because of the export gap.
- [ ] **Step 2:** Confirm FAIL, implement, confirm PASS. Explanations are one plain sentence with the amount, the dates and the evidence.
- [ ] **Step 3:** Commit `feat: reconciliation rules`.

### Task 5: Engine, totals and CSV export

**Files:** Create `app/recon/engine.py`, `app/recon/service.py`, `scripts/export_exceptions.py`, `output/exceptions.csv`; Test `tests/test_november.py`, `tests/test_multi_month.py`

**Interfaces:**
- Produces `reconcile(ds, p) -> Result(issues: list[Issue], totals: Totals)`, `Totals(expected, received, in_transit, shortfalls, excess, difference)` in paise, `run_month(session, month: str) -> int` (run ID), `to_csv(issues) -> str`.
- Issues are sorted by amount, largest first.

- [ ] **Step 1:** Write failing tests asserting every count, amount and total in the tables above, `difference == 0`, and the exact CSV header.
- [ ] **Step 2:** Write a failing multi-month test: shift the whole dataset by one month with new order IDs, load it beside November, and expect the same counts for each month. Add a webhooks-only test where `received == 0`.
- [ ] **Step 3:** Confirm FAIL, implement, confirm PASS.
- [ ] **Step 4:** Generate `output/exceptions.csv` with 51 rows. Commit `feat: tie-out and exceptions export`.

### Task 6: API, login and dashboard

**Files:** Create `app/auth.py`, `app/api.py`, `app/pages.py`, `app/templates/*`, `app/static/style.css`; Test `tests/test_api.py`

**Interfaces:**
- API: `POST /api/uploads`, `POST /api/runs?month=YYYY-MM`, `GET /api/summary?month=`, `GET /api/exceptions?month=&type=`, `GET /api/exceptions.csv?month=`, `GET /api/orders/{order_id}/trail`, `PATCH /api/exceptions/{id}` (status `open` or `resolved`, plus a note). `GET /health` is public; all others need login.
- A resolved status survives a re-run by matching on issue type, order ID and payment ID.

- [ ] **Step 1:** Write failing tests: API without login returns 401; summary matches the engine totals; CSV matches `output/exceptions.csv`; a resolved exception stays resolved after a re-run; an upload over 10 MB is rejected.
- [ ] **Step 2:** Confirm FAIL, implement, confirm PASS.
- [ ] **Step 3:** Build four pages: Overview (totals, tie-out, counts by type), Exceptions (filter, search, resolve, download), Order trail (order → payment → settlement → bank), Upload (drag and drop, per-file result). Every type has a plain label and a suggested action.
- [ ] **Step 4:** Check each page in the browser on desktop and mobile widths. Commit `feat: finance dashboard`.

### Task 7: Razorpay test-mode integration

**Files:** Create `app/razorpay_client.py`; Modify `app/api.py`, upload page; Test `tests/test_razorpay.py`

**Interfaces:**
- Produces `fetch_payments(start: datetime, end: datetime) -> list[dict]` using `GET https://api.razorpay.com/v1/payments` with `from`, `to`, `count=100`, `skip`, and the linked order's receipt as the store order ID. `POST /api/sync/razorpay?month=` saves them with source `api`.
- Timeout 10 seconds; 3 retries with backoff on 429, 5xx and network errors; no retry on 401.

- [ ] **Step 1:** Write failing tests with a mocked transport: two pages are combined; a 429 then success works; a 401 gives "Check the Razorpay keys"; syncing twice adds nothing.
- [ ] **Step 2:** Confirm FAIL, implement, confirm PASS. Test once with real test-mode keys.
- [ ] **Step 3:** Commit `feat: pull payments from Razorpay`.

### Task 8: Deploy and submit

**Files:** Create `render.yaml`, `README.md`, `BUILD_LOG.md`

- [ ] **Step 1:** Push to GitHub, deploy on Render, connect Neon, set environment variables.
- [ ] **Step 2:** On the live link: upload all files, run November, confirm 51 exceptions and difference 0.
- [ ] **Step 3:** Run the emitter against the live endpoint twice, the second time with `--seed 8`. Expected: totals unchanged.
- [ ] **Step 4:** Complete `BUILD_LOG.md` with all seven sections from `00-READ-ME-FIRST.md`. Add to it after every task, not only here.
- [ ] **Step 5:** Run `/code-review` and fix real problems.
- [ ] **Step 6 (Purav):** Record the 3–5 minute video, put the test login and webhook secret in the reviewer-access field, and submit.

## If time runs short

Cut in this order: search and mobile polish, resolve and notes, the order trail page. Never cut Tasks 1–5, the Razorpay call, or deployment.
