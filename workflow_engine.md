# A lightweight workflow engine for Beacon

* **Author:** pjsaran
* **Date:** 2026-12-18
* **Status:** Brainstorm proposal. Nothing decided yet.
* **Context:** The author asked how Beacon could get Temporal-style "continue
  where it left off" behaviour without running a separate server. This builds
  on the queue in `queue_design.md`: it doesn't replace it.

## 1. What we want from Temporal, and what we don't

**Want:**

* Write one message's whole flow as one ordinary Python function.
* Each slow, costly or outside-facing step runs once. Its result is saved, and
  a retry skips finished steps.
* Each step has its own retry rules (ServiceNow is not Outlook).
* Later phases: wait for hours or days ("follow up in 24 hours"), and wait for
  an event ("the user replied"), without a worker sitting idle.
* A history of every run, step by step, for the message screen.

**Don't want:**

* A separate server or cluster, or an outside service.
* Replaying a full event history, or strict rules on all workflow code.
* Anything that doesn't run on one EC2 instance with Postgres on RDS.

## 2. The idea in one paragraph

A **workflow** is a Python function. A **step** is a call inside it whose
result is saved in Postgres. To run or resume a workflow, Beacon simply calls
the function again from the top. Each step looks up its saved result by its
position (step 1, step 2, ...). If it's there, the step returns it without
doing anything. If not, the step runs and saves its result. Waiting ("sleep 24
hours", "wait for a reply") is a step too: the function stops, and the queue
wakes it up later. There's no server: the engine is a library, the state lives
in Postgres, and the existing queue workers run it.

This is how DBOS Transact works (a Python library that keeps workflow state in
Postgres). It's simpler than Temporal, which replays a full event history.

## 3. Tables

Three new tables. `queue_tasks` from `queue_design.md` stays as it is and
does the waking.

```sql
-- One row per workflow run.
CREATE TABLE workflow_runs (
  id           bigserial PRIMARY KEY,
  name         text NOT NULL,        -- 'message.handle'
  version      int  NOT NULL,        -- code version the run started on
  key          text,                 -- 'message:5001'; unique while not finished
  status       text NOT NULL,        -- running | waiting | completed | failed | cancelled
  input        jsonb NOT NULL,       -- {"message": 5001}
  output       jsonb,
  error        text,
  waiting_for  text,                 -- 'sleep' | 'signal:user_reply' | NULL
  wake_at      timestamptz,
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX workflow_runs_key_active
  ON workflow_runs (key) WHERE status IN ('running', 'waiting');

-- One row per step that has started. The run's history.
CREATE TABLE workflow_steps (
  run_id       bigint NOT NULL REFERENCES workflow_runs(id),
  seq          int    NOT NULL,      -- 1, 2, 3 ... in the order the code calls them
  name         text   NOT NULL,      -- 'ai_triage'; checked on resume
  status       text   NOT NULL,      -- completed | failed | waiting
  output       jsonb,                -- the saved result
  error        text,
  attempts     int    NOT NULL DEFAULT 0,
  started_at   timestamptz,
  finished_at  timestamptz,
  PRIMARY KEY (run_id, seq)
);

-- Events sent to a waiting run, e.g. "the user replied".
CREATE TABLE workflow_signals (
  id           bigserial PRIMARY KEY,
  run_id       bigint NOT NULL REFERENCES workflow_runs(id),
  name         text   NOT NULL,      -- 'user_reply'
  payload      jsonb,
  consumed_at  timestamptz,
  created_at   timestamptz NOT NULL DEFAULT now()
);
```

## 4. What the code looks like

```python
@workflow("message.handle", version=1)
def handle_message(wf, message_id: int):
    raw, channel = load_message_and_channel(message_id)       # plain code: redone each resume

    wf.step("status_processing", lambda: channel.update_status(raw, "processing"),
            retry=BestEffort)

    msg = channel.normalize(raw)                               # cheap, same result every time
    if isinstance(msg, Noise):
        outcome = Outcome(kind="noise")
    else:
        service = match_service(msg)
        triage = wf.step("ai_triage", lambda: ai_triage(msg, service),
                         retry=Retry(tries=3, backoff=[10, 60]))
        ticket = wf.step("create_ticket",
                         lambda key: create_ticket(msg, service, triage, idempotency_key=key),
                         retry=Retry(tries=5, backoff=[10, 60, 300, 900]))
        outcome = Outcome(kind=triage.kind, ticket=ticket)

    wf.release_lock()                                          # next email in thread may run
    wf.step("status_finished", lambda: channel.update_status(raw, "finished", outcome),
            retry=Retry(tries=10, backoff=[60, 300, 900, 3600]))
    return outcome
```

Starting one, from the poller (same transaction as storing the message):

```python
start_workflow("message.handle", {"message_id": 5001},
               key="message:5001", lock="thread:AAQk...")
```

Later phases add waiting, with no change to the engine's design:

```python
    wf.step("send_answer", lambda key: channel.send_reply(raw, answer, key))
    reply = wf.wait_for("user_reply", timeout=timedelta(hours=24))   # worker is free meanwhile
    if reply is None:
        wf.step("follow_up_1", ...)
```

## 5. How it runs

**Starting.** `start_workflow` inserts a `workflow_runs` row and a
`queue_tasks` row (`workflow.resume`, payload `{"run": 77}`) in one
transaction. The unique key stops a second run for the same message.

**Resuming** (every time the queue hands the task to a worker):

1. Load the run, find the function by name and version, call it from the top.
2. Each `wf.step(name, fn)` takes the next sequence number and looks for a
   saved row:
   * **completed:** return the saved output. Nothing runs.
   * **missing, or failed with attempts left:** run `fn`, save the output,
     return it.
   * **name doesn't match the saved name at this position:** the code changed
     under a running workflow. Stop with "workflow code changed" (see section 7).
3. The function returns: mark the run `completed`, delete the queue task.

**A step fails.** Save the error and attempt count on the step row. If the
step has attempts left, end this resume and put the queue task back with that
step's backoff delay. The next resume skips the finished steps and retries
this one. If it has none left, the run is `failed`, `on_failure` code runs,
and it shows on the failed list with the step name: "create_ticket failed
after 5 attempts".

**Waiting.** `wf.sleep(d)` or `wf.wait_for(name, timeout)` saves a `waiting`
step with its wake time, marks the run `waiting`, and ends the resume. The
queue task is put back with `available_at = wake time`, so no worker is busy.
`send_signal(key, "user_reply", payload)` inserts the signal and sets the
task's `available_at` to now, in one transaction. On resume, `wait_for` finds
the signal (or sees the timeout passed) and returns.

**Crash.** The worker dies mid-step. The queue lease runs out, another worker
resumes the run, finished steps are skipped, and the unfinished step runs
again.

## 6. The rules

1. **Steps run at least once, not exactly once.** A crash after a step's side
   effect but before its result is saved runs the step again. So every step
   that changes something outside Beacon gets an idempotency key (`run id +
   step number`) and must use it. For tickets: look up the key in ServiceNow
   before creating. No engine, Temporal included, removes this rule.
2. **Code outside steps must give the same result on every resume.** No clock
   reads, random values or network calls outside a step. Use `wf.now()` and
   `wf.uuid()`, which are saved as steps. Reading Beacon's own database is
   allowed, as long as it doesn't change the order of steps.
3. **Step names in a function must be unique, and step order must not depend
   on anything outside steps.** That is what makes position-based lookup safe.
4. **Step results must fit in JSON.** Results are pydantic models or plain
   values.

## 7. Changing workflow code while runs are in flight

Every run records the `version` it started on. When a change would alter the
steps (adding, removing or reordering), raise the version and keep the old
function registered until its runs finish:

```python
@workflow("message.handle", version=2)
def handle_message_v2(wf, message_id): ...

@workflow("message.handle", version=1)    # delete when no v1 run is left
def handle_message_v1(wf, message_id): ...
```

New runs start on the latest version. A command lists runs still on old
versions. Message runs finish in minutes, so in Phase 1 an old version can be
deleted on the next deploy. In later phases, runs that wait for days need the
old version kept longer. Temporal's "patching" is more flexible, but this is
much simpler to reason about.

## 8. How it fits the existing queue

| Concern | Handled by |
| --- | --- |
| Claiming work, leases, crash recovery | The queue (`queue_tasks`), unchanged |
| Timeouts | The queue's per-task timeout applies to one resume |
| One message per thread at a time | The queue's overlap lock, released early with `wf.release_lock()` |
| Only one service sync | The workflow key's unique index |
| Nightly sync | The scheduler starts a workflow instead of a task |
| Retries | Per step, from the step's `retry=` |
| History | `workflow_steps`, shown on the message screen |
| Simple jobs (prune old rows) | Plain tasks; not everything needs to be a workflow |

## 9. Size and cost

* About 600–900 lines for the engine, plus tests for crash, retry, timeout,
  version and signal cases. That's a rough estimate.
* Each step adds one small write. About 300 emails a day with 4–5 steps is
  1,500 rows a day; prune completed runs after a set period.
* Phase 1 needs only `step`, keys, the lock release and versions. `sleep`,
  `wait_for` and signals can wait until the AI-answer phase, when follow-ups
  need them.

## 10. Risks

* **It's still your engine.** The bugs in crash, lease and resume handling are
  yours to find. Test with forced crashes at every step boundary.
* **The rules in section 6 aren't enforced by Python.** A developer who reads
  the clock outside a step gets wrong behaviour only on resume, which is hard
  to spot. Code review and a lint check for `datetime.now()` inside workflow
  functions are the only guards.
* **Two kinds of work** (tasks and workflows) is one more idea for the team to
  learn. Keep the rule simple: anything with more than one outside step is a
  workflow.

## 11. Alternative to building it

**DBOS Transact** (Python library, MIT licence) does sections 2–7 already:
workflows and steps saved in Postgres, durable sleep, send and receive
messages between workflows, queues, schedules, no separate server. If it's in
your Artifactory, it could replace both this design and most of
`queue_design.md`. *(Check: availability, current version and how it handles
the thread-lock case.)*
