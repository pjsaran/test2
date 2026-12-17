# Beacon queue: design notes, modelled on Laravel 13.x Queue

* **Author:** pjsaran
* **Date:** 2026-12-16
* **Naming:** Beacon says **task** where Laravel says *job* (task class,
  `queue_tasks` table, failed tasks). Sections 1–2 keep Laravel's own names
  when describing Laravel.
* **Status:** Brainstorm. Decision 31 in `concepts_brief.md` says Beacon writes
  its own Postgres queue in Python, inspired by Laravel. This file looks at how
  Laravel does it (source read from `laravel/framework`, branch `13.x`,
  `src/Illuminate/Queue` and `src/Illuminate/Bus/UniqueLock.php`), what to copy,
  and what to change for Beacon.

## 1. How Laravel's database queue works (what we read)

### Tables

From `Console/stubs/jobs.stub` and `failed_jobs.stub`:

```
jobs                                   failed_jobs
  id            bigint, auto             id          bigint, auto
  queue         string, indexed          uuid        string, unique
  payload       longText (JSON)          connection  string
  attempts      small int                queue       string
  reserved_at   int (unix), nullable     payload     longText
  available_at  int (unix)               exception   longText
  created_at    int (unix)               failed_at   timestamp
```

* The `jobs` table holds only work that is **waiting or running**. A finished
  job is **deleted**. A job that gives up moves to `failed_jobs`.
* `payload` is JSON. It holds the job class, its data, a `uuid`, and the job's
  settings (`maxTries`, `backoff`, `timeout`, `retryUntil`, and so on).
* A third table, `job_batches`, exists for batching. Beacon doesn't need it.

### Claiming a job (`DatabaseQueue::pop`)

Inside one transaction:

```sql
SELECT * FROM jobs
WHERE queue = :queue
  AND ( (reserved_at IS NULL AND available_at <= now)     -- waiting and due
     OR (reserved_at <= now - retry_after) )              -- lease ran out
ORDER BY id
LIMIT 1
FOR UPDATE SKIP LOCKED;

UPDATE jobs SET reserved_at = now, attempts = attempts + 1 WHERE id = :id;
```

* **The lease is a timestamp, not a heartbeat.** A job reserved longer than
  `retry_after` seconds ago is treated as abandoned and handed to the next
  worker, **even if the first worker is still running it**. That's why
  Laravel's docs say `retry_after` must be longer than the longest job's
  `timeout`.
* `attempts` goes up when a job is **claimed**, not when it fails. So a worker
  crash also uses up an attempt.

### Running a job (`Worker::process`)

1. If the job has already used up its tries (for example, it kept timing out),
   mark it failed.
