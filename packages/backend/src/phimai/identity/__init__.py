"""Identity (P01): Descope adapter, validated Principal, ownership checks.

Maps the stable Descope subject (never email) to an internal user UUID. Identity and tenant scope
are always derived server-side; client-supplied role/tenant values are never trusted. One personal
account per user: the user ID is the tenant key (ADR 0007).
"""
