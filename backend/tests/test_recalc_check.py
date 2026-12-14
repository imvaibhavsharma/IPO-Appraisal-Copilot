"""LibreOffice recalculation check on the Tonbo case (scripts/recalc_check.py): sources and the container path."""

import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("recalc_check", REPO / "backend" / "scripts" / "recalc_check.py")
rc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rc)


def test_missing_sources_are_listed_and_nothing_runs(tmp_path, capsys):
    assert rc.main(["--data", str(tmp_path)]) == 2
    out = capsys.readouterr().out
    assert "source files missing" in out and "rhp.pdf" in out and "exposure_summary.csv" in out


def test_the_default_data_folder_is_the_repos_and_the_case_is_tonbos_as_of():
    assert rc.DEFAULT_DATA == REPO / "data"
    assert rc.AS_OF.isoformat() == "2026-10-14T09:00:00+05:30" and str(rc.AMOUNT_TESTED) == "150000000"
