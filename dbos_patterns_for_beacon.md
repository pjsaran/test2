# Beacon on DBOS: workers, queues, channels and workflows

* **Author:** pjsaran
* **Date:** 2026-12-18 (rewritten the same day to match the decisions below)
* **Updated:** 2026-12-23: replies, handled messages, stuck messages and the ticket key (decision 39)
* **Status:** Proposal. Builds on decisions 35 (adopt DBOS), 38 (channels only talk to their system) and
  39 (the four fixes) in `concepts_brief.md`.
* **Sources:** `docs.dbos.dev/llms.txt` and about 30 Python, production and explanation pages it
  links; the example apps; the installed `dbos` 3.8.0 package; the `dbos-trial/` project.

## 1. Decisions in this document

| # | Decision |
|---|---|
| 1 | **Each channel names its own workflow in YAML** (`workflow:`). Two Outlook mailboxes can run different workflows, for example one for people and one for automated mail. Workflows are short; the steps they call are shared. |
| 2 | **Two queues per channel:** `pull:<channel>` for fetching (pulled channels only) and `messages:<channel>` for processing. One busy channel can't take another's slots. |
| 3 | **One or more workers, set in YAML.** Each worker has a fixed, unique name and listens only to the queues of the channels assigned to it. Phase 1 runs one worker. |
| 4 | **A channel class only talks to its system.** `OutlookChannel` reads, searches, tags and moves mail; it holds no Beacon rules and no hooks. Pulled channels share `start_cursor` and `fetch`; pushed channels share `authenticate` and `parse`. |
| 5 | **Everything else is in the channel's workflow,** one workflow run per message: noise rules, matching, AI, ticket, and the explicit start and end actions in the source system. |
| 6 | **Free DBOS core only.** No Conductor, no Enterprise features. Beacon builds its own cleanup, metrics and admin page. |
| 7 | **Pinned `application_version` plus `DBOS.patch`,** so ordinary deploys don't strand runs in progress. |
| 8 | **A reply on a thread that already has a ticket creates no new ticket.** It is tagged with that ticket's number and stays in the Inbox for a person (section 8.3). |
| 9 | **Beacon's own tables record whether a message was handled** (`raw_messages.handled_at`), never the presence of a DBOS run (section 7.3). |
| 10 | **A message with no outcome after 30 minutes is always shown to someone** (section 7.4). |
| 11 | **The ticket key comes from the source message ID,** not from Beacon's `raw_id` (section 8.2). |

## 2. The shape

```
                         Postgres on RDS
             ┌──────────────────────────────────────────┐
             │ Beacon tables      │ DBOS tables (schema  │
             │ raw_messages,      │ "dbos"): workflow    │
             │ outcomes, services │ rows, step results,  │
             │ held_changes ...   │ queues, schedules    │
             └──────────────────────────────────────────┘
                 ▲            ▲                ▲
                 │            │                │
 ┌───────────────┴──┐  ┌──────┴──────────┐  ┌──┴──────────────┐
 │ beacon-web       │  │ beacon-worker-1 │  │ beacon-worker-2 │  (later)
 │ FastAPI          │  │ DBOS launched   │  │ DBOS launched   │
 │ DBOSClient only  │  │ outlook-support │  │ monitoring-     │
 │ (queues work,    │  │ gmail-partners  │  │   alerts        │
 │  never runs it)  │  │ sync, upkeep    │  │ snow-intake     │
 └──────────────────┘  └─────────────────┘  └─────────────────┘
```

* **`beacon-web`** serves the screens, the Approve buttons and the push endpoints. It never
  calls `DBOS.launch()`; it only queues and lists work through `DBOSClient`. It is not a DBOS
  worker, so it owns no runs.
* **Each `beacon-worker-N`** is a systemd service on the same EC2 machine. It launches DBOS
  with its own fixed name and takes work only from the queues of its channels.
* **Phase 1:** one worker, `beacon-worker-1`, with `outlook-support`, `sync` and `upkeep`.

## 3. Configuration

```yaml
# config/channels.yaml
channels:
  - id: outlook-support                  # mail from people
    kind: graph-mail                     # the class that talks to the source
    workflow: process_support_email      # the workflow that handles each message
    pull_schedule: "*/30 * * * * *"     # every 30 s (seconds field first)
    concurrency: 3                       # messages processed at once for this channel
    mailbox: support@corp.com
    # ... noise rules, tags, folders

  - id: outlook-automated                # later; mail from monitoring and batch jobs
    kind: graph-mail                     # same class as outlook-support ...
    workflow: process_automated_email    # ... different workflow
    pull_schedule: "0 * * * * *"
    concurrency: 2
    mailbox: alerts@corp.com
    subject_pattern: '^\[(?P<severity>\w+)\] (?P<app>[^:]+): (?P<text>.*)$'

  - id: gmail-partners                   # later
    kind: gmail
    workflow: process_partner_email
    pull_schedule: "0 * * * * *"         # every 60 s
    concurrency: 2

  - id: monitoring-alerts                # later; pushed, so no pull_schedule
    kind: http-api
    workflow: process_monitoring_alert
    concurrency: 2

  - id: snow-intake                      # later; needs its own decision (Phase 1 never
    kind: servicenow-table               #   edits tickets after creating them)
    workflow: process_snow_intake
    pull_schedule: "0 */2 * * * *"
    concurrency: 1
    table: incident
    filter: assignment_group=Beacon Intake^active=true

# config/workers.yaml
workers:
  - name: beacon-worker-1
    channels: [outlook-support, outlook-automated, gmail-partners]
    sync: true          # runs the service sync queue
    upkeep: true        # runs cleanup and orphan checks
  - name: beacon-worker-2                # later
    channels: [monitoring-alerts, snow-intake]
```

**Start-up checks** (both web and worker refuse to start if any fail):
* every channel is listed under exactly one worker;
* exactly one worker has `sync: true` and exactly one has `upkeep: true`;
* the worker's own name (from its systemd unit, `BEACON_WORKER=beacon-worker-1`) is in the
  list;
* every channel's `workflow` is a registered workflow (section 8).

## 4. How work gets picked up

