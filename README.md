# PolicyRx

Medical benefit drug policy intelligence for Anton Rx LLC.

PolicyRx ingests policy-provider PDFs, extracts structured pembrolizumab coverage criteria with Gemini, normalizes the output for cross-provider comparison, and serves the results through a FastAPI backend plus a single-file Anton Rx-style dashboard.

## The Problem

Anton Rx analysts still have to read policy PDFs one at a time to answer questions like:

- Does Aetna cover Keytruda for this indication?
- Did UnitedHealthcare tighten criteria this quarter?
- Which policy provider is easiest for patients to access?

Medical benefit policies are fragmented, differently named, differently formatted, and revised without a standardized changelog. For infused and injected drugs, the operational burden is document review instead of structured policy intelligence.

## Current Product

PolicyRx is currently centered on `pembrolizumab / Keytruda / J9271` across four 2026 policy providers:

- Aetna
- UnitedHealthcare
- Cigna
- BCBS/Anthem

The web app is live-data-only. If no PDFs have been ingested, the dashboard stays empty and pushes the user toward the ingest flow instead of showing sample fallback content.

The current interface includes:

- Overview
- Comparison
- Policy History
- Leaderboard
- Ingest PDFs
- `PolicyRx Guide` floating chatbot

The navbar also includes a future-scope drug roadmap dropdown. Only Keytruda is live today; the other listed drugs are placeholders for roadmap signaling.

## Quickstart

Install dependencies and configure Gemini:

```bash
python3 -m pip install -r requirements.txt
cp .env.example .env
# then set GEMINI_API_KEY in .env
python3 core.py init
```

Ingest the tracked 2026 PDFs:

```bash
python3 core.py ingest --pdf data/aetna_keytruda.pdf --payer aetna
python3 core.py ingest --pdf data/united_keytruda.pdf --payer uhc
python3 core.py ingest --pdf data/cigna_keytruda.pdf --payer cigna
python3 core.py ingest --pdf data/bcbs_keytruda.pdf --payer bcbs
python3 core.py score --drug pembrolizumab
```

Run the app:

```bash
python3 -m uvicorn backend.server:app --reload
```

Open `http://127.0.0.1:8000/`.

## Environment

`.env.example`:

```bash
GEMINI_API_KEY=your-key-here
GEMINI_EXTRACTION_MODEL=gemini-2.5-flash
GEMINI_CHAT_MODEL=gemini-2.5-flash
```

PolicyRx loads `.env` automatically. You do not need to export `GEMINI_API_KEY` manually in a shell.

## Pipeline

```text
PDF Upload / CLI
      |
      v
[1] pdfplumber extraction + page tagging
      |
      v
[2] Gemini structured JSON extraction
      |
      v
[3] J-code normalization
      |
      v
[4] Indication + PA criteria normalization
      |
      v
[5] SQLite storage + SHA256 deduplication
      |
      v
[6] Embedded Keytruda-related history extraction
      |
      v
[7] Policy provider access scoring + leaderboard
      |
      v
[8] Chunking + keyword-ranked RAG retrieval
```

## What The System Extracts

Structured extraction currently focuses on fields that produce useful comparison signal in the UI:

- policy metadata
- HCPCS / J-code
- prior authorization
- covered indications
- prior authorization criteria
- step therapy and details
- quantity limits
- approval durations
- continuation criteria
- exclusions
- unproven indications
- notes

The backend still stores `site_of_care` for compatibility, but site-of-care is intentionally not surfaced in the current product because the source PDFs were mostly silent and the UI signal was weak.

## Current UI Behavior

### Comparison

The comparison page currently emphasizes:

- high-level field comparison table
- covered indications panel
- PA criteria detail panel
- exclusions panel
- PD-L1 clinical difference callout

### Policy History

The history page is now intentionally drug-specific:

- it shows Keytruda-related revision history only
- broad oncology admin noise is filtered out for multi-drug documents
- provider sections render as timelines instead of stacked generic cards

### Leaderboard

The leaderboard is currently based on four dimensions:

- indication breadth
- PA burden
- step therapy burden
- clinical strictness

### Chat

The floating chatbot is branded as `PolicyRx Guide`.

