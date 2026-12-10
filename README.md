# Text-to-SQL System with an Intelligent Clarification Engine

Ask plain-English questions of a retail PostgreSQL database. Before any SQL is written, a **Clarification
Engine** checks whether the question is ambiguous ("best customer", "sales", "performing poorly") and asks a
targeted follow-up. SQL is generated only after intent is verified, validated, dry-run with `EXPLAIN`, and
executed over a **SELECT-only** database role.

```
User ─► Clarification Engine ──ambiguous──► follow-up question (quick-reply buttons) ─┐
              │ clear                                                                 │
              ▼                                                                       │
     Context merge (bounded PostgreSQL conversation history) ◄───────────────────────┘
              ▼
   SQL generation (PostgreSQL) ─► safety validation ─► EXPLAIN dry-run (auto-repair) ─► execute (read-only role)
              ▼
   Plain-English answer + table + SQL audit view
```

## Layout
| Path | Purpose (doc stage) |
|---|---|
| `db/schema.sql`, `db/readonly_role.sql`, `scripts/seed.py` | Stage 1 – schema, read-only role, sample data |
| `app/semantic_layer.py` | Stage 1 – schema metadata & business metric rules (revenue = completed payments) |
| `app/schemas.py`, `app/clarification.py`, `app/session.py`, `app/conversation_store.py` | Stage 2 – Pydantic models, Clarification Engine, persistent bounded context |
| `app/sql_generator.py`, `app/sql_safety.py`, `app/executor.py` | Stage 3 – SQL generation, safety rails, EXPLAIN repair loop |
| `app/main.py`, `app/pipeline.py`, `app/synthesis.py`, `ui/streamlit_app.py` | Stage 4 – API, orchestration, chat UI |
| `eval/` , `tests/` | Text-to-SQL benchmark (offline references and opt-in pipeline evaluation) and unit tests |

## Quick start
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # add the LLM key and set database URLs to the Compose host port :5433

docker compose up -d            # PostgreSQL 16 on host port :5433
python -m scripts.seed          # for a brand-new disposable development database only
alembic upgrade head            # adds conversation tables; safe additive migration

