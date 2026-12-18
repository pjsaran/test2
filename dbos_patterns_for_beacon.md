# How DBOS patterns fit Beacon

* **Author:** pjsaran
* **Date:** 2026-12-18
* **Status:** Proposal. Builds on decision 35 (adopt DBOS) in `concepts_brief.md`.

## 1. What I read

* The queue patterns page (`docs.dbos.dev/python/examples/queue-patterns`): fair queueing,
  rate limiting, debouncing.
* Five example apps in detail:
  * Document Ingestion Pipeline: one workflow per item, fanned out onto a queue.
  * Human-in-the-Loop Agent Inbox: workflows that wait for a person.
  * Reliable Customer Service Agent: approval by email link.
  * Fault-Tolerant Checkout: idempotency key used as the workflow ID.
  * the queue patterns app itself.
* The installed `dbos` 3.8.0 package, to check signatures the pages don't show (schedules,
  debouncer, events).

**What the docs don't cover.** No example polls an inbox or runs a scheduled sync. Those two
parts of Beacon are my own design below, built from the schedule API in the package. I did not
read the Queue Worker, Outbox, Scouts or Slackbot examples.

## 2. The shape of Beacon on DBOS

Two processes on the one EC2 instance, each its own systemd service:

| Process | What it runs | DBOS role |
|---|---|---|
| `beacon-web` | FastAPI: screens, approvals, admin actions | Does not run workflows. Starts them through `DBOSClient` (enqueue, send, list). |
| `beacon-worker` | All queues and schedules | `DBOS.launch()` with a fixed `executor_id` and Beacon-set `application_version`. |

**Why split:** restarting or redeploying the web UI never interrupts a running workflow, and
schedules can only fire in one place. The cost is a second systemd unit. One process with
`DBOS(fastapi=app)` also works and is simpler; the split is a preference, not a requirement.

Two queues and two schedules. Each email is **one workflow on one
queue**, with its steps inside it:

```
 every 30 s (per channel)            nightly, off by default
        │                                     │
        ▼                                     ▼
 [schedule only, no queue]             [queue: sync]
 pull_channel(channel_id)              sync_services()
   one at a time per channel             one at a time, duplicates refused
        │ enqueues one workflow per new message
        ▼
 [queue: messages]
 process_message(raw_id)
   one at a time per conversation, 4 at once overall
   steps: mark processing → normalize → match service → AI triage
          → create ticket → record outcome → tag + move in Outlook
```

The `sync` queue is not an extra stage for an email. It exists because "refuse duplicates"
(`deduplication_id`) only works on a queue. Polling needs no queue of its own (section 3.1).

## 3. Each pattern, and where it goes in Beacon

### 3.1 Polling the inbox: a plain schedule

DBOS schedules take a cron string with **seconds** (6 fields), so a 30-second poll is
`"*/30 * * * * *"`. DBOS gives each run an ID made of the schedule name and the time slot, so
each slot runs once.

```python
for ch in CHANNELS.values():
    if isinstance(ch, PulledChannel):
        DBOS.create_schedule(
            schedule_name=f"pull:{ch.id}",
            workflow_fn=pull_channel,
            schedule="*/30 * * * * *",
            context=ch.id,                 # passed to the workflow
        )

@DBOS.workflow()
def pull_channel(scheduled_at: datetime, channel_id: str):
    ch = CHANNELS[channel_id]
    cursor = load_cursor(channel_id)                        # step
    batch = fetch_step(ch, cursor)                          # step: Graph delta call
    new_ids = save_raw_and_cursor(channel_id, batch)        # step: ONE DB transaction,
                                                            #   INSERT ... ON CONFLICT DO NOTHING
    for raw_id, thread_key in new_ids:
        with SetEnqueueOptions(queue_partition_key=thread_key or str(raw_id)):
            with SetWorkflowID(f"msg:{raw_id}"):
                DBOS.enqueue_workflow("messages", process_message, raw_id)
```

* **Why no queue for polls** (changed 2026-12-18): the docs say scheduled runs go on DBOS's
  internal queue, which has no stated concurrency limit. So if a poll takes longer than 30 s,
  the next one can start while it's still running. That is harmless here:
  * both polls may fetch the same mail, but the insert skips rows that already exist, so only
    the first poll gets the new IDs back and enqueues them;
  * the enqueue uses workflow ID `msg:<raw_id>`, a second guard against doubles;
  * the slower poll may save an older cursor, which only means the next poll fetches a few
    emails again, and they are skipped the same way.

  The cost is a few wasted Graph calls in the rare case a poll runs long. If that ever
  matters, the docs' answer is `queue_name` pointing at a queue with `global_concurrency=1`.
* **Why save mail and cursor in one transaction:** a crash can't move the cursor past mail that
  was never saved.
* **The workflow ID `msg:<raw_id>` makes the enqueue safe to repeat.** If the poll crashes
  after enqueuing and runs again, the same ID is refused, not processed twice. This is the
  Checkout example's `SetWorkflowID(idempotency_key)` pattern.
* **One change to the channel interface:** the thread key has to be known when the message is
  queued, before `normalize` runs. So `fetch` should fill a `thread_key` on each `RawMessage`
  (Outlook: `conversationId`; an API channel may leave it empty, and Beacon uses the message's
  own ID instead).

**Trade-off:** a schedule every 30 s writes about 2,900 small workflow rows a day to the DBOS
tables, many with no mail. That needs the table cleanup checked in the remaining tests. The
alternative, a single workflow that loops with `DBOS.sleep(30)`, writes one step per loop
instead and stays forever in one workflow, which a deploy would strand (decision 35's version
problem). I'd use the schedule.

### 3.2 One email per thread at a time: the partitioned queue

The docs call this "fair queueing". Their example uses two queues and a "manager" workflow
because they want a per-tenant limit **and** a limit across several servers. Beacon has one
worker process, so one queue with both settings is enough. The trial project already ran this
and it passed.

