# ADR 0009: Object storage, upload scanning and parsing (P02)

- Status: Accepted for development; production prerequisites open
- Date: 2026-12-11
- Phase: P02. The owner asked for "P02 with MinIO, ClamAV and limits of 10 MB for scripts and
  8 MB for images". MinIO was then replaced by a real R2 dev bucket (owner's choice, same day),
  because the MinIO image is no longer pullable from Docker Hub.

## Context

Handouts §6 and §14 require uploads to land in a private quarantine area, be checked for size,
type (magic bytes), malware, and decompression or page bombs, and be parsed in a sandbox with no
network or root and with resource caps. Canonical normalised text goes into PostgreSQL before any
chunking. Deleting a project leaves a tombstone, so a stale worker cannot bring data back.
Download URLs are short-lived bearer credentials.

## Decision

### Storage: a private Cloudflare R2 bucket, including in development

- **Access.** One S3-compatible adapter (`storage/s3.py`, boto3 1.44.23, path-style, SigV4).
  The bucket is private and has no public domain.
  - Dev uses its own bucket, `phimai-dev`, with an "Object Read & Write" token scoped to that
    bucket only.
  - The owner puts the credentials in `.env`; they are never in git or chat.
- **Object keys.**
  - Uploads go to `quarantine/<user>/<project>/<random>`; promoted files go to
    `assets/<user>/<project>/<random>`.
  - The adapter refuses any other key.
  - Ownership is always checked in PostgreSQL through RLS, never from the key.
- **Signed URLs.** Upload URLs last 10 minutes and download URLs 5 minutes (handouts defaults).
  - An upload URL signs `Content-Type` and `Content-Length`.
  - A download URL forces `attachment` with a sanitised filename and `private, no-store`.
  - URLs are returned once, in the response body, and are never logged, cached or stored.
- **Not Supabase Storage.** The database is Supabase (ADR 0003); files are not stored there.
- **Without storage settings,** the project routes still work, and upload and download answer
  503: fail closed.

### Upload policy (owner-approved limits)

| Kind | Types (declared type + extension + magic bytes must agree) | Max size |
|---|---|---|
| `script` | `.txt` (UTF-8, or UTF-8/UTF-16 with BOM), `.docx`, `.pdf` | 10 MiB |
| `reference_image` | `.jpg`/`.jpeg`, `.png`, `.webp` | 8 MiB |

- **Other limits:**
  - Extracted text: at most 3,000,000 characters. Note that a 10 MiB `.txt` of Vietnamese is
    about 8 M characters and is rejected as `too_long`.
  - PDF: at most 500 pages; encrypted files rejected.
  - DOCX archives: at most 2,000 entries and 100 MiB uncompressed, compression ratio at most 100.
    Encrypted entries and macros are rejected, and XML is parsed with DTDs and entities refused.
  - Images: at most 40 M pixels and 8,192 px per side.
- **No SVG or GIF.**
- **Where limits are enforced:**
  - The API, at request time.
  - The signed URL (`Content-Length`).
  - The `complete` call (HEAD size and type).
  - The worker: a ranged read of at most limit + 1 bytes.
  - PostgreSQL check constraints.

### Flow and states

1. `POST /v1/projects/{id}/uploads` creates a `pending` row and returns the upload URL.
2. The client PUTs the file directly to R2.
3. `POST .../complete` checks the object with HEAD. On a size or type mismatch the upload is
   `rejected` and the object deleted. Otherwise it becomes `uploaded` and is queued.
4. The worker claims the upload (`processing`, `attempts + 1`, lease 600 s). It then:
   - reads the bytes;
   - checks magic bytes;
   - scans with **ClamAV** (clamd INSTREAM, `clamav/clamav:1.5.5-debian13-slim`);
   - parses in the **sandbox**.
5. Promotion, in one transaction that holds the project row lock (`FOR NO KEY UPDATE`):
   - It writes the asset row. For a script it also writes the document (canonical NFC text) and
     a new project version (compare-and-set on `current_version`).
   - It sets `ready`, conditional on `expected_attempts`. A worker whose lease was taken over
     is fenced out, and its writes and object are undone.
