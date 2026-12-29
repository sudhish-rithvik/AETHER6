# Contributing

No licence has been chosen yet. Until there is one, please ask before reusing or contributing code.

## Before a change is committed

```bash
make lint   # ruff, mypy, oxlint, TypeScript
make test   # Python and interface logic
make e2e    # the dashboard in Google Chrome
```

## Rules that protect the results

- A controller, predictor or twin may see telemetry only, never `ground_truth` or the simulator.
- Random draws must not depend on what a controller does. Otherwise runs with the same seed are no
  longer comparable. `backend/tests` checks this.
- Tune on seeds 101 to 108. Seeds from 201 up are kept for the
  [final benchmark](docs/experiment_protocol.md).
- Report every result that was planned, also a bad one, with its interval and the plan that produced it.
- Label data as simulated, predicted or measured. Cite only sources you have opened.
- Do not commit datasets, models, runs or keys. `.gitignore` covers the usual places.

## Style

Python 3.12 with type hints, 100 columns, formatted by ruff. Comments say why, not what. New
settings go into the Pydantic models in `backend/simulation/config.py`, with limits.
