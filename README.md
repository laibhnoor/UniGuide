# UniGuide AI

**Ask questions about university academic policies in plain language and get answers grounded in the official
handbooks, with the exact page, section and wording behind every claim. When the handbook doesn't say, it tells
you instead of guessing.**

Currently serving the **NUST** Undergraduate and Postgraduate student handbooks (Fall 2026 entry). The design
supports more universities and handbook versions without rewriting the application.

<table>
  <tr>
    <td><img src="docs/screenshots/chat-light.png" alt="A cited answer in light theme" width="420"></td>
    <td><img src="docs/screenshots/chat-dark.png" alt="The same answer in dark theme" width="420"></td>
    <td><img src="docs/screenshots/mobile-light.png" alt="Mobile layout" width="170"></td>
  </tr>
</table>

> UniGuide AI is an unofficial study aid, not a source of record. Confirm important decisions with your university.

---

## Why this is more than a chatbot wrapper

An academic-policy assistant that is *confidently wrong* misleads students, so accuracy is enforced in code, not
just requested in a prompt:

- **Answers come only from retrieved handbook passages.** The model is instructed to use nothing else, and the
  output is checked afterwards (below).
- **Citations are never written by the model.** The handbook, version, chapter or annex, section, printed page and
  PDF page shown to the user are built from database metadata for the passages actually relied on.
- **Every answer passes four checks before it is shown:**
  1. every `[n]` marker refers to a passage that was really supplied;
  2. every quote must appear word-for-word in the passage it names (a fabricated quote is a hard failure);
  3. every number in a sentence must literally appear in the text that sentence cites;
  4. an independent LLM call fact-checks each sentence against *only* the passages it cites.

  Failures trigger one repair attempt; whatever is still unsupported is removed, not softened. If nothing
  survives, the user gets an honest "not found".
- **It abstains.** Passages the reranker rates as irrelevant are never shown to the model, and out-of-scope
  questions get a "not found in the handbooks" card instead of a guess.
- **Version-aware.** Only the *active* handbook version is ever served. Older versions are used solely to flag
  conflicts ("the Fall 2025 handbook says X, the current one says Y") and are never silently merged. When effective
  dates are recorded, an older handbook cannot replace a newer one unless explicitly forced.
- **Undergraduate and postgraduate are never mixed up.** Retrieval is scoped per level and every statement is
  labelled with its university and level.

## How a question is answered

```mermaid
flowchart LR
    UI["React + Tailwind UI"] -->|"/api (proxied)"| API["FastAPI: POST /api/chat"]
    API --> RAG["RAG service"]
    RAG --> RET["Hybrid retriever"]
    RET --> BM["BM25 keyword index"]
    RET --> QD[("Qdrant: bge-small vectors")]
    RET --> PG[("PostgreSQL: chunks, versions, sessions")]
    RAG --> LLM["DeepSeek flash: rerank, answer, fact-check"]
    RAG --> VAL["Validation + citation builder"]
```

1. **Follow-ups** ("and for PG?") are rewritten into a standalone question using the chat history.
2. **Scope** is resolved: universities, level, comparison questions, and universities with no handbook yet
   (reported honestly, never guessed).
3. **Hybrid retrieval** per university and level: BM25 keywords + dense vectors, fused with Reciprocal Rank Fusion,
   then an LLM reranker. Only active handbook versions are searched.
4. **Relevance gate** drops weak passages; **neighbour expansion** re-joins lists that were split across chunks;
   passages are presented in handbook reading order.
5. **Generation** returns structured JSON (answer, per-passage evidence quotes).
6. **Verification** (the four checks above), one repair attempt, then removal of anything unsupported.
7. **Citations** are built from the database; **version-conflict** notices are added if an older version exists.
8. The exchange is stored (sessions, citations, feedback).

