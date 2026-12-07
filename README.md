# Text-to-SQL System with an Intelligent Clarification Engine

Ask plain-English questions of a retail PostgreSQL database. Before any SQL is written, a **Clarification
Engine** checks whether the question is ambiguous ("best customer", "sales", "performing poorly") and asks a
targeted follow-up. SQL is generated only after intent is verified, validated, dry-run with `EXPLAIN`, and
executed over a **SELECT-only** database role.

```
User ─► Clarification Engine ──ambiguous──► follow-up question (quick-reply buttons) ─┐
              │ clear                                                                 │
              ▼                                                                       │
     Context merge (session memory) ◄─────────────────────────────────────────────────┘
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
| `app/schemas.py`, `app/clarification.py`, `app/session.py` | Stage 2 – Pydantic models, Clarification Engine, session memory |
| `app/sql_generator.py`, `app/sql_safety.py`, `app/executor.py` | Stage 3 – SQL generation, safety rails, EXPLAIN repair loop |
| `app/main.py`, `app/pipeline.py`, `app/synthesis.py`, `ui/streamlit_app.py` | Stage 4 – API, orchestration, chat UI |
| `eval/` , `tests/` | Stage 5 – benchmark (clarification precision, execution accuracy) and unit tests |

## Quick start
```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # add your GEMINI_API_KEY (or GROQ_/OPENAI_ key and set LLM_PROVIDER)

docker compose up -d            # PostgreSQL 16 on :5432
python -m scripts.seed          # creates tables, sample data, and the readonly_user role

uvicorn app.main:app --reload   # API on :8000
streamlit run ui/streamlit_app.py   # UI on :8501
```

Run the tests (no DB or API key needed): `pytest -q`
Run the benchmark (needs DB + key): `python -m eval.benchmark`

## API
`POST /chat` `{ "session_id": "abc", "message": "Show me the best customer from last month." }`
returns `type: "clarification" | "answer" | "error"` with `options`, `sql`, `columns`, `rows`.
`DELETE /session/{id}` resets memory. `GET /health`.

## Security guardrails
1. App connects as `readonly_user` (SELECT only, `default_transaction_read_only=on`).
2. Keyword/function filter, single-statement and SELECT/WITH-only checks (`app/sql_safety.py`).
3. `EXPLAIN` dry run with up to 2 automatic repair attempts.
4. Row cap (`MAX_ROWS`) enforced by wrapping/limiting queries; `statement_timeout` guards runaway queries.

## Design notes / extension points
- Clarification is capped at `MAX_CLARIFICATION_ROUNDS` (default 2), after which the engine proceeds with stated
  assumptions rather than interrogating the user forever.
- Session memory is in-process; swap `SessionStore` for Redis to scale horizontally.
- Add new business definitions in `app/semantic_layer.py`: that is the main lever for accuracy.
