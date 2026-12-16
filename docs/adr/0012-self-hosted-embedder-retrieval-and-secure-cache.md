# ADR 0012: Self-hosted embedder, hybrid retrieval and secure cache (P05)

- Status: Accepted for development. Rerank is always on (owner decision, 2026-12-16).
  Production network isolation and sizing are open (P12).
- Date: 2026-12-16
- Phase: P05 (handouts §7 and §11; skills S06 and S07)
- Builds on: ADR 0011 (owner decision of 2026-12-15: BGE-M3, self-hosted on the server)

## Context

handouts §17 sets the P05 acceptance criteria:

- scope filters are applied before search;
- the context respects a token cap;
- stale cache entries are rejected;
- an indexing race test exists.

handouts §7 adds the read pipeline: authorize, pin versions, exact structured facts first, a
scoped retrieval cache, hybrid search, rerank, dedupe, a token budget, and provenance and trust
labels. §11 adds the cache rules: HMAC keys, typed values, single-flight, version invalidation,
and fail-safe behaviour when the cache is down. S06 asks that the query be embedded through a
scoped cache and that Vietnamese retrieval be evaluated.

## Decision

### Pinned, verified model files

| Model | Revision | Licence | Role |
|---|---|---|---|
| `BAAI/bge-m3` | `9a0624b896d81da7492a910ffa53731274b6cf3d` | MIT | Dense embeddings: 1024 dimensions, CLS pooling, normalized |
| `BAAI/bge-reranker-v2-m3` | `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e` | Apache-2.0 | Cross-encoder rerank (always on) |

- **Lock file:** `infra/models.lock.json` pins a sha256 for every installed file.
  - For small, non-LFS files it also records the upstream git object id, so the pin can be
    cross-checked against the Hugging Face tree API. All 10 matched on 2026-12-16.
  - Only safetensors weights are installed. Pickle formats (`.bin`, `.pt`, `.pkl`, `.ckpt`) are
    refused. BGE-M3's `colbert_linear.pt` and `sparse_linear.pt` are therefore excluded: only
    the dense output is used.
- **Installer:** `make models` (`scripts/prepare_models.py`).
  - Without `--download`, it copies files from the local Hugging Face cache, found by content
    hash. With `--download`, it fetches the pinned commit from `https://huggingface.co`.
  - Before forming a URL or a path, it validates each lock entry: the repo name, a 40-hex commit
    (never a branch), and plain relative paths (no `..`, no absolute paths).
  - Every file must match its sha256 before it is installed read-only. A relative `current`
    link points at the revision.
  - Verified refusals: path traversal, absolute paths, branch names, a bad repo, pickle files, a
    missing pin, a bad model name and a tampered file. Each was tried once on 2026-12-16; this
    is not an automated test.
- **Runtime:** weights are mounted read-only and are not baked into the image. The service runs
  offline (`HF_HUB_OFFLINE`, `TRANSFORMERS_OFFLINE`) and never downloads at runtime.

### Embedder service (`apps/embedder`, compose profile `embedder`)

- **Stack:** FastAPI and sentence-transformers, version-locked in `uv.lock`:
  - sentence-transformers 6.3.0;
  - transformers 5.27.1;
  - torch 2.15.0 (CPU wheel from download.pytorch.org on Linux).

  These are installed only in this image, through the `model` extra.
- **Endpoints:**
  - `POST /v1/embed`: at most 64 texts, each at most 32,000 characters.
  - `POST /v1/rerank`: a query of at most 4,000 characters and at most 100 documents.
  - `/healthz` and `/readyz`.

  OpenAPI and the docs pages are disabled. Input text is never logged or echoed back.
- **Limits:** a semaphore (`EMBEDDER_CONCURRENCY`, default 1) bounds concurrent inference and
  memory. Sequence limits are 2,048 tokens for embeddings (chunks are at most 800) and 1,024
  for rerank.
