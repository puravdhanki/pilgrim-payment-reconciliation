# Payment reconciliation

Live: https://pilgrim-payment-reconciliation-xi.vercel.app (the login page shows one shared account that opens all the data)

Tells a finance team, for any month, how much money should have come in, how much reached the bank, what is on its way, and every exception with the reason for it.

Built for the Pilgrim AI Intern challenge, project 02. See [BUILD_LOG.md](BUILD_LOG.md) for the design and [output/exceptions.csv](output/exceptions.csv) for November's exceptions.

## Run it locally

Needs Python 3.12.

```
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt     # Linux and Mac: .venv/bin/pip
cp .env.example .env                                  # then fill in the values
.venv/Scripts/python -m uvicorn app.main:app --port 8000
```

Open http://localhost:8000, log in as `admin` with `APP_PASSWORD`, and upload the CSV files.

## Send the webhooks

```
python 02-pack/02-payment-reconciliation/data/webhook_emitter.py --url http://localhost:8000/webhooks/payments --secret <WEBHOOK_SECRET>
```

## Other commands

```
python -m pytest                                                      # all tests
python scripts/export_exceptions.py <data folder> <YYYY-MM>           # write output/exceptions.csv
python scripts/check_emitter.py                                       # replay the emitter twice and check the result
python scripts/check_live.py <app URL>                                # load November into a running app, replay the webhooks, check the answers
```

## Roles

| Role | Can do |
|---|---|
| Viewer | Look at everything and download `exceptions.csv` |
| Finance | Also upload files, fetch payments and resolve problems. The shared account is this role |
| Admin | Also manage logins, change the day limits and clear data |

`finance@example.com` (shared) and `admin` (owner) come from environment variables. Admins add everyone else on the Settings page.

## Font

National Park, under the SIL Open Font License. The licence is in `app/static/fonts/`.

## API

Interactive docs are at `/docs`. Every `/api` route needs the login cookie, and routes that change something need the Finance or Admin role.

| Route | What it does |
|---|---|
| `POST /webhooks/payments` | Receives signed gateway events |
| `POST /api/uploads` | Loads any of the nine files |
| `GET /api/summary?month=2026-11` | Totals and tie-out |
| `GET /api/exceptions?month=&type=` | Exceptions with next steps |
| `GET /api/exceptions.csv?month=` | The required CSV |
| `PATCH /api/exceptions/{id}` | Mark resolved, which needs a note, or reopen |
| `GET /api/orders?q=` | Find orders by order, payment or refund ID, email, amount, AWB, settlement or bank reference |
| `GET /api/orders/{id}/trail` | One order from store to bank |
| `POST /api/runs?month=` | Reconcile again |
| `POST /api/reset` | Admin. Deletes all loaded data, after typing DELETE |
| `POST /api/accounts`, `PATCH /api/accounts/{id}` | Admin. Add or change a login |
| `PUT /api/limits` | Admin. Days before money counts as late |
| `POST /api/sync/razorpay?month=` | Fetch payments from Razorpay test mode |
