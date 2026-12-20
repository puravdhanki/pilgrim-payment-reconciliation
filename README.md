# Payment Reconciliation

Find the money that never reached the bank.

For any month, this app tells a finance team how much money should have come in, how much reached the bank, what is still on its way, and every problem with its reason and next step.

| | |
|---|---|
| **Live app** | https://pilgrim-payment-reconciliation-xi.vercel.app |
| **Demo video** (3 min) | https://youtu.be/dMrUHJyc1vY |
| **Required output** | [output/exceptions.csv](output/exceptions.csv), November's 51 problems |
| **Design and decisions** | [BUILD_LOG.md](BUILD_LOG.md) |
| **The brief** | [Project 02](02-pack/02-payment-reconciliation/brief.md) of the Pilgrim AI Intern challenge |

To try it, open the live app and press **Log in**. The login page fills in a shared account, and November is already loaded. All orders, customers and payments are made up.

![Overview: money received, on its way and missing](docs/images/overview.jpg)

**Contents:** [Problem](#the-problem) · [Result](#result-for-november-2026) · [Features](#features) · [How it works](#how-it-works) · [Problems it finds](#problems-it-finds) · [Run it locally](#run-it-locally) · [Webhooks](#webhooks) · [API](#api) · [Roles and security](#roles-and-security) · [Tests](#tests-and-checks) · [Deploy](#deploy) · [Project structure](#project-structure) · [Limits](#known-limits)

## The problem

An online store sells about 5,000 orders a month through two payment gateways and cash on delivery (COD). The money arrives days later, in batches, with fees, refunds and disputes already taken out. Nobody can look at one bank credit and say which orders it paid for, so missing money is found weeks late or never.

Finance has to prove three things every month: every order was paid, every rupee reached the bank, and every refund reached the customer.

## Result for November 2026

| | Rupees |
|---|---:|
| Expected (orders less fees and refunds) | 53,62,149.86 |
| Reached the bank | 50,84,720.13 |
| On its way, not due yet | 1,85,327.35 |
| Missing, listed as problems | 1,05,351.68 |
| Less extra money we may have to return | -13,249.30 |
| **Unexplained** | **0.00** |

Expected comes from store orders and received comes from bank credits. They are worked out separately, so a gap that no rule explains would show up in the last line.

## Features

- **Upload:** drop in any mix of the nine CSV files. The app recognises each one by its columns, so file names do not matter. Loading a file again never counts money twice.
- **Overview:** what came in, what is on its way, what is missing, and which problems to deal with first.
- **Problems:** each one has a reason, an amount and a next step. Urgent ones come first: a customer is owed money, or ₹5,000 or more is at stake.
- **Resolve with a note:** a problem cannot be closed without saying what was done. Every decision is kept with the person and time, and can be undone.
- **Orders:** search by order ID, payment or refund ID, email, amount, courier AWB, or bank or settlement reference. Opening an order shows its money trail from the store to the bank. `Ctrl K` searches from any page.
- **Export:** `exceptions.csv` in the exact format the brief asks for.
- **Live data:** signed webhooks, and payments fetched from Razorpay in test mode.
- **Many months:** months stay apart even when they share order IDs. A new month needs no code change.
- **Activity and settings:** who changed what, logins and roles, and how many days before money counts as late.
- **Landing page:** explains the rules, every problem and every term in plain words.

| Problems | Money trail of one order |
|---|---|
| ![List of problems with reasons and next steps](docs/images/problems.jpg) | ![An order that was charged twice, traced to the bank](docs/images/order-trail.jpg) |

## How it works

```mermaid
flowchart LR
    A[9 kinds of CSV file] --> P[Parsers<br>paise and UTC]
    W[Signed webhooks] --> V[Check signature<br>store once]
    R[Razorpay API<br>test mode] --> D
    P --> D[(Database)]
    V --> D
    D --> L[Ledger<br>links records by ID]
    L --> U[Rules<br>find problems]
    L --> T[Totals<br>tie-out]
    U --> O[Dashboard<br>JSON API<br>exceptions.csv]
    T --> O
```

The chain of evidence:

- **Prepaid:** order ID → payment ID → settlement batch → UTR in the bank statement
- **COD:** order ID → courier AWB → remittance reference → bank statement

The rules it keeps to:

1. **Match by ID, never by amount.** 60 prepaid orders cost ₹699, so a match on amount could hide missing money.
2. **The bank has the last word.** Money counts as received only when its reference is in the bank statement.
3. **Late is judged from the last date in the bank statement**, not today, so the same files always give the same answer. Gateways get 3 days and couriers get 10 after delivery. An admin can change both.
4. **All money is whole paise**, never decimals, so no paisa is lost to rounding.
5. **No AI inside the app.** Finance must be able to check every answer.

**Built with:** Python 3.12, FastAPI, SQLAlchemy, Jinja2 and plain JavaScript. Postgres on Neon when deployed, SQLite locally. Hosted on Vercel.

## Problems it finds

There are 23 kinds. November has 11 of them, 51 problems in all.

| Label in `exceptions.csv` | Meaning | November |
|---|---|---:|
| `SETTLEMENT_NOT_IN_BANK` | Settlement never reached the bank | 1 |
| `SETTLEMENT_SHORT_IN_BANK` | Settlement arrived short | 1 |
| `SETTLEMENT_EXCESS_IN_BANK` | Settlement arrived with extra money | |
| `SETTLEMENT_DEDUCTION_MISMATCH` | Wrong amount settled | |
| `UNKNOWN_DEDUCTION` | Unexplained deduction | |
| `PAYMENT_NOT_SETTLED` | Payment never settled | 7 |
| `DUPLICATE_PAYMENT` | Customer charged twice | 4 |
| `PAYMENT_WITHOUT_ORDER` | Payment with no order | 6 |
| `PAID_ORDER_PAYMENT_FAILED` | Shipped but payment failed | 5 |
| `PAID_ORDER_NO_PAYMENT` | Marked paid, no payment found | |
| `PAID_ORDER_STILL_PENDING` | Paid but order still pending | |
| `AMOUNT_MISMATCH` | Paid amount differs from order | 5 |
| `REFUND_FAILED` | Refund failed | 4 |
| `REFUND_NOT_FOUND` | Refund never sent | |
| `REFUND_EXCEEDS_PAYMENT` | Refunded more than was paid | |
| `CHARGEBACK_DEDUCTED` | Chargeback deducted | 3 |
| `COD_NOT_REMITTED` | COD cash overdue from courier | 10 |
| `COD_SHORT_REMITTED` | Courier sent less COD cash | 5 |
| `COD_EXCESS_REMITTED` | Courier sent too much COD cash | |
| `REMITTANCE_NOT_IN_BANK` | COD transfer never reached the bank | |
| `REMITTANCE_SHORT_IN_BANK` | COD transfer arrived short | |
| `REMITTANCE_EXCESS_IN_BANK` | COD transfer arrived with extra money | |
| `UNMATCHED_BANK_CREDIT` | Bank credit nobody can place | |

Some things look wrong but are not, such as a double charge that was already refunded. [BUILD_LOG.md](BUILD_LOG.md#4-cases-handled) lists them.

## Run it locally

Needs Python 3.12.

**Windows (PowerShell)**

```powershell
git clone https://github.com/puravdhanki/pilgrim-payment-reconciliation.git
cd pilgrim-payment-reconciliation
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
copy .env.example .env
```

**Linux and Mac**

```bash
git clone https://github.com/puravdhanki/pilgrim-payment-reconciliation.git
cd pilgrim-payment-reconciliation
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
```

Fill in `.env`:

| Variable | Needed | What it is |
|---|---|---|
| `DATABASE_URL` | Yes | `sqlite:///local.db` locally, or a Postgres URL |
| `WEBHOOK_SECRET` | Yes | Secret shared with the gateway. Signs webhooks |
| `APP_PASSWORD` | Yes | Password of the `admin` login |
| `SESSION_SECRET` | Yes | Random text that signs the login cookie |
| `SHARED_PASSWORD` | No | Password of the shared login. **The login page shows it to everyone**, so leave it empty for no shared login |
| `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET` | No | Razorpay **test** keys. Live keys are refused |

Then start it:

```
python -m uvicorn app.main:app --port 8000
```

Open http://localhost:8000, log in as `admin` with your `APP_PASSWORD`, choose **Upload files**, and add the nine CSV files from `02-pack/02-payment-reconciliation/data/`.

## Webhooks

Replay November's gateway events against your local copy:

```
python 02-pack/02-payment-reconciliation/data/webhook_emitter.py --url http://127.0.0.1:8000/webhooks/payments --secret <WEBHOOK_SECRET>
```

On Windows, use `127.0.0.1` and not `localhost`, which can add about two seconds to every request.

`Non-2xx: 1` at the end is correct: that is the forged event being refused.

| What arrives | What the app does |
|---|---|
| Wrong or missing signature | Refuses it. Nothing is saved |
| Same event twice | Applies it once |
| Same payment under a new event ID | Still counts it once |
| "Failed" after "captured" | Keeps "captured", because money taken cannot be un-taken |
| A payment the CSV files already have | Keeps the file's version, which is the gateway's final record |

## API

Interactive docs are at [`/docs`](https://pilgrim-payment-reconciliation-xi.vercel.app/docs). Every `/api` route needs the login cookie.

| Route | Role | What it does |
|---|---|---|
| `GET /health` | Public | Says the app is up |
| `POST /webhooks/payments` | Signature | Receives gateway events |
| `GET /api/months` | Viewer | Months that have orders |
| `GET /api/summary?month=2026-11` | Viewer | Totals and tie-out |
| `GET /api/exceptions?month=&type=` | Viewer | Problems with next steps |
| `GET /api/exceptions.csv?month=` | Viewer | The required CSV |
| `GET /api/orders?q=&by=&page=` | Viewer | Finds orders by any ID, email or amount |
| `GET /api/orders/{id}/trail` | Viewer | One order from store to bank |
| `POST /api/uploads` | Finance | Loads any of the nine files |
| `POST /api/runs?month=` | Finance | Reconciles again |
| `PATCH /api/exceptions/{id}` | Finance | Resolves, which needs a note, or reopens |
| `POST /api/sync/razorpay?month=` | Finance | Fetches payments from Razorpay test mode |
| `POST /api/accounts`, `PATCH /api/accounts/{id}` | Admin | Adds or changes a login |
| `PUT /api/limits` | Admin | Changes the day limits and the urgent amount |
| `POST /api/reset` | Admin | Deletes all loaded data, after typing DELETE |

## Roles and security

| Role | Can do |
|---|---|
| Viewer | Look at everything and download `exceptions.csv` |
| Finance | Also upload files, fetch payments and resolve problems. The shared account is this role |
| Admin | Also manage logins, change limits and clear data |

`admin` and the shared `finance@example.com` come from environment variables. Admins add everyone else on the Settings page.

- Secrets live in environment variables, never in the repository.
- Webhook signatures (HMAC-SHA256) are checked on the raw body before anything is read.
- Passwords are stored only as salted scrypt hashes. A new password ends old sessions.
- The login cookie is signed, hidden from scripts, sent only over HTTPS when deployed, and lasts 12 hours.
- Ten wrong passwords in five minutes lock that address out for a while.
- The server checks the role on every change, not only the page.
- The content security policy allows only the app's own scripts and styles.
- CSV cells that look like formulas are made safe before export.

## Tests and checks

```
python -m pytest                                              # 194 tests
python scripts/check_emitter.py                               # replays the emitter twice and checks the result
python scripts/check_live.py <app URL>                        # loads November into a running app, replays webhooks, checks answers
python scripts/export_exceptions.py <data folder> <YYYY-MM>   # writes output/exceptions.csv without a server
```

The tests cover the parsers, every rule, November's exact totals, several months at once, webhooks, search, roles and database upgrades.

## Deploy

The live app runs on Vercel's free plan with a free Neon Postgres database, and each push to `main` deploys it.

1. Create a Neon database and copy its connection URL.
2. Import this repository in Vercel. `vercel.json` already sets FastAPI and the Singapore region.
3. Add the variables from the table above in the project's settings.
4. Deploy. The app creates its own tables on first start.
5. Run `python scripts/check_live.py <app URL>` to check it. It reads the passwords and webhook secret from your `.env`, so they must match the server's.

## Project structure

```
app/
  main.py               starts the app
  ingest/               reads the CSV files: the only code that knows their formats
  webhooks.py           checks, stores and applies gateway events
  razorpay_client.py    fetches payments from Razorpay test mode
  recon/                the reconciliation
    ledger.py             links order, payment, settlement and bank line by ID
    rules.py              one function per problem
    engine.py             runs the rules and works out the totals
    catalog.py            name and next step of each problem
    reused.py             keeps months apart when they share order IDs
  search.py             finds orders
  api.py, pages.py      JSON API and web pages
  accounts.py, auth.py  logins, roles and activity
  models.py, migrate.py database tables and upgrades
  templates/, static/   the pages, styles and scripts
scripts/                checks and the CSV export
tests/                  194 tests
output/exceptions.csv   the required output for November
02-pack/                Pilgrim's brief and data
docs/                   the build plan and screenshots
BUILD_LOG.md            design, decisions, cases handled, what went wrong
```

## Known limits

- Razorpay runs in test mode only. Cashfree comes in by file and webhook, not by API.
- There are no email or Slack alerts yet.
- People cannot change their own password. An admin sets it.
- One upload can be at most 4.5 MB in total. November's nine files are 1.4 MB.
- The free server and database sleep when idle, so the first visit can be slow.

Next would be alerts for large problems and Cashfree's API. The full list is in [BUILD_LOG.md](BUILD_LOG.md#6-what-is-missing-or-fragile).

## Credits

Built by Purav Dhanki with Claude Code for the Pilgrim AI Intern challenge. The font is National Park, under the [SIL Open Font License](app/static/fonts/NationalPark-OFL.txt).
