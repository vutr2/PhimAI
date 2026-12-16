"""Task names that cross module boundaries.

A producer module enqueues work that another module handles without importing it (ADR 0001):
``projects`` stores a parsed script, ``memory`` ingests it. The name is the contract; routing
follows the ``phimai.<namespace>`` prefix (queues.py).
"""

from __future__ import annotations

# projects -> memory: a canonical document was stored (subject = document ID).
MEMORY_INGEST_DOCUMENT = "phimai.memory.ingest_document"
# memory -> memory: index one context record (subject = context record ID).
MEMORY_INDEX_CONTEXT = "phimai.memory.index_context"
