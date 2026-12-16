# ADR 0011: Memory writer, chunking, embedding cache and versioned index (P04)

- Status: Accepted for development. The embedding model is an open decision; the mock is used.
  Update 2026-12-16: the owner's choice below (BGE-M3) is implemented in ADR 0012 (P05).
- Date: 2026-12-15
- Phase: P04 (handouts §6; skills S05)

## Context

handouts §6 makes the context write loop mandatory:

- canonical context is saved **before** chunking;
- every approved agent result and every user revision enters memory;
- only changed chunks are re-embedded;
- the index is published atomically by version;
- an older job never publishes over a newer one;
- deletion stops stale workers.

There is no embedding model or budget ledger yet (P06), and the runtime agents arrive in P07.

## Decision

### One writer, typed writes (`memory/schemas.py`, `memory/writer.py`)

- `MemoryWriter.write(owner, project, ContextWrite)` is the only write path. Kinds: user prompt,
  revision and preference; Director plan; Producer scene summary and asset metadata; Verifier
  facts and repair note. Uploaded scripts arrive through `record_document`.
- **Trust and approval policy is code, not model output.**
  - The owner's own inputs are approved canon.
  - Agent output is a draft unless the caller states an allowed approver: Verifier or owner for
    plans; Verifier for Producer output and for Verifier facts.
  - Repair notes are never canon.
  - Graph code (P07) supplies the approver from graph state.
- The schema has no field for hidden reasoning. Bodies are capped at 200k characters and facts
  at 200. Text containing credentials or signed URLs is refused.
- Text is normalized by `core/text.normalize_canonical_text`, the same function the upload
  parser uses, so offsets always refer to one canonical form.
- **One transaction** locks the active project, inserts the canonical record and its structured
  facts (jsonb, also rendered into the text so they are searchable), queues the indexing
  operation (P03 outbox) and writes an audit event. Chunking happens later. The record is
  readable at once (read-your-writes on structured state), whatever its indexing status.
- An identical write (same subject, kind, approval and content hash) returns the existing record:
  no new version and no new embedding.
- Uploaded scripts: P02's promotion queues `phimai.memory.ingest_document` in the same transaction
  as the document. Each record **references** its document (no copy) and is versioned by project
  version, so a late older upload cannot replace a newer one. The cross-module task name lives
  in `execution/task_names.py`: projects never imports memory.

### Chunking (`rag/chunker.py`)

- Splits at chapter, act and scene headings (Vietnamese and English slug lines), then at
  paragraphs, then sentences, then whitespace.
- Proposed budget: target 600 tokens, hard maximum 800, overlap about 80, all configurable.
- Exact `[char_start, char_end)` offsets; the chunk text is the substring.
- Token counts are a conservative heuristic (`rag/tokens.py`) until the model's tokenizer is
  known.

### Embedding (`rag/embedding.py`, `security/gateway.py`)

- `ChunkEmbedder` binds the provider, the model spec and the **provider call gate**. Memory never
  sees the provider (ADR 0001; the architecture test caught an early violation).
- Until P06, `MockOnlyGate` admits only the zero-cost mock and refuses every other provider. No
  paid call can bypass budget admission, and P06 replaces the gate without changing callers.
- Responses are validated: model, vector count and dimension, finite values. Batches of 64;
  the provider is called outside database transactions.

### Index (migration 0005)

- `chunk_embeddings` is a **project-scoped** cache keyed by (model, dimensions, text hash). It
  is never shared across users, even for identical text (tested).
- `document_chunks` carry `kind`, `trust` and `approval` labels, so P05 can filter before
  search. Each chunk is valid for a range of project index versions (`valid_from` to
  `valid_to`). P05 retrieval pins a version, and older versions stay queryable without copying
  rows.
- Indexing runs inside a claimed operation (P03). Every staging and publishing transaction checks
  the operation's lease and fence (`lease_held` locks the operation row FOR SHARE).
- Publish is one transaction:
  1. Lock the project (it must be active) and its index version.
  2. Re-check ordering: a draft is stale behind any newer record; approved canon is stale only
     behind newer approved canon.
  3. Verify that every planned chunk is staged.
  4. Make the chunks visible at v+1.
  5. Retire what the record replaces: approved replaces everything older, a draft only older
     drafts.
  6. Record the version and write an audit event.
- A failure leaves only invisible staged rows, deleted on the next attempt or on final failure.
  After the last attempt the record is marked `failed` and stays readable as canonical context.
- The vector column has no fixed dimension, because the model is undecided. P05 adds a
  per-model HNSW index (`(embedding::vector(N))` with `WHERE model = ...`).
- RLS:
  - Runtime role, own rows only. Inserts need an active project.
  - Deletes are limited to staged chunks and to rows of deleted projects. The purge task removes
    memory first, then files.
  - The relay role has no access.

## Consequences

- P05 reads `visible_chunks(project, version)` and adds hybrid search, rerank and the token cap.
  Cache invalidation is by version: no retrieval cache exists yet.
- P07 graph nodes call `MemoryWriter.write` with their observable outputs and an approver from
  graph state. "Wait for exact indexed version" uses `index_status` and `indexed_version`.
- `projects` emits work for `memory` only through a task name; the dependency graph is unchanged.

## Owner decision (2026-12-15): self-hosted BGE-M3

- The owner chose **BGE-M3 (BAAI, MIT licence), self-hosted on the server**. The model is
  downloaded once to the server's disk. No hosted embedding API is used: the owner declined
  Voyage AI, and scripts never leave the server.
- Considered and rejected:
  - **mUSE:** its 16 languages do not include Vietnamese, and it handles 100 to 256 tokens.
  - **NVIDIA NIM self-hosting:** it requires an NVIDIA GPU, which conflicts with "no always-on
    GPU". NIM also serves `baai/bge-m3`, so that path stays open.
  - **multilingual-e5-large:** 512-token limit.
- Facts from the official pages (read 2026-12-15):
  - "more than 100 working languages" (Vietnamese not named);
  - 8192 tokens; 1024 dimensions; dense, sparse and multi-vector retrieval;
  - 568M parameters (NVIDIA support matrix).
- Not verified yet (P05 measures them): Vietnamese retrieval quality, CPU latency, and the exact
  file size (about 2.2 GB fp32 / 1.1 GB fp16, estimated from the parameter count).
- Latency expectation:
  - Query embedding at search time avoids a network round trip.
  - Bulk indexing on CPU may be slower than a GPU-backed API, but it runs in background workers.
- Implementation (P05):
  - An internal-only `embedder` service, with the model pinned to a revision and checksum.
  - The provider adapter `local-bge-m3`; the gate admits this zero-cost local provider.
  - CI keeps the mock. The server needs about 2 to 3 GB of extra RAM (P12 sizing).

## Open items

- **Embedding model and dimension:** decided above. Until P05 lands, the mock with 256
  dimensions is used.
  Choosing one also chooses the tokenizer. After that, replace the token heuristic and run a
  real Vietnamese tokenization and retrieval benchmark. Today only chunker throughput and the
  heuristic's tokens-per-word ratio are measured.
- Chunk budgets (600/800/80) are proposals; tune them with P05 retrieval evaluation.
- Old index versions accumulate. A retention job to delete retired chunks after N versions is a
  P05/P12 item.
- There is no HTTP route for user context writes yet. Preproduction (P07) and revisions (P09)
  are the entry points in the handouts' HTTP contract.
