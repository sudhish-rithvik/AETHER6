# API reference

`uv run aether6 serve` starts the server. The full, always current list of endpoints with their
schemas is generated from the code: http://127.0.0.1:8000/docs. This page covers what that list
does not show.

## Behaviour

- There is one simulation. `POST /api/simulation/create` replaces it, with either
  `{"preset": "01_base_station_failure"}` or `{"config": {...}}`, an optional `seed`
  and an optional `controller` (see `GET /api/controllers`).
- `POST /api/simulation/{start|pause|resume|stop|reset}`. `reset` starts the same scenario over.
- `PUT /api/simulation/speed` with `{"speed": 10}` runs ten times faster than real time; `0` means
  as fast as possible.
- `POST /api/events` injects a fault now; the `time_s` of the event is replaced by the current time.
- A run changed by hand has `manual_actions > 0`. Its configuration alone does not reproduce it.
- The unified controller acts by itself or only recommends (`PUT /api/healing/mode`). A proposal is
  carried out with `POST /api/healing/execute`, and the newest decision undone with
  `POST /api/healing/rollback`.
- Experiments run in the background, one at a time, next to the live simulation. `POST
  /api/experiments` stores a plan, `/start` begins or continues it, `/cancel` keeps the finished
  runs, `/results` compares the runs finished so far, and `/export` returns a ZIP file with the plan,
  every run, tables and figures. At most 2000 runs per experiment; larger ones belong on the
  [command line](experiment_protocol.md).
- Errors: 409 the command does not fit the current state, 422 invalid input, 403 request from a
  foreign web page, 400 unexpected host name.

## Live streams

| Path | Message |
|---|---|
| `/ws/network` | `{simulation, base_stations, devices}`: the current state. `devices` holds one array per attribute |
| `/ws/telemetry` | `{run_id, rows}`: network rows since the last message; a new connection receives the whole run first |
| `/ws/events` | `{run_id, events}`: log entries, sent in the same way |
| `/ws/twin` | `{run_id, twin}`: error, confidence and all checks of the digital twin, after every check |
| `/ws/predictions` | `{run_id, predictions}`: the latest predictions, or null (no models, or first minute of a run) |
| `/ws/healing` | `{run_id, incidents, actions}`: all incidents whenever one changes, and new actions |
| `/ws/experiments` | `{experiments}`: every experiment with its progress, whenever something changes |

A changed `run_id` means that a new run has replaced the old one.

## Settings

Environment variables, all optional:

| Variable | Default | Meaning |
|---|---|---|
| `AETHER6_HOST`, `AETHER6_PORT` | `127.0.0.1`, `8000` | Where to listen |
| `AETHER6_DATABASE` | `runs/aether6.db` | SQLite file |
| `AETHER6_MODELS` | `models/default` | Trained prediction models |
| `AETHER6_EXPERIMENTS` | `runs/experiments` | Results of experiments |
| `AETHER6_EXPERIMENT_JOBS` | half of the cores | Runs at the same time |
| `AETHER6_REFRESH_HZ` | `5` | Live updates per second (1 to 20) |
| `AETHER6_KEPT_RUNS` | `20` | Older runs are deleted |
| `AETHER6_ALLOWED_ORIGINS` | the development server | Web pages allowed to use the API |
| `AETHER6_ALLOWED_HOSTS` | `localhost,127.0.0.1` | Accepted host names |

There is no login. Do not make the server reachable from other computers.