The workflow itself never looks for work. The queue and the workflow are chosen when the work
is queued, and written into a row.

**1. Queuing writes a row.** For example, after a pull finds new email 41:

```python
with SetWorkflowID("msg:41"):
    with SetEnqueueOptions(queue_partition_key="outlook-support:AAQk..."):
        DBOS.enqueue_workflow("messages:outlook-support", process_support_email, 41)
```

| workflow_uuid | name | queue_name | queue_partition_key | status | inputs |
|---|---|---|---|---|---|
| `msg:41` | `process_support_email` | `messages:outlook-support` | `outlook-support:AAQk...` | `ENQUEUED` | `[41]` |

**2. Each worker checks the queues it listens to,** about once a second per queue. If the queue
has a free slot (its `concurrency`), it picks the oldest waiting rows, skipping any whose
partition key (the email thread) already has a run going. It marks them `PENDING`, owned by its
own name.

**3. The worker finds the function by name.** Every `@DBOS.workflow()` function is registered
under its name when its module is imported. The worker reads `name = "process_support_email"`,
finds the function, loads the inputs `[41]`, and runs `process_support_email(41)` on its own
thread. When it ends, the row becomes `SUCCESS` or `ERROR` and the slot is free.

**What follows from this:**
* A queue that no worker listens to never runs; its rows wait in `ENQUEUED` with no error.
  Hence the start-up check in section 3.
* Every worker imports every workflow module, so any name in a row can be found.
* Renaming a workflow or a queue strands rows still carrying the old name. Names are fixed
  before go-live.
* One worker runs many workflows at once, of different kinds and from different queues, each
  on its own thread. The trial ran three workflow types from two queues in one process.

## 5. Queues

`beacon/workflows/queues.py`, called by each worker after `DBOS.launch()`:

```python
def register_queues(worker):
    for c in CONFIG.values():                          # register all; listen only to own
        DBOS.register_queue(f"messages:{c.id}",
                            worker_concurrency=c.concurrency,
                            partition_concurrency=1)   # one message per thread at a time
        if c.pull_schedule:
            DBOS.register_queue(f"pull:{c.id}", worker_concurrency=1)   # one pull at a time
    DBOS.register_queue("sync", worker_concurrency=1)
    DBOS.register_queue("upkeep", worker_concurrency=1)

def queues_for(worker) -> list[str]:                  # passed to DBOS.listen_queues
    names = []
    for ch_id in worker.channels:
        names.append(f"messages:{ch_id}")
        if CONFIG[ch_id].pull_schedule:
            names.append(f"pull:{ch_id}")
    if worker.sync:
        names.append("sync")
    if worker.upkeep:
        names.append("upkeep")
    return names
```

| Queue | Runs | Limits | Why it exists |
|---|---|---|---|
| `pull:<channel>` | `pull_channel` | 1 at a time | Lets a schedule's runs go to the worker that owns the channel, and stops two pulls of one channel overlapping. |
| `messages:<channel>` | the channel's workflow | `concurrency` from YAML; 1 per thread | One channel's backlog can't take another's slots. |
| `sync` | `sync_services`, `apply_held_change` | 1 at a time; duplicates refused | `deduplication_id` only works on a queue. |
| `upkeep` | `prune_runs`, `requeue_orphans`, `flag_stuck_messages` | 1 at a time | Housekeeping runs on one worker only. |

**Why pulls have their own queue again.** Earlier we let schedules run on DBOS's internal
queue. With more than one worker, the docs don't say which worker runs a schedule on the
internal queue, or whether `listen_queues` affects it. Putting each channel's schedule on its
own `pull:<channel>` queue makes it run on the worker that listens to that queue, which is
documented behaviour.

**Partition key** is always `f"{channel_id}:{thread_key}"`, or `f"{channel_id}:msg:{raw_id}"`
when a channel has no threads. A run with no key on a partitioned queue never starts.

**Database connections.** Each worker's running workflows share its pool (20 by default). Keep
the total `concurrency` of a worker's channels, plus 3 for pulls, sync and upkeep, under about
15.

## 6. Channels

### 6.1 What a channel is

A **channel class** talks to one outside system and nothing else. `OutlookChannel` knows how
to read, search, tag and move mail in Outlook. It does not know what Beacon does with a message:
no noise rules, no service matching, no tickets, no "what happens on success". All of that is
in the channel's workflow (section 8).

A **channel entry** in `channels.yaml` is one configured account: `outlook-support` is an
`OutlookChannel` bound to `support@corp.com`, plus that account's settings (workflow, queue
size, noise rules, folders). Two Outlook mailboxes are two entries and two objects of the same
class.

```python
# beacon/channels/registry.py
@dataclass
class ChannelConfig:              # one YAML entry
    id: str                       # "outlook-support"
    kind: str                     # "graph-mail" -> OutlookChannel
    workflow: str                 # "process_support_email"
    concurrency: int
    pull_schedule: str | None     # None for pushed channels
    settings: dict                # mailbox, noise_rules, folders, ... (read by the workflow)

CHANNEL_KINDS = {"graph-mail": OutlookChannel, "gmail": GmailChannel,
                 "http-api": AlertsApiChannel, "servicenow-table": ServiceNowIntakeChannel}
CONFIG:   dict[str, ChannelConfig] = {}     # channel id -> its settings
CHANNELS: dict[str, object] = {}            # channel id -> its channel object

def load_channels(settings):
    for entry in settings["channels"]:
        cfg = ChannelConfig.from_yaml(entry)
        CONFIG[cfg.id] = cfg
        CHANNELS[cfg.id] = CHANNEL_KINDS[cfg.kind](cfg.settings)   # connection details only
```

### 6.2 Rules for every channel method

1. **Only talks to its system.** No Beacon rules, no Beacon database, no DBOS import. A channel
   can be tested against a fake mailbox with no database.
2. **Plain data in and out.** IDs, strings, dicts, lists. Methods are always called from inside
   a step, and DBOS stores step inputs and results.
3. **Raises when it didn't work.** DBOS knows a step failed only because it raised. A method
   that catches an error and returns normally is saved as a success and never retried.
