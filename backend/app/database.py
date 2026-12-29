"""SQLite persistence. Tables for later phases are added together with the code that fills them."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import JSON, ForeignKey, String, create_engine, delete, event, select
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


class Database:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(f"sqlite:///{path}")

        @event.listens_for(self.engine, "connect")
        def _pragmas(connection: Any, _: Any) -> None:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA journal_mode=WAL")

        Base.metadata.create_all(self.engine)
        self.session: sessionmaker[Session] = sessionmaker(self.engine, expire_on_commit=False)

    def prune_runs(self, keep: int) -> None:
        """Delete the oldest runs beyond `keep`, with their telemetry and events."""
        with self.session.begin() as session:
            newest = select(RunRow.id).order_by(RunRow.created_at.desc(), RunRow.id.desc())
            session.execute(delete(RunRow).where(RunRow.id.not_in(newest.limit(keep))))

    def close(self) -> None:
        self.engine.dispose()
