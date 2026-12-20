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
# relay schedule (SQL) -> billing: check one open payment order with its provider
# (subject = payment order ID). Queued by phimai_schedule_payment_reconciliation (migration 0008).
BILLING_RECONCILE_ORDER = "phimai.billing.reconcile_order"