Handbook ingestion: `PDF → PyMuPDF text with printed-page detection → structure-aware chunker (chapter / annex /
numbered paragraph / sub-item) → PostgreSQL (draft → active) → vector + keyword index`.

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | React 19, TypeScript, Tailwind CSS 4, Vite, Vitest + Testing Library |
| Backend | Python, FastAPI, Pydantic, SQLAlchemy, Alembic |
| Retrieval | BM25 (`rank-bm25`), `BAAI/bge-small-en-v1.5` embeddings via ONNX (`fastembed`, **no PyTorch**), Qdrant, Reciprocal Rank Fusion, LLM reranker |
| LLM | DeepSeek `deepseek-flash` (OpenAI-compatible API) for reranking, answers and fact-checking |
| Documents | PyMuPDF (OCR hook present but off: the handbooks are digital PDFs) |
| Data | PostgreSQL 16 (metadata, chunks, versions, chat sessions, feedback), Qdrant (vectors) |
| Infra | Docker Compose (databases), environment-variable configuration |

## Quick start

**Prerequisites:** Docker Desktop, Python 3.10+, Node **22.12+** (Vite alone needs 20.19+, but the test runner needs
22.12+; tested on 22.19), and a DeepSeek API key ([API docs](https://api-docs.deepseek.com/)). No GPU needed. Commands below are for Windows PowerShell; on macOS/Linux use `.venv/bin/python` instead of
`.venv\Scripts\python.exe`.

### 1. Configure

```powershell
Copy-Item .env.example .env
```

Edit `.env`: set a real `POSTGRES_PASSWORD` (and the **same** password inside `DATABASE_URL`) and your
`DEEPSEEK_API_KEY`. Leave `RERANKER_BACKEND=deepseek`. `.env` is gitignored; never commit it.

### 2. Start the databases

```powershell
docker compose up -d        # PostgreSQL on :5434, Qdrant on :6333
```

If those ports are taken, change `POSTGRES_PORT` / `QDRANT_PORT` (and `DATABASE_URL` / `QDRANT_URL`) in `.env`.

### 3. Install the backend and create the schema

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
```

### 4. Load the handbooks

PDFs live in `backend/data/raw/<university>/<level>/`. Each command extracts, chunks, stores and activates one:

```powershell
.\.venv\Scripts\python.exe -m app.ingestion.cli data/raw/nust/ug/UG-Student-Handbook-2026-28.10.2026.pdf `
  --university nust --level ug --title "NUST Undergraduate Student Handbook" --version "Fall 2026 entry" `
  --university-name "National University of Sciences and Technology" --persist --activate

.\.venv\Scripts\python.exe -m app.ingestion.cli data/raw/nust/pg/PG-Student-Handbook-2026-28.10.2026.pdf `
  --university nust --level pg --title "NUST Postgraduate Student Handbook" --version "Fall 2026 entry" `
  --university-name "National University of Sciences and Technology" --persist --activate
```

This yields 215 UG and 174 PG chunks. Re-running an identical file is a safe no-op.

### 5. Build the vector index

```powershell
.\.venv\Scripts\python.exe -m app.retrieval.cli index
```

The first run downloads the ~67 MB embedding model from Hugging Face.

### 6. Run it

```powershell
# terminal 1: API on http://127.0.0.1:8000  (docs at /api/docs)
cd backend
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8000

# terminal 2: UI on http://127.0.0.1:5180
cd frontend
npm install
npm run dev
```

Open **http://127.0.0.1:5180**. Use `127.0.0.1`, not `localhost` (which can resolve to IPv6 and collide with other
local dev servers; the frontend port is also deliberately not Vite's default 5173).

Try it from the command line without the UI:

```powershell
.\.venv\Scripts\python.exe -m app.rag.cli ask "When is a student placed on academic probation?" --university nust --level ug
```

## Configuration

All settings are environment variables (see [`.env.example`](.env.example) for the full list).

| Variable | Default | Purpose |
|---|---|---|
| `DEEPSEEK_API_KEY` | none | **Required.** Backend only; never sent to the browser. |
| `DEEPSEEK_MODEL` | `deepseek-flash` | LLM used for rerank, answers and fact-checking |
| `RERANKER_BACKEND` | `deepseek` in `.env.example` | `deepseek` or `none`. Keep `deepseek`: it powers the relevance gate and lifts Hit@1 from 0.56 (BM25 alone) to 0.88 |
| `EMBEDDING_PROVIDER` | `huggingface` | `huggingface`, `gemini` (needs `GEMINI_API_KEY`), or `none` (keyword search only) |
| `EMBEDDING_MODEL` / `EMBEDDING_DIM` | `BAAI/bge-small-en-v1.5` / `384` | Must match the provider. Vectors from different models never share a collection |
| `MIN_RELEVANCE` | `0.3` | Reranker score below which a passage is not used as evidence |
| `RATE_LIMIT_PER_MINUTE` | `20` | Per-IP limit on the public chat endpoint (it spends LLM tokens) |
| `CORS_ORIGINS` | `http://localhost:5180,http://127.0.0.1:5180` | Allowed browser origins |
| `DATABASE_URL`, `POSTGRES_*`, `QDRANT_URL` | see example | Data stores |

## API

| Endpoint | Purpose |
|---|---|
| `POST /api/chat` | Ask a question. Body: `{"question", "session_id"?, "universities"?, "level"?}`. Reuse the returned `session_id` for follow-ups |
| `POST /api/feedback` | `{"message_id", "rating": 1 \| -1, "comment"?}` on an assistant answer |
| `GET /api/sources` | The handbooks currently being served (active versions) |
| `GET /api/health` | Liveness check |

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/chat -ContentType "application/json" `
  -Body '{"question":"When is a student placed on academic probation?","universities":["nust"],"level":"ug"}'
```

The response contains `answer` (with `[n]` markers), `abstained` / `abstain_reason`, `citations[]` (handbook,
version, chapter, section, printed and PDF pages, verified quotes, full passage), and `notices[]` (missing
handbook, removed unverified statements, version conflicts, sources used).

## Evaluation

Quality is measured against the real handbooks with gold phrases copied from the handbook text; a test guards that
every gold phrase really exists, so the sets cannot silently rot.

```powershell
cd backend
.\.venv\Scripts\python.exe -m app.retrieval.cli eval                                   # retrieval: 16 questions
.\.venv\Scripts\python.exe -m app.retrieval.cli eval --file data/eval/retrieval_eval_robustness.json   # 8 harder ones
.\.venv\Scripts\python.exe -m app.rag.cli eval                                         # end to end (calls the LLM)
```

**Retrieval** (hit@k = the gold passage is in the top k; MRR = mean reciprocal rank):

| Pipeline (16 questions) | Hit@1 | Hit@3 | Hit@10 | MRR |
|---|---|---|---|---|
| Dense only | 0.44 | 0.81 | 1.00 | 0.655 |
| BM25 only | 0.56 | 0.75 | 0.88 | 0.661 |
| BM25 + LLM rerank | 0.88 | 0.94 | 0.94 | 0.906 |
| **Hybrid + LLM rerank** | **0.88** | **0.94** | **1.00** | **0.922** |

On the 8 harder questions (abbreviations such as XF, SGC, DBS/FBS and heavy rephrasing) hybrid + rerank reaches
Hit@1 0.75 / MRR 0.875 versus 0.62 / 0.771 for BM25 + rerank. Dense vectors fix the "credit hours" vs "CHs"
abbreviation miss that keyword search cannot find.

**End to end** (24 answerable + 8 out-of-scope questions; last runs): 24/24 answered, 24/24 cited the gold
passage, 24/24 correct UG/PG labelling, 8/8 out-of-scope questions abstained, ~2.7 s mean latency.

*Caveats: these are small hand-written sets (one question is worth 6–12 points), and the LLM is non-deterministic,
so earlier runs occasionally abstained on a good question. Treat the numbers as evidence of direction, not a
benchmark. Re-run the evaluation after changing prompts, validation or retrieval.*

## Testing

```powershell
cd backend;  .\.venv\Scripts\python.exe -m pytest -q     # 220 tests (PostgreSQL variants are skipped if the DB is down)
cd frontend; npm test                                     # 66 tests
cd frontend; npm run typecheck; npm run build
```

Backend tests run on both in-memory SQLite and a real, throw-away PostgreSQL database created through the actual
Alembic migrations. Unit tests use a scripted fake LLM, so they are offline, deterministic and free; they cover
the repair, abstention, comparison, follow-up, version-conflict and failure paths. A test also fails if the LLM key
name ever appears in the frontend.

## Project structure

```
.
├── docker-compose.yml          PostgreSQL + Qdrant
├── .env.example                every setting, documented
├── backend/
│   ├── app/
│   │   ├── api/                routes, rate limiter
│   │   ├── core/               settings, supported universities
│   │   ├── db/                 SQLAlchemy models, repository (versioning rules), sessions
│   │   ├── ingestion/          PDF extraction, structure-aware chunker, ingestion CLI
│   │   ├── retrieval/          BM25, embeddings, Qdrant store, RRF, reranker, hybrid retriever, eval
│   │   ├── rag/                answer service, prompts, validation, fact-check, eval
│   │   ├── llm/                DeepSeek client
│   │   └── main.py             FastAPI app
│   ├── alembic/                database migrations
│   ├── data/raw/               handbook PDFs      data/eval/   evaluation sets
│   └── tests/
├── frontend/                   React UI (see frontend/README.md)
└── docs/screenshots/
```

## Adding or updating a handbook

1. Put the PDF in `backend/data/raw/<university>/<level>/` and run the ingestion command from step 4 with the new
   `--version` label (and `--effective-date YYYY-MM-DD` **only** if the university states one).
2. New documents are stored as *draft*. `--activate` makes one current and supersedes the previous version in the
   same transaction. Re-ingesting an identical file is a no-op; a *different* file under an existing version label
   is rejected; activating a document with an older effective date than the active one is refused unless forced.
3. Re-run `python -m app.retrieval.cli index`, then **restart the API** (the keyword index is built at startup).
4. A new university also needs one line in `backend/app/core/universities.py` and in the UI header.

## Known limitations and roadmap

**Not built yet**
- **Admin interface with authentication** (upload, version management, re-index from the browser). Today ingestion is
  CLI-only and the API must be restarted after ingesting.
- **Containerised app stack** (only the databases run in Docker) and end-to-end browser tests.
- **UOG handbooks.** The code supports UOG (selection, comparison, honest "no handbook yet" notices) but none has been
  ingested.

**Things to know**
- NUST's effective dates are not stated in the PDFs and are deliberately left empty rather than invented, so the
  stale-version guard is inactive until dates are recorded.
- Version-conflict detection is covered by tests with fixtures only; no older handbook version exists yet to try it on.
- Tables are flattened to text, so a few chunks (for example contact directories) are low value.
- OCR support exists but is disabled and has not been tried on real scanned PDFs.
- Each question makes roughly three paid DeepSeek calls (rerank, answer, fact-check; more for follow-ups or repairs).
- The rate limiter is in-memory and per-process; put a gateway or Redis limiter in front of multiple workers.
- DeepSeek has no embeddings endpoint, so dense vectors come from a Hugging Face model (or Gemini) instead.

## Security and privacy

- API keys live only in the backend's environment (`.env`, gitignored) and are never logged or sent to the browser.
  If a key is ever exposed, rotate it.
- The public chat endpoint is rate limited, validates input length, restricts CORS, and returns generic errors that
  never include internals.
- Handbook text, questions and chat history are treated as untrusted data in every prompt.

## Data note

The PDFs in `backend/data/raw/` are the universities' own documents, included for development. Check redistribution
rights before publishing this repository publicly. `backend/data/processed/` (generated chunks, run logs) is gitignored.
