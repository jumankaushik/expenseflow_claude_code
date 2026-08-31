# ExpenseFlow — Architecture

Design for the one user journey defined in `CLAUDE.md`: **submit an expense → convert it to base
currency (INR) → approve or reject it.** Every decision below is justified against one of these
three verbs; nothing else is in scope.

## 1. Schema — `expenses` table (SQLite, via SQLAlchemy)

| Column | Type | Why it exists |
|---|---|---|
| `id` | `Integer`, primary key | Handle for retrieving and deciding on a specific expense. |
| `description` | `String(255)`, not null | Context an approver needs to judge the expense. |
| `original_amount_minor` | `Integer`, not null, `> 0` | Amount as submitted, in minor units of the original currency — never float. |
| `original_currency` | `String(3)`, not null | ISO 4217 code; input to the conversion step. |
| `converted_amount_minor` | `Integer`, nullable | INR amount in paise — the output of "convert to base currency," normalised on write. |
| `fx_rate_used` | `String` | Exact decimal string of the rate applied, stored as-used (no float round-trip) — audit trail for the conversion. `"1"` when original currency is already INR. |
| `fx_rate_timestamp` | `DateTime` (UTC), nullable | When the rate was fetched/applied — FX rates are time-sensitive. |
| `status` | `String`, not null, default `"pending"` | Drives approve/reject; constrained to `pending` / `approved` / `rejected`. |
| `status_updated_at` | `DateTime` (UTC), nullable | When the approve/reject decision was made. |
| `approver_note` | `String(500)`, nullable | Optional reason attached to a decision. |
| `created_at` | `DateTime` (UTC), not null, default now | When the expense was submitted. |

Excluded as out of scope: `user_id`/submitter, `category`, `receipt_url`, soft-delete flags — none
are implied by the one journey.

`converted_amount_minor`/`fx_rate_used`/`fx_rate_timestamp` are nullable at the schema level for
robustness, but the API contract (§4.1) guarantees a row is only ever committed fully converted —
they are never `NULL` in steady state.

## 2. Endpoints

| Method & Path | Request Body | Response Body | Status Codes |
|---|---|---|---|
| `POST /expenses` | `{ description: str, original_amount_minor: int (>0), original_currency: str (ISO 4217) }` | `ExpenseOut` (see below) | `201` created · `422` validation · `502` FX provider unavailable |
| `GET /expenses/{expense_id}` | — | `ExpenseOut` | `200` · `404` not found |
| `POST /expenses/{expense_id}/decision` | `{ decision: "approved" \| "rejected", approver_note?: str }` | `ExpenseOut` (updated) | `200` · `404` not found · `409` not currently `pending` · `422` invalid decision |

`ExpenseOut`:
```
id: int
description: str
original_amount_minor: int
original_currency: str
converted_amount_minor: int
fx_rate_used: str
fx_rate_timestamp: datetime
status: str
status_updated_at: datetime | None
approver_note: str | None
created_at: datetime
```

Endpoint justification:
- `POST /expenses` is "submit." Conversion is folded into this same call (not a separate endpoint)
  because CLAUDE.md requires amounts normalised to base **on write** — conversion is a side effect
  of submission, not a distinct user action.
- `GET /expenses/{id}` is the minimal connective tissue between "convert" and "approve or reject":
  an approver cannot decide on an expense they cannot retrieve. No list/search/filter endpoint is
  included — nothing in the brief implies "list all expenses."
- `POST /expenses/{id}/decision` is "approve or reject," modeled as one endpoint with a `decision`
  field rather than separate `/approve` and `/reject` routes, since both are the same operation
  (a status transition) differing only in target state.

No other endpoints (no auth, no edit/delete, no listing) — none are implied by the journey.

## 3. File Layout

- **`app/db.py`** — SQLAlchemy `engine` (`sqlite:///expenseflow.db`, read from `DATABASE_URL` env
  var via `python-dotenv`, no hardcoded path/secret), `SessionLocal`, `Base`, and the `get_db()`
  FastAPI dependency.
- **`app/models.py`** — the single `Expense` ORM class mapping the table in §1, with a
  `CheckConstraint("original_amount_minor > 0")` and a status constraint as defense in depth
  alongside pydantic validation.
- **`app/schemas.py`** — `ExpenseCreate`, `ExpenseDecision`, `ExpenseOut` pydantic models.
  `original_currency` validated against a 3-letter ISO 4217 pattern; `original_amount_minor`
  constrained `gt=0`.
- **`app/fx.py`** — small service module wrapping the `httpx` FX-rate call and the Decimal
  rounding logic (§4.3): `get_fx_rate(from_currency: str) -> tuple[Decimal, datetime]`. This is a
  deviation from CLAUDE.md's literal 5-file list, added for testability (the FX call can be mocked
  independently of route logic) and to keep I/O concerns out of `routes.py`.
- **`app/routes.py`** — the three endpoints from §2. Each route validates via pydantic, loads/
  updates the ORM row via `get_db`, calls `app.fx.get_fx_rate` on submission, enforces the status
  state machine on decision, commits, and returns `ExpenseOut.model_validate(...)`. Docstring on
  every endpoint per CLAUDE.md convention.
- **`app/main.py`** — creates the FastAPI `app`, calls `load_dotenv()`, runs
  `Base.metadata.create_all(bind=engine)` on startup, includes the router from `app/routes.py`.

## 4. Edge Cases

### 4.1 FX rate API unavailable or times out
Conversion happens synchronously inside `POST /expenses` (money is normalised to base "on write" —
there is no deferred conversion step). The `httpx` call in `app/fx.py` uses an explicit timeout
(e.g. 5s) wrapped in `try/except` for `httpx.TimeoutException`/`httpx.HTTPError`. If original
currency is INR, the FX API is never called at all (§4.2). If it is foreign and the call fails, the
whole request fails with `502` and **no row is committed** — the INSERT only happens after a
successful conversion, so an approver never has to handle an expense stuck half-converted.

### 4.2 State machine violations and the same-currency short-circuit
- **Same currency**: if `original_currency == "INR"`, conversion is a no-op by definition
  (`converted_amount_minor = original_amount_minor`, `fx_rate_used = "1"`, `fx_rate_timestamp =
  now()`) — the external FX API is not called, removing the most common failure path for the
  common case.
- **Status transitions**: `status` only ever moves `pending → approved` or `pending → rejected`;
  both are terminal. `POST /expenses/{id}/decision` checks `status == "pending"` before mutating
  and returns `409 Conflict` otherwise — re-deciding an already-decided expense is rejected rather
  than silently overwriting `status_updated_at`/`approver_note`. This is enforced in the route
  handler (read-then-check-then-write); a real concurrent system would need a compare-and-swap
  `UPDATE ... WHERE status='pending'` to close the race — acceptable as a known PoC limitation,
  not something to solve with locking infrastructure.

### 4.3 Rounding/precision converting float FX rates to integer minor units
FX rates arrive as floats/JSON numbers, but money must stay integer per CLAUDE.md. `app/fx.py`
converts the rate to `Decimal` immediately on receipt via `Decimal(str(rate))` (never
`Decimal(rate)` directly on a float). `converted_amount_minor` is computed as
`(Decimal(original_amount_minor) * fx_rate_decimal).quantize(Decimal("1"),
rounding=ROUND_HALF_UP)`, cast to `int` only at the point of storage. This is the single canonical
place precision is resolved — the approve/reject step never touches money math, only `status`.
`fx_rate_used` stores that same decimal string, so the audit trail matches the arithmetic exactly.