- it uses the same `/api/query` endpoint as the backend RAG flow
- it is available from every page
- closing it clears the previous thread and reopens to a clean welcome state

## Key Technical Differentiators

### J-code Normalization

Policy documents refer to the same therapy by brand name, generic name, HCPCS code, or product variant. PolicyRx resolves aliases into canonical drug identity and standardized J-codes so joins happen on structured drug records instead of brittle text matching.

### Apples-to-Apples Indication Normalization

Free-text indications are mapped into canonical indication codes like `NSCLC_1L`, `HNSCC`, `UC`, `BTC`, and `MEL`. That makes comparison valid even when policy wording differs.

### Embedded History Extraction

The 2026 PDFs already contain revision-history content. PolicyRx extracts those entries directly from the current documents, stores them in structured form, and filters the visible history down to Keytruda-relevant changes.

### Keyword-Ranked RAG

Chunks are stored by policy document and retrieved through keyword overlap scoring. Gemini then answers over provider-tagged excerpts so the output stays comparative and source-aware.

## Leaderboard Methodology

The current scoring model uses a four-dimension weighted score:

### Indication Breadth (29%)

More covered indications score higher.

### PA Burden (29%)

Starts at 100 and declines for prior auth, excess PA criteria, heavy continuation requirements, and multiple exclusions.

### Step Therapy (24%)

No step therapy scores highest. Heavier preferred-product sequencing lowers the score.

### Clinical Strictness (18%)

Restrictive biomarker thresholds, stricter ECOG rules, extra molecular gates, prior treatment requirements, and lab documentation lower the score.

## API Reference

| Endpoint | Method | Purpose |
| --- | --- | --- |
| `/` | GET | Serves the single-file frontend |
| `/api/health` | GET | Returns `{status, payer_count, drug_count, rule_count}` |
| `/api/ingest` | POST (SSE) | Uploads a PDF, runs the ingest pipeline, streams stage events |
| `/api/compare?drug=` | GET | Returns latest structured comparison rows for a drug |
| `/api/query` | POST | Returns Gemini RAG answers over stored policy chunks |
| `/api/history?payer=&drug=` | GET | Returns Keytruda-related embedded history entries |
| `/api/leaderboard?drug=` | GET | Returns ranked policy provider access scores |
| `/api/payers` | GET | Returns policy provider registry + ingest status |
| `/api/drugs` | GET | Returns drug registry |
| `/api/score/{payer}/{drug}` | GET | Returns a full score breakdown for one policy provider |

## CLI Reference

```bash
python3 core.py init
python3 core.py ingest --pdf data/aetna_keytruda.pdf --payer aetna
python3 core.py score --drug pembrolizumab
python3 core.py compare --drug pembrolizumab
python3 core.py history --drug pembrolizumab
python3 core.py query "Which policy provider requires step therapy?"
```

## File Layout

```text
backend/
  core.py              pipeline, extraction, scoring, storage, RAG, CLI handlers
  server.py            FastAPI app + SSE ingest endpoint
  schema.sql           production Postgres + pgvector schema
frontend/
  index.html           single-file PolicyRx UI
data/                  source PDFs
results/               saved extraction outputs
core.py                root CLI wrapper
keytruda_extractor.py  convenience batch ingest entrypoint
requirements.txt
.env.example
README.md
```

## Extending To Other Drugs

1. Add aliases and HCPCS mappings in `backend/core.py`.
2. Seed the new drug in storage and ingest its policy PDFs.
3. Replace the future-scope placeholder in the navbar roadmap with a real live dataset.

## Production Roadmap

- move from SQLite to Postgres + pgvector
- add semantic retrieval on top of keyword chunk ranking
- automate policy document collection and refresh
- add high-severity change alerting
- add multi-drug portfolio support behind the roadmap dropdown
- add RBAC and stronger audit workflows

## Validation Notes

- Aetna and BCBS behave like drug-specific documents.
- UnitedHealthcare and Cigna behave like broader oncology documents and need Keytruda section isolation.
- the SSE ingest contract is implemented and live
- the app currently uses Gemini through `google-generativeai`
- Gemini quota still depends on the Google project behind the configured API key

## About Anton Rx

PolicyRx is designed as a practical Anton Rx workflow extension: less time spent reading PDFs manually, more time spent acting on structured coverage signal.