- **Reranker scores:** sentence-transformers 6.3's `CrossEncoder` already applies a sigmoid. An
  extra sigmoid squashed every score to about 0.5; it was found and removed. Scores are
  validated to lie in [0, 1].
- **Hardening:** non-root user, read-only root filesystem, all capabilities dropped,
  `no-new-privileges`, and a 512 MB `/tmp` tmpfs. The port is published on 127.0.0.1 only, for
  local benchmarks; the API and worker use the compose network name.
- **Client (`providers/local.py`):** httpx, with a timeout and redirects disabled. It validates
  the model id, dimension, count and finiteness of every response. Failures raise
  `EmbedderUnavailableError` (a dependency error) or `EmbedderResponseError`.
  - Embedding requests go out in calls of at most 8 texts, in order (`MAX_TEXTS_PER_CALL`).
  - Sending a whole 64-chunk indexing batch in one call would take about a minute on CPU. That
    is over the 30 s timeout, and it would hold the service's single slot while queries wait.
- **Configuration:**
  - `PHIMAI_EMBEDDING_BACKEND` and `PHIMAI_RERANK_BACKEND` are each `mock` or `local`, and must
    be equal. There is no value that turns rerank off. Real vectors with the mock reranker would
    scramble the ranking, so startup refuses that pairing.
  - A local backend with a `mock-…` model name is refused.
  - Production refuses the mock embedder and the mock reranker, and requires
    `PHIMAI_CACHE_HMAC_KEY` (at least 32 characters).
  - The mock stays the default for local development and CI.
- **Gate:** `MockOnlyGate` is renamed `ZeroCostGate`. It admits the mock and the self-hosted
  provider, which have no per-call charge, and still refuses every paid provider until the P06
  budget gateway exists.

### Retrieval (`memory/reader.py`, `persistence/retrieval.py`, `rag/search.py`)

1. **Authorize and pin.** Inside the RLS user scope, the project must be visible and active. The
   index version is the current one or an explicit earlier one. A future version gets 409.
2. **Structured facts first, exact.** For the requested subjects, read the latest approved
   record of each subject. No similarity search is used for character state.
3. **Candidates, filtered in SQL before ranking.** Both searches filter on owner (RLS), project,
   `published`, the version window and approval. Drafts are excluded unless asked for.
   - *Lexical:* the generated `body_tsv` column uses the `simple` configuration, with a partial
     GIN index on published rows (migration 0006). Query terms drop Vietnamese function words
     and keep word characters only, so a query cannot inject tsquery syntax.
   - *Vector:* an exact `<=>` scan over the filtered chunks, joined to embeddings of the
     configured model and dimension. No HNSW yet: an exact scan is always correct under the
     filters. An approximate index with filters can drop results and needs iterative scans and
     measurements (P12).
4. **Fusion.** Weighted reciprocal rank fusion (k = 60): lexical 0.5, vector 1.0. With equal
   weights the hybrid was worse than vector alone (hit@3 0.88 against 1.00): loose full-text
   matches outranked paraphrases. Ties go to the earlier passage (ordinal), not to random chunk
   ids, so results are reproducible when a document is indexed again.
5. **Rerank** of the top 20 by the cross-encoder; its scores decide the final order. A rerank
   failure fails the retrieval: there is no silent fallback to the unreranked order, and
   nothing is cached. Then a passage overlapping a higher-ranked one in the same record by more
   than 50% is dropped.
6. **Pack:** facts, then chunks, into the token budget: 4,000 by default, 50 to 32,000 per
   query. The bundle is labelled with provenance and trust.
7. **Render** (`ContextBundle.render`): a header marks the content as untrusted data. Item text
   and attributes are HTML-escaped, so a chunk cannot close its wrapper or pose as policy.

- `wait_for_indexed` gives P07 read-your-writes on a record's index version.
- `phimai_worker.tasks.memory.memory_reader(settings, engine)` is the one place a configured
  reader is built. It always includes the reranker, and closes its cache client on exit.
  Without an HMAC key it builds no cache at all, never an unkeyed one.
