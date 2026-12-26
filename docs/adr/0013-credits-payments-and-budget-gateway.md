# ADR 0013: Credits, payments, quotes and the budget gateway (P06)

- Status: Accepted for development. Real payments (SePay) wait for P11 and merchant approval.
  **Partly superseded by ADR 0015 (2026-12-25):** packages with bonus credits, per-second film
  prices, a daily cap of 7,000 credits, and expiring gift credits.
- Date: 2026-12-20
- Phase: P06 (handouts §5, §16 and §17; skills S08)

## Context

P06 acceptance (handouts §17):

- concurrent holds cannot overspend;
- a duplicate payment callback credits once;
- uncertain costs stay held.

Further rules from handouts §5 and §16:

- The server price catalog is the only source of prices.
- A redirect never grants credits. Payments are verified before anything is changed. Refunds
  are compensating entries.
- Holds come before work, and each paid call reserves its maximum and checks user and company
  caps. Customer credits and company cost are kept apart.
- No agent may change money.
- Mutations take an idempotency key, and reusing a key for another payload is a 409.

## Owner decisions (2026-12-20)

- Top-up packages of **50,000, 100,000 and 200,000 VND**, at **1 credit = 100 VND**, with no
  bonus. This gives 500, 1,000 and 2,000 credits.
- **Credits never expire.**
- **Only delivered results are charged.** A system or provider failure releases the hold. An
  uncertain outcome keeps it for reconciliation (target: within 24 hours).
- **No cash refunds**, except where the law requires them.
- **At most 2,000 credits a day per user**, counted as credits held by approved quotes in the
  Vietnam calendar day.
- **The price per film is set in P08**, after real provider costs are measured. Operation rates
  in `billing/catalog.py` are placeholders that mirror the web mock.

## Decision

### Money model (migration 0008)

- **Units.** Credits are integers, VND amounts are integers, and provider cost is integer USD
  micros. `credit_accounts` holds `balance` and `held`, and the CHECK `held <= balance` makes
  negative available credit impossible.
- **One write path.** Balances and the ledger change only through `phimai_ledger_post`, a
  SECURITY DEFINER function. It:
  - locks the account and refuses a duplicate event key (idempotent);
  - refuses anything that would make the balance or the available credit negative;
  - checks the daily hold cap while the account is locked;
  - writes the ledger row and the new balance together.

  The runtime role has SELECT only on both tables, so the balance always equals the ledger sum,
  which tests assert.
- **Append-only records.** `credit_ledger`, `payment_transactions` and `usage_records` reject
  UPDATE always, through a trigger, even for the owner role. DELETE is rejected unless
  `phimai.ledger_purge = 'allow'`, which is used only to erase test users.
- **Ledger kinds:**
  - `topup`: balance +;
  - `hold`: held +;
  - `release`: held −;
  - `charge`: balance and held − (settled from a hold);
  - `refund`: balance +;
  - `adjustment`: compensating, for example a refunded payment.

  CHECK constraints tie each kind to the sign of its deltas.
- **RLS.** Every billing table is owner-only for `phimai_app`. `billing_daily_costs` is a
  company-wide counter with no tenant data: service code only, no RLS.

### Payments

- **Port.** `PaymentProvider` has four operations:
  - `checkout`: bank transfer, with the order code as the transfer note;
  - `verify_callback`;
  - `acknowledge`;
  - `query`, used by reconciliation.
- **Mock provider** (local and test only; refused in production):
  - HMAC-SHA256 over `"<timestamp>." + body` with `PHIMAI_PAYMENT_MOCK_SECRET`.
  - A 5-minute replay window, and a 16 KB body limit read as a bounded stream.
  - Comparison in constant time.
- **SePay is not guessed.** It is implemented in P11 from its official documentation.
- **Payment modes:**
  - `mock`: local only;
  - `disabled`: orders answer 503; the only valid production mode until P11;
  - `sepay`: refused by Settings until P11.
- **Orders:**
  - The client names a package, never an amount.
  - `Idempotency-Key` is required: the same key and package return the same order, and another
    package with the same key is a 409.
  - Codes are `PHIM` + 8 characters from an alphabet without 0/O/1/I.
  - Orders expire after 15 minutes, and a user has at most 5 open orders.
