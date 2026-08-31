# ExpenseFlow — Production Readiness Gap Audit

This audits the current code (not `docs/ARCHITECTURE.md`'s intended design) against a production
bar. Every gap below was verified against the actual files in this repo as of this audit — see the
inline references.

## Summary

| # | Area | Classification | Rough effort |
|---|---|---|---|
| 1 | Authentication and key rotation | **Blocking** | Medium (1–3 days minimal; 1–2 weeks for real identity) |
| 2 | Input validation | **Blocking** | Small (0.5–1 day) |
| 3 | Rate limiting | **Blocking** | Small–Medium (0.5–2 days) |
| 4 | Observability and logging | **Blocking** | Medium (2–4 days minimal; +1–2 weeks for full tracing) |
| 5 | Error handling | **Blocking** | Small–Medium (1 day) |
| 6 | Database migrations and pooling | **Blocking** | Large (2–3 days for migrations; 1–2 weeks to leave SQLite) |
| 7 | Secrets management | **Blocking** | Small (under an hour) immediate fix; Medium (0.5–2 days) for real secret manager |
| 8 | Tests and coverage | **Blocking** | Large (1–2 weeks) |
| 9 | Deployment and health checks | **Blocking** | Medium (1–3 days; +3–5 days for full CI/CD) |
| 10 | Data privacy for expense data | **Blocking** | Medium–Large (3 days to ~2 weeks depending on at-rest encryption) |

Every category is currently blocking. That's an accurate reflection of where this project is —
it's a PoC (`CLAUDE.md`'s own words) that has not yet had a production pass on any of these axes.
None of this is a criticism of the PoC itself; it's the actual distance to a production bar.

---

## 1. Authentication and key rotation

**Gap**: There is no authentication or authorization on any endpoint. `app/main.py` mounts the
router with no auth dependency, middleware, or API-key check — `POST /expenses/{id}/approve`,
`/reject`, and `DELETE /expenses/{id}` are exactly as open as `GET /expenses`. There's no user or
session model at all: `submitted_by` and `decided_by` (`app/schemas.py`) are free-text strings, not
tied to a verified identity — anyone can approve their own expense and simply type any name into
`decided_by`. The only external credential in the system is `ANTHROPIC_API_KEY`
(`app/insights.py`), which has no rotation *process* documented anywhere, though it is re-read from
the environment on every call (so a rotated value takes effect without a restart).

**Classification**: Blocking. No auth on financial-approval actions is disqualifying for any real
deployment.

**Effort**: Medium — a minimal scheme (API-key header check, or OAuth2/JWT bearer auth gating
write/decision routes) is roughly 1–3 days. Replacing free-text `submitted_by`/`decided_by` with
real authenticated identities and role checks (submitter vs. approver) is closer to 1–2 weeks.
Formalizing key rotation for `ANTHROPIC_API_KEY` (runbook + alerting on failure) is a few hours once
secrets management (§7) is in place.

## 2. Input validation

**Gap**: `ExpenseCreate` (`app/schemas.py`) validates `amount_minor > 0` and a 3-letter `currency`
code, but `description`, `category`, and `submitted_by` have no length or content constraints at
the pydantic layer. The DB columns declare `String(255)`/`String(100)` limits (`app/models.py`),
but **SQLite does not enforce `VARCHAR` length at all** — an arbitrarily long string in any of these
fields is silently accepted and stored, with no validation error. `ExpenseDecision.decided_by` is
required but not checked for non-empty content — an empty string passes pydantic and would be
stored as the decision-maker (the Streamlit UI enforces non-empty client-side via `.strip()`, but
the API itself does not). `GET /expenses`'s `status`/`category` query filters accept any string —
`?status=nonsense` silently returns an empty list rather than a `422`. On the positive side: all
DB access goes through SQLAlchemy's ORM with parameterized queries, so there is no SQL-injection
vector in the current code.

**Classification**: Blocking. Unbounded string fields are a storage/DoS risk (nothing stops one
request from writing megabytes into `description`), and an empty `decided_by` undermines the one
piece of accountability the approval flow has.

**Effort**: Small — add `Field(min_length=1, max_length=...)` to the relevant schema fields, a
`Literal["pending", "approved", "rejected"]` type (or explicit validation) for the `status` filter
and for `decided_by`/`submitted_by` non-emptiness. Roughly 0.5–1 day including tests.

## 3. Rate limiting

