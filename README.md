# LeadBridge

LeadBridge is a Python backend for sales teams. Its goal is to qualify inbound
leads with AI and deliver qualification results to the team's CRM so sales
representatives can prioritize follow-up.

## Initial scope

The first release exposes a liveness check. `GET /health` returns HTTP 200
with `{"status": "ok"}` when the FastAPI application can serve requests.
Lead qualification and CRM delivery are planned for later releases.
SQLAlchemy and psycopg are included for future PostgreSQL access.

## Local development

With uv and Python 3.13, run these commands from the repository root:

```sh
uv sync --locked
uv run leadbridge
```

Open [the health endpoint](http://127.0.0.1:8000/health) to check the running
service. The app and its tests run without a database or credentials.
`.env.example` shows the PostgreSQL URL format for future configuration.

Run the test suite with `uv run --locked pytest`.