4. **A timeout on every call** (for example `timeout=20`). A call that hangs never raises.
5. **Safe to repeat where it changes something.** A retry runs the call again, and the first
   attempt may have worked even though its reply was lost. `move` checks the current folder
   first and does nothing if the message is already there.

Example: the workflow's `outlook_move_step` calls `CHANNELS[...].move(...)`; Outlook returns
`503`; `move` raises; DBOS waits and calls the step again; the move works and the step is
saved as done. If the worker crashes mid-move, nothing was saved for that step, so it runs
again after the restart.

### 6.3 The one shared shape: pulled channels

The pull workflow (section 7.1) is the same for every pulled channel, so pulled channels share
two methods. Nothing else is shared; Outlook folders and Gmail labels stay different.

```python
# beacon/channels/base.py
@dataclass
class RawMessage:
    id: int | None            # Beacon's ID, set when saved
    channel_id: str
    external_id: str          # unique within the channel: Graph ID, Gmail ID, sys_id, caller's key
    thread_key: str | None    # known before queuing; used for the partition key
    received_at: datetime
    payload: dict             # whatever the system returned; read by the workflow

@dataclass
class Batch:
    messages: list[RawMessage]
    next_cursor: str

class PulledChannel(Protocol):
    def start_cursor(self, since: datetime) -> str: ...
    def fetch(self, cursor: str) -> Batch: ...     # all new since cursor, or raise; never partial
                                                   # raise CursorExpired if too old

class PushedChannel(Protocol):
    def authenticate(self, headers: dict, body: bytes) -> str: ...   # caller name, or raise
    def parse(self, body: bytes, caller: str) -> list[RawMessage]: ...
```

### 6.4 `OutlookChannel` (`beacon/channels/outlook.py`)

```python
class OutlookChannel:                                   # is a PulledChannel
    def __init__(self, settings):
        self.mailbox = settings["mailbox"]
        self._graph = GraphClient(settings["tenant"], timeout=20)

    # Every Graph request sends the header  Prefer: IdType="ImmutableId",  so a message keeps
    # its ID when it moves to another folder. external_id and the ticket key depend on this.

    # reading
    def check(self) -> None: ...                                   # can we open the Inbox?
    def start_cursor(self, since: datetime) -> str: ...            # delta link from a date
    def fetch(self, cursor: str) -> Batch: ...                     # delta query, every page
    def get_message(self, message_id: str) -> dict: ...            # headers + body
    def search(self, query: str, folder: str = "Inbox") -> list[dict]: ...
    def get_conversation(self, conversation_id: str) -> list[dict]: ...

    # categories (Beacon's own tags; other people's tags are left alone)
    def get_categories(self, message_id: str) -> list[str]: ...
    def set_categories(self, message_id: str, add: list[str] = (), remove: list[str] = ()) -> None: ...

    # folders
    def get_folder(self, path: str) -> str | None: ...             # "Incidents/2026/12-December" -> id
    def ensure_folder(self, path: str) -> str: ...                 # creates missing levels
    def remove_folder(self, path: str) -> None: ...
    def current_folder(self, message_id: str) -> str: ...
    def move(self, message_id: str, path: str) -> None:            # no-op if already there
        target = self.ensure_folder(path)
        if self.current_folder(message_id) != target:
            self._graph.post(f"/users/{self.mailbox}/messages/{message_id}/move",
                             json={"destinationId": target}).raise_for_status()
```

### 6.5 Other channels (later)