uvicorn app.main:app --reload --host 127.0.0.1   # API on localhost :8000
streamlit run ui/streamlit_app.py   # UI on :8501
```

### React frontend

The `frontend/` directory contains the React + TypeScript application. Start it in a second terminal:

```bash
cd frontend
npm install
cp .env.example .env.local  # optional; defaults to http://localhost:8000
npm run dev
```

Set `VITE_API_BASE_URL` in `frontend/.env.local` if FastAPI runs at a different origin. The frontend uses the conversation API and `POST /chat`. Conversation records are server-persisted in PostgreSQL; only the theme preference is stored in browser storage.

The React frontend provides the persistent history list and refresh-safe selection. The legacy Streamlit client now creates conversations through the same API, but its rendered transcript remains scoped to the Streamlit session; use React to browse, rename, or reopen saved conversations.

The backend supports persistent conversations and saved queries/result snapshots. Database source management and schema browsing remain planned placeholders in the frontend.

Persistent history requires the additive Alembic migration below to be applied before using the conversation endpoints. Never run `scripts.seed` to update an existing database: its sample-data setup is for a new disposable database and the older retail schema script contains destructive recreation statements. Conversation migrations do not use the seed process and do not alter retail tables or records.

Run unit tests: `pip install -r requirements-dev.txt && pytest -q` (PostgreSQL integration tests use a separate database; see Testing below).
Run the offline benchmark (needs an isolated benchmark database; no model key/call): `python -m eval.benchmark --mode offline`

### Text-to-SQL evaluation benchmark

`eval/benchmark.py` evaluates the same `Pipeline`, `SQLGenerator`, safety validator, and executor used by the
application. Cases in `eval/cases.json` declare `query`, `clarification`, or `reject` behavior. Query cases and
clarification follow-ups include reference SQL; reject cases intentionally have no executable reference SQL.

Offline mode is the default. It validates case structure, applies the existing SELECT-only safety checks to each
reference query, asks PostgreSQL to `EXPLAIN` it, executes it through a read-only connection with the configured
statement timeout and row cap, checks any declared result expectations, and writes JSON plus Markdown reports.
It does not import or construct an LLM client and does not evaluate generated SQL. Clarification and rejection
behavior is reported as skipped in offline mode. This mode verifies reference queries against the database state
observed at run time; it does not assert that the model is correct.

The benchmark requires `BENCHMARK_DATABASE_URL` to point to database `inquery_test` or a disposable database
named `inquery_benchmark_*`. It refuses the `retail` database and has no fallback to `ADMIN_DATABASE_URL` or
`READONLY_DATABASE_URL`. The database must contain the retail tables from `db/schema.sql` and data appropriate
for the cases. The conversation-only PostgreSQL integration database may not have those tables. Never seed or
reset an existing `inquery_test` database merely to run this benchmark.

For a new local disposable benchmark database, use a fresh database name. `scripts.seed` runs the destructive
`db/schema.sql`, so the commands below are only for a database created moments earlier and dedicated to this
benchmark. If database creation reports that the name already exists, choose a new suffix; do not reuse or seed
an existing database. Substitute local credentials without printing or committing them:

```powershell
docker compose exec db createdb -U postgres inquery_benchmark_phase2a
$env:ADMIN_DATABASE_URL = "postgresql+psycopg://<admin-user>:<password>@localhost:5433/inquery_benchmark_phase2a"
python -m scripts.seed
docker compose exec db psql -U postgres -d postgres -c "GRANT CONNECT ON DATABASE inquery_benchmark_phase2a TO readonly_user"
$env:BENCHMARK_DATABASE_URL = "postgresql+psycopg://readonly_user:<password>@localhost:5433/inquery_benchmark_phase2a"
python -m eval.benchmark --mode offline
```

The seed script is not invoked automatically by the benchmark. It is destructive to its configured target and
must never be pointed at `retail`, an existing development database, or an existing test database. The dedicated
benchmark name is intentionally required even if the same PostgreSQL server hosts other project databases.

Live mode is an explicit opt-in. It runs natural-language questions through the configured provider and can
consume model quota. It uses the model/provider settings and backend-only key already configured for In-Query;
it does not load a key from the benchmark case file or report it. Run it only when you intend to make provider
requests:

```powershell
python -m eval.benchmark --mode live
```

Both modes write timestamped reports under `eval/reports/` by default. Reports include mode, UTC date, case and
category counts, metrics, per-case outcomes, and skip/failure reasons. They omit result values, generated SQL,
connection URLs, and credentials. Use `--report-dir <path>` to choose another output directory.

To add a case, assign a unique lowercase `case_id`, question, category, difficulty, expected behavior, tags, and
notes in `eval/cases.json`. Query cases require a read-only `reference_sql`. Use `expected_result` for stable
column/value/count or empty-result assertions; omit record-specific assertions when database contents are not
part of the contract. Set `ordered: true` only when row ordering is semantically required. Clarification cases
must define `expected_clarification`; add a reply and reference SQL to measure follow-up results. Reject cases
must not include SQL. Offline mode checks reference execution, not model behavior. Live result equivalence compares
columns by default, values with declared absolute numeric tolerance, and rows in order only when requested.

The deterministic metrics and live pipeline metrics are separated in each report. Offline numbers concern
reference SQL safety/execution and expectation checks. Live numbers include generation, EXPLAIN validity, safe
SQL acceptance/rejection, execution, result equivalence, clarification, empty-result behavior, and latency.
These tests do not grade answer prose, establish semantic equivalence outside the observed data, or establish
multi-user security. Live results can vary with the selected model and provider availability.

## API
`POST /chat` `{ "session_id": "<conversation UUID>", "message": "Show me the best customer from last month." }`
returns `type: "clarification" | "answer" | "error"` with `options`, `sql`, `columns`, `rows`, and `truncated`.
`GET /health` checks API process health. `DELETE /session/{id}` is retained for compatibility and does not delete durable history; use `DELETE /conversations/{id}` for that.

## Conversation persistence

Conversation storage uses the existing PostgreSQL database through SQLAlchemy and a small repository in `app/conversation_store.py`. It is intended for a trusted, single-user local or self-hosted deployment. There is no authentication or user ownership boundary; do not expose this API to an untrusted network. The API and development server bind to localhost by default. Conversation IDs are identifiers, not access controls.

The migrations add conversation storage and saved-item tables without changing the retail schema:

- `conversations`: UUID primary key, title and custom-title flag, creation/update/activity timestamps, plus clarification-round state needed to resume follow-ups.
- `conversation_messages`: UUID primary key, conversation foreign key with `ON DELETE CASCADE`, checked `user`/`assistant` role, stable per-conversation position, content, timestamp, and nullable JSONB response data. Assistant response data preserves clarification options or answer SQL, columns, rows, and truncation status.
- `chat_requests`: a per-conversation idempotency record keyed by a client request UUID, with a message digest, processing/completed/failed state, and a reference to the stored assistant response. It prevents duplicate query execution when clients retry after a lost response.
- `saved_items`: reusable natural-language query requests or explicit insight snapshots, optionally linked to a source conversation. Deleting a conversation sets the link to null and preserves the saved item.

Conversation activity pagination uses a composite `(last_activity_at, id)` index to match its descending keyset order.

The migrations are versioned and reversible at the schema level. Downgrading migrations that own saved items or conversations drops those tables and their saved contents; back up the database before downgrading. Startup does not apply migrations automatically. These migrations do not rewrite existing conversation messages or retail product, order, or payment rows.

### Migrations and development database

The Compose file maps PostgreSQL to host port `5433`. Configure both admin and read-only connection URLs in your ignored `.env` file when using that Compose port; keep credentials out of source control. For example, use the appropriate local values for `ADMIN_DATABASE_URL` and `READONLY_DATABASE_URL`, with database `retail` and host port `5433`.

```bash
pip install -r requirements-dev.txt
docker compose up -d
alembic upgrade head
uvicorn app.main:app --reload --host 127.0.0.1
```

`ADMIN_DATABASE_URL` is used by migrations and remains the compatibility fallback for runtime persistence. Set `PERSISTENCE_DATABASE_URL` to give the API a separate least-privilege runtime role; when unset, existing deployments continue to use `ADMIN_DATABASE_URL`. The persistence role needs `CONNECT` on the database, `USAGE` on the schema, and `SELECT`, `INSERT`, `UPDATE`, and `DELETE` on `conversations`, `conversation_messages`, `chat_requests`, and `saved_items` (or only the tables present/enabled for that deployment). It does not need role/database administration or access to analytical retail tables. `READONLY_DATABASE_URL` remains the separate analytical role and should have SELECT only on intended analytics tables; it should not be granted access to conversations, messages, idempotency records, or saved items.

For online Alembic commands, set `ALEMBIC_EXPECTED_DATABASE` to the exact intended database name to enable a fail-closed target check. If enabled, an empty value, invalid PostgreSQL URL, or database-name mismatch aborts before connecting/applying migrations. Leave it unset only when relying on another deployment-level target verification. The guard checks the database name without printing the URL or credentials; it does not hardcode a host, so it works across deployment environments. Offline SQL generation is not a database connection and does not perform this online target check.

The versioned migrations create `alembic_version`, `conversations`, `conversation_messages`, `chat_requests`, and `saved_items`, plus their indexes; they never run `db/schema.sql`, drop existing tables, or seed data. Apply migrations explicitly before starting the API.

### Conversation API

- `POST /conversations` creates an empty conversation and returns its summary (`201`). Optional JSON: `{ "title": "New conversation" }`.
- `GET /conversations?limit=30&cursor=...` returns a page of summaries ordered by activity descending, with ID as a deterministic tie-breaker. Page size is 1–100 (default 30); the optional `X-Next-Cursor` and `X-Has-More` response headers support loading more while preserving the legacy array response body.
- `GET /conversations/{id}` returns the full ordered transcript, including structured assistant response data.
- `PATCH /conversations/{id}` renames a conversation with `{ "title": "Quarterly revenue" }`.
- `DELETE /conversations/{id}` deletes the conversation and its messages (`204`). Unknown UUIDs return `404`; malformed UUID paths return `422`.
- `POST /chat` appends one user/assistant interaction to the existing conversation in one transaction. Clients should provide a stable `request_id` UUID and reuse it when retrying the same submission. A successful or failed request is replayed for the same ID and same message; reusing an ID with different message content returns `409`. A matching request that is still processing returns `409` and `Retry-After: 2`. Legacy clients may omit `request_id`; the server creates one per received request, so those clients do not get retry idempotency.

Example summary:

```json
{
  "id": "c6d865f8-6ce9-44a8-94d0-e29d2e8bbf7d",
  "title": "Show completed revenue this month.",
  "created_at": "2026-12-09T10:00:00Z",
  "updated_at": "2026-12-09T10:02:00Z",
  "last_activity_at": "2026-12-09T10:02:00Z"
}
```

Example create request and chat response:

```http
POST /conversations
Content-Type: application/json

