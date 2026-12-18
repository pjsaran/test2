"""
Run a worker process:

    python -m trial.worker --executor worker-1 --version 1

--executor  fixed ID for this process. Restart with the SAME ID and it recovers
            its own unfinished workflows (what systemd would do).
--version   application version. Workflows only resume on a worker with the
            same version. Leave it out to see DBOS's default (a hash of the code).
"""
import argparse
import time

from dbos import DBOS, DBOSConfig

from . import app  # noqa: F401  registers the workflows and queues
from .settings import DB_URL


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--executor", default="worker-1")
    parser.add_argument("--version", default=None)
    args = parser.parse_args()

    config: DBOSConfig = {
        "name": "dbos-trial",
        "system_database_url": DB_URL,
        "executor_id": args.executor,
    }
    if args.version:
        config["application_version"] = args.version

    DBOS(config=config)
    DBOS.launch()
    app.register_queues()
    print(f"worker {args.executor} running, version {DBOS.application_version}. Ctrl+C to stop.",
          flush=True)
    while True:
        time.sleep(1)


if __name__ == "__main__":
    main()