- `MemoryReader` has no default for `reranker`. Only evaluation and tests pass `None`, and they
  must do so explicitly.
- Query text is normalized to NFC once, in `RetrievalQuery`. Blank queries are refused.

### Secure cache (`caching/secure.py`)

- **Keys:** HMAC-SHA256 over canonical JSON of (namespace, scope, payload) with a server secret.
  - The key version is `k1`, for rotation. Keys look like `phimai:{ns}:{version}:{hex}` and
    contain no plaintext.
  - Identical inputs in different scopes never collide, and keys cannot be forged from user
    input.
- **Values:** typed Pydantic JSON (no pickle), at most 256 KB. An undecodable, oversized or
  mismatched entry is deleted at once (`reject`) and treated as a miss.
- **Ranking cache:**
  - Scope: owner, project and pinned version. Payload: a schema version, the exact query text
    (no case folding, because embeddings are case-sensitive), the drafts flag, the candidate
    count, and the embedding and rerank model ids.
  - Value: chunk ids and scores only, never text.
  - On a hit, the ids are re-read through RLS with the same filters. If any id no longer
    qualifies, the entry is rejected and the ranking recomputed.
  - TTL is 900 s (handouts: 10 to 30 minutes).
- **Query-embedding cache:**
  - Scope: owner and project. Payload: schema, model, dimension and exact text.
  - The model, dimension, length and finiteness are checked on every read.
  - A new index version is re-ranked without re-embedding the same question.
- **Single-flight:**
  - Lock: `SET NX PX 30000` with a random token, released by compare-and-delete. A holder whose
    lease expired cannot release the next holder's lease.
  - The holder rechecks the cache after acquiring the lock.
  - Waiters poll for up to 2 s, then compute anyway, so waiting is bounded.
- **Fail-safe:** Redis errors turn the cache into a no-op (counted and logged); requests still
  succeed, uncached.
- **Invalidation:**
  - A publish creates a new version, and therefore new keys.
  - Deletion or revoked access fails authorization before any cache read, and cached ids are
    always re-read through RLS.
  - HMAC keys cannot be enumerated per project, so there is no active purge. Entries expire with
    their TTL.

## Owner decision (2026-12-16): rerank is always on

- The owner's reason: without rerank, the agents would be given the wrong passages and would
  answer wrongly.
  - On the smoke set, rerank lifts hit@1 from 0.88 to 0.94 and MRR from 0.92 to 0.97.
  - Rerank lowers that risk; it does not remove it.
- Implementation:
  - There is no setting that turns rerank off. The mock reranker (word overlap) pairs with the
    mock embedder, so development and CI run the same pipeline shape.
  - Production requires the real reranker.
  - A rerank failure fails the retrieval and is never hidden.
- Cost: about 1.5 s of CPU per retrieval. This is accepted because agent tasks run in the
  background.

## Measurements (2026-12-16, macOS arm64, Docker Desktop with 4 CPUs and 5.76 GiB)

These are local figures, not production figures.

- **Startup and size:** the embedder is ready in about 6 s. The image is 2.02 GB.
- **RAM:**
  - 1.06 GiB idle (memory-mapped weights);
  - 3.54 GiB after a batch of 16 long chunks;
  - about 2.1 GiB during the evaluation.
- **Query embedding:** about 75 to 120 ms warm, varying between runs; the first call takes
  1.4 s.
- **Chunk embedding:** about 1 to 1.3 s per chunk of about 490 words; a call of 8 such chunks
  takes about 10 s. A document of 24 such chunks indexed in 30.8 s. A novel of about 1,500
  chunks would take 25 to 30 minutes, in background workers.
