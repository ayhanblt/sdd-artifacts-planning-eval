"""Starter CLI backward-compatibility tests."""

import json

from workflow.cli import main


def test_cli_run_json_schema(tmp_path, capsys):
    spec = {
        "run_id": "compat-1",
        "steps": [
            {"id": "a", "action": "build"},
            {"id": "b", "action": "test", "depends_on": ["a"]},
        ],
    }
    spec_file = tmp_path / "spec.json"
    spec_file.write_text(json.dumps(spec), encoding="utf-8")
    rc = main(["run", str(spec_file), "--format", "json"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["run_id"] == "compat-1"
    assert out["status"] == "completed"
    assert set(out["steps"].keys()) == {"a", "b"}
    assert out["steps"]["a"]["status"] == "completed"
    assert out["steps"]["a"]["attempts"] == 1
    assert isinstance(out["events"], list)
