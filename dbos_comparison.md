# DBOS Transact vs Beacon's own queue and workflow engine

* **Author:** pjsaran
* **Date:** 2026-12-18
* **Status:** Comparison for a decision. Nothing decided yet.
* **Compares:** `queue_design.md` + `workflow_engine.md` (build our own)
  against DBOS Transact, the `dbos` Python package (MIT, version 3.8.0 on
  2026-12-15, Python 3.10+), used **without** DBOS Conductor (the paid part).
* **Source:** DBOS documentation read on 2026-12-18 (links at the end).
  Items marked *(check)* were not found in the docs and need a test.

## 1. Short answer

DBOS covers almost everything we designed, often with the same idea under a
different name. It also has two features we hadn't designed yet: per-key queue
limits (which give us the thread lock) and admin commands to fork or rewind a
workflow from a chosen step.

It has three gaps that matter for Beacon, and each needs a short test before
committing (section 5):

1. **Deploys and in-flight work.** Recovery only resumes workflows started by
   the same application version, and the version is a hash of the code by
   default. Without care, a deploy can strand messages that were mid-flight.
2. **A hung call.** DBOS has no lease or kill. A sync step stuck on a network
   call stays stuck until the process restarts. Every outside call needs its
   own timeout.
3. **No global pause.** Beacon's stop switch and "service sync enabled" switch
   stay our own code.

## 2. Feature by feature

| What Beacon needs | Our design | DBOS | Gap or note |
| --- | --- | --- | --- |
| Run work in the background, survive crashes | `queue_tasks`, `FOR UPDATE SKIP LOCKED`, lease via `reserved_at` + `retry_after` | Workflows and queues in its own Postgres tables; each process recovers its own unfinished workflows when it restarts | No lease. Recovery happens on restart, which systemd provides. |
| Continue where it left off | `workflow_steps` saved by position | `@DBOS.step()`; outputs saved in `dbos.operation_outputs` | Same idea. |
| Retry rules per step | `retry=Retry(tries, backoff)` | `@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=10, backoff_rate=2.0, max_interval_seconds=900)` | Backoff is exponential (rate), not our fixed list of delays. Fine. |
| One run per message | Unique `key` on running runs | Workflow ID: `SetWorkflowID("message:outlook-support:<id>")`; a second start with the same ID returns the existing run | Same. |
| "Unique until finished" (one service sync at a time) | Unique index on `unique_key` | `SetEnqueueOptions(deduplication_id="services.sync")`; held until the workflow finishes, then released | Same as ours, built in. |
| One email per thread at a time | Advisory lock on `overlap_key`, released early once the ticket is saved | **Partitioned queue:** `partition_concurrency=1`, enqueue with `queue_partition_key=<conversation key>` | Holds for the whole workflow; no early release. See 4.2. Every message needs a key (use its own ID when it has no thread). |
| Number of workers | 2 inbox + 1 batch processes | `worker_concurrency` per process, `global_concurrency` overall | Same idea, set per queue. |
| Delays | `available_at` | `SetEnqueueOptions(delay_seconds=...)`, `DBOS.sleep(...)` | Same. |
| Timeouts | Per task; worker exits, systemd restarts it | `SetWorkflowTimeout(seconds)` cancels the run; step `timeout_seconds` only for async steps | Gap: see 4.3. |
| Failed list | `queue_failed_tasks` + `queue:failed` / `queue:retry` | Workflows in `ERROR` status; `dbos workflow list`, `resume`, `fork --step N`, `DBOS.rewind_workflow` | DBOS gives more: restart from a chosen step. |
| Scheduler (nightly sync) | `schedule:run` with unique key per run | `DBOS.create_schedule(...)` / `DBOS.apply_schedules([...])`, cron, "executed by exactly one worker process" | Missed runs can be backfilled (`automatic_backfill`). Our decision A11 says *alert* on a missed run; keep backfill off and keep our alert. |
| Wait hours or days (later phases) | `wf.sleep`, `wf.wait_for` + signals table | `DBOS.sleep`, `DBOS.recv(topic, timeout_seconds)` / `DBOS.send(workflow_id, message, topic)` | Freeing the worker while waiting (`suspend=True`) is an **Enterprise** feature. See 4.4. |
| Changing code while runs are in flight | `version` per run, keep old function until drained | `application_version` (hash of code by default); `DBOS.patch("name")` / `DBOS.deprecate_patch` | Gap: see 4.1. |
| Run history for the message screen | `workflow_steps` | `DBOS.list_workflow_steps(id)`, `dbos workflow steps` | Same. |
| Stop switch, "service sync enabled" | `queue_state` table | Not found | Our own flag, checked before enqueue and at the start of each workflow. |
| Store message + queue work in one transaction | Insert task in the caller's transaction | Not needed: see 4.5 | Different approach, same result. |
| Database | Our tables in RDS | Schema `dbos` (configurable) in a Postgres database; `dbos migrate` for least-privilege setups | Same RDS instance works. Minimum Postgres version *(check)*. |
| Serialization of step results | JSON (pydantic) | Configurable `serializer`; `py_pickle` and `portable_json` exist | Use JSON so rows are readable and safe *(check the default)*. |
| Async / FastAPI | Sync workers | Sync and `async def` workflows; FastAPI handlers can start workflows | Fine. |