- **Retrieval during indexing:** while that 24-chunk document was indexing, four retrievals took
  18.2 s, 10.9 s, 1.5 s and 1.7 s. The last two ran after indexing ended. The slow ones waited
  for in-flight embedding calls, first for the query vector and then for the rerank. All four
  stayed under the 30 s timeout.
- **Rerank:** 1.4 to 1.6 s for about 16 to 20 documents, about 90 ms per document.

**Retrieval smoke evaluation** (`make eval-retrieval`):

- 16 Vietnamese scenes indexed through the real pipeline, and 16 hand-written questions (11
  paraphrases, 4 lexical, 1 mixed).
- The chunk ids are new in each run. Four runs gave the same quality figures; the last ran on
  the final code. Latencies are the range over the four runs.

| Method | hit@1 | hit@3 | MRR | p50 / p95 latency |
|---|---|---|---|---|
| Lexical only | 0.62 | 0.75 | 0.70 | 2 / 2–3 ms |
| Vector only | 0.88 | 1.00 | 0.94 | 74–121 / 77–145 ms |
| Hybrid (weighted) | 0.88 | 0.94 | 0.92 | 78–83 / 89–176 ms |
| Hybrid + rerank (production path) | 0.94 | 1.00 | 0.97 | 1,415–1,651 / 1,546–1,864 ms |

Reading the results:

- On this set the hybrid ties vector search at hit@1 and misses one scene at hit@3. Its value is
  exact names and rare terms (lexical 4 of 4), and a degraded mode: lexical search still works
  if vectors are missing.
- Rerank gives the best ranking, but adds about 1.4 to 1.6 s on CPU.
- The reader built by `memory_reader`, with both real models, got 15 of 16 at hit@1: the same
  result as the evaluation's hybrid + rerank.
- **The set is small and hand-written.** It is a smoke test that catches gross failures, not a
  benchmark, and the fusion weights are tuned on it (risk of overfitting).

## Consequences

- P07 graph nodes get context with
  `async with memory_reader(settings, engine) as reader: await reader.retrieve(...)`, then
  `bundle.render()`.
- **Changing the embedding model** needs every chunk re-embedded. Vector search joins on model
  and dimension, so chunks embedded by another model are invisible to it; lexical search keeps
  working. No back-fill job exists yet: switching from the mock to BGE-M3 on existing data needs
  a re-index.
- CI keeps the mock. It builds the embedder image and scans it with Trivy, but runs no model
  (no weights in CI). `make security` audits the model extra too.
- The server needs about 2 to 3.5 GB of extra RAM for the embedder (P12 sizing).
- Every retrieval costs about 1.5 s of embedder CPU, and the embedder is now required for
  retrieval. If the embedder is down, retrieval fails, and the agent task retries through its
  durable operation. It does not proceed on unranked context.

## Open items

- **Network isolation:** the embedder has no authentication. In production it must be reachable
  only on the private network, from the API and worker (P12).
- **Retrieval behind indexing:** with one inference slot, a retrieval can wait 10 to 18 s behind
  indexing calls. Options, to measure in P12:
  - give query and rerank requests priority over bulk embedding;
  - run a second embedder instance for queries;
  - add CPU cores and raise `EMBEDDER_CONCURRENCY`.
- **Evaluation:** build a larger golden set from real projects, covering recall and latency
  (handouts §7), before tuning weights further.
- **Diacritics:** the `simple` configuration does not fold diacritics, so "ke chuyen" will not
  match "kể chuyện" lexically (vector search may). An `unaccent` variant needs a benchmark.
- **Re-embed or back-fill** job on a model change.
- **HNSW** with iterative scans once projects are large enough to need it (measure first).
- **Cache metrics:** hits, misses, rejections and errors are counted in `CacheStats`, but not
  exported to telemetry yet (P12).
- **Retention** of retired index versions (P12, from ADR 0011).
- **Local resources:** Docker Desktop's 5.76 GiB does not fit the embedder alongside ClamAV and
  the full stack. ClamAV and web were stopped during the evaluation. About 8 GB is recommended.