{}
```

```json
{"id":"c6d865f8-6ce9-44a8-94d0-e29d2e8bbf7d","title":"New conversation","created_at":"2026-12-09T10:00:00Z","updated_at":"2026-12-09T10:00:00Z","last_activity_at":"2026-12-09T10:00:00Z"}
```

```http
POST /chat
Content-Type: application/json

{"session_id":"c6d865f8-6ce9-44a8-94d0-e29d2e8bbf7d","message":"Show completed revenue this month."}
```

Preferred retry-safe request:

```json
{"session_id":"c6d865f8-6ce9-44a8-94d0-e29d2e8bbf7d","message":"Show completed revenue this month.","request_id":"87a6c6c4-24d2-413a-ad8d-4bd7f1aa47cc"}
```

```json
{"type":"answer","message":"Revenue was 42.","options":[],"sql":"SELECT ...","columns":["revenue"],"rows":[[42]],"truncated":false}
```

Prompt context is reconstructed from the stored conversation after every request and limited to the latest 10 messages (20 stored records are loaded as a safety bound). Clarification question/options and round count persist across browser refreshes and backend restarts. Query results are stored because they are part of the transcript. Avoid putting secrets or highly sensitive data in prompts; this single-user deployment does not provide access control or per-user retention policies.

Each conversation allows one active chat request at a time. If a client receives a processing response, it should wait for `Retry-After` and retry with the same request ID. A request recorded as failed is replayed as the same failure; use a new request ID only when the user explicitly starts a fresh attempt. If the database is unavailable while recording the outcome, a processing marker may remain and requires operator review; the application does not automatically re-execute an ambiguous request.

## Saved queries and insights

Saved queries and saved insights are separate item kinds stored in PostgreSQL's `saved_items` table. A saved
query retains its title, notes, originating question, optional clarified standalone wording, optional conversation
link, and generated SQL for provenance. Its SQL is never executed from storage: choosing **Run again** creates a
fresh conversation and submits the clarified wording when available, otherwise the original question, through the
existing `/chat` pipeline with a new request ID. The original wording stays visible for context. Current schema discovery,
clarification, analytical reasoning, read-only validation, and execution safeguards therefore apply. A rerun does
not carry forward prior clarification answers.

A saved insight is an explicit snapshot of an executed answer, including its explanation, columns, returned rows,
SQL, generation timestamp, and truncation flag. It is not refreshed when database contents change. Only the rows
already returned under `MAX_ROWS` are stored. Truncated snapshots are labeled partial in the UI and in exports.
Saved item lists return summaries; opening an insight loads its snapshot separately to avoid transferring every
saved result at once.

The additive migration `20261209_03` creates `saved_items`, references `conversations(id)` with `ON DELETE SET NULL`,
and adds an update-order index and kind constraint. It does not recreate schemas, seed tables, or touch retail data.
Apply it explicitly in the existing backend setup after reviewing migration state:

```powershell
alembic current
alembic upgrade head
```

API endpoints:

- `GET /saved-items?kind=query|insight` lists up to 500 saved item summaries.
- `POST /saved-items` creates an item. A `query` requires its question and may include its reference SQL. An
  `insight` additionally requires a `snapshot` whose type is `answer`.
- `GET /saved-items/{id}` opens the saved item, including its snapshot when it is an insight.
- `PATCH /saved-items/{id}` updates `{ "title": "...", "description": "..." }`.
- `DELETE /saved-items/{id}` removes the item and returns `204`.

Example reusable query request:

```json
{
  "kind": "query",
  "title": "Monthly revenue",
  "description": "Use for the finance review",
  "question": "Show completed revenue by month",
  "conversation_id": "c6d865f8-6ce9-44a8-94d0-e29d2e8bbf7d",
  "sql": "SELECT ..."
}
```

Example insight snapshot fields:

```json
{
  "kind": "insight",
  "title": "Revenue at query time",
  "question": "Show completed revenue by month",
  "snapshot_generated_at": "2026-12-09T10:00:00Z",
  "snapshot": {
    "type": "answer",
    "message": "Revenue was returned by month.",
    "options": [],
    "sql": "SELECT ...",
    "columns": ["month", "revenue"],
    "rows": [["2026-11", 42.0]],
    "truncated": false
  }
}
```

Result actions export the returned table as CSV or structured JSON. CSV includes a metadata preamble with the
question, result generation time, SQL, and completeness flag, and prefixes formula-like text cells to reduce spreadsheet
formula injection risk. JSON includes the returned rows and explicit completeness metadata. Export filenames are
sanitized; a row-limited result receives a `-partial` filename suffix. Exports contain only response rows, never
connection details, API credentials, internal prompts, or data PostgreSQL did not return.

Saved data follows the same trusted, single-user local/self-hosted assumption as conversation storage. There is
no authentication, owner ID, or per-user authorization boundary. Do not expose the API to an untrusted network.
The `saved_items` table is excluded from schema introspection by default. Deleting an originating conversation
leaves saved items intact and clears their optional conversation link.

### Testing

Unit tests run with `pytest -q`. PostgreSQL integration tests run only when `INQUERY_TEST_DATABASE_URL` points to a dedicated database whose name contains `test`; tests refuse database names containing `retail`. Create a separate test database and run the suite with that URL; the fixture applies the Alembic migration, for example:

```bash
docker compose exec db createdb -U postgres inquery_test
INQUERY_TEST_DATABASE_URL="postgresql+psycopg://postgres:postgres@localhost:5433/inquery_test" pytest -q
```

Never point this variable at `retail` or another development/customer database. API tests use Starlette's `TestClient` (`httpx2` is in `requirements-dev.txt`). Frontend tests run with `cd frontend && npm test`.

## Security guardrails
1. App connects as `readonly_user` (SELECT only, `default_transaction_read_only=on`).
2. Keyword/function filter, single-statement and SELECT/WITH-only checks (`app/sql_safety.py`).
3. `EXPLAIN` dry run with up to 2 automatic repair attempts.
4. Row cap (`MAX_ROWS`) enforced by wrapping/limiting queries; `statement_timeout` guards runaway queries.

## PostgreSQL schema intelligence

The chat pipeline discovers database structure lazily through SQLAlchemy's PostgreSQL inspector, using the same
`READONLY_DATABASE_URL` engine used for `EXPLAIN` and query execution. Discovery reads catalog metadata only; it
does not select customer, order, payment, or other table rows and requires no administrator connection. The URL
is checked for the PostgreSQL dialect when the query executor is constructed. Credentials and driver exception
details are not returned to clients.

By default only `public` is included. PostgreSQL system schemas (`pg_*`, including `pg_catalog`) and
`information_schema` are always excluded, and the
conversation and saved-item tables plus `alembic_version` are excluded by default. Configure inclusion and exclusion with
`SCHEMA_INCLUDE_SCHEMAS`, `SCHEMA_EXCLUDE_SCHEMAS`, and `SCHEMA_EXCLUDE_TABLES` (comma-separated names; use `*`
to include every non-system schema). Metadata includes table/column names, PostgreSQL types, nullability, catalog
comments where available, primary and foreign keys, unique constraints, and indexes. Schemas or tables the read-only role cannot inspect are skipped
with sanitized notes; no relationship is assumed unless PostgreSQL metadata verifies it.

For each question the application deterministically matches normalized question words and configured terms to
table and column names/descriptions. It retains shortest verified foreign-key paths between relevant tables and
includes the key columns needed to join them. If no relevant object can be selected confidently, it uses all
accessible configured tables as a safe fallback. This selector is heuristic; it does not use embeddings or an LLM.

The existing retail business rules remain active under `SCHEMA_SEMANTIC_PROFILE=retail` only when the expected
retail columns and foreign keys are verified. Set the profile to `none` for another database unless you explicitly
configure semantics. Schema metadata alone never establishes business meaning. Optional JSON environment settings
are:

- `SCHEMA_TABLE_DESCRIPTIONS_JSON`: object mapping `schema.table` or `table` to a description.
- `SCHEMA_COLUMN_DESCRIPTIONS_JSON`: object mapping `schema.table.column` or `table.column` to a description.
- `SCHEMA_BUSINESS_TERMINOLOGY_JSON`: object mapping a phrase to one or more verified column references. For
  example, `{"net sales":["public.invoice_items.net_amount"]}`.
- `SCHEMA_BUSINESS_DEFINITIONS_JSON`: object mapping a phrase to an explicitly configured business definition.

PowerShell example (set values in the backend process environment; do not commit credentials):

```powershell
$env:SCHEMA_INCLUDE_SCHEMAS = "public,reporting"
$env:SCHEMA_EXCLUDE_TABLES = "alembic_version,conversations,conversation_messages,chat_requests,saved_items"
$env:SCHEMA_SEMANTIC_PROFILE = "none"
$env:SCHEMA_TABLE_DESCRIPTIONS_JSON = '{"reporting.invoice_items":"Invoice line items."}'
$env:SCHEMA_COLUMN_DESCRIPTIONS_JSON = '{"reporting.invoice_items.net_amount":"Net amount in the invoice currency."}'
$env:SCHEMA_BUSINESS_TERMINOLOGY_JSON = '{"net sales":["reporting.invoice_items.net_amount"]}'
$env:SCHEMA_BUSINESS_DEFINITIONS_JSON = '{"net sales":"Sum of net_amount for posted invoices."}'
uvicorn app.main:app --reload --host 127.0.0.1
```

Metadata is cached per application process for `SCHEMA_CACHE_TTL_SECONDS` (default 300). After expiry, the next
chat request refreshes it. A failed refresh returns the previous snapshot marked stale and sends that warning into
the prompt; an initial discovery failure stops the chat request. Every generated query still passes the existing
safety validator and PostgreSQL `EXPLAIN`. A process restart clears the cache. With multiple Uvicorn workers each
worker has its own cache and refreshes independently. The service exposes an internal `refresh()` method, but no
HTTP schema or refresh endpoint is provided because this application does not yet authenticate callers; schema
metadata can itself reveal database structure.

Only PostgreSQL is supported. The introspection account needs ordinary access to the configured schemas and their
catalog metadata; inaccessible schemas are skipped. There is no arbitrary user-supplied database URL or
multi-connection management in this phase. For a non-retail database, configure descriptions and business
definitions explicitly, then verify behavior against a dedicated database before deployment.

## Design notes / extension points
- Analytical requests receive a deterministic intent checklist (lookup, aggregation, comparison, trend, ranking,
  segmentation, distribution, outlier, or multi-step) before the existing SQL-generation stage. This is heuristic
  prompt context only; it neither rewrites the question nor executes a plan. Verified table and date-column
  candidates come from the PostgreSQL schema context. For recognized current-period comparisons, the plan supplies
  half-open current-to-date and aligned prior-period boundaries; a comparison is withheld when equal-length windows
  cannot be formed. No fiscal calendar or missing periods are inferred.
- Analytical synthesis includes deterministic facts computed from all returned rows. For period-labeled values it
  separates absolute change, percentage change, and percentage-point difference, and leaves percentage change
  undefined when the prior value is zero. Trend summaries require at least three distinct dated observations for
  one numeric series; otherwise a deterministic insufficient-data response is returned. These facts are descriptive
  only and do not establish causation or statistical significance.
- Clarification is capped at `MAX_CLARIFICATION_ROUNDS` (default 2), after which the engine proceeds with stated
  assumptions rather than interrogating the user forever.
- Repeated clarification questions are suppressed; when the same detail remains unresolved, the assistant asks the
  user to restate it instead of silently picking a business definition. Requests outside read-only analytics or
  unsupported by the schema are returned as an error and do not proceed to SQL generation.
- Conversation turns and clarification state are stored in PostgreSQL; each prompt uses only the latest 10 messages.
  Prior answer context includes the resolved question and result column/count metadata, not old SQL for reuse.
- SQL repair is limited to a small set of PostgreSQL syntax/schema SQLSTATEs. Connection, permission, and timeout
  failures are not retried as model-generation problems. Repair prompts receive a sanitized error category, while
  every candidate SQL still passes `prepare()` and `EXPLAIN` before execution.
- Result summaries receive labeled values for at most 20 returned rows and are instructed not to infer causes or
  values beyond those rows. LLM-written prose is still not formally proven to be factually correct.
- Add new business definitions in `app/semantic_layer.py`: that is the main lever for accuracy.