2. Run it.
3. On success, delete the row.
4. On an exception:
   * if this was the last try, or the exception says "don't retry", or the
     `retryUntil` time has passed → **fail it** (copy to `failed_jobs`, delete
     from `jobs`, call the job's `failed()` hook);
   * otherwise → **release it** (`reserved_at = NULL`,
     `available_at = now + backoff`).
5. Backoff is a list, for example `[10, 60, 300]`: the delay for retry 1, 2,
   3. The last value repeats.

### Timeouts (`Worker::registerTimeoutHandler`)

Laravel uses a Unix alarm signal (`SIGALRM`). When the job runs past its
`timeout`, the signal **kills the whole worker process**. The process
supervisor (Supervisor, systemd) starts a new worker. The job's row stays
reserved until `retry_after` passes, then another worker picks it up.

### Unique jobs (`Bus/UniqueLock`)

* A job marked `ShouldBeUnique` takes a **cache lock** named
  `laravel_unique_job:<JobClass>:<uniqueId>` **when it is dispatched**. If the
  lock is taken, the dispatch is silently skipped.
* `ShouldBeUnique` releases the lock when the job **finishes** (success or
  final failure). `ShouldBeUniqueUntilProcessing` releases it when the job
  **starts**.
* `uniqueFor` gives the lock an expiry, so a lost lock doesn't block forever.

### No overlapping (`Middleware/WithoutOverlapping`)

* Wraps the job's run in a **cache lock** named by a key, for example the case
  ID.
* If the lock is taken, the job is **released** back to the queue to try again
  after `releaseAfter` seconds. Or it is dropped, if `dontRelease()` is set.
* `expireAfter` frees the lock if a worker dies while holding it.
* `shared()` lets different job classes share one key.

### Other parts worth knowing

* **Pause and resume** (`queue:pause`, `queue:resume`): a flag in the cache
  per queue. Workers check it before each claim and stop claiming.
* **Restart** (`queue:restart`): a timestamp in the cache. Workers compare it
  after each job and exit cleanly, so a deploy picks up new code.
* **Retry failed** (`queue:retry <uuid|all>`): copies the payload from
  `failed_jobs` back into `jobs` and deletes the failed row.
* **Monitor** (`queue:monitor`): warns when a queue is longer than N jobs.
* **Prune** (`queue:prune-failed --hours=`): deletes old failed rows.
* **Debounce** (new in 13.x, `#[DebounceFor]`): if the same job is dispatched
  again within N seconds, only the latest runs. `maxWait` caps how long the job
  can keep being pushed back.
* **Events** fire at every step (queued, processing, processed, failed,
  released, and so on). Monitoring hooks into these.

## 2. What doesn't carry over to Beacon as-is

| Laravel relies on | Problem for Beacon | Beacon's version |
| --- | --- | --- |
| A **cache** (Redis or a cache table) for unique locks, overlap locks, pause flags and restart signals | Beacon has only Postgres (decision 22) | Hold all of them in Postgres: a `queue_locks` table, plus a `queue_state` table for pause and restart. One store, one backup, one place to look. |
| **`SIGALRM` kills the worker process** on timeout | Python can't safely kill a running thread or coroutine mid-call. `asyncio` timeouts only work if the code awaits. A blocking call ignores them. | Each worker is its own **process** running one task at a time. A supervisor thread in that process enforces the timeout by exiting the process (`os._exit`). The process supervisor (systemd on the EC2 instance) restarts it. This matches Laravel's behaviour and keeps it simple. |
| **Lease = fixed `retry_after`**, no heartbeat | A slow ServiceNow call longer than `retry_after` means a **second worker runs the same task**, which could create a second ticket | Keep Laravel's model, and **enforce `timeout < retry_after` in code** when a task class is registered (decision 31). Optionally add a heartbeat (`reserved_until` extended every N seconds) later if jobs get long. |
| **Delete on success**, so `jobs` holds no history | Beacon wants a record of what ran for each email (decision record, S23) | Keep delete-on-success for the queue table itself, so it stays small and fast. Write the history to Beacon's own decision record, not the queue. Optional `queue_task_runs` table if you want queue-level history too. |
| Unique lock taken **at dispatch** and released at the end. If the lock store loses it, the job runs twice | Postgres makes this transactional | Use a unique index instead of a separate lock (see section 3). |
| Integer Unix timestamps | Postgres has proper time types | `timestamptz` everywhere, and use the **database clock** (`now()`), never the worker's clock. Worker clocks can drift, and the lease depends on time. |

## 3. Proposed Beacon tables (Postgres)

```sql
-- Waiting and running tasks. Finished tasks are deleted.
CREATE TABLE queue_tasks (
  id            bigserial PRIMARY KEY,
  uuid          uuid        NOT NULL UNIQUE,
  queue         text        NOT NULL,               -- 'live' | 'batch'
  task_name      text        NOT NULL,               -- e.g. 'mail.process'
  payload       jsonb       NOT NULL,               -- task data only
  unique_key    text,                               -- null = not unique
  overlap_key   text,                               -- null = no overlap lock
  attempts      smallint    NOT NULL DEFAULT 0,
  max_tries     smallint    NOT NULL,
  timeout_s     integer     NOT NULL,
  retry_after_s integer     NOT NULL CHECK (retry_after_s > timeout_s),
  available_at  timestamptz NOT NULL DEFAULT now(),
  reserved_at   timestamptz,
  reserved_by   text,                               -- worker id, for the UI
  created_at    timestamptz NOT NULL DEFAULT now(),
  dispatched_by text,                               -- 'scheduler', 'mail-poller', 'admin:jdoe', 'cli:jdoe'
  labels        jsonb NOT NULL DEFAULT '{}'         -- display/filter only, e.g. {"channel": "outlook-support"}
);
-- Task names are '<area>.<action>', e.g. 'message.process', 'message.settle',
-- 'services.sync' (see channel_interface.md section 13).

-- "Unique until finished": at most one waiting-or-running task per key.
-- The row is deleted on finish or final failure, so the key frees itself.
CREATE UNIQUE INDEX queue_tasks_unique ON queue_tasks (unique_key)
  WHERE unique_key IS NOT NULL;

-- Claim index.
CREATE INDEX queue_tasks_claim ON queue_tasks (queue, available_at, id)
  WHERE reserved_at IS NULL;

CREATE TABLE queue_failed_tasks (
  id         bigserial PRIMARY KEY,
  uuid       uuid        NOT NULL UNIQUE,
  queue      text        NOT NULL,
  task_name   text        NOT NULL,
  payload    jsonb       NOT NULL,
  unique_key text,
  attempts   smallint    NOT NULL,
  exception  text        NOT NULL,                  -- type, message, traceback
  failed_at  timestamptz NOT NULL DEFAULT now(),
  retried_at timestamptz,                           -- set when retried, row kept for audit
  retried_by text
);

-- Pause flags and restart signal (Laravel keeps these in its cache).
CREATE TABLE queue_state (
  key        text PRIMARY KEY,                      -- 'paused:live', 'paused:batch', 'restart'
  value      jsonb       NOT NULL,                  -- who, when, reason
  updated_at timestamptz NOT NULL DEFAULT now()
);
```

**Why a unique index instead of Laravel's cache lock.** "Unique until
finished" then comes for free and can't drift:

* Dispatch is `INSERT … ON CONFLICT (unique_key) DO NOTHING RETURNING id`. If
  nothing comes back, a task with that key is already waiting or running. The
  caller learns that and can show "sync already running, started 09:12 by
  A. Admin" (your scenario).
* The key frees itself when the row is deleted (finished or failed). There is
  no separate lock to leak, and no expiry to tune.
* "Unique while waiting" (Laravel's `ShouldBeUniqueUntilProcessing`) is
  possible later as a second key column, if ever needed.

**Overlap lock (one task per case at a time).** Two ways, still to decide:

* **(a) Claim-time filter:** the claim query skips a task if another task with
  the same `overlap_key` is reserved and its lease hasn't run out. Nothing else
  to clean up; the cost is a more complex claim query.
* **(b) Postgres advisory lock**, taken on `hash(overlap_key)` while the task
  runs. If it can't be taken, the task is released with a short delay, like
  Laravel's `releaseAfter`. Postgres frees the lock automatically if the
  worker's connection dies, so it can't leak. The cost is that the worker must
  hold one database connection for the whole task.

## 4. Proposed Python shape (Laravel-like API)

```python
class ProcessMail(Task):
    queue = "live"
    tries = 5
    backoff = [10, 60, 300, 900]      # seconds; last value repeats
    timeout = 60                      # retry_after is derived: timeout + margin
    unique = "until_finished"         # or None

    def __init__(self, message_id: str):
        self.message_id = message_id

    def unique_key(self) -> str:       # 'mail:<internet message id>'
        return f"mail:{self.message_id}"

    def overlap_key(self) -> str | None:
        return None                   # e.g. f"case:{case_id}" for follow-ups later

    async def handle(self, ctx: TaskContext) -> None: ...
    async def failed(self, ctx: TaskContext, exc: BaseException) -> None: ...

# Dispatch
result = dispatch(ProcessMail(message_id))          # returns Dispatched | AlreadyQueued
dispatch(SyncServices(), delay=timedelta(minutes=5))
```

* Task classes register by name (`task_name`), so the payload never stores a
  Python import path. Renaming a class doesn't break waiting tasks.
* Payload is validated with Pydantic on dispatch and on claim.
* `dispatch()` can join the caller's database transaction. Then "save the
  email record" and "queue its task" commit together or not at all. This
  replaces Laravel's `afterCommit` and gives you the outbox from decision 27.
  It's the main advantage of putting the queue in the same database.

**Commands (Laravel names kept where they fit):**

| Command | Does |
| --- | --- |
| `beacon queue:work --queue=live` | Run a worker (one task at a time; run N copies) |
| `beacon queue:pause live` / `queue:resume live` | Set or clear the pause flag, with a reason |
| `beacon queue:restart` | Workers finish their current task and exit, so a deploy loads new code |
| `beacon queue:failed` | List failed tasks |
| `beacon queue:retry <uuid>|all` | Put failed tasks back, and record who retried |
| `beacon queue:prune-failed --days=` | Delete old failed rows (retention, S34) |
| `beacon queue:monitor` | Queue length and age of oldest task (also shown on screen P1-8) |
| `beacon schedule:run` | The scheduler (nightly service sync) |

## 5. What Phase 1 leaves out

Batches, chains, rate limiting, `ThrottlesExceptions`, debounce, events as a
plugin system, other drivers (Redis, SQS, Beanstalkd), failover queues, and
closures as tasks. Each can be added later without changing the tables above.

## 6. Open questions

*Hosting (decision 32): one EC2 instance runs all Beacon processes; Postgres
is Amazon RDS. All times use the RDS clock (`now()`).*

1. **Overlap lock:** *decided: advisory lock (b), plus a unique thread record
   at ticket creation.* See `thread_concurrency_options.md` and decision 31.
2. **Scheduler:** *answered by decision 32.* One EC2 instance runs one
   scheduler process. It still dispatches with a unique key per scheduled run
   (for example `schedule:service-sync:2026-12-17T01:00`), so a restart or a
   later second instance can't fire the same run twice. This is Laravel's
   `onOneServer()`, done with the unique index.
3. **How mail enters the queue:** *decided (decision 33):* an `IntakeSource`
   interface; Outlook is polled with a Graph delta query every 30 seconds
   (YAML). Each item is stored and dispatched with
   `unique_key = intake:<source>:<item id>`; the delta link is saved in the
   same transaction.
4. **Waking workers:** poll the table every second or two, or use Postgres
   `LISTEN/NOTIFY` so a new task starts at once. At ~250 emails a day, polling
   is enough.
5. **Worker count and placement:** *partly answered by decision 32.* All
   processes run on the one EC2 instance under systemd: the web app, the mail
   poller, the scheduler, and the workers. Proposed: 2 worker processes for
   `live` and 1 for `batch`. systemd restarts any worker that exits, which the
   timeout design relies on.
6. **Task history:** delete on success only, or keep a `queue_task_runs` history
   table as well?
