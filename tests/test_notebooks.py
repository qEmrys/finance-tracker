import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import nbformat
import pytest
from conftest import BLACK, make_tx
from nbclient import NotebookClient

from finance_tracker import db
from finance_tracker.categorize import reclassify
from finance_tracker.config import DB_NAME
from finance_tracker.transfers import TRANSFER_MCC

ROOT = Path(__file__).parents[1]
SPENDING_NOTEBOOK = ROOT / "notebooks" / "spending.ipynb"
UNKNOWN_MCC = 7399
HISTORY_DAYS = 150
STEP_DAYS = 10


def repository_notebooks() -> list[Path]:
    """Notebooks that are in git or would be added by `git add`."""
    command = ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "*.ipynb"]
    names = subprocess.run(command, cwd=ROOT, check=True, capture_output=True, encoding="utf-8").stdout
    return [ROOT / name for name in names.split("\0") if name]


def cells_with_results(notebook: nbformat.NotebookNode) -> list[str]:
    return [cell.id for cell in notebook.cells if cell.get("outputs") or cell.get("execution_count")]


def test_notebooks_are_stored_without_outputs():
    paths = repository_notebooks()
    assert SPENDING_NOTEBOOK in paths
    assert {path.name: cells_with_results(nbformat.read(path, as_version=4)) for path in paths} == {
        path.name: [] for path in paths
    }


@pytest.mark.parametrize("result", [{"outputs": [nbformat.v4.new_output("stream", text="1")]}, {"execution_count": 1}])
def test_stored_results_are_detected(result):
    notebook = nbformat.v4.new_notebook(cells=[nbformat.v4.new_code_cell("1", **result)])
    assert len(cells_with_results(notebook)) == 1


def test_spending_notebook_runs_on_synthetic_data(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / DB_NAME)
    db.upsert_account(conn, BLACK)
    for days in range(0, HISTORY_DAYS, STEP_DAYS):
        time = int((datetime.now(db.LOCAL_TZ) - timedelta(days=days)).timestamp())
        for name, mcc in (("Corner Shop", 5411), ("Recipient $A$", TRANSFER_MCC), ("Mystery", UNKNOWN_MCC)):
            db.upsert_transaction(conn, BLACK["id"], make_tx(f"{name}-{days}", time, description=name, mcc=mcc))
    reclassify(conn, [])
    conn.commit()
    conn.close()
    monkeypatch.setenv("DATA_DIR", str(tmp_path))

    notebook = nbformat.read(SPENDING_NOTEBOOK, as_version=4)
    NotebookClient(notebook, timeout=120, resources={"metadata": {"path": str(SPENDING_NOTEBOOK.parent)}}).execute()

    tables = [
        o.data["text/html"] for c in notebook.cells for o in c.get("outputs", []) if "text/html" in o.get("data", {})
    ]
    assert any("Mystery" in table for table in tables)
