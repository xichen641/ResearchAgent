"""Xixi v1 PostgreSQL 17 physical schema (Schema v1).

Revision ID: 0001_xixi_v1_schema
Revises:
Create Date: 2026-12-31
"""

from __future__ import annotations

from alembic import op

revision = "0001_xixi_v1_schema"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA_V1_UP_SQL = """
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE research_space (
    id UUID PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    goal TEXT NOT NULL DEFAULT '',
    is_default BOOLEAN NOT NULL DEFAULT FALSE,
    revision INTEGER NOT NULL DEFAULT 1,
    records_revision BIGINT NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX idx_research_space_single_default
    ON research_space(is_default) WHERE is_default = TRUE;

CREATE TABLE workspace_view_state (
    space_id UUID PRIMARY KEY REFERENCES research_space(id) ON DELETE CASCADE,
    active_center_tab TEXT NOT NULL DEFAULT 'reader'
        CHECK (active_center_tab IN ('reader', 'experiments', 'compare', 'pending')),
    open_tabs JSONB NOT NULL DEFAULT '[]'::jsonb,
    active_document_version_id UUID NULL,
    active_pdf_page INTEGER NOT NULL DEFAULT 1 CHECK (active_pdf_page >= 1),
    active_pdf_scroll_ratio DOUBLE PRECISION NOT NULL DEFAULT 0,
    compare_baseline_run_id UUID NULL,
    compare_candidate_run_id UUID NULL,
    compare_diff_only BOOLEAN NOT NULL DEFAULT TRUE,
    active_session_id UUID NULL,
    selected_excerpt_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    selected_run_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    layout_prefs JSONB NOT NULL DEFAULT '{"leftWidth": 232, "leftCollapsed": false, "rightWidth": 368, "rightCollapsed": false}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE document (
    id UUID PRIMARY KEY,
    space_id UUID NOT NULL REFERENCES research_space(id),
    title TEXT NOT NULL,
    authors JSONB NOT NULL DEFAULT '[]'::jsonb,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'deleted')),
    current_version_id UUID NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at TIMESTAMPTZ NULL
);

CREATE TABLE document_version (
    id UUID PRIMARY KEY,
    document_id UUID NOT NULL REFERENCES document(id),
    version_number INTEGER NOT NULL CHECK (version_number >= 1),
    original_filename TEXT NOT NULL,
    sha256 CHAR(64) NOT NULL,
    blob_relpath TEXT NOT NULL,
    byte_size BIGINT NOT NULL CHECK (byte_size > 0),
    page_count INTEGER NULL CHECK (page_count IS NULL OR page_count >= 1),
    parse_status TEXT NOT NULL CHECK (
        parse_status IN (
            'pending',
            'parsing',
            'ready',
            'fallback_ready',
            'no_text_layer',
            'failed'
        )
    ),
    parser_name TEXT NOT NULL,
    parser_version TEXT NOT NULL DEFAULT '',
    pipeline_version TEXT NOT NULL DEFAULT 'xixi-doc-tree-v1',
    fallback_to_pages BOOLEAN NOT NULL DEFAULT FALSE,
    parse_quality JSONB NOT NULL DEFAULT '{}'::jsonb,
    parse_error TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (document_id, version_number)
);

ALTER TABLE document
    ADD CONSTRAINT fk_document_current_version
    FOREIGN KEY (current_version_id) REFERENCES document_version(id)
    DEFERRABLE INITIALLY DEFERRED;

CREATE INDEX idx_document_version_sha256 ON document_version(sha256);

CREATE TABLE parse_job (
    id UUID PRIMARY KEY,
    document_version_id UUID NOT NULL REFERENCES document_version(id) ON DELETE CASCADE,
    parser_id TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT 'queued',
    status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 2,
    progress_current INTEGER NOT NULL DEFAULT 0,
    progress_total INTEGER NOT NULL DEFAULT 0,
    lease_expires_at TIMESTAMPTZ NULL,
    error_code TEXT NULL,
    error_message TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at TIMESTAMPTZ NULL,
    finished_at TIMESTAMPTZ NULL
);

CREATE INDEX idx_parse_job_claimable
    ON parse_job(created_at) WHERE status = 'queued';

CREATE TABLE document_section (
    id UUID PRIMARY KEY,
    document_version_id UUID NOT NULL REFERENCES document_version(id) ON DELETE CASCADE,
    parent_id UUID NULL REFERENCES document_section(id) ON DELETE CASCADE,
    level INTEGER NOT NULL CHECK (level >= 1),
    order_index INTEGER NOT NULL,
    title TEXT NOT NULL,
    page_start INTEGER NOT NULL CHECK (page_start >= 1),
    page_end INTEGER NOT NULL CHECK (page_end >= page_start),
    UNIQUE (document_version_id, order_index)
);

CREATE TABLE document_block (
    id UUID PRIMARY KEY,
    document_version_id UUID NOT NULL REFERENCES document_version(id) ON DELETE CASCADE,
    section_id UUID NULL REFERENCES document_section(id) ON DELETE SET NULL,
    order_index INTEGER NOT NULL,
    block_type TEXT NOT NULL CHECK (
        block_type IN ('heading', 'paragraph', 'table', 'figure', 'caption', 'equation')
    ),
    label TEXT NULL,
    content_md TEXT NOT NULL,
    content_plain TEXT NOT NULL,
    table_html TEXT NULL,
    page_start INTEGER NOT NULL CHECK (page_start >= 1),
    page_end INTEGER NOT NULL CHECK (page_end >= page_start),
    bboxes JSONB NULL,
    token_estimate INTEGER NOT NULL CHECK (token_estimate >= 0),
    search_tsv TSVECTOR GENERATED ALWAYS AS (
        to_tsvector('simple', coalesce(label, '') || ' ' || content_plain)
    ) STORED,
    UNIQUE (document_version_id, order_index)
);

CREATE INDEX idx_document_block_version_page
    ON document_block(document_version_id, page_start, order_index);
CREATE INDEX idx_document_block_tsv ON document_block USING GIN (search_tsv);
CREATE INDEX idx_document_block_trgm ON document_block USING GIN (content_plain gin_trgm_ops);

CREATE TABLE embedding_space (
    id UUID PRIMARY KEY,
    model_id TEXT NOT NULL,
    dimension INTEGER NOT NULL CHECK (dimension > 0),
    is_active BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE document_block_embedding (
    block_id UUID NOT NULL REFERENCES document_block(id) ON DELETE CASCADE,
    embedding_space_id UUID NOT NULL REFERENCES embedding_space(id) ON DELETE CASCADE,
    embedding VECTOR NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (block_id, embedding_space_id)
);

CREATE TABLE paper_excerpt (
    id UUID PRIMARY KEY,
    space_id UUID NOT NULL REFERENCES research_space(id),
    document_version_id UUID NOT NULL REFERENCES document_version(id),
    block_id UUID NULL REFERENCES document_block(id) ON DELETE SET NULL,
    page_number INTEGER NOT NULL CHECK (page_number >= 1),
    rects JSONB NOT NULL,
    quote_text TEXT NOT NULL,
    normalized_quote TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE experiment (
    id UUID PRIMARY KEY,
    space_id UUID NOT NULL REFERENCES research_space(id),
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    purpose TEXT NOT NULL DEFAULT '',
    linked_version_id UUID NULL REFERENCES document_version(id),
    changed_variables JSONB NOT NULL DEFAULT '{}'::jsonb,
    controlled_conditions JSONB NOT NULL DEFAULT '{}'::jsonb,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'archived')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (space_id, code),
    UNIQUE (space_id, id)
);

CREATE TABLE experiment_run (
    id UUID PRIMARY KEY,
    experiment_id UUID NOT NULL,
    space_id UUID NOT NULL,
    run_number INTEGER NOT NULL CHECK (run_number >= 1),
    label TEXT NOT NULL DEFAULT '',
    run_status TEXT NOT NULL CHECK (
        run_status IN ('planned', 'running', 'completed', 'failed', 'aborted')
    ),
    dataset_name TEXT NULL,
    eval_split TEXT NULL,
    eval_protocol TEXT NULL,
    model_backbone TEXT NULL,
    code_version TEXT NULL,
    seed TEXT NULL,
    train_config JSONB NOT NULL DEFAULT '{}'::jsonb,
    log_ref TEXT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (experiment_id, run_number),
    UNIQUE (space_id, id),
    FOREIGN KEY (space_id, experiment_id) REFERENCES experiment(space_id, id)
);

CREATE TABLE experiment_result (
    id UUID PRIMARY KEY,
    experiment_run_id UUID NOT NULL,
    space_id UUID NOT NULL,
    metric_name TEXT NOT NULL,
    protocol_key TEXT NOT NULL DEFAULT '',
    current_revision INTEGER NOT NULL CHECK (current_revision >= 1),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (experiment_run_id, metric_name, protocol_key),
    UNIQUE (space_id, id),
    FOREIGN KEY (space_id, experiment_run_id) REFERENCES experiment_run(space_id, id)
);

CREATE TABLE experiment_result_revision (
    result_id UUID NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    space_id UUID NOT NULL,
    records_revision BIGINT NOT NULL,
    operation_id UUID NOT NULL,
    request_hash TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('create', 'correct', 'withdraw')),
    status TEXT NOT NULL CHECK (status IN ('active', 'withdrawn')),
    value_numeric NUMERIC(16, 6) NOT NULL,
    value_display TEXT NOT NULL,
    unit TEXT NOT NULL CHECK (unit IN ('percent', 'ratio', 'raw', 'ms', 'count')),
    direction TEXT NOT NULL DEFAULT 'higher_is_better' CHECK (
        direction IN ('higher_is_better', 'lower_is_better')
    ),
    information_type TEXT NOT NULL DEFAULT 'user_result' CHECK (information_type = 'user_result'),
    verification_status TEXT NOT NULL DEFAULT 'unverified' CHECK (
        verification_status IN ('unverified', 'log_attached')
    ),
    log_ref TEXT NULL,
    source_type TEXT NOT NULL CHECK (source_type IN ('workspace_ui', 'confirmed_draft')),
    source_session_id UUID NULL,
    source_message_id UUID NULL,
    source_run_id UUID NULL,
    reason TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (result_id, revision),
    UNIQUE (space_id, operation_id),
    UNIQUE (space_id, records_revision),
    FOREIGN KEY (space_id, result_id) REFERENCES experiment_result(space_id, id)
);

ALTER TABLE experiment_result
    ADD CONSTRAINT fk_experiment_result_current_rev
    FOREIGN KEY (id, current_revision) REFERENCES experiment_result_revision(result_id, revision)
    DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE research_note (
    id UUID PRIMARY KEY,
    space_id UUID NOT NULL REFERENCES research_space(id),
    kind TEXT NOT NULL CHECK (kind IN ('observation', 'hypothesis', 'conclusion', 'todo')),
    current_revision INTEGER NOT NULL CHECK (current_revision >= 1),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (space_id, id)
);

CREATE TABLE research_note_revision (
    note_id UUID NOT NULL,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    space_id UUID NOT NULL,
    records_revision BIGINT NOT NULL,
    operation_id UUID NOT NULL,
    request_hash TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('create', 'correct', 'withdraw', 'review')),
    status TEXT NOT NULL CHECK (status IN ('active', 'withdrawn')),
    information_type TEXT NOT NULL CHECK (
        information_type IN ('user_view', 'ai_inference', 'hypothesis')
    ),
    title TEXT NOT NULL,
    body_md TEXT NOT NULL,
    scope_note TEXT NOT NULL DEFAULT '',
    source_type TEXT NOT NULL CHECK (source_type IN ('workspace_ui', 'confirmed_draft')),
    source_draft_id UUID NULL,
    source_run_id UUID NULL,
    reason TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (note_id, revision),
    UNIQUE (space_id, operation_id),
    UNIQUE (space_id, records_revision),
    FOREIGN KEY (space_id, note_id) REFERENCES research_note(space_id, id)
);

ALTER TABLE research_note
    ADD CONSTRAINT fk_research_note_current_rev
    FOREIGN KEY (id, current_revision) REFERENCES research_note_revision(note_id, revision)
    DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE research_dependency_link (
    id UUID PRIMARY KEY,
    note_id UUID NOT NULL,
    note_revision INTEGER NOT NULL,
    relation TEXT NOT NULL CHECK (relation IN ('depends_on', 'mentions')),
    target_kind TEXT NOT NULL CHECK (
        target_kind IN ('experiment_result', 'research_note', 'document_block', 'paper_excerpt')
    ),
    target_id UUID NOT NULL,
    target_revision INTEGER NULL,
    document_version_id UUID NULL REFERENCES document_version(id),
    quote TEXT NULL,
    FOREIGN KEY (note_id, note_revision) REFERENCES research_note_revision(note_id, revision)
);

CREATE INDEX idx_dependency_target
    ON research_dependency_link(target_kind, target_id, target_revision);

CREATE TABLE research_draft (
    id UUID PRIMARY KEY,
    space_id UUID NOT NULL REFERENCES research_space(id),
    session_id UUID NOT NULL,
    run_id UUID NOT NULL,
    message_id UUID NOT NULL,
    draft_kind TEXT NOT NULL CHECK (draft_kind IN ('observation', 'hypothesis', 'conclusion', 'todo')),
    target_note_id UUID NULL REFERENCES research_note(id),
    expected_target_revision INTEGER NULL,
    dependency_snapshot JSONB NOT NULL DEFAULT '[]'::jsonb,
    candidate JSONB NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (
        status IN ('pending', 'confirmed', 'dismissed', 'expired')
    ),
    operation_id UUID NULL,
    receipt JSONB NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at TIMESTAMPTZ NULL,
    UNIQUE (space_id, operation_id)
);

CREATE TABLE chat_session (
    id UUID PRIMARY KEY,
    space_id UUID NOT NULL REFERENCES research_space(id),
    title TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE chat_message (
    id UUID PRIMARY KEY,
    session_id UUID NOT NULL REFERENCES chat_session(id) ON DELETE CASCADE,
    sequence INTEGER NOT NULL CHECK (sequence >= 1),
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content_text TEXT NOT NULL,
    blocks JSONB NOT NULL DEFAULT '[]'::jsonb,
    basis_refs JSONB NOT NULL DEFAULT '[]'::jsonb,
    draft_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    warnings JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (session_id, sequence)
);

CREATE TABLE chat_run (
    id UUID PRIMARY KEY,
    session_id UUID NOT NULL REFERENCES chat_session(id) ON DELETE CASCADE,
    space_id UUID NOT NULL REFERENCES research_space(id),
    client_request_id UUID NOT NULL,
    execution_mode TEXT NOT NULL DEFAULT 'client_local_codex' CHECK (
        execution_mode IN ('client_local_codex', 'server_managed')
    ),
    status TEXT NOT NULL CHECK (
        status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')
    ),
    execution_generation BIGINT NOT NULL DEFAULT 1,
    lease_expires_at TIMESTAMPTZ NULL,
    user_message_id UUID NOT NULL REFERENCES chat_message(id),
    assistant_message_id UUID NULL REFERENCES chat_message(id),
    retry_of_run_id UUID NULL REFERENCES chat_run(id),
    accepted_records_revision BIGINT NOT NULL,
    analysis_records_revision BIGINT NOT NULL,
    input_scope JSONB NOT NULL,
    route_snapshot JSONB NOT NULL,
    usage JSONB NULL,
    error_code TEXT NULL,
    error_message TEXT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    completed_at TIMESTAMPTZ NULL,
    cancelled_at TIMESTAMPTZ NULL,
    UNIQUE (session_id, client_request_id)
);

CREATE UNIQUE INDEX idx_chat_run_single_active
    ON chat_run(session_id) WHERE status IN ('queued', 'running');

CREATE TABLE chat_run_event (
    run_id UUID NOT NULL REFERENCES chat_run(id) ON DELETE CASCADE,
    sequence INTEGER NOT NULL CHECK (sequence >= 1),
    execution_generation BIGINT NOT NULL,
    event_type TEXT NOT NULL CHECK (
        event_type IN (
            'route_locked',
            'progress',
            'draft_created',
            'run_completed',
            'run_failed',
            'run_cancelled',
            'done'
        )
    ),
    payload JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, sequence)
);
"""

