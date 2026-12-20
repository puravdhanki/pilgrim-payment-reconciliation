# Build log

## 1. The problem and who it is for

The brand sells about 5,000 orders a month through two gateways and cash on delivery. The money arrives days later, in batches, with fees, refunds and disputes already taken out. Nobody can look at a bank credit and say which orders it paid for, so missing money is found weeks late or never.

I designed this for **the finance person who closes the month**. They know what a settlement and a UTR are, but they should not need training to use the tool. They need three answers: does the month add up, what is wrong, and what should I do about each problem.

## 2. How it works

```
 CSV files (9 kinds) ──> parsers ──┐
 Signed webhooks ──> verify HMAC ──┼──> database ──> Ledger ──> rules ──> exceptions ──> dashboard
 Razorpay API (test mode) ─────────┘   (Postgres)  (links by ID)     └──> totals            JSON API
                                                                          (tie-out)         exceptions.csv
```

- `app/ingest/` is the only code that knows file formats. Units, time zones and column names stop there. After it, all money is whole paise and all times are UTC.
- `app/webhooks.py` checks the signature on the raw body, stores the event once, then applies it.
- `app/recon/` is plain Python with no database or web code, so each rule is tested with tiny hand-made data. `ledger.py` links records, `rules.py` has one function per problem, `engine.py` runs them and computes totals.
- `app/api.py` and `app/pages.py` show the result.

### The chain of evidence

Order ID → payment ID → settlement item → settlement batch → UTR in the bank narration. For COD: order ID → courier AWB → remittance reference → bank narration. Money counts as received only at the last step.

### The tie-out for November 2026

| | Rupees |
|---|---|
| Expected (orders less fees and refunds) | 53,62,149.86 |
| Reached the bank | 50,84,720.13 |
| On its way (COD inside 10 days) | 1,85,327.35 |
| Missing, explained by exceptions | 1,05,351.68 |
| Less money we hold that is not ours | 13,249.30 |
| **Unexplained** | **0.00** |

Expected comes from store orders and received comes from bank credits. They are worked out separately, so any gap between them that no rule explains shows up as a difference. Problems that do not move our total, such as a bank credit nobody can place, need their own rule.

## 3. Key decisions

| Decision | Other options | Why |
|---|---|---|
| Match by ID only, never by amount | Fuzzy matching on amount and date | Many orders share an amount: 60 prepaid orders are ₹699. A wrong match hides missing money, which is worse than no match |
| No AI inside the app | An LLM to match or explain | The same input must always give the same answer, and finance must be able to audit it. It also costs nothing to run |
| Integer paise | Floats, decimals | Razorpay sends paise and Cashfree rupees. Floats lose paise |
| Re-run the whole month each time | Update results step by step | 15,000 rows take about a second. It is far simpler and cannot drift |
| Files beat webhooks for the same payment | Latest wins | The export is the gateway's final record. Webhooks fill in what files do not have yet |
| Judge lateness from the last date in the bank statement | Today's date | Running the same files next week gives the same answer. New files move the date forward |
| Postgres on Neon | Supabase | Free Supabase projects pause when idle, which could break the link during review |
| The app explains itself: plain words, a next step on every problem and a guide page | Assume finance knows every term | A new team member should be able to use it without training |
| Vercel, Singapore region | Render | Neon connects to it directly, and Render's free server goes to sleep when idle |
| Server-rendered pages | React | Six simple pages do not need a build step, and there is less to explain and break |

## 4. Cases handled

**The 51 exceptions in November**

| Type | Count | Rupees |
|---|---|---|
| `SETTLEMENT_NOT_IN_BANK` | 1 | 79,720.43 |
| `COD_NOT_REMITTED` | 10 | 10,131.55 |
| `PAYMENT_NOT_SETTLED` | 7 | 6,518.85 |
| `DUPLICATE_PAYMENT` | 4 | 6,262.60 |
| `PAYMENT_WITHOUT_ORDER` | 6 | 4,293.00 |
| `PAID_ORDER_PAYMENT_FAILED` | 5 | 4,109.85 |
| `CHARGEBACK_DEDUCTED` | 3 | 3,421.00 |
| `REFUND_FAILED` | 4 | 2,693.70 |
| `AMOUNT_MISMATCH` | 5 | 650.00 |
| `COD_SHORT_REMITTED` | 5 | 550.00 |
| `SETTLEMENT_SHORT_IN_BANK` | 1 | 250.00 |

