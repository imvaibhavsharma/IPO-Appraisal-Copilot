"""Source manifest checker (scripts/check_sources.py) and the committed data/sources.yaml."""

import hashlib
import importlib.util
import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("check_sources", REPO / "backend" / "scripts" / "check_sources.py")
cs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cs)


def entry(path: str, data: bytes) -> dict:
    return {"path": path, "what": "test", "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def test_statuses(tmp_path):
    (tmp_path / "tonbo").mkdir()
    (tmp_path / "tonbo" / "good.pdf").write_bytes(b"same")
    (tmp_path / "tonbo" / "edited.pdf").write_bytes(b"edited")
    (tmp_path / "tonbo" / "extra.pdf").write_bytes(b"x")
    (tmp_path / ".gitkeep").write_bytes(b"")
    manifest = {"files": [entry("tonbo/good.pdf", b"same"), entry("tonbo/edited.pdf", b"origin"),
                          entry("tonbo/gone.pdf", b"gone")],
                "wanted": [{"path": "tonbo/hindi.pdf", "why": "OCR"}]}
    got = {p: s for p, s, _ in cs.check(manifest, tmp_path)}
    assert got == {"tonbo/good.pdf": cs.OK, "tonbo/edited.pdf": cs.CHANGED, "tonbo/gone.pdf": cs.MISSING,
                   "tonbo/hindi.pdf": cs.WANTED, "tonbo/extra.pdf": cs.UNLISTED}


def test_committed_manifest_is_well_formed():
    manifest = yaml.safe_load((REPO / "data" / "sources.yaml").read_text(encoding="utf-8"))
    paths = [e["path"] for e in manifest["files"]]
    assert len(paths) == len(set(paths))
    for e in manifest["files"]:
        assert re.fullmatch(r"[0-9a-f]{64}", e["sha256"]), e["path"]
        assert e["as_of"] in {"before", "same day", "after"}
        assert e["share"] in {"public filing", "third-party site"}
        assert not e["path"].startswith(("private/", "/")) and ".." not in e["path"]
    assert "tonbo/rhp.pdf" in paths
