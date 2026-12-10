"""Identity (P01): Descope adapter, validated Principal, RBAC and ownership checks.

Maps the stable Descope subject (never email) to an internal user UUID. Identity and tenant scope
are always derived server-side; client-supplied role/tenant values are never trusted.
"""
