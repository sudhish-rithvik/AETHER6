"""SQLite persistence. Tables for later phases are added together with the code that fills them."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    ForeignKey,
    String,
    create_engine,
    delete,
    event,
    inspect,
    select,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON}  # noqa: RUF012


class ScenarioRow(Base):
    __tablename__ = "scenarios"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    config: Mapped[dict[str, Any]]
    updated_at: Mapped[str] = mapped_column(default=_now, onupdate=_now)


class RunRow(Base):
    __tablename__ = "simulation_runs"
    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    seed: Mapped[int]
    controller: Mapped[str] = mapped_column(default="none", server_default="none")
    status: Mapped[str]
    config: Mapped[dict[str, Any]]
    config_sha256: Mapped[str]
    created_at: Mapped[str] = mapped_column(default=_now)
    simulated_s: Mapped[float] = mapped_column(default=0.0)
    # Runs that were steered by hand cannot be repeated from their configuration alone
    manual_actions: Mapped[int] = mapped_column(default=0)
    summary: Mapped[dict[str, Any] | None]


def _run_key() -> Mapped[str]:
    return mapped_column(ForeignKey("simulation_runs.id", ondelete="CASCADE"), index=True)


class BaseStationRow(Base):
    __tablename__ = "base_stations"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = _run_key()
    base_station_id: Mapped[str]
    cell_type: Mapped[str]
    x_m: Mapped[float]
    y_m: Mapped[float]


class DeviceRow(Base):
    __tablename__ = "devices"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = _run_key()
    device_id: Mapped[str]
    device_type: Mapped[str]


class TelemetryRow(Base):
    """One row per station and interval, plus one with source "network"."""

    __tablename__ = "telemetry"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = _run_key()
    time_s: Mapped[float]
    source: Mapped[str]
    metrics: Mapped[dict[str, Any]]


class EventRow(Base):
    __tablename__ = "event_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = _run_key()
    time_s: Mapped[float]
    type: Mapped[str]
    target: Mapped[str]
    detail: Mapped[str]


class IncidentRow(Base):
    __tablename__ = "incidents"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = _run_key()
    number: Mapped[int]
    kind: Mapped[str]
    station: Mapped[str]
    opened_s: Mapped[float]
    closed_s: Mapped[float | None]
    evidence: Mapped[str]


class ActionRow(Base):
    __tablename__ = "controller_actions"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = _run_key()
    time_s: Mapped[float]
    kind: Mapped[str]
    station: Mapped[str]
    value: Mapped[str | None]
    reason: Mapped[str]
    incident: Mapped[int | None]
    outcome: Mapped[str]


class DecisionRow(Base):
    """What the unified controller considered, chose and observed afterwards."""

    __tablename__ = "controller_decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = _run_key()
    time_s: Mapped[float]
    decision: Mapped[dict[str, Any]]


class TwinEvaluationRow(Base):
    """What the digital twin predicted for a set of options."""

    __tablename__ = "twin_evaluations"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = _run_key()
    time_s: Mapped[float]
    result: Mapped[dict[str, Any]]


class PredictionRow(Base):
    """What the models predicted for every station at one time."""

    __tablename__ = "predictions"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = _run_key()
    time_s: Mapped[float]
    result: Mapped[dict[str, Any]]


class AnomalyRow(Base):
    """A station that looked more unusual than 99 % of normal operation (score above 1)."""

    __tablename__ = "anomalies"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = _run_key()
    time_s: Mapped[float]
    station: Mapped[str]
    score: Mapped[float]


class ExperimentRow(Base):
    __tablename__ = "experiments"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    plan: Mapped[dict[str, Any]]
    status: Mapped[str]
    error: Mapped[str | None]
    finished: Mapped[int] = mapped_column(default=0)
    total: Mapped[int]
    created_at: Mapped[str] = mapped_column(default=_now)


class ExperimentResultRow(Base):
    """One run. Everything else about it is in the experiment's `runs.jsonl`."""

    __tablename__ = "experiment_results"
    id: Mapped[int] = mapped_column(primary_key=True)
    experiment_id: Mapped[int] = mapped_column(
        ForeignKey("experiments.id", ondelete="CASCADE"), index=True
    )
    case: Mapped[str]
    controller: Mapped[str]
    seed: Mapped[int]
    config_sha256: Mapped[str]
    metrics: Mapped[dict[str, Any]]


class Database:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(f"sqlite:///{path}")

        @event.listens_for(self.engine, "connect")
        def _pragmas(connection: Any, _: Any) -> None:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA journal_mode=WAL")

        Base.metadata.create_all(self.engine)
        # Databases written before Phase 3 lack this column
        columns = {c["name"] for c in inspect(self.engine).get_columns("simulation_runs")}
        if "controller" not in columns:
            with self.engine.begin() as connection:
                connection.execute(
                    text(
                        "ALTER TABLE simulation_runs "
                        "ADD COLUMN controller VARCHAR NOT NULL DEFAULT 'none'"
                    )
                )
        self.session: sessionmaker[Session] = sessionmaker(self.engine, expire_on_commit=False)

    def prune_runs(self, keep: int) -> None:
        """Delete the oldest runs beyond `keep`, with their telemetry and events."""
        with self.session.begin() as session:
            newest = select(RunRow.id).order_by(RunRow.created_at.desc(), RunRow.id.desc())
            session.execute(delete(RunRow).where(RunRow.id.not_in(newest.limit(keep))))

    def close(self) -> None:
        self.engine.dispose()
