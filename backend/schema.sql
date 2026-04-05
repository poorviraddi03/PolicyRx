CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE drugs (
    id              SERIAL PRIMARY KEY,
    canonical_name  TEXT NOT NULL UNIQUE,
    brand_name      TEXT,
    hcpcs_code      TEXT UNIQUE,
    drug_class      TEXT,
    aliases         TEXT[],
    created_at      TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE payers (
    id         SERIAL PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    slug       TEXT NOT NULL UNIQUE,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE TABLE policy_documents (
    id             SERIAL PRIMARY KEY,
    payer_id       INTEGER REFERENCES payers(id),
    drug_id        INTEGER REFERENCES drugs(id),
    policy_number  TEXT,
    policy_year    INTEGER DEFAULT 2026,
    effective_date DATE,
    fetched_at     TIMESTAMPTZ DEFAULT NOW(),
    raw_text       TEXT,
    pdf_filename   TEXT,
    content_hash   TEXT,
    version        INTEGER DEFAULT 1,
    is_latest      BOOLEAN DEFAULT TRUE
);

CREATE TABLE coverage_rules (
    id                              SERIAL PRIMARY KEY,
    policy_document_id              INTEGER REFERENCES policy_documents(id),
    drug_id                         INTEGER REFERENCES drugs(id),
    payer_id                        INTEGER REFERENCES payers(id),
    prior_auth_required             BOOLEAN,
    step_therapy_required           BOOLEAN,
    step_therapy_details            TEXT,
    quantity_limits                 TEXT,
    site_of_care                    JSONB,
    approval_duration_initial       TEXT,
    approval_duration_continuation  TEXT,
    covered_indications             JSONB,
    prior_auth_criteria             JSONB,
    continuation_criteria           JSONB,
    unproven_indications            JSONB,
    exclusions                      JSONB,
    normalized_indications          JSONB,
    tagged_criteria                 JSONB,
    notes                           TEXT,
    extracted_at                    TIMESTAMPTZ DEFAULT NOW(),
    extraction_model                TEXT DEFAULT 'gemini-2.5-flash'
);

CREATE TABLE policy_changes (
    id             SERIAL PRIMARY KEY,
    payer_id       INTEGER REFERENCES payers(id),
    drug_id        INTEGER REFERENCES drugs(id),
    field_changed  TEXT NOT NULL,
    old_value      JSONB,
    new_value      JSONB,
    severity       TEXT CHECK (severity IN ('HIGH','MEDIUM','LOW')),
    change_type    TEXT CHECK (change_type IN
                   ('restricted','expanded','added','admin')),
    change_summary TEXT,
    source         TEXT DEFAULT 'embedded_history',
    detected_at    TIMESTAMPTZ DEFAULT NOW(),
    old_policy_id  INTEGER REFERENCES policy_documents(id),
    new_policy_id  INTEGER REFERENCES policy_documents(id)
);

CREATE TABLE payer_scores (
    id                          SERIAL PRIMARY KEY,
    payer_id                    INTEGER REFERENCES payers(id),
    drug_id                     INTEGER REFERENCES drugs(id),
    policy_year                 INTEGER DEFAULT 2026,
    scored_at                   TIMESTAMPTZ DEFAULT NOW(),
    indication_breadth_score    NUMERIC(5,2),
    pa_burden_score             NUMERIC(5,2),
    step_therapy_score          NUMERIC(5,2),
    site_flexibility_score      NUMERIC(5,2),
    clinical_strictness_score   NUMERIC(5,2),
    overall_score               NUMERIC(5,2),
    overall_rank                INTEGER,
    total_payers_ranked         INTEGER,
    score_breakdown             JSONB
);

CREATE TABLE policy_chunks (
    id                  SERIAL PRIMARY KEY,
    policy_document_id  INTEGER REFERENCES policy_documents(id),
    payer_id            INTEGER REFERENCES payers(id),
    drug_id             INTEGER REFERENCES drugs(id),
    chunk_text          TEXT NOT NULL,
    chunk_index         INTEGER,
    embedding           vector(768)
);

CREATE INDEX ON policy_chunks
    USING ivfflat (embedding vector_cosine_ops)
    WITH (lists = 50);

CREATE TABLE audit_log (
    id          SERIAL PRIMARY KEY,
    action      TEXT NOT NULL,
    entity_type TEXT,
    entity_id   INTEGER,
    metadata    JSONB,
    created_at  TIMESTAMPTZ DEFAULT NOW()
);
