"""Planned experiments: running, continuing, statistics and reports."""

import csv
import importlib.util
import json
from pathlib import Path
from threading import Event

import pytest
from pydantic import ValidationError

from backend.experiments import report
from backend.experiments.benchmark import Case, Plan, load_plan, read_runs, run_plan
from backend.experiments.statistics import METRICS, analyse, holm
from backend.tests.conftest import ROOT, make_config


def small_plan(**changes):
    down = {"type": "bs_failure", "target": "BS-001", "time_s": 80, "duration_s": 30}
    values = {
        "name": "test", "controllers": ["none", "reactive"], "proposed": "reactive", "seeds": 2,
        "cases": [
            {"name": "outage", "config": make_config(duration_s=140, events=[down])},
            {"name": "random", "conditions": "random", "config": make_config(duration_s=200)},
        ],
    }  # fmt: skip
    return Plan.model_validate(values | changes)


@pytest.fixture(scope="module")
def finished(tmp_path_factory):
    folder = tmp_path_factory.mktemp("experiment")
    assert run_plan(small_plan(), folder, jobs=2)
    return folder


def test_an_interrupted_experiment_continues(finished, tmp_path):
    cancel, seen = Event(), []

    def stop(done, total, row):
        seen.append((done, total))
        if row is not None:
            cancel.set()

    assert not run_plan(small_plan(), tmp_path, 1, stop, cancel)
    partial = read_runs(tmp_path)
    assert 1 <= len(partial) < 8 and seen[0] == (0, 8)
    with (tmp_path / "runs.jsonl").open("a") as file:
        file.write('{"id": "outage/rea')  # the computer went down in the middle of a line
    with pytest.raises(ValueError, match="another experiment"):
        run_plan(small_plan(seeds=3), tmp_path)
    assert run_plan(small_plan(), tmp_path, 2)
    a, b = ({r["id"]: r["metrics"] for r in read_runs(f)} for f in (finished, tmp_path))
    assert len(a) == 8 and a == b


def test_plans_are_checked(tmp_path):
    with pytest.raises(ValidationError, match="unknown controller"):
        small_plan(controllers=["none", "magic"], proposed="none")
    with pytest.raises(ValidationError, match="proposed"):
        small_plan(proposed="energy")
    with pytest.raises(ValidationError, match="pattern"):
        Case(name="../x", config=make_config())
    folder = tmp_path / "configs/experiments"
    folder.mkdir(parents=True)
    (tmp_path / "secret.yaml").write_text("name: x")
    (folder / "p.yaml").write_text("name: p\ncases: [{scenario: ../secret.yaml}]")
    with pytest.raises(ValueError, match="outside"):
        load_plan(folder / "p.yaml")


def test_published_plans_are_valid():
    for path in (ROOT / "configs/experiments").glob("*.yaml"):
        assert load_plan(path).size > 0


def test_random_conditions_differ_by_seed_but_not_by_call():
    case = small_plan().cases[1]
    first, again, other = case.for_seed(1), case.for_seed(1), case.for_seed(2)
    assert first == again and first.events != other.events
    assert first.traffic.scale != other.traffic.scale


def test_holm_adjustment():
    assert holm([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])
    assert holm([]) == []


def test_differences_are_paired(finished):
    rows = read_runs(finished)
    result = analyse(rows, "reactive")
    entry = result["cases"]["outage"]["metrics"]["quality"]
    by = {(r["controller"], r["seed"]): r["metrics"]["qos_satisfied_ratio"] for r in rows
          if r["case"] == "outage"}  # fmt: skip
    by_hand = 100 * sum(by["reactive", s] - by["none", s] for s in (1, 2)) / 2
    assert entry["proposed_minus"]["none"]["mean"] == pytest.approx(by_hand)
    only = analyse([r for r in rows if r["controller"] == "none"], "reactive", ["none", "reactive"])
    assert only["cases"]["outage"]["seeds"] == []  # an experiment that has just begun
    rows = [r for r in rows if r["id"] != "outage/none/2"]
    assert analyse(rows, "reactive")["cases"]["outage"]["seeds"] == [1]  # only complete pairs


def test_every_reported_number_leads_to_a_run(finished):
    files = {p.name for p in report.write(finished)}
    assert {"report.md", "runs.csv", "summary.csv", "results.json"} <= files
    if importlib.util.find_spec("matplotlib"):
        assert {"differences.svg", "timeline_outage.png", "differences.pdf"} <= files
        assert "timeline_random.png" not in files
    text = (finished / "report.md").read_text()
    assert "All data is simulated" in text and "outage" in text
    runs = {r["id"]: r for r in read_runs(finished)}
    with (finished / "runs.csv").open() as file:
        for line in csv.DictReader(file):
            read = METRICS["power"][3]
            assert float(line["power"]) == pytest.approx(read(runs[line["id"]]))
    plan = json.loads((finished / "plan.json").read_text())
    assert plan["git_commit"] and Path(finished / "runs.jsonl").stat().st_size > 1000