SCHEMA_V1_DOWN_SQL = """
DROP TABLE IF EXISTS chat_run_event CASCADE;
DROP TABLE IF EXISTS chat_run CASCADE;
DROP TABLE IF EXISTS chat_message CASCADE;
DROP TABLE IF EXISTS chat_session CASCADE;
DROP TABLE IF EXISTS research_draft CASCADE;
DROP TABLE IF EXISTS research_dependency_link CASCADE;
ALTER TABLE IF EXISTS research_note DROP CONSTRAINT IF EXISTS fk_research_note_current_rev;
DROP TABLE IF EXISTS research_note_revision CASCADE;
DROP TABLE IF EXISTS research_note CASCADE;
ALTER TABLE IF EXISTS experiment_result DROP CONSTRAINT IF EXISTS fk_experiment_result_current_rev;
DROP TABLE IF EXISTS experiment_result_revision CASCADE;
DROP TABLE IF EXISTS experiment_result CASCADE;
DROP TABLE IF EXISTS experiment_run CASCADE;
DROP TABLE IF EXISTS experiment CASCADE;
DROP TABLE IF EXISTS paper_excerpt CASCADE;
DROP TABLE IF EXISTS document_block_embedding CASCADE;
DROP TABLE IF EXISTS embedding_space CASCADE;
DROP TABLE IF EXISTS document_block CASCADE;
DROP TABLE IF EXISTS document_section CASCADE;
DROP TABLE IF EXISTS parse_job CASCADE;
ALTER TABLE IF EXISTS document DROP CONSTRAINT IF EXISTS fk_document_current_version;
DROP TABLE IF EXISTS document_version CASCADE;
DROP TABLE IF EXISTS document CASCADE;
DROP TABLE IF EXISTS workspace_view_state CASCADE;
DROP TABLE IF EXISTS research_space CASCADE;
"""


def upgrade() -> None:
    if op.get_context().as_sql:
        op.execute(SCHEMA_V1_UP_SQL)
    else:
        op.get_bind().exec_driver_sql(SCHEMA_V1_UP_SQL)


def downgrade() -> None:
    if op.get_context().as_sql:
        op.execute(SCHEMA_V1_DOWN_SQL)
    else:
        op.get_bind().exec_driver_sql(SCHEMA_V1_DOWN_SQL)