| Class | System | Methods |
|---|---|---|
| `GmailChannel` | Gmail API | `check`, `start_cursor`, `fetch`, `get_message`, `search`, `get_labels`, `ensure_label`, `add_labels`, `remove_labels`, `archive` |
| `AlertsApiChannel` | Monitoring tool posting to Beacon | `authenticate`, `parse` |
| `ServiceNowIntakeChannel` | ServiceNow table | `check`, `start_cursor`, `fetch` (tickets in the intake group, skipping Beacon's own updates), `get_ticket`, `update_ticket`, `add_work_note` |

Ticket creation for every channel uses `tickets/servicenow.py`, which follows the same rules as
a channel class: ServiceNow calls only.

## 7. Getting messages in

Every channel ends the same way: save the raw message once, then queue the channel's own
workflow on `messages:<channel>` with workflow ID `msg:<raw_id>`.

```python
# beacon/workflows/intake.py
def queue_message(channel_id: str, raw_id: int, thread_key: str | None):
    with SetWorkflowID(f"msg:{raw_id}"):
        with SetEnqueueOptions(queue_partition_key=partition_key(channel_id, raw_id, thread_key)):
            DBOS.enqueue_workflow(f"messages:{channel_id}",
                                  WORKFLOWS[CONFIG[channel_id].workflow], raw_id)

def partition_key(channel_id, raw_id, thread_key):
    return f"{channel_id}:{thread_key}" if thread_key else f"{channel_id}:msg:{raw_id}"
```

### 7.1 Pulled channels (`beacon/workflows/pull.py`)

```python
@ds.transaction()
def load_cursor_step(channel_id: str) -> str: ...

@DBOS.step(retries_allowed=True, max_attempts=3)
def fetch_step(channel_id: str, cursor: str) -> dict:
    ch = CHANNELS[channel_id]
    try:
        return ch.fetch(cursor).to_dict()
    except CursorExpired:
        restart = ch.start_cursor(repo.last_received_at(channel_id) - timedelta(hours=1))
        return ch.fetch(restart).to_dict()            # repeats are skipped by external_id

@ds.transaction()
def save_batch_step(channel_id: str, batch: dict) -> list[dict]:
    new = repo.insert_raw_skip_existing(ds.sql_session, batch["messages"])  # unique (channel, external_id)
    repo.save_cursor(ds.sql_session, channel_id, batch["next_cursor"])
    return new                                        # [{"raw_id": 41, "thread_key": "AAQk..."}]

@DBOS.workflow()
def pull_channel(scheduled_at: datetime, channel_id: str):
    if switches.is_stopped(channel_id):
        return
    cursor = load_cursor_step(channel_id)
    batch = fetch_step(channel_id, cursor)
    for m in save_batch_step(channel_id, batch):
        queue_message(channel_id, m["raw_id"], m["thread_key"])
```

Schedules, applied by the upkeep worker at start-up:

```python
def register_schedules():
    DBOS.apply_schedules([
        *[{"schedule_name": f"pull:{c.id}", "workflow_fn": pull_channel,
           "schedule": c.pull_schedule, "context": c.id,
           "queue_name": f"pull:{c.id}"}                      # runs on the owning worker
          for c in CONFIG.values() if c.pull_schedule],
        {"schedule_name": "prune-runs", "workflow_fn": prune_runs,
         "schedule": "0 30 2 * * *", "context": None, "queue_name": "upkeep"},
        {"schedule_name": "requeue-orphans", "workflow_fn": requeue_orphans,
         "schedule": "0 */5 * * * *", "context": None, "queue_name": "upkeep"},
        {"schedule_name": "flag-stuck-messages", "workflow_fn": flag_stuck_messages,
         "schedule": "0 */5 * * * *", "context": None, "queue_name": "upkeep"},
        *([{"schedule_name": "service-sync", "workflow_fn": scheduled_sync,
            "schedule": SERVICES.schedule, "context": None, "queue_name": "sync"}]
          if SERVICES.schedule_enabled else []),
    ])
```

`apply_schedules` replaces each schedule's whole definition, so `queue_name` must always be
given; leaving it out moves the schedule back to the internal queue.

**Why overlapping pulls are safe anyway:** the insert skips rows that already exist, so only
one pull gets each new ID back; the workflow ID `msg:<raw_id>` refuses a second queue attempt;
an older cursor only means a few messages are fetched and skipped again.

### 7.2 Pushed channels (`beacon/web/inbox.py`, in `beacon-web`)

`beacon-web` doesn't run DBOS, so it saves with a normal transaction and queues through
`DBOSClient`.

```python
@app.post("/inbox/{channel_id}")
async def receive(channel_id: str, request: Request):
    cfg = CONFIG.get(channel_id)
    if cfg is None or cfg.pull_schedule is not None:
        raise HTTPException(404)
    ch = CHANNELS[channel_id]
    body = await request.body()
    caller = ch.authenticate(dict(request.headers), body)           # 401 if wrong
    results = []
    for raw in ch.parse(body, caller):
        with db.begin() as tx:
            raw_id, is_new = repo.insert_raw_or_get(tx, raw)
        client.enqueue({"queue_name": f"messages:{channel_id}",
                        "workflow_name": cfg.workflow,
                        "workflow_id": f"msg:{raw_id}",
                        "queue_partition_key": partition_key(channel_id, raw_id, raw.thread_key)},
                       raw_id)
        results.append({"external_id": raw.external_id,
                        "status": "accepted" if is_new else "duplicate"})
    return {"results": results}                  # answered once saved, not once processed
```

**Gap:** save and queue are two actions. If `beacon-web` dies between them, the message is
saved but not queued. Covered by the sender's retry and by `requeue_orphans` (section 7.3).

### 7.3 Which messages are handled (`beacon/workflows/upkeep.py`)

`raw_messages` has a nullable `handled_at` column. It is Beacon's permanent record that a
message reached an outcome. `record_outcome_step` writes the outcome and sets `handled_at` in
one transaction, for every kind of outcome: ticket, reply, noise or error.

| Job | Rule |
|---|---|
| `requeue_orphans` (every 5 min) | Queues a message only if `handled_at` is empty, it was saved more than 5 minutes ago, **and** DBOS has no run `msg:<raw_id>`. Always goes through `queue_message`, so the partition key is set. |
| `prune_runs` (nightly) | Deletes a finished message run older than N days only if its message has `handled_at` set. The message is found from the run's input, because a forked run has a different ID. Pull, sync and upkeep runs are deleted by age alone. |

Example: email 41 got its ticket on 1 December. On 31 December `prune_runs` deletes run
`msg:41`. Five minutes later `requeue_orphans` sees that `handled_at` is set and leaves email
41 alone. Without the column, it would see "no run" and process the email a second time.

* `handled_at` is in Beacon's schema and is added by Beacon's own migrations. Beacon never
  changes DBOS's tables.
* `raw_messages` rows are not deleted by `prune_runs`. If email bodies must be removed later,
  clear the payload and keep the row.
* An error counts as handled: Beacon doesn't retry it by itself. A person retries it from the
  admin page with `fork_workflow` (`resume_workflow` does nothing on a run in `ERROR`). The new
  outcome replaces the old one.

### 7.4 Messages that get stuck

Some runs stop before they record an outcome: cancelled by an admin, given up after crashing
the worker too often, or never picked up. `except Exception` does not catch a cancellation.
Every 5 minutes, `flag_stuck_messages` looks at messages saved more than 30 minutes ago
(`stuck_after_minutes` in YAML) with an empty `handled_at`, and asks DBOS for each run's state:

| Run state | Action |
|---|---|
| No run | Nothing here; `requeue_orphans` queues it. |
| `CANCELLED`, `MAX_RECOVERY_ATTEMPTS_EXCEEDED`, `ERROR` or `SUCCESS` | The run is over but left no outcome. Record an error outcome and tag the email "Beacon: Error". It stays in the Inbox. |
| `ENQUEUED`, `DELAYED` or `PENDING` | Show it in the banner only. The run may still finish, so Beacon doesn't touch it. |

```python
FINISHED = {"CANCELLED", "MAX_RECOVERY_ATTEMPTS_EXCEEDED", "ERROR", "SUCCESS"}

@DBOS.workflow()
def flag_stuck_messages(scheduled_at: datetime, context):
    ids = find_unhandled_step()                            # raw_ids older than the limit
    if not ids:
        return
    runs = DBOS.list_workflows(workflow_ids=[f"msg:{i}" for i in ids],
                               load_input=False, load_output=False)
    for run in runs:
        if run.status in FINISHED:
            raw_id = int(run.workflow_id.removeprefix("msg:"))
            if record_abandoned_step(raw_id, f"run ended as {run.status}"):   # False if handled meanwhile
                file_email(raw_id, tags=["Beacon: Error"], folder=None)
```

**The alert is a banner in the Beacon UI.** `beacon-web` runs its own query for messages with an
empty `handled_at` past the limit, so the banner still appears when the worker is down. It
also counts error outcomes nobody has looked at.

**What this doesn't catch:** a run cancelled after its outcome was recorded but before the
email was tagged and moved. The ticket is right, but the email can keep "Beacon: Processing".
The run shows as cancelled on the admin page.

**Still open (review finding R6):** if the stop switch makes a message run return early, that
run ends as `SUCCESS` with no outcome and is flagged here as an error. It isn't lost silently,
but a person has to retry it.

## 8. Workflows: one per channel

Each channel names its workflow in YAML. The workflow holds everything Beacon decides: noise
rules, turning the message into text, service matching, AI, the ticket, and what to do in the
source system at the start and the end. It does that by calling steps; each step that touches a
system calls a channel method.

```python
# beacon/workflows/registry.py
WORKFLOWS = {
    "process_support_email":    process_support_email,     # outlook-support
    "process_automated_email":  process_automated_email,   # outlook-automated (later)
    "process_partner_email":    process_partner_email,     # gmail-partners (later)
    "process_monitoring_alert": process_monitoring_alert,  # monitoring-alerts (later)
    "process_snow_intake":      process_snow_intake,       # snow-intake (later)
}
```

* The key is the function's own name, which DBOS also stores in each queued row. Renaming a
  workflow strands rows with the old name, so names are fixed before go-live.
* The start-up check refuses a channel whose `workflow` is not in `WORKFLOWS`, or whose
  workflow calls steps for a different kind of channel.
* Every workflow takes one argument, `raw_id`.

### 8.1 Steps that call a channel (`beacon/workflows/outlook_steps.py`)

Thin wrappers: look up the message's channel, call one method, let errors raise.

```python
@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=30, backoff_rate=2)
def outlook_set_categories_step(raw_id: int, add: list[str], remove: list[str] = []) -> None:
    raw = repo.load_raw(raw_id)
    CHANNELS[raw.channel_id].set_categories(raw.external_id, add=add, remove=remove)

@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=30, backoff_rate=2)
def outlook_move_step(raw_id: int, path: str) -> None:
    raw = repo.load_raw(raw_id)
    CHANNELS[raw.channel_id].move(raw.external_id, path)
```

Gmail and ServiceNow intake get their own small files the same way (`gmail_steps.py`,
`snow_steps.py`).

### 8.2 Shared Beacon steps (`beacon/workflows/steps.py`)

```python
@DBOS.step()
def read_email_step(raw_id: int, channel_id: str) -> dict:     # no network call
    raw = repo.load_raw(raw_id)
    rules = CONFIG[channel_id].settings["noise_rules"]
    noise = noise_rules.first_match(rules, raw.payload)        # beacon/rules/noise.py
    if noise:
        return {"type": "noise", "reason": noise}
    text = html_to_text(raw.payload["body"]["content"])       # beacon/text.py
    return {"type": "message", "title": raw.payload["subject"],
            "text": strip_quotes_and_signature(text), "original_text": text,
            "reporter": raw.payload["from"]["emailAddress"]["address"],
            "conversation_key": raw.thread_key,
            "has_external_party": external.any_external(raw.payload, CONFIG[channel_id].settings)}

@DBOS.step()
def find_thread_ticket_step(raw_id: int) -> str | None:        # Beacon's tables only
    raw = repo.load_raw(raw_id)
    if raw.thread_key is None:
        return None
    # newest outcome of kind "ticket" on another message with the same channel and thread_key
    return repo.find_thread_ticket(raw.channel_id, raw.thread_key, exclude_raw_id=raw_id)

@DBOS.step()
def match_service_step(msg: dict) -> dict | None: ...           # None -> default triage group

@DBOS.step(retries_allowed=True, max_attempts=4, interval_seconds=5, backoff_rate=2)
def ai_triage_step(msg: dict, service: dict | None) -> dict: ... # kind, title, summary

@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=10, backoff_rate=2)
def create_ticket_step(raw_id: int, msg: dict, service: dict | None, triage: dict) -> dict:
    raw = repo.load_raw(raw_id)
    key = ticket_key(settings.env, raw.channel_id, raw.external_id)
    existing = servicenow.find_ticket_by_key(key)              # an earlier attempt made it
    return existing or servicenow.create_ticket(key, msg, service, triage)

@ds.transaction()
def record_outcome_step(raw_id: int, outcome: dict) -> None: ...
    # saves the outcome (replacing an earlier one) and sets raw_messages.handled_at, together

@ds.transaction()
def record_abandoned_step(raw_id: int, reason: str) -> bool: ...
    # the same, as an error, but only if handled_at is still empty; returns whether it was

@ds.transaction()
def record_filing_failed_step(raw_id: int, reason: str) -> None: ...   # admin screen
```

`noise_rules`, `html_to_text`, `strip_quotes_and_signature` and `external` are plain Python
modules: Beacon's rules, used by workflows, with no channel or DBOS import.

**The ticket key** (`beacon/tickets/key.py`) is how a retry finds a ticket that was already made:

```python
def ticket_key(env: str, channel_id: str, external_id: str) -> str:
    digest = hashlib.sha256(f"{channel_id}:{external_id}".encode()).hexdigest()
    return f"beacon:{env}:{digest}"                 # "beacon:prod:9f2c..."
```

* It is saved in the ticket's `correlation_id` field when the ticket is created, and looked up
  by exact match before every create.
* **Why not `raw_id`:** it is a database counter. After a database restore the counter goes
  back, so a new email could get number 57 again, find the old email 57's ticket, and be tagged
  with someone else's ticket. A test database pointing at the same ServiceNow has the same
  problem. The source message ID never repeats, and `env` keeps test and production apart.
* `raw_id` is still used for the DBOS workflow ID (`msg:<raw_id>`), because both live in the same
  database and are restored together.
* **To confirm with the ServiceNow team before building:** `correlation_id` is long enough
  (about 80 characters), is indexed, isn't used by another integration, and isn't cleared by a
  business rule.

### 8.3 `process_support_email` (`workflows/support_email.py`)

Everything for this mailbox is visible in one function, top to bottom.

```python
@DBOS.workflow(max_recovery_attempts=5)
def process_support_email(raw_id: int):
    channel_id = "outlook-support"                              # or read once from the raw row

    # start: show that Beacon has it (a failure here is not fatal)
    try:
        outlook_set_categories_step(raw_id, add=["Beacon: Processing"])
    except Exception:
        pass

    try:
        msg = read_email_step(raw_id, channel_id)
        if msg["type"] == "noise":
            record_outcome_step(raw_id, {"kind": "noise", "reason": msg["reason"]})
            file_email(raw_id, tags=["Beacon: Noise"], folder="Noise")
            return
        thread_ticket = find_thread_ticket_step(raw_id)         # before any AI cost
        if thread_ticket:
            record_outcome_step(raw_id, {"kind": "reply", "number": thread_ticket})
            file_email(raw_id, tags=[f"Beacon: Reply to {thread_ticket}"], folder=None)
            return                                              # stays in the Inbox
        service = match_service_step(msg)
        triage  = ai_triage_step(msg, service)
        ticket  = create_ticket_step(raw_id, msg, service, triage)
    except Exception as e:                                      # a step ran out of retries
        record_outcome_step(raw_id, {"kind": "error", "reason": str(e)})
        file_email(raw_id, tags=["Beacon: Error"], folder=None) # stays in the Inbox
        raise                                                   # run shows as ERROR

    record_outcome_step(raw_id, {"kind": "ticket", "number": ticket["number"],
                                 "ticket_type": triage["kind"]})
    file_email(raw_id, tags=[f"Beacon: {ticket['number']}"],
               folder="Incidents" if triage["kind"] == "incident" else "Requests")

def file_email(raw_id: int, tags: list[str], folder: str | None):
    """Plain helper, not a step: calls two steps. Records a filing failure instead of raising."""
    try:
        outlook_set_categories_step(raw_id, add=tags, remove=["Beacon: Processing"])
        if folder:
            outlook_move_step(raw_id, dated_folder_step(raw_id, folder))  # "Incidents/2026/12-December"
    except Exception as e:
        record_filing_failed_step(raw_id, str(e))
```

**Replies.** Priya's email gets INC0012345. An hour later Priya replies "any update?" on the same
thread. `find_thread_ticket_step` finds INC0012345, so there is no AI call and no second
ticket: the reply is tagged "Beacon: Reply to INC0012345" and stays in the Inbox.

* **Someone has to watch the Inbox** for these replies. Phase 1 never edits a ticket after
  creating it, so Beacon can't add the reply to the ticket.
* Messages of one thread are processed one at a time (`partition_concurrency=1`), so two emails
  on a thread can't both find "no ticket" and each create one.
* If the first email was noise or failed, there is no ticket to find, and the reply is
  processed like a new email.
* A reply is treated the same however old or closed the ticket is.
* A reply sent as a new email, with no shared conversation ID, still gets its own ticket.

`dated_folder_step` builds the path from the message's received date. It is a step because it
reads the database, and a workflow body must not.

### 8.4 `process_automated_email` (later, `workflows/automated_email.py`)

Same `OutlookChannel`, different workflow: no AI; the subject is parsed with the channel's
`subject_pattern`; if a ticket for that alert is already open, the repeat is filed under that
ticket instead of creating a new one. (Adding a note to the open ticket would edit a ticket,
which Phase 1 does not allow.)

```python
@DBOS.workflow(max_recovery_attempts=5)
def process_automated_email(raw_id: int):
    channel_id = "outlook-automated"
    try:
        msg = read_email_step(raw_id, channel_id)
        if msg["type"] == "noise":
            record_outcome_step(raw_id, {"kind": "noise", "reason": msg["reason"]})
            file_email(raw_id, tags=["Beacon: Noise"], folder="Noise")
            return
        parsed = parse_subject_step(raw_id, channel_id)         # severity, app, text
        open_t = find_open_alert_ticket_step(parsed)
        if open_t:
            ticket = open_t
        else:
            service = match_service_step({**msg, "hints": {"service": parsed["app"]}})
            ticket  = create_ticket_step(raw_id, msg, service,
                                         {"kind": "incident", "short_description": msg["title"],
                                          "summary": parsed["text"]})   # fixed, no AI
    except Exception as e:
        record_outcome_step(raw_id, {"kind": "error", "reason": str(e)})
        file_email(raw_id, tags=["Beacon: Error"], folder=None)
        raise
    record_outcome_step(raw_id, {"kind": "ticket", "number": ticket["number"],
                                 "ticket_type": "incident"})
    file_email(raw_id, tags=[f"Beacon: {ticket['number']}"], folder="Alerts")
```

No "Processing" tag here: nobody reads this mailbox while Beacon works on it.

### 8.5 Other workflows (later)

| Workflow | Channel | Differences from `process_support_email` |
|---|---|---|
| `process_partner_email` | `GmailChannel` | Gmail steps: labels instead of categories, archive instead of a folder move. |
| `process_monitoring_alert` | `AlertsApiChannel` | No start or end steps in the source; reads the alert JSON instead of an email. |
| `process_snow_intake` | `ServiceNowIntakeChannel` | Routes the existing ticket (group and CI) only if it is still in the intake group; no AI; on failure adds a work note. Needs its own decision: it edits tickets. |

### 8.6 Rules for workflow code

* **The workflow body is not a step.** The `if`, the `try`, building outcomes and helpers like
  `file_email` run again on every resume, so they make no outside calls, read no database and
  read no clock. Those go in steps.
* **What a resume looks like:** if the worker crashes during `create_ticket_step`, the
  restarted worker runs `process_support_email(41)` from the top. Every step that finished
  returns its saved result with no Outlook or Foundry call; `create_ticket_step` runs again,
  and its ServiceNow lookup finds the ticket if the first attempt had created it.
* **Changing a workflow's steps** while runs may be in progress needs `DBOS.patch` or a drain
  (section 11.2). Each channel has its own workflow, so a change to one never touches another
  channel's runs.
* **The cost of explicit workflows:** the start and end (tag, record, file) are written out in
  each workflow instead of once. Shared helpers (`file_email`, the step files) keep each
  workflow to about 30 lines.
* **Not every run reaches an ending.** A run cancelled by an admin, one that crashed the
  worker 5 times, or one stranded by a version change stops before `file_email`.
  `flag_stuck_messages` finds these (section 7.4).

## 9. Service sync

| Function | File | Decorator | Does |
|---|---|---|---|
| `ServiceSource.check()` / `fetch_all()` | `services/base.py` | verbs | Reach the source; return the complete list or raise, never partial (S1). |
| `ServiceNowCmdbSource` | `services/servicenow_cmdb.py` | | YAML table and filter, pages through the Table API, maps fields. |
| `diff(records, current) -> SyncPlan` | `services/diff.py` | | Splits into `auto` (new, low-risk fields) and `held` (group changes, retire, over the size limit). |
| `fingerprint(settings)` | `services/diff.py` | | Hash of table, filter, mapping; a change holds the next sync. |
| `sync_services(trigger, no_limit=False)` | `workflows/sync.py` | `@DBOS.workflow()` | On `sync`, `deduplication_id="service-sync"`. Checks the sync switch, then the steps below. |
| `fetch_all_step()` | | `@DBOS.step(retries_allowed=True, max_attempts=3)` | On final failure: switch sync off, show the banner (A2). |
| `plan_step(records)` | | `@DBOS.step()` | Diff, fingerprint, size limit (`no_limit` from the CLI skips it). |
| `apply_auto_step(plan)` | | `@ds.transaction()` | Insert new, update low-risk fields. |
| `hold_changes_step(plan)` | | `@ds.transaction()` | Writes `held_changes` and the banner. The workflow then ends. |
| `apply_held_change(change_id, decided_by, approve)` | | `@DBOS.workflow()` | Queued on `sync` by the Approve / Reject button (ID `held:<change_id>`). |

* The schedule exists only if `services.yaml` turns it on (A8: ships off; first run by hand
  with `beacon sync run [--no-limit]`, which queues through `DBOSClient` with the same
  `deduplication_id`).
* The duplicate ID is released when the sync finishes, so the next one can run.
* **Held changes never wait inside a workflow.** A waiting workflow holds a thread, would block
  every later sync, and would be stranded by a version change.

## 10. Workers

### 10.1 Start-up (`beacon/worker.py`)

```python
def main():
    settings = load_settings()                          # channels, workers, services YAML
    load_channels(settings)
    me = settings.worker(os.environ["BEACON_WORKER"])   # from the systemd unit
    check_assignments(settings)                         # section 3 checks; exit if any fail
    ds_init(settings.db_url)                            # SQLAlchemyDatasource, before launch
    DBOS(config={
        "name": "beacon",
        "system_database_url": settings.db_url,
        "executor_id": me.name,                         # fixed and unique per worker
        "application_version": "beacon-1",             # pinned; section 11.2
        "run_migrations": False,                        # `dbos migrate` runs at deploy
    })
    DBOS.listen_queues(queues_for(me))                  # before launch; once only
    DBOS.launch()                                       # resumes this worker's own runs
    register_queues(me)
    if me.upkeep:
        register_schedules()
    threading.Event().wait()
```

```ini
# /etc/systemd/system/beacon-worker-1.service
[Service]
Environment=BEACON_WORKER=beacon-worker-1
ExecStart=/opt/beacon/.venv/bin/python -m beacon.worker
Restart=always
```

### 10.2 How recovery works with more than one worker

Each run belongs to the worker that started it, by name. A worker that starts up resumes the
unfinished runs carrying its own name, whatever queue they came from.

1. `beacon-worker-1` is processing Outlook email 41. The run is owned by `beacon-worker-1`.
2. `beacon-worker-1` crashes. `beacon-worker-2` carries on with its own channels and never
   touches email 41.
3. systemd restarts `beacon-worker-1` under the same name.
4. It resumes email 41 from its last saved step.

The docs' warning ("Conductor is required for correct workflow recovery in applications that
use more than one process") is about a worker that never comes back under its own name:
autoscaling, containers with random names, a replaced machine. On one EC2 machine with fixed
names in systemd, every worker comes back as itself.

### 10.3 Rules

1. **Names are fixed and unique**, set in each systemd unit. Two workers with one name would
   each resume the other's runs and repeat steps.
2. **Never rename a worker** while it has runs in progress; they would have no owner.
3. **Every queue has exactly one worker**, checked at start-up.
4. **Deploy all workers together**, with the same code and the same `application_version`.
5. **Moving a channel to another worker:** waiting messages move with it; runs in progress
   should still be resumed by the old worker, because recovery goes by name. To test.
6. **If the machine is replaced** (new EC2 instance), the workers come back under the same
   names from systemd, so recovery still works. If Beacon ever runs on more than one machine,
   revisit Conductor.

## 11. DBOS rules and settings

### 11.1 Limits

* **Free core only.** Suspended waits, auto-upgrade, archiving, retention policies, sharding
  and metrics are Enterprise or Conductor, and "For production use, the Software License
  requires applications to connect to DBOS Conductor."
* **A waiting workflow holds a thread.** No workflow waits for a person in Phase 1.
* **No automatic cleanup of old runs.** `prune_runs` (on `upkeep`, nightly) deletes finished
  runs older than N days with `DBOS.delete_workflows`, and message runs only once their message
  is handled (section 7.3). N comes from YAML. Beacon's own
  `outcomes` table keeps the history people look at.

### 11.2 Deploys

* `application_version` is pinned (`"beacon-1"`), so runs in progress resume after an ordinary
  deploy. The default (a hash of the code) would strand them on every deploy.
* A change to a workflow's steps uses `DBOS.patch("name")`: old runs take the old path, new
  runs the new one. Later `DBOS.deprecate_patch`, then remove.
* The pinned version changes only for a rewrite. Then drain first: pause the pull schedules,
  wait for the `messages:*` queues to empty, deploy. Fallback: `fork_workflow` onto the new
  version (the trial's `stuck` command).

### 11.3 Settings

| Setting | Value | Why |
|---|---|---|
| `executor_id` | worker name | Recovery by name (10.2). |
| `application_version` | pinned | 11.2. |
| Serialization | portable JSON | Readable from SQL; avoids pickle (the default). |
| `max_recovery_attempts` | 5 | Default 100; a message that crashes the worker would loop. |
| Queue limits | `worker_concurrency` | Recommended by the docs; global limits also count old stuck runs. |
| `sys_db_pool_size` | 20 (default) | Per worker. Keep at 5 or more. |
| Pooler | none, or session mode | "Do not use a connection pooler in transaction mode." |
| `run_migrations` | `False` | `dbos migrate` at deploy with an admin role. |
| HTTP timeouts | on every client | Step `timeout_seconds` only works for async steps. |

### 11.4 What Beacon builds itself

* `prune_runs`, `requeue_orphans` and `flag_stuck_messages` on `upkeep`, and the banner in
  `beacon-web` (sections 7.3 and 7.4).
* The stop switch: pauses pull schedules (`DBOS.pause_schedule`); workflows also check it at
  the start, because queues can't be paused.
* Metrics and alerts from Beacon's `outcomes` table plus `list_workflows(status="ERROR")`.
  Traces with OpenTelemetry if `dbos[otel]` is in Artifactory.
* An admin page for failed or stuck runs (`list_workflows`, `resume_workflow`,
  `fork_workflow` through `DBOSClient`).

## 12. DBOS features not used in Phase 1

| Feature | Why not now |
|---|---|
| Rate limiter (`limiter=`) | ~300 messages a day is far below any quota. A per-channel cap could guard against a mail storm later. |
| Debouncer | Merges bursts in one thread; Phase 1 never updates tickets after creating them. |
| `recv` / `send` waits | For the AI-answer phase. Long waits hold a thread and are stranded by a version change; decide then between forking on deploy or state in Beacon's tables plus a schedule. |
| Events and streams | Screens read Beacon's own tables, not DBOS internals. |

**From the examples, not to copy:** catching errors inside a step and only printing them (the
document example; the step is saved as a success); approving with a `GET` link (the
customer-service example).

## 13. File layout

```
beacon/
├── config/
│   ├── channels.yaml
│   ├── workers.yaml
│   └── services.yaml
├── beacon/
│   ├── worker.py                 # one systemd unit per worker
│   ├── cli.py                    # beacon sync run [--no-limit]; beacon runs stuck --version V
│   ├── web/
│   │   ├── app.py                # beacon-web: FastAPI + DBOSClient
│   │   ├── inbox.py              # push endpoints
│   │   ├── messages.py           # message screens
│   │   ├── services.py           # services, held changes, Approve / Reject
│   │   └── runs.py               # failed or stuck runs
│   ├── db/
│   │   ├── models.py             # raw_messages (with handled_at), outcomes, channel_cursors, services,
│   │   │                         #   held_changes, switches
│   │   ├── datasource.py         # ds = SQLAlchemyDatasource (created before launch)
│   │   └── repo.py
│   ├── channels/
│   │   ├── base.py               # RawMessage, Batch, PulledChannel, PushedChannel
│   │   ├── outlook.py
│   │   ├── gmail.py              # later
│   │   ├── alerts_api.py         # later
│   │   ├── servicenow_intake.py  # later
│   │   └── registry.py           # ChannelConfig, CONFIG, CHANNELS
│   ├── services/                 # base.py, servicenow_cmdb.py, registry.py, diff.py, matching.py
│   ├── triage/ai.py
│   ├── rules/noise.py            # noise rule matching (no channel or DBOS import)
│   ├── text.py                   # html_to_text, strip_quotes_and_signature
│   ├── tickets/key.py            # ticket_key
│   ├── tickets/servicenow.py     # find_ticket_by_key, create_ticket, get_ticket, route_ticket
│   └── workflows/
│       ├── queues.py             # register_queues, queues_for, register_schedules
│       ├── intake.py             # queue_message, partition_key
│       ├── pull.py               # pull_channel
│       ├── steps.py              # read_email, thread ticket, match, AI, ticket, record outcome
│       ├── outlook_steps.py      # outlook_set_categories_step, outlook_move_step, dated_folder_step
│       ├── registry.py           # WORKFLOWS: name -> function
│       ├── support_email.py      # process_support_email
│       ├── automated_email.py    # process_automated_email (later)
│       ├── partner_email.py      # process_partner_email (later)
│       ├── monitoring_alert.py   # process_monitoring_alert (later)
│       ├── snow_intake.py        # process_snow_intake (later)
│       ├── sync.py               # sync_services, apply_held_change
│       └── upkeep.py             # prune_runs, requeue_orphans, flag_stuck_messages
```

`channels/`, `services/`, `triage/` and `tickets/` never import `dbos`. Leaving DBOS would
mean rewriting `workflows/` and `worker.py`, not the adapters.

## 14. Tests still to run (add to `dbos-trial/`)

1. Postgres on the RDS version: table growth per day with a 30 s pull, and `prune_runs` keeping
   it in check.
2. Two workers with `listen_queues`: each takes only its own queues; a schedule with
   `queue_name` runs on the worker that listens to that queue.
3. Kill each worker in turn: each resumes only its own runs.
4. Move a channel from one worker to the other with runs in progress (10.3 rule 5).
5. Overlapping pulls (force a 40 s fetch): no duplicate messages or tickets.
6. A web process queuing through `DBOSClient` while the worker runs.
7. Portable JSON serialization with Beacon's step results.
8. A deploy with a `DBOS.patch` change while runs are in progress.
9. Two emails on one thread, queued together: one ticket and one reply outcome, no second AI call.
10. Delete a handled message's run, then run `requeue_orphans`: nothing is queued.
11. Cancel a run, and crash another until DBOS gives up: both get an error outcome and the
    "Beacon: Error" tag. Stop the worker: the banner still appears.
12. Create a ticket, lose the reply, retry: one ticket exists. Move an email to another folder:
    its external ID and ticket key don't change.
