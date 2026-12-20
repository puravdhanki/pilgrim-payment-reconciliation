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
- `app/api.py` and `app/pages.py` show the result. `app/search.py` finds orders. `app/accounts.py` and `app/auth.py` decide who may see or change it.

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
| The app explains itself: plain words, a next step on every problem and a public landing page | Assume finance knows every term | A new team member should be able to use it without training |
| Vercel, Singapore region | Render | Neon connects to it directly, and Render's free server goes to sleep when idle |
| Three roles: viewer, finance, admin | One shared password | Finance must know who resolved a problem. The shared account on the login page can use everything but cannot delete the data |
| Keep every decision on a problem | Keep only the latest note | Month-end questions are about who changed what and when |
| A problem cannot be resolved without a note, and the server checks it too | Optional note | A closed problem with no reason is no use to the next person or an auditor |
| One search for order ID, payment ID, email, amount, AWB and bank reference | Order ID only | Finance starts from whatever a customer, gateway or courier quotes |
| Server-rendered pages | React | A few simple pages do not need a build step, and there is less to explain and break |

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

**Cases the brief did not mention**: an order paid in parts, a refund that failed and was then retried, a payment settled twice or with the wrong fee, refunds larger than the payment, COD sent in two transfers, a batch that spans two months, a deduction or bank credit no file explains, a paid order still marked pending, a missing or renamed column, the same file uploaded twice, a corrected bank statement, a row dropped from a corrected payout file, two months that share order IDs, and formulas hidden in CSV cells.

**Missing files** give a notice such as "No bank statement for this month is loaded", not thousands of false alarms. This is judged per month, so November's files never make December look complete.

### Assumptions

- A gateway payment is late after 3 days. Normal is 2 for Razorpay and 1 for Cashfree. An admin can change this on the Settings page.
- If two months share order IDs, a payment belongs to the newest order that existed when it was made.
- Every problem belongs to the month of its order, even if the money moves later.
- A deducted chargeback is an exception even when we lost it, because it is money finance has to explain.
- "Excess" is money in our bank that belongs to a customer: double charges, payments with no order and failed refunds.

## 5. What didn't work, and where the AI was corrected

I built this with Claude Code. I chose the track and the direction, and it wrote the code, tests and documents, including this log. Its first version of each part usually passed November, and most of the faults showed only with other data or real use.

**Where I had to steer it**

- Before any code, I asked how it would tell payments apart when many customers pay the same amount. That question settled the main rule: match by ID, never by amount.
- It moved on to submission steps while the app was unfinished. I told it to finish the project first.
- The first login page was one password box. Nobody new could tell what the app was or why it existed. I asked for a page that explains itself, and that also led to a guide and the plain-word labels. Later I asked for a proper landing page in place of the guide, and a better menu and look.
- A problem could be marked resolved with an empty note. I asked for the note to be required. Testing it again, a string of random letters still passed, so the server now also wants a few words and refuses an unfinished note.
- Orders could be found only by a full order or payment ID. I asked for more ways to search.
- It had one shared password and listed that as a limitation. I asked for roles, and then for one shared account anyone can open. It also had shared order IDs, dropped rows and fixed day limits on that list, and I told it to fix them instead of writing them down.

**What the AI got wrong**

- **The export gap.** The code decided which months an export covers by looking at the dates in it. One stray payment from 31 October UTC made it think October was covered, so 22 good orders were flagged as unpaid. A month now needs a real share of the rows before it counts as covered. With October's file loaded the same bug came back in another form. The fix was evidence: if the gateway settled payments we have no row for, the files have a hole.
- **Corrected bank statements were counted twice.** The running balance was part of each line's identity, and one correction changes every later balance.
- **A missing file in a second month** gave thousands of false alarms, because the first month's files made the app think everything was loaded.
- **A refund that failed twice** was counted as owed twice.
- **"Expected" did not tie out at first.** Money held for customers had to become its own group and be subtracted.
- **Order IDs shared by two months were refused.** The app told finance to delete the old month first. That was the easy answer, not a good one. Now both months stay.
- **The first live version failed on every page**, because an environment variable was missing on the server. Local tests could not show that. `scripts/check_live.py` now checks the deployed app itself.

**How the faults were found**

- A second AI reviewer with no memory of the build read the whole branch. It found most of the second-month faults. Each one got a failing test before the fix.
- The totals were checked on 20,000 random datasets, 40,000 month runs, not only on November.
- One test gives October the same order IDs as November and requires exactly the same answers as with separate IDs.
- The database was first planned on Supabase and moved to Neon, because free Supabase projects pause when idle. Hosting moved from Render to Vercel for a similar reason.

## 6. What is missing or fragile

- The login page shows the shared account to everyone, because the data is made up. With real data that must go, and each person needs their own login.
- People cannot change their own password. An admin sets it for them.
- Razorpay is connected in test mode only, and that test account has no payments in it. Cashfree comes in by file and webhook, not by API.
- There are no email or Slack alerts. Someone has to open the app to see a new problem.
- The server and the free database both go idle when nobody uses them, so the first visit after a quiet spell is slower. If a webhook fails in that time, the gateway's retries cover it.
- Every run loads all months into memory. That is fine for a few years of data at this size, then it needs a date window.
- Database changes are small hand-written steps in `app/migrate.py`. More of them would need a tool such as Alembic.
- If two months share order IDs, load the new month's orders with its payments. Until the orders are there, its payments look like second charges on the old orders.
- If a corrected settlement or COD file drops a row, the app removes it. If it drops a whole batch, the old batch stays.
- If a later month's files are loaded, COD cash still missing from the earlier month becomes overdue there. That is correct, but it changes the earlier month's count.
- One upload can be at most 4.5 MB in total, which is Vercel's limit. November's nine files are 1.4 MB.
- The wrong-password counter is kept in memory, so each running copy of the server counts separately.

**Next:** alerts by email or Slack when a large problem appears, and Cashfree's API beside Razorpay's.

## 7. Running cost

| Item | Monthly cost |
|---|---|
| Vercel, Hobby plan | ₹0 |
| Neon Postgres, free plan | ₹0 |
| Razorpay API, test mode | ₹0 |
| AI calls while running | ₹0, the app makes none |