**Gap**: There is no rate limiting anywhere — no middleware, no per-IP/per-key throttling, and no
rate-limiting package installed (`pip list` confirms no `slowapi`/`limits`/similar). This applies to
every route, but is most acute on `GET /reports/insights`, which makes a live, billed call to the
Anthropic API on every single request with no caching (`app/insights.py`) — an unthrottled client
(or a bug in the UI causing repeated calls) directly translates into Anthropic API spend and
third-party latency exposure, with no circuit breaker.

**Classification**: Blocking, primarily because of the insights endpoint's direct cost exposure; the
lack of any general throttling is also a basic availability gap for a public-facing API.

**Effort**: Small–Medium — a library-based limiter (e.g. `slowapi`) on all routes, with a stricter
limit on `/reports/insights` specifically, is roughly 0.5–2 days depending on whether a shared
backing store (Redis) is needed for a multi-instance deployment.

## 4. Observability and logging

**Gap**: Only `app/insights.py` does any logging (`logging.getLogger(__name__)`, used on API/parse
failure). Nothing else in the app logs anything explicitly — no request logging beyond Uvicorn's
own unstructured stdout access log, no structured (JSON) logs, no request/correlation IDs, no
metrics endpoint, no tracing, and no alerting integration. There is no way today to answer "how
many approvals failed in the last hour" or "what's our p99 latency" without grepping raw stdout.

**Classification**: Blocking for anything beyond a local demo — without this, production incidents
(including LLM cost spikes or silent insight-generation failures) are invisible.

**Effort**: Medium — structured logging (e.g. swap to JSON logs, add a request-ID middleware) plus a
basic `/metrics` endpoint (e.g. `prometheus-fastapi-instrumentator`) is roughly 2–4 days. Full
distributed tracing (OpenTelemetry) and dashboards is a further 1–2 weeks.

## 5. Error handling

**Gap**: `app/main.py` registers no custom exception handlers. Expected failures are handled
cleanly (pydantic → `422`, explicit `HTTPException` → `404`/`409`), but any unhandled exception
(e.g. a DB error) falls through to Starlette's default handler: a bare `Internal Server Error`
plain-text `500` with no JSON body, error code, or request ID — this was observed directly earlier
in this project when a schema/DB mismatch produced exactly that response. The good news is there's
no debug-mode traceback leak; the bad news is these errors aren't logged anywhere either (see §4),
so an operator has no record of them beyond Uvicorn's own stderr dump. Separately,
`generate_insight()` (`app/insights.py`) deliberately swallows all `anthropic.APIError` and
JSON-parse failures into a fixed fallback object — correct for resilience, but the API response
gives callers no way to tell a real outage apart from an actual (coincidentally similar) insight;
there's no `degraded: true` flag or distinct status code.

**Classification**: Blocking — unstructured, unlogged `500`s and a silent degraded-mode signal both
hide real failures from operators and API consumers.

**Effort**: Small–Medium — a global exception handler in `app/main.py` returning a consistent JSON
error envelope plus server-side logging is about half a day; adding a degraded-mode flag to the
insights response is a couple of hours.

## 6. Database migrations and pooling

**Gap**: There is no migration tool (no Alembic, no hand-rolled migration scripts). `init_db()`
(`app/db.py`) only calls `Base.metadata.create_all()`, which creates missing tables but never alters
existing ones. Every schema change made in this project so far (adding `decided_by`, renaming the
amount columns) was applied by hand with raw `ALTER TABLE` statements against the live
`expenseflow.db` file — not sustainable past a single-developer PoC. On pooling:
`create_engine(DATABASE_URL, connect_args={"check_same_thread": False})` uses SQLAlchemy's
defaults — no `pool_pre_ping`, no tuned `pool_size`/`max_overflow`, no `pool_recycle`. In practice
this matters less for SQLite itself (which only supports one writer at a time regardless of pool
size) than it will the moment this project moves to a real server-based database — at which point
connection pooling and migrations both become hard requirements, not nice-to-haves.

**Classification**: Blocking — no migration tooling is a hard blocker for evolving schema in
production without downtime or data-loss risk, and SQLite-as-datastore is a blocker for any
multi-instance or concurrent-write deployment.

**Effort**: Large — introducing Alembic with an initial baseline migration is roughly 2–3 days of
setup (plus ongoing discipline). Migrating off SQLite to a server-based DB (e.g. Postgres) — schema
port, `DATABASE_URL` change, data migration, pool tuning — is closer to 1–2 weeks depending on the
hosting target.

## 7. Secrets management

