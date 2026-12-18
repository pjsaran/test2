import os

# Postgres (docker compose up -d) by default. For a quick try without Docker:
#   export DBOS_DB_URL=sqlite:///dbos_trial.sqlite
DB_URL = os.environ.get("DBOS_DB_URL", "postgresql://trial:trial@localhost:5432/dbos_trial")

# Our own "external system": a tiny SQLite file standing in for ServiceNow.
RECORDS_DB = os.environ.get("RECORDS_DB", "records.sqlite")

SLOW_SECONDS = float(os.environ.get("SLOW_SECONDS", "5"))  # how long the slow step takes
FAIL_RATE = float(os.environ.get("FAIL_RATE", "0.5"))       # chance the flaky step fails
