"""Canonical context, embeddings cache, versioned chunk index (P04).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-15

- ``context_records``: canonical context, saved before any chunking. Every write path (user
  input, uploaded document, Director/Producer/Verifier results) lands here with its trust class,
  approval (draft/approved) and a version per (project, subject). Uploaded documents are
  referenced, not copied. Indexing status: pending, indexing, indexed, failed, superseded.
- ``chunk_embeddings``: embedding cache scoped to one project (never shared across users),
  keyed by (model, dimensions, chunk text hash). Unchanged chunks are never embedded twice.
- ``document_chunks``: chunks with exact offsets into the canonical text, copied trust and
  approval labels (to filter before search), and a validity range in project index versions:
  visible at version v when ``valid_from <= v`` and (``valid_to`` is null or ``> v``). Staged
  chunks (``valid_from`` null) are invisible until their whole record is published.
- ``project_memory``: the project's current index version; publishing increments it under a row
  lock, in one transaction with the chunk visibility change (atomic publish).
- ``index_versions``: history of published versions.

The embedding column has no fixed dimension: the model is not chosen yet (open decision). P05
adds a per-model HNSW index with a cast once it is.

RLS: own rows only for the runtime role. Inserts need an active project (a stale worker cannot
add rows after deletion). Deletes are limited to staged chunks and to rows of deleted projects
(purge). The relay role gets nothing.

Downgrade drops these tables and their rows (local data loss by design).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE project_memory (
            project_id uuid NOT NULL,
            owner_id uuid NOT NULL,
            index_version integer NOT NULL DEFAULT 0,
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_project_memory PRIMARY KEY (project_id),
            CONSTRAINT fk_project_memory_project FOREIGN KEY (project_id, owner_id)
                REFERENCES projects (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_project_memory_version CHECK (index_version >= 0)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE context_records (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            project_id uuid NOT NULL,
            kind text NOT NULL,
            subject_key text NOT NULL,
            version integer NOT NULL,
            trust text NOT NULL,
            approval text NOT NULL,
            approved_by text,
            operation_id uuid,
            document_id uuid,
            body text,
            facts jsonb NOT NULL DEFAULT '[]'::jsonb,
            char_count integer NOT NULL,
            content_sha256 text NOT NULL,
            index_status text NOT NULL DEFAULT 'pending',
            indexed_version integer,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_context_records PRIMARY KEY (id),
            CONSTRAINT uq_context_records_id_owner UNIQUE (id, owner_id),
            CONSTRAINT uq_context_records_subject_version UNIQUE (project_id, subject_key, version),
            CONSTRAINT uq_context_records_document UNIQUE (document_id),
            CONSTRAINT fk_context_records_project FOREIGN KEY (project_id, owner_id)
                REFERENCES projects (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT fk_context_records_document FOREIGN KEY (document_id, owner_id)
                REFERENCES documents (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_context_records_kind CHECK (kind IN (
                'user_prompt', 'user_upload', 'user_revision', 'user_preference',
                'director_plan', 'producer_scene_summary', 'producer_asset_metadata',
                'verifier_facts', 'verifier_repair_note')),
            CONSTRAINT ck_context_records_subject
                CHECK (subject_key ~ '^[a-z_]{1,32}(:[^[:space:]]{1,64})?$'),
            CONSTRAINT ck_context_records_version CHECK (version >= 1),
            CONSTRAINT ck_context_records_trust CHECK (trust IN ('user', 'agent')),
            CONSTRAINT ck_context_records_approval CHECK (
                approval IN ('draft', 'approved')
                AND (approval = 'approved') = (approved_by IS NOT NULL)
                AND (approved_by IS NULL OR approved_by IN ('owner', 'verifier'))),
            CONSTRAINT ck_context_records_source CHECK (num_nonnulls(document_id, body) = 1),
            CONSTRAINT ck_context_records_chars CHECK (
                char_count BETWEEN 1 AND 3000000
                AND (body IS NULL OR char_count = char_length(body))),
            CONSTRAINT ck_context_records_sha256 CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_context_records_facts CHECK (
                jsonb_typeof(facts) = 'array' AND octet_length(facts::text) <= 200000),
            CONSTRAINT ck_context_records_status CHECK (
                index_status IN ('pending', 'indexing', 'indexed', 'failed', 'superseded')
                AND (index_status <> 'indexed' OR indexed_version IS NOT NULL))
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_context_records_subject "
        "ON context_records (project_id, subject_key, version DESC)"
    )

    op.execute(
        """
        CREATE TABLE chunk_embeddings (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            project_id uuid NOT NULL,
            model text NOT NULL,
            dimensions integer NOT NULL,
            content_sha256 text NOT NULL,
            embedding vector NOT NULL,
            token_count integer NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_chunk_embeddings PRIMARY KEY (id),
            CONSTRAINT uq_chunk_embeddings_id_owner UNIQUE (id, owner_id),
            CONSTRAINT uq_chunk_embeddings_key
                UNIQUE (project_id, model, dimensions, content_sha256),
            CONSTRAINT fk_chunk_embeddings_project FOREIGN KEY (project_id, owner_id)
                REFERENCES projects (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_chunk_embeddings_dimensions CHECK (
                dimensions BETWEEN 8 AND 4096 AND vector_dims(embedding) = dimensions),
            CONSTRAINT ck_chunk_embeddings_model CHECK (char_length(model) BETWEEN 1 AND 100),
            CONSTRAINT ck_chunk_embeddings_sha256 CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_chunk_embeddings_tokens CHECK (token_count >= 0)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE document_chunks (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            project_id uuid NOT NULL,
            context_record_id uuid NOT NULL,
            ordinal integer NOT NULL,
            body text NOT NULL,
            char_start integer NOT NULL,
            char_end integer NOT NULL,
            token_count integer NOT NULL,
            scene_label text,
            content_sha256 text NOT NULL,
            embedding_id uuid NOT NULL,
            kind text NOT NULL,
            trust text NOT NULL,
            approval text NOT NULL,
            chunker_version text NOT NULL,
            status text NOT NULL DEFAULT 'staged',
            valid_from integer,
            valid_to integer,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_document_chunks PRIMARY KEY (id),
            CONSTRAINT uq_document_chunks_ordinal UNIQUE (context_record_id, ordinal),
            CONSTRAINT fk_document_chunks_record FOREIGN KEY (context_record_id, owner_id)
                REFERENCES context_records (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT fk_document_chunks_project FOREIGN KEY (project_id, owner_id)
                REFERENCES projects (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT fk_document_chunks_embedding FOREIGN KEY (embedding_id, owner_id)
                REFERENCES chunk_embeddings (id, owner_id),
            CONSTRAINT ck_document_chunks_offsets CHECK (
                char_start >= 0 AND char_end > char_start
                AND char_length(body) = char_end - char_start),
            CONSTRAINT ck_document_chunks_status CHECK (
                status IN ('staged', 'published')
                AND (status = 'published') = (valid_from IS NOT NULL)
                AND (valid_to IS NULL OR valid_to > valid_from)),
            CONSTRAINT ck_document_chunks_labels CHECK (
                trust IN ('user', 'agent') AND approval IN ('draft', 'approved')),
            CONSTRAINT ck_document_chunks_sha256 CHECK (content_sha256 ~ '^[0-9a-f]{64}$')
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_document_chunks_visible ON document_chunks "
        "(project_id, valid_from, valid_to) WHERE status = 'published'"
    )
    op.execute("CREATE INDEX ix_document_chunks_embedding ON document_chunks (embedding_id)")

    op.execute(
        """
        CREATE TABLE index_versions (
            project_id uuid NOT NULL,
            version integer NOT NULL,
            owner_id uuid NOT NULL,
            context_record_id uuid NOT NULL,
            chunk_count integer NOT NULL,
            embedding_model text NOT NULL,
            published_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_index_versions PRIMARY KEY (project_id, version),
            CONSTRAINT fk_index_versions_project FOREIGN KEY (project_id, owner_id)
                REFERENCES projects (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT fk_index_versions_record FOREIGN KEY (context_record_id, owner_id)
                REFERENCES context_records (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_index_versions_version CHECK (version >= 1 AND chunk_count >= 0)
        )
        """
    )

    # ---- RLS (runtime role): own rows; inserts only into active projects -----------------------
    op.execute("ALTER TABLE project_memory ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE context_records ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE chunk_embeddings ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE document_chunks ENABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE index_versions ENABLE ROW LEVEL SECURITY")

    op.execute(
        "CREATE POLICY project_memory_select_own ON project_memory FOR SELECT TO phimai_app "
        "USING (owner_id = phimai_current_user_id())"
    )
    op.execute(
        "CREATE POLICY context_records_select_own ON context_records FOR SELECT TO phimai_app "
        "USING (owner_id = phimai_current_user_id())"
    )
    op.execute(
        "CREATE POLICY chunk_embeddings_select_own ON chunk_embeddings FOR SELECT TO phimai_app "
        "USING (owner_id = phimai_current_user_id())"
    )
    op.execute(
        "CREATE POLICY document_chunks_select_own ON document_chunks FOR SELECT TO phimai_app "
        "USING (owner_id = phimai_current_user_id())"
    )
    op.execute(
        "CREATE POLICY index_versions_select_own ON index_versions FOR SELECT TO phimai_app "
        "USING (owner_id = phimai_current_user_id())"
    )

    op.execute(
        """
        CREATE POLICY project_memory_insert_own ON project_memory FOR INSERT TO phimai_app
        WITH CHECK (owner_id = phimai_current_user_id() AND EXISTS (
            SELECT 1 FROM projects p WHERE p.id = project_memory.project_id
            AND p.owner_id = project_memory.owner_id AND p.status = 'active'))
        """
    )
    op.execute(
        """
        CREATE POLICY context_records_insert_own ON context_records FOR INSERT TO phimai_app
        WITH CHECK (owner_id = phimai_current_user_id() AND EXISTS (
            SELECT 1 FROM projects p WHERE p.id = context_records.project_id
            AND p.owner_id = context_records.owner_id AND p.status = 'active'))
        """
    )
    op.execute(
        """
        CREATE POLICY chunk_embeddings_insert_own ON chunk_embeddings FOR INSERT TO phimai_app
        WITH CHECK (owner_id = phimai_current_user_id() AND EXISTS (
            SELECT 1 FROM projects p WHERE p.id = chunk_embeddings.project_id
            AND p.owner_id = chunk_embeddings.owner_id AND p.status = 'active'))
        """
    )
    op.execute(
        """
        CREATE POLICY document_chunks_insert_own ON document_chunks FOR INSERT TO phimai_app
        WITH CHECK (owner_id = phimai_current_user_id() AND status = 'staged' AND EXISTS (
            SELECT 1 FROM projects p WHERE p.id = document_chunks.project_id
            AND p.owner_id = document_chunks.owner_id AND p.status = 'active'))
        """
    )
    op.execute(
        """
        CREATE POLICY index_versions_insert_own ON index_versions FOR INSERT TO phimai_app
        WITH CHECK (owner_id = phimai_current_user_id() AND EXISTS (
            SELECT 1 FROM projects p WHERE p.id = index_versions.project_id
            AND p.owner_id = index_versions.owner_id AND p.status = 'active'))
        """
    )

    op.execute(
        "CREATE POLICY project_memory_update_own ON project_memory FOR UPDATE TO phimai_app "
        "USING (owner_id = phimai_current_user_id()) "
        "WITH CHECK (owner_id = phimai_current_user_id())"
    )
    op.execute(
        "CREATE POLICY context_records_update_own ON context_records FOR UPDATE TO phimai_app "
        "USING (owner_id = phimai_current_user_id()) "
        "WITH CHECK (owner_id = phimai_current_user_id())"
    )
    op.execute(
        "CREATE POLICY document_chunks_update_own ON document_chunks FOR UPDATE TO phimai_app "
        "USING (owner_id = phimai_current_user_id()) "
        "WITH CHECK (owner_id = phimai_current_user_id())"
    )

    # Deletes: staged chunks (retry cleanup) and everything of a deleted project (purge).
    op.execute(
        """
        CREATE POLICY document_chunks_delete_own ON document_chunks FOR DELETE TO phimai_app
        USING (owner_id = phimai_current_user_id() AND (status = 'staged' OR EXISTS (
            SELECT 1 FROM projects p WHERE p.id = document_chunks.project_id
            AND p.owner_id = document_chunks.owner_id AND p.status = 'deleted')))
        """
    )
    op.execute(
        """
        CREATE POLICY chunk_embeddings_purge ON chunk_embeddings FOR DELETE TO phimai_app
        USING (owner_id = phimai_current_user_id() AND EXISTS (
            SELECT 1 FROM projects p WHERE p.id = chunk_embeddings.project_id
            AND p.owner_id = chunk_embeddings.owner_id AND p.status = 'deleted'))
        """
    )
    op.execute(
        """
        CREATE POLICY context_records_purge ON context_records FOR DELETE TO phimai_app
        USING (owner_id = phimai_current_user_id() AND EXISTS (
            SELECT 1 FROM projects p WHERE p.id = context_records.project_id
            AND p.owner_id = context_records.owner_id AND p.status = 'deleted'))
        """
    )
    op.execute(
        """
        CREATE POLICY index_versions_purge ON index_versions FOR DELETE TO phimai_app
        USING (owner_id = phimai_current_user_id() AND EXISTS (
            SELECT 1 FROM projects p WHERE p.id = index_versions.project_id
            AND p.owner_id = index_versions.owner_id AND p.status = 'deleted'))
        """
    )
    op.execute(
        """
        CREATE POLICY project_memory_purge ON project_memory FOR DELETE TO phimai_app
        USING (owner_id = phimai_current_user_id() AND EXISTS (
            SELECT 1 FROM projects p WHERE p.id = project_memory.project_id
            AND p.owner_id = project_memory.owner_id AND p.status = 'deleted'))
        """
    )

    op.execute("GRANT SELECT, INSERT, DELETE ON project_memory TO phimai_app")
    op.execute("GRANT UPDATE (index_version, updated_at) ON project_memory TO phimai_app")
    op.execute("GRANT SELECT, INSERT, DELETE ON context_records TO phimai_app")
    op.execute(
        "GRANT UPDATE (index_status, indexed_version, updated_at) ON context_records TO phimai_app"
    )
    op.execute("GRANT SELECT, INSERT, DELETE ON chunk_embeddings TO phimai_app")
    op.execute("GRANT SELECT, INSERT, DELETE ON document_chunks TO phimai_app")
    op.execute("GRANT UPDATE (status, valid_from, valid_to) ON document_chunks TO phimai_app")
    op.execute("GRANT SELECT, INSERT, DELETE ON index_versions TO phimai_app")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS index_versions")
    op.execute("DROP TABLE IF EXISTS document_chunks")
    op.execute("DROP TABLE IF EXISTS chunk_embeddings")
    op.execute("DROP TABLE IF EXISTS context_records")
    op.execute("DROP TABLE IF EXISTS project_memory")
