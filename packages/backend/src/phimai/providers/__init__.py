"""Providers: stateless I/O adapters for LLM, embeddings, image, video, speech and sound.

Adapters never decide policy, permissions, budget or retries. Every call must go through the tool
permission and cost gateway (``phimai.security``, P06/P07). Only deterministic mocks exist until
live adapters are approved by the owner and verified against official docs (P08/P11).
"""
