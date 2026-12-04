import json
import subprocess
from pathlib import Path

import pytest

ZERO_GUID = "00000000-0000-0000-0000-000000000000"


class RepoBuilder:
    """Builds a throw-away git repository shaped like Progetto/<Area>/<Project>/..."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.git("init", "-q", "-b", "test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "test")

    def git(self, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, text=True).stdout

    def write(self, relative: str, content: str) -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)

    def read(self, relative: str) -> str:
        return (self.root / relative).read_text()

    def add_semantic_model(self, area: str, project: str, name: str, logical_id: str = ZERO_GUID) -> None:
        base = f"{area}/{project}/{name}.SemanticModel"
        self.write(f"{base}/.platform", _platform("SemanticModel", name, logical_id))
        self.write(f"{base}/definition.pbism", '{"version": "4.2", "settings": {}}')
        self.write(f"{base}/definition/model.tmdl", "model Model\n")

    def add_report(self, area: str, project: str, name: str, model_name: str, model_path: str | None = None) -> None:
        base = f"{area}/{project}/{name}.Report"
        self.write(f"{base}/.platform", _platform("Report", name, ZERO_GUID))
        by_path = model_path or f"../{model_name}.SemanticModel"
        pbir = {"version": "4.0", "datasetReference": {"byPath": {"path": by_path}}}
        self.write(f"{base}/definition.pbir", json.dumps(pbir, indent=2))

    def commit(self, message: str = "commit") -> None:
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)

    def status(self) -> str:
        return self.git("status", "--porcelain")


def _platform(item_type: str, name: str, logical_id: str) -> str:
    return json.dumps({"metadata": {"type": item_type, "displayName": name}, "config": {"version": "2.0", "logicalId": logical_id}})


@pytest.fixture
def repo(tmp_path: Path) -> RepoBuilder:
    root = tmp_path / "repo"
    root.mkdir()
    return RepoBuilder(root)
