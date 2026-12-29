"""Runs planned experiments in the background, one at a time."""

from __future__ import annotations

import io
import logging
import shutil
import threading
import zipfile
from pathlib import Path
from typing import Any

from sqlalchemy import select, update

from backend.experiments import report
from backend.experiments.benchmark import Plan, read_runs, run_plan

from .database import Database, ExperimentResultRow, ExperimentRow
from .service import Conflict

logger = logging.getLogger("uvicorn.error")
MAX_RUNS = 2000


class Unknown(KeyError):
    """There is no experiment with this number."""


class Experiments:
    def __init__(self, database: Database, folder: Path, jobs: int, max_links: int) -> None:
        self.database, self.folder, self.jobs, self.max_links = database, folder, jobs, max_links
        self._lock, self._drawing = threading.Lock(), threading.Lock()
        self._thread: threading.Thread | None = None
        self._cancel = threading.Event()
        with database.session.begin() as session:  # the server was stopped in the middle
            session.execute(
                update(ExperimentRow)
                .where(ExperimentRow.status.in_(("running", "cancelling")))
                .values(status="interrupted")
            )

    def create(self, plan: Plan) -> dict[str, Any]:
        if plan.size > MAX_RUNS:
            raise ValueError(f"{plan.size} runs are too many here; the limit is {MAX_RUNS}")
        for case in plan.cases:
            c = case.config
            devices = sum(d.count for d in c.devices.classes.values())
            if devices * (c.topology.num_macro + c.topology.num_small) > self.max_links:
                raise ValueError(f"{case.name}: the network is too large for this server")
        with self.database.session.begin() as session:
            row = ExperimentRow(name=plan.name, plan=plan.model_dump(mode="json"),
                                status="created", total=plan.size)  # fmt: skip
            session.add(row)
            session.flush()
            return self._view(row)

    def list(self) -> list[dict[str, Any]]:
        with self.database.session() as session:
            rows = session.scalars(select(ExperimentRow).order_by(ExperimentRow.id.desc()))
            return [self._view(r) for r in rows]

    def get(self, number: int) -> dict[str, Any]:
        with self.database.session() as session:
            row = self._row(session, number)
            return self._view(row) | {"plan": row.plan}

    def start(self, number: int) -> dict[str, Any]:
        """Starts an experiment, or continues a cancelled or interrupted one."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                raise Conflict("another experiment is still running")
            with self.database.session.begin() as session:
                row = self._row(session, number)
                if row.status == "finished":
                    raise Conflict("this experiment is already finished")
                plan = Plan.model_validate(row.plan)
                row.status, row.error = "running", None
            self._cancel = threading.Event()
            self._thread = threading.Thread(
                target=self._run, args=(number, plan, self._cancel), daemon=True
            )
            self._thread.start()
        return self.get(number)

    def cancel(self, number: int) -> dict[str, Any]:
        """Finished runs are kept, so it can be continued later."""
        with self.database.session.begin() as session:
            row = self._row(session, number)
            if row.status != "running":
                raise Conflict("this experiment is not running")
            row.status = "cancelling"
        self._cancel.set()
        return self.get(number)

    def delete(self, number: int) -> None:
        with self.database.session.begin() as session:
            row = self._row(session, number)
            if row.status in ("running", "cancelling"):
                raise Conflict("cancel the experiment first")
            session.delete(row)
        shutil.rmtree(self._path(number), ignore_errors=True)

    def results(self, number: int) -> dict[str, Any]:
        manifest, _, result = report.load(self._finished_runs(number))
        metrics = {
            key: {"label": label, "unit": unit, "better": better}
            for key, (label, unit, better, _) in report.METRICS.items()
        }
        return result | {
            "data_kind": "simulated", "git_commit": manifest["git_commit"], "metrics": metrics,
            "labels": report.LABELS,
        }  # fmt: skip

    def export(self, number: int) -> bytes:
        """A ZIP file with the plan, every run, tables, report and figures."""
        folder = self._finished_runs(number)
        with self._drawing:  # Matplotlib is not safe to use from two threads
            report.write(folder)
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            for path in sorted(p for p in folder.rglob("*") if p.is_file()):
                archive.write(path, path.relative_to(folder))
        return out.getvalue()

    def shutdown(self) -> None:
        self._cancel.set()
        if self._thread is not None:
            self._thread.join(timeout=15)

    def _run(self, number: int, plan: Plan, cancel: threading.Event) -> None:
        def progress(done: int, _: int, row: dict[str, Any] | None) -> None:
            with self.database.session.begin() as session:
                session.execute(
                    update(ExperimentRow).where(ExperimentRow.id == number).values(finished=done)
                )
                if row is not None:
                    session.add(ExperimentResultRow(
                        experiment_id=number, case=row["case"], controller=row["controller"],
                        seed=row["seed"], config_sha256=row["config_sha256"],
                        metrics=row["metrics"],
                    ))  # fmt: skip

        try:
            complete = run_plan(plan, self._path(number), self.jobs, progress, cancel)
            status, error = "finished" if complete else "cancelled", None
        except Exception as problem:
            logger.exception("experiment %s failed", number)
            status, error = "failed", f"{type(problem).__name__}: {problem}"
        with self.database.session.begin() as session:
            session.execute(
                update(ExperimentRow)
                .where(ExperimentRow.id == number)
                .values(status=status, error=error)
            )

    def _finished_runs(self, number: int) -> Path:
        self.get(number)
        folder = self._path(number)
        if not read_runs(folder):
            raise Conflict("this experiment has no finished runs yet")
        return folder

    def _path(self, number: int) -> Path:
        return self.folder / str(int(number))

    @staticmethod
    def _row(session: Any, number: int) -> ExperimentRow:
        row: ExperimentRow | None = session.get(ExperimentRow, number)
        if row is None:
            raise Unknown(number)
        return row

    @staticmethod
    def _view(row: ExperimentRow) -> dict[str, Any]:
        plan = row.plan
        return {
            "id": row.id, "name": row.name, "status": row.status, "error": row.error,
            "finished": row.finished, "total": row.total, "created_at": row.created_at,
            "controllers": plan["controllers"], "proposed": plan["proposed"],
            "cases": [c["name"] for c in plan["cases"]], "seeds": plan["seeds"],
            "first_seed": plan["first_seed"],
        }  # fmt: skip
