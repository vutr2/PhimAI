"""Install the pinned embedding models into a local directory, verified file by file (ADR 0012).

    python3 scripts/prepare_models.py                 # from the local Hugging Face cache
    python3 scripts/prepare_models.py --download      # server: fetch the pinned revision

Only the files listed in infra/models.lock.json are installed, and each must match its pinned
sha256. The lock's repo, revision and file paths are validated before they form a URL or a path:
a full 40-hex commit (never a branch), plain relative paths (no "..", no absolute paths). Pickle
formats (.bin, .pt, .pkl) are never installed, whatever the cache contains. The source is found
by content hash, so it does not matter which cached snapshot holds a file. Exits non-zero,
installing nothing further, on any mismatch. Prints no secrets (the models are public).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / "infra/models.lock.json"
DEFAULT_TARGET = ROOT / "infra/.data/models"
HF_CACHE = Path(os.environ.get("HF_HUB_CACHE", Path.home() / ".cache/huggingface/hub"))
FORBIDDEN_SUFFIXES = (".bin", ".pt", ".pth", ".pkl", ".pickle", ".ckpt")
CHUNK = 1 << 20
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*")
REVISION = re.compile(r"[0-9a-f]{40}")
SHA256 = re.compile(r"[0-9a-f]{64}")
PATH_PART = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")


def checked_lock_entry(name: str, model: dict[str, object]) -> tuple[str, str, dict[str, str]]:
    """Validate one lock entry; return (repo, revision, {relative path: sha256})."""
    if not PATH_PART.fullmatch(name) or name in {".", ".."}:
        raise SystemExit("invalid model name in the lock")
    repo, revision = str(model.get("repo", "")), str(model.get("revision", ""))
    if not REPO.fullmatch(repo) or ".." in repo:
        raise SystemExit(f"{name}: invalid repo in the lock")
    if not REVISION.fullmatch(revision):
        raise SystemExit(f"{name}: revision must be a full commit hash")
    raw = model.get("files")
    if not isinstance(raw, dict) or not raw:
        raise SystemExit(f"{name}: the lock lists no files")
    files: dict[str, str] = {}
    for relative, spec in raw.items():
        parts = str(relative).split("/")
        if not all(PATH_PART.fullmatch(part) and part != ".." for part in parts):
            raise SystemExit(f"{name}: unsafe file path in the lock")
        if str(relative).endswith(FORBIDDEN_SUFFIXES):
            raise SystemExit(f"{name}: {relative} is a pickle format and is never installed")
        expected = spec.get("sha256") if isinstance(spec, dict) else None
        if not isinstance(expected, str) or not SHA256.fullmatch(expected):
            raise SystemExit(f"{name}: {relative} has no valid sha256 pin")
        files[str(relative)] = expected
    return repo, revision, files


def matches(path: Path, expected_sha256: str) -> bool:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(CHUNK):
            h.update(block)
    return h.hexdigest() == expected_sha256


def cached_candidates(repo: str, relative: str) -> list[Path]:
    snapshots = HF_CACHE / f"models--{repo.replace('/', '--')}" / "snapshots"
    return sorted(p for p in snapshots.glob(f"*/{relative}") if p.is_file())


def download(repo: str, revision: str, relative: str, destination: Path) -> None:
    # repo, revision and relative were validated by checked_lock_entry: the URL is always https to
    # huggingface.co, and whatever arrives is checked against the pinned sha256 before install.
    url = f"https://huggingface.co/{repo}/resolve/{revision}/{relative}"
    if not url.startswith("https://huggingface.co/"):
        raise SystemExit("refusing a non-Hugging Face URL")
    opened = urllib.request.urlopen(url, timeout=60)  # nosemgrep: dynamic-urllib-use-detected
    with opened as response, destination.open("wb") as out:
        shutil.copyfileobj(response, out, CHUNK)


def install(name: str, model: dict[str, object], target: Path, allow_download: bool) -> None:
    repo, revision, files = checked_lock_entry(name, model)
    final = target / name / revision
    final.mkdir(parents=True, exist_ok=True)
    for relative, expected in files.items():
        destination = final / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.is_file() and matches(destination, expected):
            print(f"  ok (already installed) {name}/{relative}")
            continue
        source = next((c for c in cached_candidates(repo, relative) if matches(c, expected)), None)
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False) as tmp:
            staging = Path(tmp.name)
        try:
            if source is not None:
                shutil.copyfile(source, staging)  # follows symlinks: a real file is installed
            elif allow_download:
                download(repo, revision, relative, staging)
            else:
                raise SystemExit(
                    f"{name}: no cached copy of {relative} matches the pinned hash "
                    "(run with --download on a machine that may fetch it)"
                )
            if not matches(staging, expected):
                raise SystemExit(f"{name}: {relative} does not match the pinned hash")
            staging.chmod(0o444)
            staging.replace(destination)
            print(f"  installed {name}/{relative} ({'cache' if source else 'download'})")
        finally:
            staging.unlink(missing_ok=True)
    (target / name / "current").unlink(missing_ok=True)
    (target / name / "current").symlink_to(revision)  # relative link: valid inside containers


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--target", type=Path, default=DEFAULT_TARGET)
    parser.add_argument("--download", action="store_true", help="fetch files missing from cache")
    parser.add_argument("--only", choices=["bge-m3", "bge-reranker-v2-m3"], action="append")
    args = parser.parse_args()
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    for name, model in lock["models"].items():
        if args.only and name not in args.only:
            continue
        print(f"{name} @ {model['revision'][:12]}")
        install(name, model, args.target, args.download)
    print(f"models ready in {args.target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
