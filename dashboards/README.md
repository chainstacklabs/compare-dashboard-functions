# Compare dashboards

The Grafana dashboards behind [Chainstack Compare](https://compare.chainstack.com/), one JSON file per dashboard in `dashboards/`: a global and three regional dashboards per chain, plus an internal probe-route dashboard. `grafana_sync.py` syncs them with Grafana Cloud. This is a separate uv project, not deployed to Vercel.

Grafana is the source of truth. Pull before editing, edit the files, then push.

## Setup

Create `.env` from [`.env.example`](.env.example):

- `GRAFANA_URL`: the Grafana instance
- `GRAFANA_TOKEN`: a service account token that can edit the dashboards
- `GRAFANA_FOLDER`: the title of the Grafana folder that holds them

## Usage

```bash
uv run grafana_sync.py status                 # which local files differ from Grafana
uv run grafana_sync.py pull                   # download every dashboard in the folder
uv run grafana_sync.py push -m "<version note>"  # upload the changed files
uv run pytest                                 # tests
```

- `pull` overwrites the files in `dashboards/` and records each dashboard's version in `.grafana_state.json` (gitignored).
- `push` uploads only dashboards that `pull` has recorded, so it can't create a dashboard. It skips a dashboard that changed in Grafana since the last pull.
- Each push bumps the dashboard's version in Grafana. Pull afterwards and commit the files, so the repo matches Grafana again.
