"""Module-boundary enforcement (handouts §3, docs/adr/0001-module-boundaries.md).

Static analysis of import statements (including TYPE_CHECKING blocks) across the backend package
and both composition roots. Changing ALLOWED_DEPENDENCIES or LIBRARY_OWNERS requires an ADR.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
BACKEND_SRC = REPO_ROOT / "packages/backend/src/phimai"
API_SRC = REPO_ROOT / "apps/api/src/phimai_api"
WORKER_SRC = REPO_ROOT / "apps/worker/src/phimai_worker"

# Allowed direct dependencies between phimai subpackages (a module may always import itself).
ALLOWED_DEPENDENCIES: dict[str, frozenset[str]] = {
    "core": frozenset(),
    "observability": frozenset({"core"}),
    "persistence": frozenset({"core", "observability"}),
    "caching": frozenset({"core", "observability"}),
    "storage": frozenset({"core", "observability"}),
    "providers": frozenset({"core", "observability"}),
    "execution": frozenset({"core", "observability", "persistence"}),
    "identity": frozenset({"core", "observability", "persistence"}),
    "billing": frozenset({"core", "observability", "identity", "persistence", "execution"}),
    "security": frozenset(
        {"core", "observability", "identity", "persistence", "caching", "billing", "providers"}
    ),
    "projects": frozenset(
        {
            "core",
            "observability",
            "identity",
            "persistence",
            "storage",
            "execution",
            "caching",
            "security",
        }
    ),
    "rag": frozenset({"core", "observability", "providers", "caching", "persistence", "security"}),
    "memory": frozenset(
        {
            "core",
            "observability",
            "identity",
            "persistence",
            "rag",
            "caching",
            "execution",
            "projects",
            "security",
        }
    ),
    "generation": frozenset(
        {
            "core",
            "observability",
            "identity",
            "persistence",
            "providers",
            "storage",
            "caching",
            "execution",
            "billing",
            "security",
            "projects",
        }
    ),
    "rendering": frozenset(
        {"core", "observability", "persistence", "storage", "execution", "generation", "projects"}
    ),
    "agents": frozenset({"core", "observability", "memory", "security", "projects", "generation"}),
    "orchestration": frozenset(
        {
            "core",
            "observability",
            "identity",
            "persistence",
            "execution",
            "agents",
            "memory",
            "generation",
            "rendering",
            "billing",
            "projects",
            "security",
        }
    ),
}

# Third-party libraries that only their owning phimai subpackages may import.
# Composition roots (apps/api, apps/worker) may wire any library they need.
LIBRARY_OWNERS: dict[str, frozenset[str]] = {
    "sqlalchemy": frozenset({"persistence"}),
    "alembic": frozenset(),  # root migrations/ only
    "psycopg": frozenset({"persistence"}),
    "redis": frozenset({"caching", "execution"}),
    "celery": frozenset({"execution"}),
    "kombu": frozenset({"execution"}),
    "fastapi": frozenset(),
    "starlette": frozenset(),
    "uvicorn": frozenset(),
    "langgraph": frozenset({"orchestration"}),
    "langchain_core": frozenset({"orchestration", "agents"}),
    "httpx": frozenset({"providers", "billing", "identity", "storage"}),
    "descope": frozenset({"identity"}),
    "jwt": frozenset({"identity"}),
    "boto3": frozenset({"storage"}),
    "pgvector": frozenset({"persistence"}),
    "subprocess": frozenset({"rendering", "security"}),
    # Untrusted file parsing lives only in the sandboxed parser (ADR 0009).
    "pypdf": frozenset({"security"}),
    "PIL": frozenset({"security"}),
    "defusedxml": frozenset({"security"}),
    "zipfile": frozenset({"security"}),
    "pickle": frozenset(),
    "marshal": frozenset(),
    "shelve": frozenset(),
}


@dataclass(frozen=True)
class ImportRef:
    source_file: Path
    line: int
    target: str  # fully qualified module or name


def _iter_imports(root: Path, package: str) -> Iterator[ImportRef]:
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root).with_suffix("")
        parts = [package, *rel.parts]
        if parts[-1] == "__init__":
            parts = parts[:-1]
        module_package = parts if path.name == "__init__.py" else parts[:-1]
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    yield ImportRef(path, node.lineno, alias.name)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = module_package[: len(module_package) - node.level + 1]
                    prefix = ".".join(base + ([node.module] if node.module else []))
                else:
                    prefix = node.module or ""
                for alias in node.names:
                    yield ImportRef(path, node.lineno, f"{prefix}.{alias.name}")


def _subpackage_of(path: Path) -> str | None:
    rel = path.relative_to(BACKEND_SRC)
    return rel.parts[0] if len(rel.parts) > 1 else None


def _backend_imports() -> list[ImportRef]:
    return list(_iter_imports(BACKEND_SRC, "phimai"))


def test_every_subpackage_has_declared_dependencies() -> None:
    on_disk = {p.name for p in BACKEND_SRC.iterdir() if (p / "__init__.py").exists()}
    assert on_disk == set(ALLOWED_DEPENDENCIES), (
        "new subpackage needs an ADR and an allowlist entry"
    )


def test_allowlist_is_acyclic() -> None:
    visiting: set[str] = set()
    done: set[str] = set()

    def visit(node: str, trail: tuple[str, ...]) -> None:
        if node in done:
            return
        if node in visiting:
            pytest.fail("cycle in allowed dependencies: " + " -> ".join((*trail, node)))
        visiting.add(node)
        for dep in ALLOWED_DEPENDENCIES[node]:
            assert dep in ALLOWED_DEPENDENCIES, f"unknown dependency {dep} of {node}"
            visit(dep, (*trail, node))
        visiting.discard(node)
        done.add(node)

    for name in ALLOWED_DEPENDENCIES:
        visit(name, ())


def test_backend_imports_respect_allowed_dependencies() -> None:
    violations = []
    for ref in _backend_imports():
        source = _subpackage_of(ref.source_file)
        if source is None or not ref.target.startswith("phimai."):
            continue
        target = ref.target.split(".")[1]
        if (
            target in ALLOWED_DEPENDENCIES
            and target != source
            and target not in ALLOWED_DEPENDENCIES[source]
        ):
            violations.append(
                f"{ref.source_file.relative_to(REPO_ROOT)}:{ref.line} {source} -> {target}"
            )
    assert not violations, "forbidden module dependencies:\n" + "\n".join(violations)


def test_no_cross_module_private_imports() -> None:
    violations = []
    for ref in _backend_imports():
        source = _subpackage_of(ref.source_file)
        parts = ref.target.split(".")
        if parts[0] != "phimai" or len(parts) < 3 or parts[1] == source:
            continue
        if any(part.startswith("_") and not part.startswith("__") for part in parts[2:]):
            violations.append(f"{ref.source_file.relative_to(REPO_ROOT)}:{ref.line} {ref.target}")
    assert not violations, "private names imported across modules:\n" + "\n".join(violations)


def test_library_ownership() -> None:
    violations = []
    for ref in _backend_imports():
        library = ref.target.split(".")[0]
        if library not in LIBRARY_OWNERS:
            continue
        source = _subpackage_of(ref.source_file)
        if source not in LIBRARY_OWNERS[library]:
            violations.append(
                f"{ref.source_file.relative_to(REPO_ROOT)}:{ref.line} {source} imports {library}"
            )
    assert not violations, "library used outside its owning module:\n" + "\n".join(violations)


def test_backend_never_imports_composition_roots() -> None:
    bad = [
        ref
        for ref in _backend_imports()
        if ref.target.split(".")[0] in {"phimai_api", "phimai_worker"}
    ]
    assert not bad, f"backend imports a composition root: {bad}"


@pytest.mark.parametrize(
    ("root", "package", "forbidden"),
    [(API_SRC, "phimai_api", "phimai_worker"), (WORKER_SRC, "phimai_worker", "phimai_api")],
)
def test_composition_roots_are_independent(root: Path, package: str, forbidden: str) -> None:
    refs = list(_iter_imports(root, package))
    assert refs, f"no sources found under {root}"
    bad = [ref for ref in refs if ref.target.split(".")[0] in {forbidden, "pickle", "marshal"}]
    assert not bad, f"{package} imports forbidden modules: {bad}"