```python
DBOS.register_queue("messages", worker_concurrency=4, partition_concurrency=1)
```

This replaces the thread lock we designed (`claim_thread`) completely.

### 3.3 Processing a message: one workflow, filing is the last step

The workflow itself has no step decorator. **It calls functions that do.** Each
`..._step` function is defined separately in the same file with `@DBOS.step()` (outside calls)
or `@ds.transaction()` (writes to Beacon's tables). The decorator goes on the function's
definition, not on the line that calls it. Calling a decorated function from inside a workflow
is what makes it a checkpointed step: DBOS saves its result, and on a resume it returns the
saved result instead of running it again.

The workflow's own code (the `if`, the `try`, building the outcome) is not a step. It runs
again on every resume, which is why it must make no outside calls and read no clock: it has to
reach the same steps in the same order every time.

`beacon/workflows/message.py`:

```python
from dbos import DBOS
from beacon.db.datasource import ds              # SQLAlchemyDatasource, created before launch
from beacon.channels.registry import CHANNELS
from beacon.db import repo
from beacon.services.matching import match_service
from beacon.triage.ai import ai_triage
from beacon.tickets import servicenow

# ---------- steps: each one is checkpointed when called from the workflow ----------

@DBOS.step()                                     # no retries: failure is logged, not fatal
def on_start_step(raw_id: int) -> None:
    raw = repo.load_raw(raw_id)
    try:
        CHANNELS[raw.channel_id].on_start(raw)
    except Exception:
        DBOS.logger.warning("on_start failed for %s", raw_id)

@DBOS.step()                                     # no network call, but saved so a resume
def normalize_step(raw_id: int) -> dict:         #   reuses the same result
    raw = repo.load_raw(raw_id)
    return CHANNELS[raw.channel_id].normalize(raw).to_dict()   # Message or Noise as a dict

@DBOS.step()
def match_service_step(msg: dict) -> dict | None:
    service = match_service(Message.from_dict(msg))
    return service.to_dict() if service else None   # None -> default triage group

@DBOS.step(retries_allowed=True, max_attempts=4, interval_seconds=5, backoff_rate=2)
def ai_triage_step(msg: dict, service: dict | None) -> dict:
    return ai_triage(Message.from_dict(msg), service).to_dict()  # kind, title, summary

@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=10, backoff_rate=2)
def create_ticket_step(raw_id: int, msg: dict, service: dict | None, triage: dict) -> dict:
    existing = servicenow.find_ticket_by_message_id(raw_id)   # guards against doubles
    if existing:
        return existing
    return servicenow.create_ticket(raw_id, msg, service, triage)   # {"number": "INC..."}

@ds.transaction()                                # write saved exactly once
def record_outcome_step(raw_id: int, outcome: dict) -> None:
    repo.save_outcome(ds.sql_session, raw_id, outcome)

# The end hooks: exactly one of them runs per message. Same retry budget for all three.
HOOK_RETRIES = dict(retries_allowed=True, max_attempts=5, interval_seconds=30, backoff_rate=2)

@DBOS.step(**HOOK_RETRIES)
def on_success_step(raw_id: int, outcome: dict) -> None:
    raw = repo.load_raw(raw_id)
    CHANNELS[raw.channel_id].on_success(raw, outcome)

@DBOS.step(**HOOK_RETRIES)
def on_noise_step(raw_id: int, outcome: dict) -> None:
    raw = repo.load_raw(raw_id)
    CHANNELS[raw.channel_id].on_noise(raw, outcome)

@DBOS.step(**HOOK_RETRIES)
def on_failure_step(raw_id: int, outcome: dict) -> None:
    raw = repo.load_raw(raw_id)
    CHANNELS[raw.channel_id].on_failure(raw, outcome)

@ds.transaction()
def record_hook_failed_step(raw_id: int, hook: str) -> None:
    repo.mark_hook_failed(ds.sql_session, raw_id, hook)   # shown on the admin screen

# ---------- the workflow: plain Python that calls the steps in order ----------

@DBOS.workflow(max_recovery_attempts=5)
def process_message(raw_id: int):
    on_start_step(raw_id)
    try:
        msg = normalize_step(raw_id)
        if msg["type"] == "noise":
            outcome = {"kind": "noise", "reason": msg["reason"]}
        else:
            service = match_service_step(msg)
            triage  = ai_triage_step(msg, service)
            ticket  = create_ticket_step(raw_id, msg, service, triage)
            outcome = {"kind": "ticket", "number": ticket["number"],
                       "ticket_type": triage["kind"]}       # "incident" or "request"
    except Exception as e:
        outcome = {"kind": "error", "reason": str(e)}   # a step ran out of retries
    record_outcome_step(raw_id, outcome)
    end_hook = {"ticket":  on_success_step,
                "noise":   on_noise_step,
                "error":   on_failure_step}[outcome["kind"]]
    try:
        end_hook(raw_id, outcome)
    except Exception:
        record_hook_failed_step(raw_id, end_hook.__name__)
    if outcome["kind"] == "error":
        raise RuntimeError(outcome["reason"])           # so the run shows as ERROR in DBOS
```

**Why the steps take `raw_id` and return dicts:** DBOS saves every step's inputs and result
in Postgres, so they must be plain data. A step can't receive the channel object or a database
connection; it looks them up from the ID. Returning dicts also keeps the saved results readable
with portable JSON (section 8.4).

**What a resume looks like:** if the worker crashes during `create_ticket_step`, then on restart
DBOS runs `process_message(raw_id)` again from the top. `on_start_step`,
`normalize_step`, `match_service_step` and `ai_triage_step` return their saved results
instantly, with no Outlook or Foundry call. `create_ticket_step` runs again; its ServiceNow
lookup finds the ticket if the first attempt had created it.

Each step has its own retry settings, so Outlook retries never use up the ticket's retries.
The end hooks get a short budget: about 5 attempts over 15 minutes. If one still fails,
Beacon records "hook failed" for the admin screen and the workflow ends normally. The
ticket already exists, so nothing is lost; the email just stays in the Inbox untagged until
someone looks.

**Why not a separate filing workflow** (dropped on 2026-12-18): it was meant to free the
thread's slot during an Outlook outage. But Beacon reads mail through the same Graph API, so
while Outlook is down no new email for that thread can arrive to wait on the slot. The split
would add a queue and a second run per email for a case that barely happens.

### 3.4 Service sync: a schedule that is off by default, plus duplicate refusal

```python
DBOS.register_queue("sync", worker_concurrency=1)

# CLI: beacon sync run [--no-limit]
with SetEnqueueOptions(deduplication_id="service-sync"):
    client.enqueue({"queue_name": "sync", "workflow_name": "sync_services", ...})
```

* The schedule is created only when the YAML turns it on (decision A8: ships off, first run by
  hand).
* `deduplication_id` refuses a second sync while one is queued or running (trial test 3).

**Held changes do not wait inside the workflow.** The Agent Inbox and Customer Service examples
park a workflow on `DBOS.recv(...)` for hours or a week, waiting for a person. Don't do that for
sync approvals:
* a sync waiting for approval would block every later sync (the duplicate rule);
* a deploy changes the version, and a workflow waiting across a deploy is stranded until
  someone forks it.

Instead the sync workflow writes held changes to Beacon's own table and finishes. The admin's
Approve button starts a small `apply_held_change(change_id)` workflow.

### 3.5 Rate limiting: not needed now, worth one line as a safety cap

`limiter={"limit": N, "period": S}` caps how many workflows **start** per window, across all
processes. At about 300 emails a day Beacon is far below any Foundry or ServiceNow quota.

One use worth considering: a cap on the `messages` queue (for example 60 per minute) as a guard
against a mail storm, such as an auto-reply loop, flooding ServiceNow. The noise rules should
catch those first, so this is a second line of defence. It is not required.

### 3.6 Debouncing: not for Phase 1

`Debouncer` runs a workflow once, after input stops arriving for a set time. It could later
merge a burst of follow-up emails in one thread into a single update. Phase 1 never edits
tickets after creating them, and reply-on-thread behaviour is still open, so there's nothing for
it to do yet. Revisit with that decision.

### 3.7 Waiting for people: later phases, with care

The Agent Inbox example (`recv` with a timeout, `send` from an endpoint, `set_event` for the
status shown on screen) is the model for the AI-answer phase: send an answer, wait 24 h,
follow up. The deploy problem above gets worse when waits last days.
* **Short waits (minutes):** `recv` is fine.
* **Long waits (hours to days):** either fork waiting workflows onto the new version as a
  deploy step (the trial's `stuck` command does this), or keep the state in Beacon's tables and
  use a schedule that wakes up due follow-ups.

Decide this at the start of that phase, not now.

## 4. What Beacon keeps for itself

* **Status shown on screens.** Read from Beacon's own `messages` / `outcomes` tables, not
  from DBOS events or DBOS's internal tables, which can change between versions. Use
  `list_workflows` / `list_workflow_steps` only for an admin "stuck or failed runs" page.
* **Stop switch and sync switch.** DBOS can pause a schedule (`DBOS.pause_schedule`), so the
  stop switch can pause the poll schedules. Queues have no pause, so workflows still check Beacon's switch at the
  start and stop cleanly.
* **Timeouts on every outside call.** Step `timeout_seconds` only works for async steps, so
  set timeouts on the HTTP clients (Graph, Foundry, ServiceNow) themselves.
* **The duplicate-ticket check.** Look up the message ID in ServiceNow before creating a ticket.
  A forked workflow gets a new workflow ID, so the DBOS ID can never be the business key.

## 5. Things in the examples not to copy

* **Document Ingestion** catches errors inside a step and only prints them, so a failed item
  is recorded as a success. In Beacon a step must raise so DBOS retries it.
* **Customer Service** approves with a `GET` link in an email. Beacon's approvals are `POST`
  from a signed-in screen.
* **Examples call `DBOS.recv` with long timeouts** without saying what happens across a
  deploy. See 3.4 and 3.7.

## 6. Still to check before building

1. The 30 s schedule on Postgres: table growth per day, and that DBOS's cleanup keeps it in
   check.
2. Two overlapping polls (force a 40 s fetch): no duplicate messages or tickets.
3. Whether a schedule's run IDs are fixed per time slot (so a restart can't double a poll).
4. Two processes (`beacon-web` enqueueing through `DBOSClient`, `beacon-worker` running).
5. The JSON serializer with Beacon's step results.

Items 1–4 can be added to the trial project as Tests 6–9.

## 7. Sample file layout and function names

Names are proposals. `services/` and `channels/` hold Beacon's own logic and never import
`dbos`; only `workflows/` and `worker.py` do. Leaving DBOS later would then mean rewriting
`workflows/`, not the adapters.

```
beacon/
├── config/
│   ├── channels.yaml            # channel list: kind, mailbox, noise rules, tags, folders
│   └── services.yaml            # source kind, table, filter, field map, hold rules, schedule
├── beacon/
│   ├── worker.py                # beacon-worker entry point (systemd)
│   ├── web/
│   │   ├── app.py               # beacon-web entry point: FastAPI, no workflows run here
│   │   ├── messages.py          # message list and detail screens
│   │   └── services.py          # service list, held changes, Approve / Reject
│   ├── cli.py                   # beacon sync run [--no-limit], beacon runs stuck --version V
│   ├── db/
│   │   ├── models.py            # raw_messages, outcomes, channel_cursors, services,
│   │   │                        #   held_changes, switches
│   │   └── repo.py              # small read/write functions used by steps
│   ├── channels/
│   │   ├── base.py              # Channel, PulledChannel, RawMessage, Message, Noise
│   │   ├── outlook.py           # OutlookChannel (Graph)
│   │   ├── partner_api.py       # PartnerApiChannel (later)
│   │   └── registry.py          # CHANNEL_KINDS, CHANNELS, load_channels()
│   ├── services/
│   │   ├── base.py              # ServiceSource, SourceRecord
│   │   ├── servicenow_cmdb.py   # ServiceNowCmdbSource
│   │   ├── registry.py          # SOURCE_KINDS, load_source()
│   │   ├── diff.py              # compare source records with Beacon's services
│   │   └── matching.py          # match_service(msg) -> Service | None
│   ├── triage/
│   │   └── ai.py                # ai_triage(msg, service) -> Triage (Foundry)
│   ├── tickets/
│   │   └── servicenow.py        # find_ticket_by_message_id(), create_ticket()
│   └── workflows/
│       ├── queues.py            # register_queues(), register_schedules()
│       ├── poll.py              # pull_channel
│       ├── message.py           # process_message
│       └── sync.py              # sync_services, apply_held_change
```

### 7.1 Start-up: `beacon/worker.py`

```python
def main():
    settings = load_settings()                        # env + YAML
    load_channels(settings.channels_yaml)             # fills CHANNELS
    DBOS(config={
        "name": "beacon",
        "system_database_url": settings.db_url,
        "executor_id": "beacon-worker-1",             # fixed, so restarts recover own work
        "application_version": "beacon-1",            # pinned; see 8.2
        # portable JSON serialization; see 8.4
    })
    DBOS.launch()
    register_queues()                                 # must come after launch
    register_schedules(settings)
    wait_forever()
```

`beacon/web/app.py` builds a `DBOSClient(system_database_url=...)` and uses it only to enqueue,
send and list runs.

### 7.2 Queues and schedules: `beacon/workflows/queues.py`

| Function | Does |
|---|---|
| `register_queues()` | Registers `messages` (`worker_concurrency=4, partition_concurrency=1`), `sync` (`worker_concurrency=1`). |
| `register_schedules(settings)` | One `pull:<channel_id>` schedule per pulled channel, every 30 s. A `service-sync` schedule only if `services.yaml` turns it on. |

### 7.3 Channel flow

**`beacon/channels/base.py`**

| Name | Kind | Does |
|---|---|---|
| `RawMessage` | dataclass | `id`, `channel_id`, `external_id`, `thread_key`, `received_at`, `payload` |
| `Message` | dataclass | `title`, `text`, `original_text`, `reporter`, `conversation_key`, `has_external_party`, `hints` |
| `Noise` | dataclass | `reason` |
| `Channel.check()` | verb | Can Beacon reach the source? Used by a health screen. |
| `Channel.normalize(raw)` | verb | `RawMessage` → `Message` or `Noise`. No network calls. |
| `Channel.on_start(raw)` | hook | Work on this message has begun. Default does nothing. |
| `Channel.on_success(raw, outcome)` | hook | A ticket was created (`outcome["number"]`). Default does nothing. |
| `Channel.on_noise(raw, outcome)` | hook | Dropped as noise (`outcome["reason"]`). Default does nothing. |
| `Channel.on_failure(raw, outcome)` | hook | Gave up after retries (`outcome["reason"]`). Default does nothing. |
| `PulledChannel.fetch(cursor)` | verb | Returns a `Batch` (messages + next cursor). Must fill `thread_key`. |
| `PushedChannel.authenticate(headers, body)` / `parse(body, caller)` | verb | Check the caller; turn the request into `RawMessage`s. |

**`beacon/channels/outlook.py`**: `OutlookChannel` implements the four verbs with Graph:
delta query for `fetch`, HTML to text and noise rules in `normalize`, categories and folder
moves in the hooks.

**`beacon/workflows/poll.py`**

| Function | Decorator | Does |
|---|---|---|
| `pull_channel(scheduled_at, channel_id)` | `@DBOS.workflow()` | Runs every 30 s per channel, from its schedule. No queue. |
| `load_cursor_step(channel_id)` | `@DBOS.step()` | Reads `channel_cursors`. |
| `fetch_step(channel_id, cursor)` | `@DBOS.step(retries_allowed=True, max_attempts=3)` | Calls `CHANNELS[channel_id].fetch(cursor)`. |
| `save_batch_step(channel_id, batch, new_cursor)` | `@DBOS.step()` | One transaction: insert new raw rows (skip existing `external_id`), save cursor. Returns new `(raw_id, thread_key)` pairs. |
| *(inline)* | | For each new message: `enqueue_workflow("messages", process_message, raw_id)` with workflow ID `msg:<raw_id>` and partition key `thread_key`. |

**`beacon/workflows/message.py`**

| Function | Decorator | Does |
|---|---|---|
| `process_message(raw_id)` | `@DBOS.workflow()` | On `messages`. Checks the stop switch, then runs the steps below in order. If a ticket step runs out of retries, the outcome is "error" and the last two steps still run. |
| `on_start_step(raw_id)` | `@DBOS.step()` | `channel.on_start(raw)`. Logs and carries on if it fails. |
| `normalize_step(raw_id)` | `@DBOS.step()` | `channel.normalize(raw)`. |
| `match_service_step(msg)` | `@DBOS.step()` | `matching.match_service(msg)`; none means the default triage group. |
| `ai_triage_step(msg, service)` | `@DBOS.step(retries_allowed=True, max_attempts=4, backoff_rate=2)` | `ai.ai_triage(...)` → kind, title, summary. |
| `create_ticket_step(raw_id, msg, service, triage)` | `@DBOS.step(retries_allowed=True, max_attempts=5, backoff_rate=2)` | `find_ticket_by_message_id()` first; create only if none. |
| `record_outcome_step(raw_id, outcome)` | `@DBOS.step()` | Writes `outcomes` (ticket number, noise reason or error). |
| `on_success_step` / `on_noise_step` / `on_failure_step(raw_id, outcome)` | `@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=30, backoff_rate=2)` | Exactly one runs, picked by the outcome. Calls the matching channel hook. |
| `record_hook_failed_step(raw_id, hook)` | `@ds.transaction()` | Marks "hook failed" for the admin screen. |

### 7.4 Service sync flow

**`beacon/services/base.py`**

| Name | Kind | Does |
|---|---|---|
| `SourceRecord` | dataclass | `external_id`, `name`, `support_group`, `identifiers`, `fields` (already mapped from YAML) |
| `ServiceSource.check()` | verb | Can Beacon reach the source with these settings? |
| `ServiceSource.fetch_all()` | verb | Returns the complete list of records, or raises. Never a partial list (decision S1). |

**`beacon/services/servicenow_cmdb.py`**: `ServiceNowCmdbSource` reads the YAML table and
filter, pages through the Table API, maps fields, and raises if any page fails.

**`beacon/services/diff.py`**

| Function | Does |
|---|---|
| `diff(records, current) -> SyncPlan` | Splits changes into `auto` (new services, low-risk fields) and `held` (support-group changes, removals → retire, anything over the size limit). |
| `fingerprint(settings) -> str` | Hash of table, filter and mapping. A change holds the whole next sync. |

**`beacon/workflows/sync.py`**

| Function | Decorator | Does |
|---|---|---|
| `sync_services(trigger, no_limit=False)` | `@DBOS.workflow()` | On `sync`, `deduplication_id="service-sync"`. Checks the sync switch, then runs the steps below. |
| `fetch_all_step()` | `@DBOS.step(retries_allowed=True, max_attempts=3)` | `load_source().fetch_all()`. On failure: switch sync off and raise the banner (decision A2). |
| `plan_step(records)` | `@DBOS.step()` | `diff.diff(...)` against Beacon's `services`; checks fingerprint and size limit (`no_limit` from the CLI skips the limit). |
| `apply_auto_step(plan)` | `@DBOS.step()` | One transaction: insert new, update low-risk fields. |
| `hold_changes_step(plan)` | `@DBOS.step()` | Writes `held_changes` rows and the banner. The workflow then ends; it never waits for approval. |
| `apply_held_change(change_id, decided_by, approve)` | `@DBOS.workflow()` | Started from the Approve / Reject button (ID `held:<change_id>`). Applies or rejects one change, including retire. |

**`beacon/cli.py`**: `beacon sync run [--no-limit]` enqueues `sync_services` through
`DBOSClient` with the same `deduplication_id`, so a CLI run and a scheduled run can't overlap.

## 8. Full docs review (llms.txt): what changes for Beacon

Read on 2026-12-18 from `docs.dbos.dev/llms.txt` and about 30 Python, production and
explanation pages it links. `llms-full.txt` was only partly read. Items marked **change**
alter the design above; the rest confirm it.

### 8.1 Hard limits from the docs

1. **One DBOS process only, unless we buy Conductor.** The FAQ says "Conductor is required for
   correct workflow recovery in applications that use more than one process." **Confirms** the
   section 2 split: `beacon-web` only uses `DBOSClient` and never calls `DBOS.launch()`, so
   `beacon-worker` is the only DBOS process. **Rule:** never run two workers, and never launch
   DBOS inside uvicorn workers. Scaling out later means Conductor, or calling
   `DBOS.recover_workflows([...])` by hand for a dead worker.
2. **No Enterprise features.** Suspended waits, auto-upgrade, archiving to S3, retention
   policies, sharding and metrics are Enterprise or Conductor only, and "For production use, the
   Software License requires applications to connect to DBOS Conductor." Beacon uses only the
   MIT core.
3. **No automatic cleanup of old runs (change).** Retention is Conductor only. Without it the
   DBOS tables grow forever: about 2,900 poll runs per channel per day plus the message runs.
   Beacon needs its own nightly `prune_runs` scheduled workflow that deletes finished runs older
   than N days (`DBOS.delete_workflows`, irreversible). N comes from YAML; Beacon's own
   `outcomes` table keeps the history people look at.
4. **A waiting workflow holds a thread** ("stays in memory, holding a thread") unless it is
   suspended, which is Enterprise. **Confirms** section 3.4: no workflow waits for an admin.

### 8.2 Deploys: pin the version and use patches (change)

Recovery only resumes runs whose `application_version` matches the running code. The default
version is a hash of the code, so every deploy strands in-flight runs (what the trial showed).

* **Pin `application_version`** to a value that changes rarely (for example `"beacon-1"`), not
  the release number. In-flight runs then resume after an ordinary deploy.
* **Use `DBOS.patch("name")`** when a deploy changes the steps of a workflow that may be in
  flight (adds, removes or reorders steps). Old runs take the old path, new runs the new one.
  Later, `DBOS.deprecate_patch`, then remove.
* **Bump the pinned version only for a rewrite**, and then drain first (pause the poll
  schedules, wait for the `messages` queue to empty, deploy). The trial's `stuck` command
  (`fork_workflow`) is the fallback.

This replaces "Beacon-set version plus drain on every deploy" in decision 35.

### 8.3 Writes to Beacon's tables: use DBOS transactions (change)

DBOS records a transaction's result "atomically in the same database transaction", so a
retry never applies the write twice. Use `SQLAlchemyDatasource` (created **before**
`DBOS.launch()`) and `@ds.transaction()` for every step that writes Beacon's tables:
`save_batch_step`, `record_outcome_step`, `record_hook_failed_step`, `apply_auto_step`,
`hold_changes_step`, `apply_held_change`. Outside calls (Graph, Foundry, ServiceNow) stay
`@DBOS.step`. The datasource adds a small `datasource_outputs` table in Beacon's database.

### 8.4 Settings to set explicitly

| Setting | Value | Why |
|---|---|---|
| `executor_id` | `"beacon-worker-1"` | Restarts recover their own runs. Default is not documented. |
| `application_version` | pinned, see 8.2 | |
| Serialization | `WorkflowSerializationFormat.PORTABLE` (portable JSON) | Readable from SQL and other languages; avoids pickle. Default is pickle. |
| `max_recovery_attempts` on `@DBOS.workflow` | `5` | Default 100. A message that crashes the worker every time would otherwise loop 100 times. |
| Queue limits | `worker_concurrency`, not `global_concurrency` | The docs recommend it; global limits also count stuck runs from old versions. |
| Partition key | always set | On a partitioned queue, a run with no key "stays ENQUEUED and is not dequeued". Beacon falls back to the message ID. |
| `sys_db_pool_size` | 20 (default) | Keep at 5 or more. |
| Connection pooler | none, or session mode only | "Do not use a connection pooler in transaction mode." Matters if RDS Proxy is suggested. |
| `run_migrations` | `False` in production | Run `dbos migrate` as a deploy step with an admin role; the app role then needs no CREATE rights. |

### 8.5 Confirmed as designed

* Each step has its own retries; a finished step never runs again; steps run at least once,
  so outside calls still need idempotency (the ServiceNow lookup).
* `deduplication_id` is released when the run finishes, so the sync can run again next time.
* Schedules fire only in processes that launch DBOS, so `beacon-web` never fires them.
  Overlap of long scheduled runs is not documented, which section 3.1 already tolerates.
* A schedule can be paused (`DBOS.pause_schedule`); the stop switch uses it for polling.
* If Postgres is down, DBOS pauses and continues when it reconnects.
* Step `timeout_seconds` works for async steps only, so HTTP clients carry their own timeouts.
  `SetWorkflowTimeout` exists but cancels the run without Beacon recording an outcome, so not
  used.
* Tests: `DBOS.reset_system_database(truncate=True)` between tests; SQLite is allowed for unit
  tests, Postgres for the trial tests.

### 8.6 Beacon must build these itself

* `prune_runs` (8.1.3).
* Metrics and alerts: counts from Beacon's `outcomes` table plus `list_workflows(status="ERROR")`.
  Traces through OpenTelemetry if `dbos[otel]` is in Artifactory.
* An admin "failed or stuck runs" page using `list_workflows`, `resume_workflow` and
  `fork_workflow` through `DBOSClient`.

## 9. Three channels, one workflow

Three example channels show that `process_message` never changes. Only the channel class and
the way a message arrives differ.

| Channel id | Kind | How mail arrives | Thread key | How status is shown |
|---|---|---|---|---|
| `outlook-support` | `graph-mail` | Pulled every 30 s (Graph delta) | Outlook `conversationId` | Categories, then move to a dated folder |
| `gmail-partners` | `gmail` | Pulled every 60 s (Gmail history) | Gmail `threadId` | Labels, then archive with a dated label |
| `monitoring-alerts` | `http-api` | Pushed: the monitoring tool POSTs JSON to Beacon | The alert's `incident_key` | Nowhere to show it; the POST reply says "accepted" |

### 9.1 The interface (`beacon/channels/base.py`)

```python
@dataclass
class RawMessage:
    id: int | None            # Beacon's ID, set when saved
    channel_id: str
    external_id: str          # unique within the channel: Graph ID, Gmail ID, caller's key
    thread_key: str | None    # needed before the message is queued (partition key)
    received_at: datetime
    payload: dict             # anything; only the channel reads it

@dataclass
class Batch:
    messages: list[RawMessage]
    next_cursor: str

class Channel:                                   # every channel
    id: str
    kind: str
    def check(self) -> None: ...                 # connection and permissions; raise if not OK
    def normalize(self, raw: RawMessage) -> Message | Noise: ...   # no network calls

    # Hooks: Beacon tells the channel what happened. Override only the ones you need.
    def on_start(self, raw: RawMessage) -> None: pass                  # work has begun
    def on_success(self, raw: RawMessage, outcome: dict) -> None: pass # ticket created
    def on_noise(self, raw: RawMessage, outcome: dict) -> None: pass   # dropped as noise
    def on_failure(self, raw: RawMessage, outcome: dict) -> None: pass # gave up after retries

class PulledChannel(Channel):                    # Beacon goes and gets the messages
    pull_schedule: str                           # cron with seconds, from YAML
    def start_cursor(self, since: datetime) -> str: ...
    def fetch(self, cursor: str) -> Batch: ...   # all new since cursor, or raise; never partial
                                                 # raises CursorExpired if the cursor is too old

class PushedChannel(Channel):                    # another system sends messages to Beacon
    route: str                                   # "/inbox/monitoring-alerts"
    def authenticate(self, headers: dict, body: bytes) -> str: ...   # caller name, or raise
    def parse(self, body: bytes, caller: str) -> list[RawMessage]: ...
```

**Naming rule (replaces the verbs-only rule in decision 34, 2026-12-18):**
* **Verbs** for what Beacon asks the channel to do and uses the answer of: `check`, `fetch`,
  `start_cursor`, `normalize`, `authenticate`, `parse`.
* **`on_` hooks** for what Beacon tells the channel has happened: `on_start`, `on_success`,
  `on_noise`, `on_failure`. They return nothing, and the default does nothing, so a channel
  overrides only the ones it needs. Outlook's success label lives only in `on_success`.
* **Pulled / Pushed** name who starts the transfer: Beacon pulls from Outlook and Gmail; the
  monitoring tool pushes to Beacon.

**Which hook runs:** `on_start` always runs first. Then exactly one of the end hooks:

| Outcome | Hook | Example |
|---|---|---|
| Ticket created | `on_success(raw, outcome)` | `outcome = {"kind": "ticket", "number": "INC0012345", "ticket_type": "incident"}` |
| Dropped as noise | `on_noise(raw, outcome)` | `outcome = {"kind": "noise", "reason": "out-of-office"}` |
| Gave up after retries | `on_failure(raw, outcome)` | `outcome = {"kind": "error", "reason": "ServiceNow 503 after 5 attempts"}` |

**No `on_retry`:** DBOS retries a step inside the step itself and gives the workflow no call
between attempts, so there is nowhere clean to call it. A message being retried keeps its
`on_start` mark ("Beacon: Processing") until an end hook runs. If a "Retrying" tag is needed
later, the step's `should_retry` check could call it, but that is a work-around.

**No `on_finish`:** exactly one end hook always runs, so code for "every outcome" goes in all
three, or in a small private helper they share.

### 9.2 Channel 1: Outlook, pulled (`beacon/channels/outlook.py`)

```python
class OutlookChannel(PulledChannel):
    kind = "graph-mail"

    def check(self):
        self._graph.get(f"/users/{self.mailbox}/mailFolders/inbox")   # 403 -> clear error

    def start_cursor(self, since):
        return self._graph.delta_link_from(since)          # first run: no old history

    def fetch(self, cursor):
        pages = self._graph.delta(cursor)                  # follows every page or raises
        msgs = [RawMessage(id=None, channel_id=self.id,
                           external_id=m["id"],            # immutable ID
                           thread_key=m["conversationId"],
                           received_at=parse_dt(m["receivedDateTime"]),
                           payload=m)
                for m in pages.items if not m.get("@removed")]
        return Batch(msgs, pages.delta_link)

    def normalize(self, raw):
        mail = raw.payload
        for rule in self.noise_rules:                      # out-of-office, auto-replies ...
            if rule.matches(mail):
                return Noise(reason=rule.name)
        text = html_to_text(mail["body"]["content"])
        return Message(title=mail["subject"],
                       text=strip_quotes_and_signature(text),
                       original_text=text,
                       reporter=mail["from"]["emailAddress"]["address"],
                       conversation_key=raw.thread_key,
                       has_external_party=self._any_external(mail))

    # ── hooks ──
    def on_start(self, raw):
        self._set_categories(raw.external_id, ["Beacon: Processing"])

    def on_success(self, raw, outcome):                       # only here: ticket label + file
        self._set_categories(raw.external_id, [f"Beacon: {outcome['number']}"])
        folder = self._dated_folder(self.folders[outcome["ticket_type"]], raw.received_at)
        self._move(raw.external_id, folder)                   # "Incidents/2026/12-December"

    def on_noise(self, raw, outcome):
        self._set_categories(raw.external_id, ["Beacon: Noise"])
        self._move(raw.external_id, self._dated_folder("Noise", raw.received_at))

    def on_failure(self, raw, outcome):                       # stays in the Inbox for a person
        self._set_categories(raw.external_id, ["Beacon: Error"])
```

### 9.3 Channel 2: Gmail, pulled (`beacon/channels/gmail.py`)

Same verbs, different service. Gmail has no folders or categories, only labels.

```python
class GmailChannel(PulledChannel):
    kind = "gmail"

    def check(self):
        self._gmail.users().getProfile(userId=self.mailbox).execute()

    def start_cursor(self, since):
        return self._gmail.profile_history_id()            # start from "now"

    def fetch(self, cursor):
        history, new_cursor = self._gmail.history_since(cursor)   # raises CursorExpired on 404
        msgs = [RawMessage(id=None, channel_id=self.id,
                           external_id=m["id"],
                           thread_key=m["threadId"],
                           received_at=from_epoch_ms(m["internalDate"]),
                           payload=m)
                for m in self._gmail.get_full(history.added_message_ids)
                if "INBOX" in m["labelIds"]]
        return Batch(msgs, new_cursor)

    def normalize(self, raw):
        mail = raw.payload
        headers = {h["name"]: h["value"] for h in mail["payload"]["headers"]}
        if headers.get("Auto-Submitted", "no") != "no":
            return Noise(reason="auto-reply")
        text = mime_to_text(mail["payload"])
        return Message(title=headers.get("Subject", ""),
                       text=strip_quotes_and_signature(text),
                       original_text=text,
                       reporter=parse_address(headers["From"]),
                       conversation_key=raw.thread_key,
                       has_external_party=self._any_external(headers))

    # ── hooks ──
    def on_start(self, raw):
        self._labels(raw.external_id, add=["Beacon/Processing"])

    def on_success(self, raw, outcome):                       # label with ticket, then archive
        dated = self._dated_label(outcome["ticket_type"], raw.received_at)
        self._labels(raw.external_id,
                     add=[f"Beacon/{outcome['number']}", dated],  # "Beacon/Incidents/2026/12-December"
                     remove=["Beacon/Processing", "INBOX"])

    # on_noise not overridden: noise stays as it is in Gmail.

    def on_failure(self, raw, outcome):
        self._labels(raw.external_id, add=["Beacon/Error"], remove=["Beacon/Processing"])
```

### 9.4 Channel 3: monitoring alerts, pushed (`beacon/channels/alerts_api.py`)

```python
class AlertsApiChannel(PushedChannel):
    kind = "http-api"
    route = "/inbox/monitoring-alerts"

    def check(self):
        if not self.api_key:
            raise ChannelMisconfigured("api_key is not set")

    def authenticate(self, headers, body):
        if not hmac.compare_digest(headers.get("x-api-key", ""), self.api_key):
            raise Unauthorized()
        return "monitoring-tool"

    def parse(self, body, caller):
        alert = json.loads(body)      # {"alert_id": "A-991", "incident_key": "db-latency",
                                      #  "severity": "high", "app": "PayPortal", "text": "..."}
        return [RawMessage(id=None, channel_id=self.id,
                           external_id=alert["alert_id"],     # the sender's retry key
                           thread_key=alert["incident_key"],  # repeats of one alert run in order
                           received_at=utcnow(),
                           payload=alert)]

    def normalize(self, raw):
        a = raw.payload
        if a["severity"] == "info":
            return Noise(reason="info-alert")
        return Message(title=f"[{a['severity']}] {a['app']}: {a['text'][:80]}",
                       text=a["text"], original_text=a["text"],
                       reporter="monitoring-tool",
                       conversation_key=raw.thread_key,
                       has_external_party=False,
                       hints={"service": a["app"]})          # helps service matching

    # No hooks overridden: there is nowhere to show progress.
```

### 9.5 How each one reaches the workflow

All three end in the same call: save the raw message once, then queue `process_message` with
workflow ID `msg:<raw_id>` and the thread key as partition key.

**Channels 1 and 2 (pulled):** one generic workflow, `pull_channel`, works for both. It only
calls `fetch`, so it doesn't know whether it's talking to Outlook or Gmail.

```python
# beacon/workflows/poll.py  (runs in beacon-worker)

@DBOS.step(retries_allowed=True, max_attempts=3)
def fetch_step(channel_id: str, cursor: str) -> dict:
    ch = CHANNELS[channel_id]
    try:
        return ch.fetch(cursor).to_dict()
    except CursorExpired:
        restart = ch.start_cursor(repo.last_received_at(channel_id) - timedelta(hours=1))
        return ch.fetch(restart).to_dict()            # overlap is skipped by external_id

@ds.transaction()
def save_batch_step(channel_id: str, batch: dict) -> list[dict]:
    new = repo.insert_raw_skip_existing(ds.sql_session, batch["messages"])  # unique (channel, external_id)
    repo.save_cursor(ds.sql_session, channel_id, batch["next_cursor"])
    return new                                        # [{"raw_id": 41, "thread_key": "AAQk..."}]

@DBOS.workflow()
def pull_channel(scheduled_at: datetime, channel_id: str):
    cursor = load_cursor_step(channel_id)
    batch = fetch_step(channel_id, cursor)
    for m in save_batch_step(channel_id, batch):
        enqueue_message(m["raw_id"], m["thread_key"])

def enqueue_message(raw_id: int, thread_key: str | None):
    with SetWorkflowID(f"msg:{raw_id}"):
        with SetEnqueueOptions(queue_partition_key=thread_key or f"msg:{raw_id}"):
            DBOS.enqueue_workflow("messages", process_message, raw_id)
```

```python
# beacon/workflows/queues.py
def register_schedules(settings):
    for ch in CHANNELS.values():
        if isinstance(ch, PulledChannel):
            DBOS.create_schedule(schedule_name=f"pull:{ch.id}", workflow_fn=pull_channel,
                                 schedule=ch.pull_schedule,   # "*/30 * * * * *" / "0 * * * * *"
                                 context=ch.id)
```

**Channel 3 (pushed):** no schedule and no poll. The monitoring tool calls `beacon-web`.
`beacon-web` doesn't run DBOS, so it saves with a normal database transaction and queues the
workflow through `DBOSClient`.

```python
# beacon/web/inbox.py  (runs in beacon-web)

@app.post("/inbox/{channel_id}")
async def receive(channel_id: str, request: Request):
    ch = CHANNELS.get(channel_id)
    if not isinstance(ch, PushedChannel):
        raise HTTPException(404)
    body = await request.body()
    caller = ch.authenticate(dict(request.headers), body)          # 401 if wrong key
    results = []
    for raw in ch.parse(body, caller):
        with db.begin() as tx:
            raw_id, is_new = repo.insert_raw_or_get(tx, raw)        # same unique key as polling
        client.enqueue({"queue_name": "messages",
                        "workflow_name": "process_message",
                        "workflow_id": f"msg:{raw_id}",             # a retried POST can't double it
                        "queue_partition_key": raw.thread_key or f"msg:{raw_id}"},
                       raw_id)
        results.append({"external_id": raw.external_id,
                        "status": "accepted" if is_new else "duplicate"})
    return {"results": results}                                     # before processing, not after
```

**Gap in the push path, and its fix:** the insert and the enqueue are two separate actions.
If `beacon-web` crashes between them, the message is saved but never queued. Two things cover
it:
* the sender retries on any error, and the retry finds the saved row and queues it with the
  same workflow ID;
* a `requeue_orphans` schedule in `beacon-worker` (every 5 minutes) queues any raw message
  older than 5 minutes with no outcome and no run. Queuing an ID that already exists does
  nothing, so it is safe to repeat.

### 9.6 Same email flow, three starts

| Step | Outlook | Gmail | Monitoring alert |
|---|---|---|---|
| Arrives | `pull:outlook-support` fires every 30 s | `pull:gmail-partners` fires every 60 s | POST to `/inbox/monitoring-alerts` |
| Saved | `save_batch_step` (with cursor) | `save_batch_step` (with cursor) | `insert_raw_or_get` in `beacon-web` |
| Queued | `msg:<raw_id>`, partition `conversationId` | `msg:<raw_id>`, partition `threadId` | `msg:<raw_id>`, partition `incident_key` |
| `on_start` | Category "Beacon: Processing" | Label "Beacon/Processing" | Nothing (default) |
| `normalize_step` | Noise rules, HTML to text | Header check, MIME to text | Severity check, `hints.service` |
| Match, AI, ticket | Same code | Same code | Same code (uses the `app` hint) |
| `on_success` | Category "Beacon: INC…" + move to `Incidents/2026/12-December` | Labels + archive | Nothing (default) |
| `on_noise` | Category "Beacon: Noise" + move to `Noise/2026/12-December` | Nothing (not overridden) | Nothing (default) |
| `on_failure` | Category "Beacon: Error", stays in Inbox | Label "Beacon/Error" | Nothing (default) |

`register_channels` in the registry adds two lines to `CHANNEL_KINDS`:
`"gmail": GmailChannel` and `"http-api": AlertsApiChannel`. Nothing in `workflows/` changes
when a channel is added.
