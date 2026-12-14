"""
Checks the local source PDFs in data/raw/ against data/sources.yaml (SHA-256 and size), so every teammate works
from identical files. The PDFs live in the team's shared Drive, never in git.

Inputs:   data/sources.yaml, files under data/raw/
Outputs:  one line per file (ok, missing, changed, not listed, wanted); exit code 1 if a listed file is missing
          or changed
Tests:    tests/test_check_sources.py
Usage:    cd backend && python scripts/check_sources.py
Status:   done (see docs/file-ownership.md)
"""

import hashlib
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
OK, MISSING, CHANGED, UNLISTED, WANTED = "ok", "missing", "changed", "not listed", "wanted"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def check(manifest: dict, raw_root: Path) -> list[tuple[str, str, str]]:
    """(path, status, detail) for every listed, wanted and unlisted file."""
    out = []
    listed = set()
    for entry in manifest.get("files", []):
        rel = entry["path"]
        listed.add(rel)
        path = raw_root / rel
        if not path.is_file():
            out.append((rel, MISSING, entry.get("what", "")))
        elif path.stat().st_size != entry["bytes"] or sha256(path) != entry["sha256"]:
            out.append((rel, CHANGED, "checksum differs from data/sources.yaml"))
        else:
            out.append((rel, OK, ""))
    for entry in manifest.get("wanted", []):
        rel = entry["path"]
        listed.add(rel)
        if not (raw_root / rel).is_file():
            out.append((rel, WANTED, entry.get("why", "")))
        else:
            out.append((rel, UNLISTED, "present but not yet listed under files: add its entry"))
    for path in sorted(raw_root.rglob("*")):
        rel = path.relative_to(raw_root).as_posix()
        if path.is_file() and not path.name.startswith(".") and rel not in listed:
            out.append((rel, UNLISTED, "add an entry to data/sources.yaml"))
    return out


def main() -> int:
    manifest = yaml.safe_load((REPO / "data" / "sources.yaml").read_text(encoding="utf-8"))
    results = check(manifest, REPO / "data" / "raw")
    for rel, status, detail in results:
        print(f"{status:11} {rel}" + (f"  ({detail})" if detail else ""))
    bad = [r for r in results if r[1] in (MISSING, CHANGED)]
    print(f"\n{sum(r[1] == OK for r in results)} ok, {len(bad)} missing or changed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
