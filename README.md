# ExpenseFlow

A small proof-of-concept expense submission and approval API. It covers one user journey:
**submit an expense → normalise it to a base amount → approve or reject it** — plus a Claude-powered
spending-insights endpoint and a Streamlit UI on top of the API.

> Note on scope: `amount_base_minor` is currently a 1:1 passthrough of `amount_minor` — real FX
> conversion is marked as a `TODO` in `app/routes.py` and not implemented yet.
>
> Note on amounts: the API's `amount_minor` field is still named and validated as if it holds
> integer minor units (e.g. paise), but the Streamlit UI's "Amount" input sends whatever number you
> type straight through with no ×100/÷100 scaling in either direction — so amounts entered via the
> UI today are effectively treated as whole rupees, not paise. This is a real, current inconsistency
> between the UI and the API's naming, not a documentation error.

## Features

- Submit an expense (`POST /expenses`), starting in `pending` status.
- List expenses, optionally filtered by `status` and/or `category` (`GET /expenses`).
- Look up a single expense by id (`GET /expenses/{id}`).
- Approve or reject a pending expense, recording who decided (`POST /expenses/{id}/approve` /
  `/reject`).
- Delete an expense (`DELETE /expenses/{id}`) — mainly for clearing out test data.
- Generate three short AI-written bullet insights about all recorded spending
  (`GET /reports/insights`), backed by the Claude API.
- A Streamlit UI (`ui/app.py`) to do all of the above without curl or the Swagger docs.

## Stack

- Python (this repo's own `.venv` currently runs **3.10.12**; `CLAUDE.md` targets 3.12 — either
  works, but be aware of the mismatch if you hit version-specific issues)