## 3. What Beacon would still write with DBOS

* Channel and ServiceSource adapters (unchanged).
* Beacon core: thread claim, service matching, the AI call, ticket creation.
* The stop switch, the "service sync enabled" switch, and the alert banner.
* The `mail_threads` unique row and the ServiceNow lookup before creating a
  ticket. DBOS steps run at least once, like ours.
* Beacon's screens, reading DBOS's tables for status and history.

What goes away: the `Task` base class, the worker loop, leases, the failed
table, the scheduler, the uniqueness and lock code, and the workflow engine.
That's most of `queue_design.md` and all of `workflow_engine.md`.

## 4. The gaps in detail

### 4.1 Deploys can strand in-flight messages

DBOS only recovers workflows whose application version matches the running
code. By default the version is a hash of the workflow source, so any code
change is a new version. Example: message 5001 is mid-flight when you deploy.
The old process stops, the new one starts with a new version, and 5001 is
**not** resumed.

Options:

* Set `application_version` yourself (for example the release number) and
  change it only when a workflow's steps change. Use `DBOS.patch` for small
  step changes.
* Drain before deploying: stop the poller, wait until no message workflow is
  pending (they take minutes), then deploy.
* After a deploy, list workflows still pending on old versions
  (`DBOS.list_workflows(app_version=..., status=[...])`) and fork them onto the
  new version.

Beacon deploys are rare and message workflows are short, so draining plus a
fixed version is enough. **It must be in the deploy runbook.**

### 4.2 The thread lock holds for the whole workflow

A partitioned queue with `partition_concurrency=1` lets one workflow per
conversation run at a time. That's the lock we wanted, without our advisory
lock code. But it's held until the workflow ends, including the final Outlook
update. If Outlook is down for an hour, a follow-up email in the same thread
waits an hour.

Options:

* Accept it. Outlook outages are rare, and the follow-up email is not lost.
* Make the Outlook update its own small workflow on a normal queue, started
  as the last step. The message workflow ends once the ticket is saved.

The second is the same split as our earlier "process + finalize" tasks, but
here it costs one line, not a second task class.

### 4.3 A hung call is never cut off

Our design kills a task that runs past its timeout. DBOS doesn't: a sync step
waiting on a network call that never returns blocks that worker slot until
the process restarts. `SetWorkflowTimeout` marks the run cancelled, but
doesn't stop Python code that's already running.

Fix: every outside call has its own timeout (httpx, Graph SDK, Foundry,
ServiceNow), which we need anyway. Or write steps as `async def`, where
`timeout_seconds` is supported.

### 4.4 Long waits in later phases

