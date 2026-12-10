"""Caching: generic scoped keys, TTL, locks, invalidation and cache policy (P05).

Owns the *cache* Redis instance (allkeys-lfu). Never used as the broker; never the source of truth
for auth decisions, balances, secrets or signed URLs. Domain-specific invalidation belongs to
domain owners.
"""
