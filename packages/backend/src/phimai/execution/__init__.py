"""Execution: transactional outbox, scheduling, job state, retry, reconciliation (P03).

Owns the *broker* Redis instance (noeviction + persistence) and the queue topology. Orchestration
owns graph dependencies, not broker internals.
"""