**Things that look wrong but are not, so they are not flagged**

- 22 orders from the first hours of 1 November have no Razorpay payment row, because that export covers the UTC month. The settlements prove they were paid, and webhooks then link each one.
- 9 payments in the same export belong to December in India time.
- 4 double charges that were already refunded.
- 60 replacement orders worth ₹0.
- 1 chargeback we won, and 2 disputes opened after the bank statement ends.
- Failed attempts followed by a successful payment.
- COD still inside the 10 day limit.

**Webhooks**: forged, unsigned, repeated, out of order, malformed, and the same payment resent under a new event ID.

**Cases the brief did not mention**: an order paid in parts, a refund that failed and was then retried, a payment settled twice or with the wrong fee, refunds larger than the payment, COD sent in two transfers, a batch that spans two months, a deduction or bank credit no file explains, a paid order still marked pending, a missing or renamed column, the same file uploaded twice, a corrected bank statement, and formulas hidden in CSV cells.

**Missing files** give a notice such as "No bank statement for this month is loaded", not thousands of false alarms. This is judged per month, so November's files never make December look complete.

### Assumptions

- A gateway payment is late after 3 days. Normal is 2 for Razorpay and 1 for Cashfree.
- Every problem belongs to the month of its order, even if the money moves later.
- A deducted chargeback is an exception even when we lost it, because it is money finance has to explain.
- "Excess" is money in our bank that belongs to a customer: double charges, payments with no order and failed refunds.

## 5. What didn't work, and where the AI was corrected

I built this with Claude Code, test first. November passing was not enough: most faults only appeared with other data.

- **The export gap was detected wrongly at first.** The code decided which months an export covers by looking at the dates in it. One stray payment from 31 October UTC made it think October was covered, and 22 good orders were flagged as unpaid. The November test caught it. A month now needs a real share of the rows before it counts as covered.
- **A two-month test found the same bug in another form.** With October's file also loaded, those 22 orders were flagged again. The fix uses evidence: if the gateway settled payments we have no row for, the files have a hole.
- **A fresh AI reviewer then read the whole branch and found real faults**, mostly about a second month. Each one was reproduced with a failing test before it was fixed. The main ones:
  - A corrected bank statement was added on top of the old one, which doubled the money received. The running balance was part of each line's identity, and one correction changes every later balance.
  - A new month that reuses order IDs would have overwritten the old month. The app now refuses it and explains why.
  - If one of the new month's files was missing, the old month's files made the app think it was loaded, giving thousands of false alarms.
  - A refund that failed twice was counted as owed twice.
- **The tie-out was then tested on 20,000 random datasets**, not only on November.
- **The first database choice was changed** from Supabase to Neon, because of idle pausing.
- **An early definition of "expected" did not tie out** until money held for customers was treated as its own group and subtracted.

## 6. What is missing or fragile

- One shared password. A real team needs separate users and a record of who resolved what.
- The server and the free database both go idle when nobody uses them, so the first visit after a quiet spell is slower. If a webhook fails in that time, the gateway's retries cover it.
- Every run loads all months into memory. That is fine for a few years of data at this size, then it needs a date window.
- Tables are created at start-up. Changing them later needs a migration tool such as Alembic.
- If a payout file is never uploaded, the app says so but does not chase anyone.
- Two months cannot share order IDs. If they do, the data must be cleared first.
- If a corrected settlement or COD file drops a row, the old row stays. Bank statements do not have this problem.
- If a later month's files are loaded, COD cash still missing from the earlier month becomes overdue there. That is correct, but it changes the earlier month's count.
- One upload can be at most 4.5 MB in total, which is Vercel's limit. November's nine files are 1.4 MB.
- The wrong-password counter is kept in memory, so each running copy of the server counts separately.
- The grace periods are constants in `ledger.py`, not settings on a page.

**Next:** alerts by email or Slack when a large exception appears, user accounts with an audit trail, Cashfree's API beside Razorpay's, and letting finance edit the grace periods.

## 7. Running cost

| Item | Monthly cost |
|---|---|
| Vercel, Hobby plan | ₹0 |
| Neon Postgres, free plan | ₹0 |
| Razorpay API, test mode | ₹0 |
| AI calls while running | ₹0, the app makes none |
