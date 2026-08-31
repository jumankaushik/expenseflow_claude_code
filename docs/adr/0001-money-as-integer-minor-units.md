# ADR 0001: Money as integer minor units

## Status

Accepted.

## Context

ExpenseFlow stores and compares monetary amounts (an expense's original amount and its
base-currency amount). This arithmetic needs to be exact: two expenses of "₹1.00" must always
compare and sum identically, and a stored amount must never silently drift from what was submitted.
`CLAUDE.md` states this as a hard project rule: "Money is stored as integer minor units (paise /
cents), never float."

## Decision

Represent every monetary amount as a plain `int` counting minor units of its currency (e.g. paise
for INR, cents for USD) — never as a `float`.

This shows up in the code as:

- `app/models.py`: `Expense.amount_minor` and `Expense.amount_base_minor` are bare `int` columns,
  with a `CheckConstraint("amount_minor > 0")` enforced at the SQLite level as defense-in-depth.
- `app/schemas.py`: `ExpenseCreate.amount_minor: int`, validated `> 0` by
  `amount_minor_must_be_positive`.
- The API and UI both pass this value around as a JSON integer, never a decimal/string.

## Alternatives considered

1. **`float`** (e.g. `10.5`). Rejected: binary floating-point cannot represent most decimal
   currency values exactly (the classic `0.1 + 0.2 != 0.3` problem). Over repeated writes,
   conversions, or aggregation, this risks silent rounding drift in stored totals — unacceptable for
   money, and exactly what `CLAUDE.md` rules out explicitly.

2. **`Decimal`.** More precise than `float`, but heavier for this PoC: SQLite has no native
   `DECIMAL` type (SQLAlchemy would back it with text or a float-affinity column), and `Decimal`
   isn't natively JSON-serializable — every API boundary would need a custom encoder/decoder. Worth
   revisiting if this project grows beyond a PoC, but more machinery than the current scope needs.

3. **String-encoded amounts** (e.g. `"10.50"`). Rejected: pushes parsing and validation onto every
   consumer of the API, is error-prone (leading/trailing whitespace, locale decimal separators), and
   has no natural ordering or arithmetic without first converting it back to a number anyway.

4. **Integer minor units** (chosen). Exact integer arithmetic, trivially serializable as a plain
   JSON number, and matches how real payment processors (Stripe, Razorpay, etc.) represent money
   internally. The only cost is that every layer touching an amount must be explicit about whether
   it's minor units or major units — a naming/display discipline, not a storage limitation.

## Consequences

**Positive**: stored amounts have no floating-point rounding error; equality and ordering by
`amount_minor` are exact; the design is consistent with the existing `CheckConstraint` and pydantic
validator, so invalid amounts are rejected at both the API and DB layer.

**Negative — must be actively maintained**: every boundary that displays or accepts an amount must
agree on whether it's handling minor or major units, and nothing in the type system enforces this —
it's a naming convention only. This has already caused a real inconsistency in this codebase: the
Streamlit UI's "Amount" input (`ui/app.py`) sends the number the user types straight into
`amount_minor` with no ×100 scaling, so amounts entered through the UI today are effectively whole
rupees rather than paise, even though the field is still named and validated end-to-end as minor
units. Any future work must either fix the UI to scale correctly on submission and display, or
formally redefine what `amount_minor` means for this project — see `docs/HANDOFF.md`.

**Also pending**: real FX conversion (`amount_base_minor`) is not implemented yet — it's a straight
copy of `amount_minor` (`TODO` in `app/routes.py`). When it is implemented, the conversion must be
done with integer or `Decimal` arithmetic rounded to the nearest minor unit, never via naive `float`
multiplication, or this ADR's guarantee is defeated at the one place it matters most.
