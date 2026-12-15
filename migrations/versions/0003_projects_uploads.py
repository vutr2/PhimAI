"""Projects, immutable versions, uploads, assets and canonical documents (P02).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-11

Every table carries ``owner_id`` (the tenant key, ADR 0007) and a composite foreign key
``(project_id, owner_id) -> projects (id, owner_id)``, so a child row can never point at another
user's project. RLS: the runtime role (``phimai_app``) sees and writes only rows whose
``owner_id`` is ``phimai_current_user_id()``.

Deletion is a tombstone (``projects.status = 'deleted'``). New versions, assets and documents can
only be inserted for an active project (RLS WITH CHECK), and writers lock the project row
``FOR SHARE`` first, so a worker that started before the deletion cannot add rows after it.
Document text of a deleted project can be purged; nothing else is ever deleted by the app role.

Downgrade drops these tables and their rows (local data loss by design).
"""

from collections.abc import Sequence

from alembic import op

# Static DDL: f-strings below interpolate only literals defined in this file (table and
# function names, policy expressions), never runtime input. Semgrep's formatted-SQL audit
# rules are therefore suppressed line by line (nosemgrep), not globally.

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OWN = "owner_id = phimai_current_user_id()"


def _project_in_state(table: str, status: str) -> str:
    # Columns qualified with the policy's table: unqualified names would bind to projects.
    return (
        # Both values are literals from this file, never user input.
        f"EXISTS (SELECT 1 FROM projects p WHERE p.id = {table}.project_id "  # noqa: S608
        f"AND p.owner_id = {table}.owner_id AND p.status = '{status}')"
    )


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE projects (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            title text NOT NULL,
            status text NOT NULL DEFAULT 'active',
            current_version integer NOT NULL DEFAULT 1,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            deleted_at timestamptz,
            CONSTRAINT pk_projects PRIMARY KEY (id),
            CONSTRAINT uq_projects_id_owner UNIQUE (id, owner_id),
            CONSTRAINT fk_projects_owner_id_users
                FOREIGN KEY (owner_id) REFERENCES users (id) ON DELETE CASCADE,
            CONSTRAINT ck_projects_title CHECK (char_length(btrim(title)) BETWEEN 1 AND 120),
            CONSTRAINT ck_projects_status CHECK (status IN ('active', 'deleted')),
            CONSTRAINT ck_projects_tombstone
                CHECK ((status = 'deleted') = (deleted_at IS NOT NULL)),
            CONSTRAINT ck_projects_current_version CHECK (current_version >= 1)
        )
        """
    )
    op.execute("CREATE INDEX ix_projects_owner ON projects (owner_id, created_at DESC)")

    op.execute(
        """
        CREATE TABLE assets (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            project_id uuid NOT NULL,
            kind text NOT NULL,
            object_key text NOT NULL,
            filename text NOT NULL,
            content_type text NOT NULL,
            size_bytes bigint NOT NULL,
            sha256 text NOT NULL,
            width integer,
            height integer,
            created_at timestamptz NOT NULL DEFAULT now(),
            purged_at timestamptz,
            CONSTRAINT pk_assets PRIMARY KEY (id),
            CONSTRAINT uq_assets_object_key UNIQUE (object_key),
            CONSTRAINT uq_assets_id_owner UNIQUE (id, owner_id),
            CONSTRAINT fk_assets_project FOREIGN KEY (project_id, owner_id)
                REFERENCES projects (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_assets_kind CHECK (kind IN ('script_source', 'reference_image')),
            CONSTRAINT ck_assets_size CHECK (size_bytes BETWEEN 1 AND 16777216),
            CONSTRAINT ck_assets_sha256 CHECK (sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT ck_assets_object_key CHECK (object_key ~ '^assets/'),
            CONSTRAINT ck_assets_filename CHECK (char_length(filename) BETWEEN 1 AND 200)
        )
        """
    )
    op.execute("CREATE INDEX ix_assets_project ON assets (project_id, created_at)")

    op.execute(
        """
        CREATE TABLE documents (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            project_id uuid NOT NULL,
            asset_id uuid NOT NULL,
            body text NOT NULL,
            char_count integer NOT NULL,
            page_count integer,
            sha256 text NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_documents PRIMARY KEY (id),
            CONSTRAINT uq_documents_asset UNIQUE (asset_id),
            CONSTRAINT uq_documents_id_owner UNIQUE (id, owner_id),
            CONSTRAINT fk_documents_project FOREIGN KEY (project_id, owner_id)
                REFERENCES projects (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT fk_documents_asset FOREIGN KEY (asset_id, owner_id)
                REFERENCES assets (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT ck_documents_chars
                CHECK (char_count = char_length(body) AND char_count BETWEEN 1 AND 3000000),
            CONSTRAINT ck_documents_sha256 CHECK (sha256 ~ '^[0-9a-f]{64}$')
        )
        """
    )

    op.execute(
        """
        CREATE TABLE project_versions (
            project_id uuid NOT NULL,
            version integer NOT NULL,
            owner_id uuid NOT NULL,
            script_document_id uuid,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_project_versions PRIMARY KEY (project_id, version),
            CONSTRAINT fk_project_versions_project FOREIGN KEY (project_id, owner_id)
                REFERENCES projects (id, owner_id) ON DELETE CASCADE,
            -- Purging a deleted project's text keeps the version rows (history), without text.
            CONSTRAINT fk_project_versions_document FOREIGN KEY (script_document_id, owner_id)
                REFERENCES documents (id, owner_id) ON DELETE SET NULL (script_document_id),
            CONSTRAINT ck_project_versions_version CHECK (version >= 1)
        )
        """
    )

    op.execute(
        """
        CREATE TABLE uploads (
            id uuid NOT NULL DEFAULT gen_random_uuid(),
            owner_id uuid NOT NULL,
            project_id uuid NOT NULL,
            kind text NOT NULL,
            file_type text NOT NULL,
            filename text NOT NULL,
            content_type text NOT NULL,
            declared_size bigint NOT NULL,
            quarantine_key text NOT NULL,
            status text NOT NULL DEFAULT 'pending',
            reject_reason text,
            asset_id uuid,
            attempts integer NOT NULL DEFAULT 0,
            claimed_at timestamptz,
            expires_at timestamptz NOT NULL,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT pk_uploads PRIMARY KEY (id),
            CONSTRAINT uq_uploads_quarantine_key UNIQUE (quarantine_key),
            CONSTRAINT fk_uploads_project FOREIGN KEY (project_id, owner_id)
                REFERENCES projects (id, owner_id) ON DELETE CASCADE,
            CONSTRAINT fk_uploads_asset FOREIGN KEY (asset_id, owner_id)
                REFERENCES assets (id, owner_id),
            CONSTRAINT ck_uploads_kind CHECK (kind IN ('script', 'reference_image')),
            CONSTRAINT ck_uploads_file_type
                CHECK (file_type IN ('txt', 'docx', 'pdf', 'jpeg', 'png', 'webp')),
            CONSTRAINT ck_uploads_size CHECK (
                declared_size >= 1 AND declared_size <=
                CASE kind WHEN 'script' THEN 10485760 ELSE 8388608 END
            ),
            CONSTRAINT ck_uploads_status CHECK (
                status IN ('pending', 'uploaded', 'processing', 'ready', 'rejected', 'cancelled')
            ),
            CONSTRAINT ck_uploads_ready CHECK ((status = 'ready') = (asset_id IS NOT NULL)),
            CONSTRAINT ck_uploads_rejected
                CHECK ((status = 'rejected') = (reject_reason IS NOT NULL)),
            CONSTRAINT ck_uploads_quarantine_key CHECK (quarantine_key ~ '^quarantine/'),
            CONSTRAINT ck_uploads_filename CHECK (char_length(filename) BETWEEN 1 AND 200)
        )
        """
    )
    op.execute("CREATE INDEX ix_uploads_project ON uploads (project_id, created_at)")

    for table in ("projects", "assets", "documents", "project_versions", "uploads"):
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(
            f"CREATE POLICY {table}_select_own ON {table} FOR SELECT TO phimai_app USING ({_OWN})"
        )

    # projects: create own; update own (column grants below limit what can change).
    op.execute(
        f"CREATE POLICY projects_insert_own ON projects FOR INSERT TO phimai_app "
        f"WITH CHECK ({_OWN} AND status = 'active')"
    )
    op.execute(
        f"CREATE POLICY projects_update_own ON projects FOR UPDATE TO phimai_app "
        f"USING ({_OWN}) WITH CHECK ({_OWN})"
    )
    # Children: inserts only into an active project the caller owns (stale-writer fence).
    for table in ("assets", "documents", "project_versions", "uploads"):
        op.execute(
            f"CREATE POLICY {table}_insert_own ON {table} FOR INSERT TO phimai_app "
            f"WITH CHECK ({_OWN} AND {_project_in_state(table, 'active')})"
        )
    for table in ("uploads", "assets"):
        op.execute(
            f"CREATE POLICY {table}_update_own ON {table} FOR UPDATE TO phimai_app "
            f"USING ({_OWN}) WITH CHECK ({_OWN})"
        )
    # Purge: document text of a deleted project may be removed by its owner's scope.
    op.execute(
        "CREATE POLICY documents_purge_deleted ON documents FOR DELETE TO phimai_app "
        f"USING ({_OWN} AND {_project_in_state('documents', 'deleted')})"
    )

    # Least privilege, column by column where rows are updated.
    op.execute("GRANT SELECT, INSERT ON projects TO phimai_app")
    op.execute(
        "GRANT UPDATE (title, status, current_version, updated_at, deleted_at) "
        "ON projects TO phimai_app"
    )
    op.execute("GRANT SELECT, INSERT ON assets TO phimai_app")
    op.execute("GRANT UPDATE (purged_at) ON assets TO phimai_app")
    op.execute("GRANT SELECT, INSERT, DELETE ON documents TO phimai_app")
    op.execute("GRANT SELECT, INSERT ON project_versions TO phimai_app")
    op.execute("GRANT SELECT, INSERT ON uploads TO phimai_app")
    op.execute(
        "GRANT UPDATE (status, reject_reason, asset_id, attempts, claimed_at, updated_at) "
        "ON uploads TO phimai_app"
    )


def downgrade() -> None:
    for table in ("uploads", "project_versions", "documents", "assets", "projects"):
        # nosemgrep: formatted-sql-query, sqlalchemy-execute-raw-query
        op.execute(f"DROP TABLE IF EXISTS {table}")