- [FastAPI](https://fastapi.tiangolo.com/) + [Uvicorn](https://www.uvicorn.org/) for the API and dev server
- [SQLAlchemy](https://www.sqlalchemy.org/) ORM on SQLite (`expenseflow.db`) for storage
- [Pydantic v2](https://docs.pydantic.dev/) for request/response models and validation
- [httpx](https://www.python-httpx.org/) — used by the Streamlit UI to call the API (there is no
  outbound FX call yet, despite `httpx` being listed in `CLAUDE.md` for that purpose)
- [python-dotenv](https://pypi.org/project/python-dotenv/) to load environment variables from `.env`
- [anthropic](https://pypi.org/project/anthropic/) SDK for the insights feature
- [Streamlit](https://streamlit.io/) for the UI
- [pytest](https://pytest.org/) as the test runner (see the note in **Run the tests** below —
  no test files exist in the repo yet)

## Project layout

```
app/
  main.py       FastAPI app; includes the router; calls init_db() on startup
  db.py         SQLAlchemy engine/session, Base, get_db() dependency, init_db()
  models.py     Expense ORM model
  schemas.py    ExpenseCreate, ExpenseDecision, ExpenseOut (pydantic)
  routes.py     All API routes
  insights.py   Claude-backed generate_insight()
ui/
  app.py        Streamlit UI that talks to the API over HTTP
docs/
  ARCHITECTURE.md
CLAUDE.md
expenseflow.db  SQLite database file (created by init_db())
```

## Setup

### Windows

```powershell
# from the project root
py -m venv .venv
.venv\Scripts\Activate.ps1        # PowerShell
# or: .venv\Scripts\activate.bat  # cmd.exe

pip install --upgrade pip
pip install fastapi "uvicorn[standard]" sqlalchemy pydantic python-dotenv httpx anthropic streamlit pytest
```

If PowerShell blocks the activation script with an execution-policy error, run this once in an
elevated PowerShell and retry:

```powershell
Set-ExecutionPolicy -ExecutionPolicy RemoteSigned -Scope CurrentUser
```

### macOS / Linux

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install fastapi "uvicorn[standard]" sqlalchemy pydantic python-dotenv httpx anthropic streamlit pytest
```

There is no `requirements.txt` or `pyproject.toml` in the repo — the commands above install the
actual top-level packages each module imports.

## Configure `.env`

Create a `.env` file in the project root (never commit it):

```
ANTHROPIC_API_KEY=your-anthropic-api-key
```

- `ANTHROPIC_API_KEY` — read by `app/insights.py`. Required for `GET /reports/insights` to
  actually call Claude; without it (and without another credential source the `anthropic` SDK can
  resolve) the endpoint falls back to a safe default insight object instead of erroring.
- `DATABASE_URL` — read by `app/db.py`, optional, defaults to `sqlite:///expenseflow.db`. Set it
  only if you want a different SQLite path or database.
- `API_BASE` — read by `ui/app.py`, defaults to `http://127.0.0.1:8000`. **This one is read via
  `os.getenv` directly and is *not* loaded from `.env`** (`ui/app.py` never calls
  `load_dotenv()`) — set it as a real environment variable before running Streamlit if the API
  isn't on the default host/port.

## Run the server

```bash
python -m uvicorn app.main:app --reload
```

This starts the API on `http://127.0.0.1:8000` and calls `init_db()` on startup, which creates
`expenseflow.db` (and the `expenses` table) if it doesn't already exist. Interactive API docs are
at `http://127.0.0.1:8000/docs`.

Note: `init_db()` only calls SQLAlchemy's `create_all` — it creates missing tables but never alters
existing ones. If you change `app/models.py`, you'll need to migrate the existing `expenseflow.db`
by hand (e.g. `ALTER TABLE`) or delete the file and let it be recreated.

## Run the UI

```bash
streamlit run ui/app.py
```

Set `API_BASE` first (see above) if your API isn't running on `127.0.0.1:8000`.

## Run the tests

```bash
python -m pytest -q
```

There are currently no test files in the repository, so this will report `no tests ran` — this
command is documented here (per `CLAUDE.md`) for when tests are added, not because any exist today.

## Endpoint reference

All request/response bodies are JSON. Money fields are integer minor units (e.g. paise for INR).

### `POST /expenses`

Create a new expense with status `pending`.

Request body (`ExpenseCreate`):

| Field | Type | Notes |
|---|---|---|
| `description` | `string` | |
| `amount_minor` | `int` | must be `> 0` |
| `currency` | `string` | must be a 3-letter alphabetic code; normalised to uppercase |
| `category` | `string` | free text |
| `submitted_by` | `string` | |

Responses: `201` → `ExpenseOut` · `422` → validation error.

### `GET /expenses`

List expenses, optionally filtered.

Query params: `status` (optional), `category` (optional) — both exact-match filters.

Response: `200` → `list[ExpenseOut]`.

### `GET /expenses/{expense_id}`

Fetch a single expense.

Responses: `200` → `ExpenseOut` · `404` → expense not found.

### `POST /expenses/{expense_id}/approve`

Approve a pending expense.

Request body (`ExpenseDecision`): `{"decided_by": "string"}` (required).

Responses: `200` → `ExpenseOut` (with `status: "approved"` and `decided_by` set) · `404` → not
found · `409` → expense is not currently `pending` · `422` → missing/invalid `decided_by`.

### `POST /expenses/{expense_id}/reject`

Same shape as `/approve`, sets `status: "rejected"` instead.

### `DELETE /expenses/{expense_id}`

Delete an expense outright.

Responses: `204` → deleted, no body · `404` → not found.

### `GET /reports/insights`

Generate three short bullet insights (plus a summary) from every expense currently stored, via
Claude (`claude-sonnet-4-6`).

Response: `200` →
```json
{
  "insight": {
    "summary": "string",
    "bullets": ["string", "string", "string"]
  }
}
```
If the Claude call or JSON parsing fails after one retry, `insight` falls back to a safe default
object with the same shape (`"Insights are temporarily unavailable."` in `summary` and all three
`bullets`), rather than returning an error.

### `ExpenseOut` shape

Returned by every endpoint above that returns an expense:

```json
{
  "id": 1,
  "description": "string",
  "amount_minor": 0,
  "currency": "string",
  "category": "string",
  "submitted_by": "string",
  "amount_base_minor": 0,
  "status": "pending",
  "decided_by": null,
  "created_at": "2026-01-01T00:00:00"
}
```

`status` is one of `pending`, `approved`, `rejected`. `decided_by` is `null` until the expense is
approved or rejected.
