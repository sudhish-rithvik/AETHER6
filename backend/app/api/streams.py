"""WebSocket streams.

Each connection polls the service at the refresh rate and sends only what is new. A slow client
therefore skips frames and never holds up the simulation.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..experiments import Experiments
from ..service import SimulationService

router = APIRouter()
Poll = Callable[[], Any | None]


async def _stream(socket: WebSocket, poll: Poll) -> None:
    await socket.accept()
    interval = 1 / socket.app.state.settings.refresh_hz

    async def send() -> None:
        while True:
            message = await asyncio.to_thread(poll)
            if message is not None:
                await socket.send_json(message)
            await asyncio.sleep(interval)

    sender = asyncio.create_task(send())
    try:
        while True:  # notices when the client leaves, even if there is nothing to send
            await socket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        sender.cancel()
        await asyncio.gather(sender, return_exceptions=True)


@router.websocket("/ws/network")
async def network(socket: WebSocket) -> None:
    """Simulation status, stations and devices, whenever something changed."""
    service: SimulationService = socket.app.state.service
    last: list[Any] = [None]

    def poll() -> Any | None:
        state = service.describe()
        if state == last[0]:
            return None
        frame = service.frame()
        last[0] = frame["simulation"]
        return frame

    await _stream(socket, poll)


@router.websocket("/ws/telemetry")
async def telemetry(socket: WebSocket) -> None:
    """Every network-level sample, without gaps, in batches."""
    service: SimulationService = socket.app.state.service
    seen: dict[str, Any] = {"run_id": "", "sequence": 0}

    def poll() -> Any | None:
        with service.lock:
            if service.run_id != seen["run_id"]:
                seen.update(run_id=service.run_id, sequence=0)
            sequence, rows = service.metrics_since(seen["sequence"])
            seen["sequence"] = sequence
            return {"run_id": service.run_id, "rows": rows} if rows else None

    await _stream(socket, poll)


@router.websocket("/ws/events")
async def events(socket: WebSocket) -> None:
    service: SimulationService = socket.app.state.service
    seen: dict[str, Any] = {"run_id": "", "count": 0}

    def poll() -> Any | None:
        with service.lock:
            if service.run_id != seen["run_id"]:
                seen.update(run_id=service.run_id, count=0)
            new = service.events_since(seen["count"])
            seen["count"] = seen["count"] + len(new)
            return {"run_id": service.run_id, "events": new} if new else None

    await _stream(socket, poll)


@router.websocket("/ws/healing")
async def healing(socket: WebSocket) -> None:
    """All incidents and decisions whenever one changes, and the new controller actions."""
    service: SimulationService = socket.app.state.service
    seen: dict[str, Any] = {"run_id": "", "incidents": None, "actions": 0, "decisions": None}

    def poll() -> Any | None:
        with service.lock:
            if service.run_id != seen["run_id"]:
                seen.update(run_id=service.run_id, incidents=None, actions=0, decisions=None)
            incidents = service.incidents()
            actions = service.actions_since(seen["actions"])
            state = service.healing_state()
            same = incidents == seen["incidents"] and state == seen["decisions"]
            if same and not actions:
                return None
            count = seen["actions"] + len(actions)
            seen.update(incidents=incidents, actions=count, decisions=state)
            return {"run_id": service.run_id, "incidents": incidents, "actions": actions, **state}

    await _stream(socket, poll)


@router.websocket("/ws/predictions")
async def predictions(socket: WebSocket) -> None:
    service: SimulationService = socket.app.state.service
    seen: list[Any] = ["", -1.0]

    def poll() -> Any | None:
        with service.lock:
            key = [service.run_id, service.latest.time_s if service.latest else 0.0]
            if key == seen:
                return None
            seen[:] = key
        return {"run_id": key[0], "predictions": service.predictions()}

    await _stream(socket, poll)


@router.websocket("/ws/twin")
async def twin(socket: WebSocket) -> None:
    """The twin's agreement with the network, whenever a new check is available."""
    service: SimulationService = socket.app.state.service
    seen: list[Any] = ["", -1]

    def poll() -> Any | None:
        with service.lock:
            state = service.twin_state()
            key = [service.run_id, len(state["checks"]) if state else 0]
            if key == seen:
                return None
            seen[:] = key
        return {"run_id": key[0], "twin": state}

    await _stream(socket, poll)


@router.websocket("/ws/experiments")
async def experiments(socket: WebSocket) -> None:
    """The list of experiments with their progress, whenever it changes."""
    found: Experiments = socket.app.state.experiments
    last: list[Any] = [None]

    def poll() -> Any | None:
        now = found.list()
        if now == last[0]:
            return None
        last[0] = now
        return {"experiments": now}

    await _stream(socket, poll)
