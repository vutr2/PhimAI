"""Operation states and legal transitions (handouts §13).

The database enforces transitions with compare-and-swap UPDATEs (``WHERE status = ...`` plus the
fence); this table is the single written specification, checked by unit tests against the SQL.
"""

from __future__ import annotations

from enum import StrEnum
from types import MappingProxyType


class OperationStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING_PROVIDER = "waiting_provider"
    WAITING_APPROVAL = "waiting_approval"
    WAITING_CONTEXT = "waiting_context"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    NEEDS_REVIEW = "needs_review"


ACTIVE = frozenset({OperationStatus.QUEUED, OperationStatus.RUNNING})
WAITING = frozenset(
    {
        OperationStatus.WAITING_PROVIDER,
        OperationStatus.WAITING_APPROVAL,
        OperationStatus.WAITING_CONTEXT,
    }
)
TERMINAL = frozenset(
    {
        OperationStatus.SUCCEEDED,
        OperationStatus.FAILED,
        OperationStatus.CANCELLED,
        OperationStatus.NEEDS_REVIEW,
    }
)
# Dead-letter set: terminal failures that need a person or a reconciliation job.
DEAD_LETTER = frozenset({OperationStatus.FAILED, OperationStatus.NEEDS_REVIEW})

_S = OperationStatus
TRANSITIONS: MappingProxyType[OperationStatus, frozenset[OperationStatus]] = MappingProxyType(
    {
        # claim; cancel while queued; dispatch dead-lettered
        _S.QUEUED: frozenset({_S.RUNNING, _S.CANCELLED, _S.FAILED}),
        # finish; retry later (back to queued); suspend on an external wait (P07/P08)
        _S.RUNNING: frozenset(
            {_S.SUCCEEDED, _S.FAILED, _S.NEEDS_REVIEW, _S.CANCELLED, _S.QUEUED, *WAITING}
        ),
        # a durable resume event re-queues waiting work; waits can also be cancelled
        _S.WAITING_PROVIDER: frozenset({_S.QUEUED, _S.CANCELLED, _S.NEEDS_REVIEW}),
        _S.WAITING_APPROVAL: frozenset({_S.QUEUED, _S.CANCELLED}),
        _S.WAITING_CONTEXT: frozenset({_S.QUEUED, _S.CANCELLED, _S.FAILED}),
        _S.SUCCEEDED: frozenset(),
        _S.FAILED: frozenset(),
        _S.CANCELLED: frozenset(),
        _S.NEEDS_REVIEW: frozenset(),
    }
)


def can_transition(current: OperationStatus, target: OperationStatus) -> bool:
    return target in TRANSITIONS[current]
