"""Memory (P04/P05): MemoryWriter, authorized MemoryReader, canonical context, versions, retention.

Owns the persistence lifecycle of context and calls rag for transformation/search. Canonical
context is saved before chunking; every approved agent result and user revision flows through the
writer.
"""