6. **Scanner unavailable:** the upload goes back to `uploaded`, and Celery retries with backoff
   (30 s doubling, at most 600 s, 6 retries). An upload is never promoted unscanned.
7. **Rejections:** `malware`, `type_mismatch`, `too_long`, `encrypted` and the rest are stored as
   `reject_reason`. A non-sensitive audit event is written; for malware it includes the
   signature name.
8. **Images** are re-encoded without metadata (EXIF, GPS, ICC, text chunks). Only the re-encoded
   file is stored.

### Sandbox for parsing

The parser runs as `python -I -B -m phimai.security.parse_worker <type>`: a fixed argv, no shell
and an empty environment. Its limits are:

- CPU 20 s;
- address space 1 GiB (Linux only);
- no file writes (`RLIMIT_FSIZE 0`);
- 64 file descriptors;
- no core dumps;
- 30 s wall clock;
- 40 MiB of output.

The worker container runs as non-root (uid 10001) with a read-only filesystem and all
capabilities dropped. A parser crash or limit hit is a rejection, not a retry.

### Deletion

1. `DELETE /v1/projects/{id}`:
   - tombstones the project (`status = 'deleted'`);
   - cancels open uploads;
   - answers 202;
   - queues `phimai.maintenance.purge_project`.
2. From that moment every read, write, download and promotion sees the project as missing.
3. The purge task deletes the asset and quarantine objects, marks assets `purged_at`, and deletes
   the documents' text. Version rows remain, without text (`ON DELETE SET NULL
   (script_document_id)`).

### Queue messages

Tasks carry only a `TaskEnvelope` (IDs). The worker re-reads and re-checks everything in
PostgreSQL as the runtime role, under RLS.

Interim until P03: the API publishes after commit, without an outbox. A lost message leaves the
upload in `uploaded`, or in `processing` after its lease expires, and the client's next
`complete` re-queues it. Duplicates are harmless because of the claim.

## Consequences

- **Tables (migration 0003):**
  - `projects`, `project_versions`, `documents`, `assets` and `uploads`, with composite
    `(id, owner_id)` foreign keys.
  - Row-level security: select own; insert own into an active project; column-level update
    grants. Documents can be deleted only for deleted projects.
- **New owned libraries:**
  - `boto3` belongs to storage.
  - `pypdf`, `PIL`, `defusedxml` and `zipfile` belong to security (enforced by
    `test_architecture.py`).
  - `celery` moved into the backend package because the API publishes tasks.
- **Local stack.** It gains a `clamav` service. On first start it downloads public signatures
  from the ClamAV mirrors; no user data leaves the machine.
- **Deferred to their writer phases:** the scripts, scenes and characters tables (P04 onward).
  The documents table holds the canonical source text now.

## Open items (production prerequisites)

1. **Network isolation for the parser.** The parser never opens sockets, but the OS does not
   prevent it yet. A network namespace or a separate network-less container is still needed.
2. **The R2 adapter is untested against R2.** Signing is tested offline, and
   `tests/integration/test_r2_storage.py` skips until the dev bucket is configured. The
   unconfirmed points are:
   - that R2 enforces the signed `Content-Length`;
   - that the bucket answers 403 to unsigned access.
3. **R2 lifecycle rule** on `quarantine/` (for example, delete after 1 day), set by the owner, to
   remove leftovers that best-effort deletes missed.
4. **Durable outbox** (P03) to replace publish-after-commit. **Idempotency-Key** for `POST`
   mutations (handouts §16) is not implemented yet.
5. **Production storage account.** A separate production bucket and token; the data-residency
   review (ADR 0003).
6. **ClamAV operations:**
   - The memory footprint is about 1 GB with signatures.
   - Signature update monitoring.
   - Deciding whether to fail closed during long scanner outages. Today uploads wait, retry, and
     are re-queued by `complete`.