**Gap**: The only secret is `ANTHROPIC_API_KEY`, loaded from a local `.env` via `python-dotenv`.
**There is no `.gitignore` anywhere in this repo** — verified directly. `.env` is currently
untracked only because no one has yet run a broad `git add`; there are zero commits in this repo so
far, so nothing has actually leaked yet, but nothing is stopping it either. This is not
hypothetical: this exact `.env` already caused one real incident in this project, where a stray
trailing `\r` byte in the shell-sourced value made every Anthropic API call fail with an "illegal
header value" error, masked by the app's own error handling as a generic "Connection error." There
is no secret-manager integration (Vault, cloud provider secret store, etc.) — acceptable for local
dev, not for production — and no documented rotation process.

**Classification**: Blocking — a missing `.gitignore` for a file already holding a live API key is
an immediate, live leak risk, independent of any production timeline.

**Effort**: Small for the immediate fix — add a `.gitignore` covering `.env`, `*.db`,
`__pycache__/`, `.venv/` (under an hour). Medium for real secret-manager integration, roughly
0.5–2 days depending on the target platform.

## 8. Tests and coverage

**Gap**: Verified directly — there are zero test files anywhere in this repository, and
`python -m pytest -q` collects and runs 0 tests. There is no CI configuration (no
`.github/workflows`, no other CI setup found). `CLAUDE.md` documents `python -m pytest -q` as the
test command, but nothing currently backs it. Coverage is 0% by definition.

**Classification**: Blocking, unambiguously — no automated tests at all for a service that handles
money and irreversible actions (hard deletes, one-way status transitions) is one of the clearest
production blockers possible.

**Effort**: Large — a solid first pass (schema/validator unit tests; route integration tests
including the state-machine edge cases like re-deciding an already-decided expense, 404s, delete,
and the insights fallback path) is realistically 1–2 weeks for a codebase this size. A CI workflow
to run them on every push/PR is small on top of that, about half a day, once the tests exist.

## 9. Deployment and health checks

**Gap**: There is no `Dockerfile`, no CI/CD configuration, and no process-manager config (no
`systemd` unit, no `Procfile`, no production `gunicorn`/`uvicorn` worker setup). The only documented
run command (`README.md`) is `python -m uvicorn app.main:app --reload` — `--reload` is a
development-only flag (it watches the filesystem and restarts on change) and must never be used in
production; no separate production command is documented anywhere. There is no `/health` or
`/ready` endpoint — the only way to check liveness today is hitting a real business route like
`GET /expenses`, which also touches the database, conflating liveness with readiness.

**Classification**: Blocking — no containerization artifact and no health-check endpoint are both
baseline requirements for any standard container-orchestrated deployment (Kubernetes, ECS, etc. all
expect health probes to exist).

**Effort**: Medium — a `Dockerfile`, a `/health` endpoint (plus optionally a `/ready` that pings the
DB), and a documented production run command (e.g. `uvicorn app.main:app --host 0.0.0.0 --port 8000`
with no `--reload`, or behind `gunicorn`) is roughly 1–3 days. A full CI/CD pipeline (build, test,
deploy) is a further 3–5 days depending on the target platform.

## 10. Data privacy for expense data

**Gap**: Expense data — descriptions, amounts, and the free-text `submitted_by`/`decided_by` names
(effectively PII) — is stored in plaintext in a single SQLite file with no encryption at rest.
Nothing in the code enforces or documents HTTPS; the documented dev URL is plain
`http://127.0.0.1:8000`, and TLS termination is left entirely to whatever infrastructure eventually
sits in front of this (undocumented). Combined with the Authentication gap (§1), anyone who can
reach the API can read every expense record, including who submitted and who approved/rejected it.
`DELETE /expenses/{id}` (`app/routes.py`) is a genuine hard delete — `db.delete(expense);
db.commit()` — with no soft-delete flag, no tombstone, and no audit log of the deletion itself,
so there is no way to distinguish "a user's erasure request was honored" from "someone cleared out
test data," and no data-retention policy exists in any doc. The same missing `.gitignore` from §7
also means a raw copy of `expenseflow.db` — with all historical names and expense details — could
end up committed to source control.

**Classification**: Blocking — no auth, no documented transport/at-rest encryption, no `.gitignore`
for the database file, and PII-bearing fields with no retention policy compound into a real risk for
data this app is specifically designed to hold (employee names tied to financial approvals).

**Effort**: Medium–Large. TLS is often infra-level and small if a reverse proxy/load balancer already
exists in the target environment (otherwise 0.5–1 day to add one). At-rest encryption for SQLite
specifically is nontrivial — SQLite has no native encryption, so this needs SQLCipher or a move to a
DB engine with native encryption support, roughly a week including migration. A documented
retention/deletion policy plus a deletion audit log is another 2–3 days of design and
implementation. Access control itself is the Authentication gap (§1), already estimated there.
