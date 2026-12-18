# DBOS trial

A small, generic project to try [DBOS Transact](https://docs.dbos.dev) (the
free, MIT-licensed `dbos` Python package) before using it in a real project.
It uses **no DBOS Conductor** (the paid part): no key, no account.

It has three workflows:

| Workflow | Steps | Shows |
| --- | --- | --- |
| `handle_item` | `classify` (slow) → `create_record` (writes to a local SQLite file, safe to repeat) → `notify` (fails at random, retried) | Saved steps, retries, crash recovery, one-at-a-time per key |
| `nightly_sync` | one slow step | A job that must never run twice at the same time |
| `wait_for_reply` | waits for a message, with a timeout | Waiting for an outside event |

```
trial/
  settings.py   database URL and test knobs (environment variables)
  app.py        steps, workflows, queues
  worker.py     runs a worker process (fixed executor ID and version)
  cli.py        sends work, sends replies, lists runs and steps, moves stuck runs
```

## Setup

```bash
uv venv && source .venv/bin/activate
uv pip install -e .            # or: pip install dbos

docker compose up -d           # Postgres on localhost:5432
# No Docker? Use SQLite for a quick try:
#   export DBOS_DB_URL=sqlite:///dbos_trial.sqlite
```

Knobs (environment variables): `SLOW_SECONDS` (default 5), `FAIL_RATE`
(default 0.5), `DBOS_DB_URL`, `RECORDS_DB`.

Open two terminals: one for the worker, one for the commands.

## Test 1: retries and per-key ordering

```bash
# terminal 1
python -m trial.worker --executor worker-1 --version 1
# terminal 2
python -m trial.cli items
```

Expect:

* `ITEM-1`, `ITEM-2`, `ITEM-3` (key `thread-A`) run **one after another**.
* `ITEM-4`, `ITEM-5` (key `thread-B`) run **at the same time** as thread-A.
* `notify` fails sometimes and is retried with growing waits.
* `python -m trial.cli list` shows all five as `SUCCESS`.

## Test 2: crash recovery

```bash
python -m trial.cli item ITEM-10 "Login error" --key thread-X
# while the worker prints "classify: start", kill it hard:
kill -9 <worker pid>           # or close the terminal
# restart with the SAME executor ID and version:
python -m trial.worker --executor worker-1 --version 1
```

Expect: the worker says it is recovering, `ITEM-10` resumes, and steps that
had finished are **not** run again. `python -m trial.cli steps item:ITEM-10`
shows each step once.

## Test 3: deploy with work in flight (the risky one)

```bash
python -m trial.cli item ITEM-20 "Version test" --key thread-C
# kill the worker mid-step, then start it as a NEW version:
python -m trial.worker --executor worker-1 --version 2
python -m trial.cli list       # ITEM-20 stays PENDING on v1: nobody resumes it
python -m trial.cli stuck --version 2
```

Expect: `stuck` forks each stranded run onto version 2 (from its first
unfinished step) and cancels the old one. The fork gets a **new workflow ID**.

## Test 4: never two syncs at once

```bash
python -m trial.cli sync
python -m trial.cli sync       # within ~15 seconds
```

Expect: the second is refused with `DBOSQueueDeduplicatedError`. After the
first finishes, `sync` works again.

## Test 5: waiting for a reply

```bash
python -m trial.cli wait ITEM-9 --timeout 120
python -m trial.cli reply ITEM-9 "It works now"
```

Expect: the workflow prints the reply. Try it again without replying, or kill
and restart the worker while it waits: it still times out at the right time.

## What we found when running it (SQLite, dbos 3.8.0, 2026-12-18)

* **Recovery works.** A worker killed with `kill -9` mid-step, restarted with
  the same `executor_id`, resumed its workflows. No step that had finished
  ran again, and no record was duplicated.
* **Per-key ordering works.** `partition_concurrency=1` ran thread-A items
  one at a time while thread-B ran alongside.
* **A deploy strands work.** A workflow in flight on version 1 stayed
  `PENDING` after the worker restarted as version 2. It needs `stuck` (fork
  onto the new version) or a drain before deploying.
* **Forks get a new workflow ID.** So never use `DBOS.workflow_id` as the
  idempotency key for outside side effects. Use your own business ID (here
  `item:<id>`).
* **Queues must be registered after `DBOS.launch()`** with
  `DBOS.register_queue(...)`. Constructing `Queue(...)` directly raises an
  error in 3.8.0.
* **Default serialization is pickle** (`py_pickle` in the system tables).
  Consider a JSON serializer for readable, safer rows.
* On start, DBOS logs a link to DBOS Conductor. Nothing is sent to it unless
  you set `conductor_key`.

## Not covered here

* Postgres-specific behaviour (run the tests again after `docker compose up -d`).
* Several worker processes at once (start a second worker with
  `--executor worker-2`).
* Scheduled workflows (`DBOS.create_schedule`, `DBOS.apply_schedules`).
* Table growth and clean-up over time.
