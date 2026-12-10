"""Task registration by pool: orchestration, ingestion, media, render, maintenance.

Task names follow ``phimai.<namespace>.<action>`` and must be routable by
``phimai.execution.queues.queue_for_task``. Tasks stay thin: validate the envelope, re-check scope
and cancellation, then call an application service.
"""
