# ExpenseFlow — Handoff

## What it does

ExpenseFlow is a small proof-of-concept API covering one journey: **submit an expense → normalise
it to a base amount → approve or reject it**. It also exposes a Claude-generated spending-insights
endpoint, and ships a Streamlit UI (`ui/app.py`) that drives the API over plain HTTP.

Concretely, it lets a caller:

- Submit an expense (`POST /expenses`) — starts in `pending` status.
- List expenses, filterable by `status` and/or `category` (`GET /expenses`).
- Fetch one expense by id (`GET /expenses/{id}`).
- Approve or reject a pending expense, recording who decided (`POST /expenses/{id}/approve` /
  `/reject`).
- Delete an expense (`DELETE /expenses/{id}`).
- Get three AI-generated bullet insights about all stored spending (`GET /reports/insights`).

Full endpoint reference (request/response shapes, status codes) is in `README.md` — this document
is about how it's built and what to watch for operationally, not the API contract.

## How it works

```
Streamlit UI (ui/app.py) ──HTTP──▶ FastAPI app (app/main.py)
                                        │
                                        ├─ app/routes.py    (request handling, status-machine checks)
                                        ├─ app/schemas.py   (pydantic validation, in/out shapes)
                                        ├─ app/models.py    (SQLAlchemy ORM: the Expense table)
                                        ├─ app/db.py        (engine/session, SQLite file)
                                        └─ app/insights.py  (Anthropic API call for /reports/insights)
```

- **`app/main.py`** builds the FastAPI app, mounts the router, and calls `init_db()` on the
  `startup` event, which runs `Base.metadata.create_all()` against the SQLite file.
- **`app/db.py`** owns the SQLAlchemy `engine`/`SessionLocal`/`get_db()` dependency. The database
  URL is `DATABASE_URL` (env var) or defaults to `sqlite:///expenseflow.db` — a single file in the
  project root.
- **`app/models.py`** defines the single `Expense` table: `id`, `description`, `amount_minor`,
  `currency`, `category`, `submitted_by`, `amount_base_minor`, `status`, `decided_by`,
  `created_at`. `status` is constrained at the DB level to `pending` / `approved` / `rejected`.
- **`app/routes.py`** is where the actual state machine lives: `approve`/`reject` load the row,
  409 if it isn't currently `pending`, otherwise flip `status` and record `decided_by`. There is no
  optimistic-locking or `UPDATE ... WHERE status='pending'` compare-and-swap — under concurrent
  requests this read-then-write is racy (see `docs/ARCHITECTURE.md` §4.2, which calls this out as a
  known PoC limitation).
- **`app/insights.py`** calls the Anthropic API (`claude-sonnet-4-6`) with a system prompt demanding
  strict JSON, strips markdown code fences the model sometimes adds anyway, validates the parsed
  shape, retries once on failure, and otherwise returns a fixed fallback object — it never raises
  out of `generate_insight()`.
- **`ui/app.py`** is a separate process. It never imports anything from `app/` — it only talks to
  the API over `httpx`, using `API_BASE` (env var, default `http://127.0.0.1:8000`) as the base URL.

## What a deployment engineer needs to know

- **No authentication or authorization anywhere.** Every endpoint — including delete, approve, and
  reject — is open to anyone who can reach the port. Do not expose this beyond a trusted network
  without adding an auth layer first.
- **No CORS middleware is configured** in `app/main.py`. If you serve `ui/app.py` (or any other
  frontend) from a different origin than the API, browsers will block the requests until you add
  `CORSMiddleware`.
- **Storage is a single SQLite file.** SQLite serializes writes at the file level; running multiple
  Uvicorn worker processes against the same `expenseflow.db` will serialize (and can contend on)
  writes. This is fine for a PoC or single-worker deployment; a real multi-instance deployment needs
  a server-based database (e.g. Postgres) before it needs to scale out.
- **There is no migration tool** (no Alembic, no hand-rolled migration scripts). `init_db()` only
  creates tables that don't exist yet — it never alters existing ones. Every schema change made so
  far in this project (adding `decided_by`, renaming amount fields) was applied by hand against the
  live `expenseflow.db` with raw `ALTER TABLE` statements. Budget for this on every future model
  change, or introduce Alembic before this goes anywhere near production data you can't recreate.
- **Secrets**: only `ANTHROPIC_API_KEY` is read from the environment (via `.env` / `python-dotenv`
  in `app/insights.py`). Never commit `.env`. Watch for invisible corruption in env vars sourced
  from files — this project already hit a real bug where a trailing `\r` in a shell-sourced env var
  made every Anthropic API call fail with `Illegal header value`, silently masked by the
  try/except as "Connection error." If insights suddenly stop working, check the raw bytes of
  `ANTHROPIC_API_KEY` before assuming the API or network is at fault.
- **`GET /reports/insights` makes a live Anthropic API call on every single request** — there is no
  caching. At real traffic volumes this is a live latency, cost, and third-party-availability
  dependency on a hot path. Consider caching or rate-limiting before exposing it broadly.
- **No health-check endpoint exists.** Liveness/readiness probes will need to hit a real route like
  `GET /expenses` or `GET /docs` — there's no dedicated `/health`.
- **No automated tests exist yet.** `python -m pytest -q` currently collects and runs zero tests.
  There is no regression safety net for any of this.
- **FX conversion is not implemented.** `amount_base_minor` is currently a straight copy of
  `amount_minor` (see the `TODO` in `app/routes.py::create_expense`). Do not treat
  `amount_base_minor` as a real INR-converted value in any report or downstream system until that
  TODO is resolved.
- **The UI and the API can disagree about units.** The Streamlit "Amount" field currently sends the
  number the user types straight into `amount_minor` with no scaling, so amounts entered through the
  UI are effectively whole rupees, not minor units, even though the field is still named/validated
  as minor units end-to-end. See `docs/adr/0001-money-as-integer-minor-units.md` for the
  consequences of this.
- **`GET /expenses` has no pagination.** It returns every row in the table on every call; this will
  not scale to a large expense volume as-is.
- **Deletes are hard deletes** with no soft-delete flag, audit trail, or backup mechanism. Once an
  expense is deleted via the API or UI, it's gone.
- **No `decided_at` timestamp.** The `Expense` model records *who* approved/rejected
  (`decided_by`) but not *when* — only `created_at` (submission time) is timestamped. If you need a
  decision audit trail, that column doesn't exist yet.
