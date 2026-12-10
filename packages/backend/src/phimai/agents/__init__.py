"""Agents (P07): Director, Producer, Verifier nodes, prompts and typed output schemas.

Runtime agents are graph nodes with narrow tool permissions. They never mutate credits, execute
shell, or call providers except through the security tool gateway.
"""
