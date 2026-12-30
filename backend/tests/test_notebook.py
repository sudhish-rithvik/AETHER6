"""The example notebook must run on the output of the experiment engine."""

import json

from backend.experiments.benchmark import load_plan, run_plan
from backend.tests.conftest import ROOT


def test_notebook_runs(tmp_path, monkeypatch, capsys):
    plan = load_plan(ROOT / "configs/experiments/smoke.yaml")
    plan.controllers = ["none", "aether6"]
    plan.cases = [
        c.model_copy(update={"config": c.config.model_copy(update={"duration_s": 60})})
        for c in plan.cases[:1]
    ]
    (tmp_path / "configs").mkdir()
    assert run_plan(plan, tmp_path / "reports/smoke", jobs=2)
    monkeypatch.chdir(tmp_path)
    notebook = json.loads((ROOT / "notebooks/experiment.ipynb").read_text("utf-8"))
    names: dict = {}
    for cell in notebook["cells"]:
        if cell["cell_type"] == "code":
            exec("".join(cell["source"]), names)
    assert "difference" in capsys.readouterr().out