- **Callbacks** (`POST /v1/payments/ipn/{provider}`, no session):
  - Steps:
    1. Verify, before anything is stored.
    2. Map the order code to its owner (definer function).
    3. In the owner's scope, lock the order.
    4. Check that the transaction is new, classify it, insert it (unique per provider), and
       credit it, all in one transaction.
  - Outcomes:
    - `credited`;
    - `late_credited`: an exact payment after expiry, which is still credited because the
      money arrived;
    - `amount_mismatch`, `currency_mismatch` and `order_not_payable`: stored for review, no
      credit;
    - `not_succeeded`;
    - `unmatched`: stored through a definer function;
    - `duplicate`.

    Every verified callback gets the same acknowledgement.
- **Reconciliation:**
  - Every 15 s the relay calls `phimai_schedule_payment_reconciliation`, which queues one
    durable `phimai.billing.reconcile_order` operation per due open order (P03 outbox) and is
    executable only by `phimai_system`.
  - The worker runs it in the owner's scope. It queries the provider, credits through the same
    path as a callback, and expires unpaid orders that are overdue.
- **Refund:** `refund_order` posts a compensating `adjustment`. It is refused if the credits are
  already held or spent (manual review).

### Quotes, holds and per-call reservations

- **Quotes** are priced from the catalog and record the pricing version, the lines, the retry
  reserve (10%) and a 15-minute expiry.
- **Approval** (`approve_quote_in`, composable into the caller's transaction, used by the P07
  run approval):
  - It locks the quote and requires the expected total and pricing version. A changed quote
    gets 409 `quote_changed`, and an expired one 409 `quote_expired`.
  - It writes the hold row and the `hold` ledger entry, under the daily cap. Not enough credit
    gets 402 `insufficient_credit`; over the cap gets 429 `credit_limit_reached`, with
    Retry-After set to midnight Vietnam time.
  - Approving twice returns the same hold. If the caller's transaction fails, nothing is held.
- **Reservations** (`security.budget.BudgetGateway`, for P07 and P08 graph code):
  - `reserve` takes `(operation_id, call_key)` and is idempotent across job retries. It reserves
    the call's maximum credits within the hold, and its maximum provider cost within the
    company's daily cap (default 0, which refuses every paid call; 503 `budget_exhausted`).
  - `settle` charges at most the reserved maximum, exactly once, records usage, and moves the
    cost from reserved to spent.
  - `release` is for a call that was definitely not made. `mark_uncertain` keeps everything.
  - `close_hold` releases what was not charged, and is refused while any reservation is
    reserved or uncertain.
- **Lock order** is reservation, then hold, then account, everywhere; there is no deadlock
  path.

### HTTP

| Route | What it does |
|---|---|
| `GET /v1/payments/packages` | Catalog packages and pricing version |
| `POST /v1/payments/orders` | Create an order; `Idempotency-Key` required |
| `GET /v1/payments/orders`, `GET /v1/payments/orders/{id}` | Orders, with checkout details while open |
| `POST /v1/payments/ipn/{provider}` | Provider callback; not in the OpenAPI schema |
| `GET /v1/credits/balance`, `GET /v1/credits/ledger` | Balance and history; read only |
| `POST /v1/payments/mock/orders/{id}/pay` | Local and test with mock payments only, not in the schema: a signed callback through the production path |

Quotes and holds have no HTTP route yet. The run approval endpoint (P07) uses them.

## Consequences

- The web mock now shows the same packages as the catalog. P10b swaps the mock for these routes.
- P07 calls `issue_quote_in` and `approve_quote_in` inside the run approval transaction,
  together with the production job's outbox row.
- P08 calls `BudgetGateway.reserve`, then `settle`, `release` or `mark_uncertain`, around every
  media call.
- Before P08 enables a paid provider, the owner sets `PHIMAI_COMPANY_DAILY_COST_CAP_MICROS`.
- A user with an open uncertain reservation keeps credits held until it is reconciled. This is
  by design.

## Open items

- **P11:** the SePay adapter, from its official documentation, with merchant approval and a
  sandbox. Real acknowledgement codes, signature canonicalization and the status query API.
- **Review queue:** unmatched, mismatched and double payments are stored but no admin view lists
  them yet (P12). Refunds also have no admin route.
- **"I have transferred":** the `confirming` status exists, but there is no route for it yet
  (P10b). It must never grant credit.
- **Revision quotes** (P09).
- **Before selling for real:** VAT, invoices, a published refund policy and terms (P13).
- **Monitoring:** alerts on reconciliation backlogs, stale uncertain reservations and spend
  against the company cap (P12).