`DBOS.sleep` and `DBOS.recv` survive restarts. Without the Enterprise
`suspend=True` option, a waiting workflow still occupies its process: an
`async` coroutine, or a thread for a sync workflow. *(Check: whether it
counts against the queue's `worker_concurrency`.)* At Beacon's scale (tens
of tickets waiting for users at once), async workflows waiting are cheap.
This only matters from the AI-answer phase.

### 4.5 Storing a message and starting its work

Our design inserts the task row in the same database transaction as the
stored message. With DBOS, this isn't needed. Make the poll itself a
workflow: one step fetches and stores the batch and the cursor; the next
starts one message workflow per email, with ID `message:<channel>:<external
id>`. If the poller crashes between the two, recovery reruns the second
step, and the fixed IDs stop duplicates.

## 5. Tests before deciding (about a day in total)

1. **Crash recovery under systemd.** Fixed `executor_id` per process. Kill a
   worker in the middle of a step; check that it resumes after restart, skips
   finished steps, and reruns only the unfinished one.
2. **Deploy with work in flight.** Start 10 slow workflows, change the code,
   restart. Check which resume, with a fixed `application_version` and with
   the default.
3. **Thread lock.** Send three emails with one conversation key and two
   with another. Check that the first three run one at a time and the other
   two run alongside.
4. **Housekeeping.** Postgres version on RDS, the default serializer, how big
   the `dbos` tables grow at 300 messages a day, and how old rows are pruned.

## 6. Trade-off

| | Build our own | DBOS |
| --- | --- | --- |
| Code to write | Roughly 1,500–2,500 lines plus crash tests (estimate) | Roughly 200–400 lines of setup and wiring (estimate) |
| Who finds the crash and recovery bugs | Us | DBOS and its users |
| Fit to our rules | Exact | Close; gaps in section 4 |
| Admin tools | Ours to build | CLI and API included |
| Lock-in | None | Workflow code uses DBOS decorators. Moving off means rewriting the workflow functions, not the adapters or core. |
| Supplier risk | None | MIT and in your Artifactory, so you can pin and fork it. The company behind it sells Conductor and Enterprise features; the free library is still a commercial product's entry point. |
| Team learning | Our design | DBOS's rules (steps run at least once; workflow code must replay the same way) are the same rules ours had |

## 7. Trial results (2026-12-18, SQLite, dbos 3.8.0)

Run with the standalone project in `dbos-trial/` (see its README).

* Test 1 passed: a worker killed with `kill -9` mid-step and restarted with
  the same `executor_id` resumed its workflows. Finished steps were not rerun;
  no duplicate records.
* Test 2 confirmed the risk: a workflow in flight on version 1 stayed
  `PENDING` when the worker restarted as version 2. Forking it onto version 2
  from its first unfinished step worked. **Forks get a new workflow ID**, so
  idempotency keys must be Beacon's own IDs (`message:<channel>:<id>`), never
  `DBOS.workflow_id`.
* Test 3 passed: `partition_concurrency=1` ran one item per key at a time,
  while other keys ran alongside.
* Duplicate sync refused (`DBOSQueueDeduplicatedError`); `recv` with a reply
  worked.
* Queues must be registered after `DBOS.launch()` with `DBOS.register_queue`.
* The default serializer is pickle.
* Still to run: the same tests on Postgres (RDS version), two worker
  processes, schedules, and table growth.

## Sources

* https://docs.dbos.dev/python/tutorials/workflow-tutorial
* https://docs.dbos.dev/python/tutorials/step-tutorial
* https://docs.dbos.dev/python/tutorials/queue-tutorial
* https://docs.dbos.dev/python/reference/queues
* https://docs.dbos.dev/python/tutorials/scheduled-workflows
* https://docs.dbos.dev/python/tutorials/workflow-communication
* https://docs.dbos.dev/python/tutorials/upgrading-workflows
* https://docs.dbos.dev/python/tutorials/workflow-management
* https://docs.dbos.dev/python/reference/configuration
* https://docs.dbos.dev/explanations/system-tables
* https://docs.dbos.dev/production/workflow-recovery
* https://pypi.org/project/dbos/
