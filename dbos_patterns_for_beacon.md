# Beacon on DBOS: workers, queues, channels and workflows

* **Author:** pjsaran
* **Date:** 2026-12-18 (rewritten the same day to match the decisions below)
* **Status:** Proposal. Builds on decision 35 (adopt DBOS) and decision 36 (channel hooks) in
  `concepts_brief.md`.
* **Sources:** `docs.dbos.dev/llms.txt` and about 30 Python, production and explanation pages it
  links; the example apps; the installed `dbos` 3.8.0 package; the `dbos-trial/` project.

## 1. Decisions in this document

| # | Decision |
|---|---|
| 1 | **Each channel names its own workflow in YAML** (`workflow:`). Two Outlook mailboxes can run different workflows, for example one for people and one for automated mail. Workflows are short; the steps they call are shared. |
| 2 | **Two queues per channel:** `pull:<channel>` for fetching (pulled channels only) and `messages:<channel>` for processing. One busy channel can't take another's slots. |
| 3 | **One or more workers, set in YAML.** Each worker has a fixed, unique name and listens only to the queues of the channels assigned to it. Phase 1 runs one worker. |
| 4 | **Channels are `PulledChannel` or `PushedChannel`.** Verbs for what Beacon asks of a channel; `on_start`, `on_success`, `on_noise`, `on_failure` hooks for what has happened. |
| 5 | **One workflow per message,** with the channel hooks as its first and last steps. No separate filing workflow. |
| 6 | **Free DBOS core only.** No Conductor, no Enterprise features. Beacon builds its own cleanup, metrics and admin page. |
| 7 | **Pinned `application_version` plus `DBOS.patch`,** so ordinary deploys don't strand runs in progress. |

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
    for ch in CHANNELS.values():                       # register all; listen only to own
        DBOS.register_queue(f"messages:{ch.id}",
                            worker_concurrency=ch.concurrency,
                            partition_concurrency=1)   # one message per thread at a time
        if isinstance(ch, PulledChannel):
            DBOS.register_queue(f"pull:{ch.id}", worker_concurrency=1)   # one pull at a time
    DBOS.register_queue("sync", worker_concurrency=1)
    DBOS.register_queue("upkeep", worker_concurrency=1)

def queues_for(worker) -> list[str]:                  # passed to DBOS.listen_queues
    names = []
    for ch_id in worker.channels:
        names.append(f"messages:{ch_id}")
        if isinstance(CHANNELS[ch_id], PulledChannel):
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
| `upkeep` | `prune_runs`, `requeue_orphans` | 1 at a time | Housekeeping runs on one worker only. |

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

### 6.1 The interface (`beacon/channels/base.py`)

```python
@dataclass
class RawMessage:
    id: int | None            # Beacon's ID, set when saved
    channel_id: str
    external_id: str          # unique within the channel: Graph ID, Gmail ID, sys_id, caller's key
    thread_key: str | None    # known before queuing; used for the partition key
    received_at: datetime
    payload: dict             # any shape; only the channel reads it

@dataclass
class Batch:
    messages: list[RawMessage]
    next_cursor: str

class Channel:
    id: str
    kind: str
    workflow: str             # name of the workflow for this channel, from YAML
    concurrency: int

    # Verbs: Beacon asks, and uses the answer.
    def check(self) -> None: ...                                   # raise if not reachable
    def normalize(self, raw: RawMessage) -> Message | Noise: ...   # no network calls

    # Hooks: Beacon tells the channel what happened. Default: do nothing.
    def on_start(self, raw: RawMessage) -> None: pass
    def on_success(self, raw: RawMessage, outcome: dict) -> None: pass
    def on_noise(self, raw: RawMessage, outcome: dict) -> None: pass
    def on_failure(self, raw: RawMessage, outcome: dict) -> None: pass

class PulledChannel(Channel):          # Beacon goes and gets the messages
    pull_schedule: str
    def start_cursor(self, since: datetime) -> str: ...
    def fetch(self, cursor: str) -> Batch: ...    # complete or raise; never partial
                                                  # raise CursorExpired if too old

class PushedChannel(Channel):          # another system sends messages to Beacon
    route: str                         # "/inbox/monitoring-alerts"
    def authenticate(self, headers: dict, body: bytes) -> str: ...   # caller, or raise
    def parse(self, body: bytes, caller: str) -> list[RawMessage]: ...
```

### 6.2 Hooks: when each runs

`on_start` always runs first. Then exactly one end hook runs:

| Outcome | Hook | `outcome` |
|---|---|---|
| Ticket created or routed | `on_success` | `{"kind": "ticket", "number": "INC0012345", "ticket_type": "incident"}` |
| Dropped as noise | `on_noise` | `{"kind": "noise", "reason": "out-of-office"}` |
| Gave up after retries | `on_failure` | `{"kind": "error", "reason": "ServiceNow 503 after 5 attempts"}` |

* **No `on_retry`:** DBOS retries inside a step, with no call back to the workflow between
  attempts. A message being retried keeps its `on_start` mark until an end hook runs.
* **No `on_finish`:** exactly one end hook always runs.

### 6.3 Rules every hook follows

1. **Let errors raise.** DBOS knows a step failed only because it raised. A hook that catches
   an error and only logs it is saved as a success and never retried. (`on_start` is the
   one exception: the workflow ignores its failure on purpose.)
2. **Put a timeout on every outside call** (for example `timeout=20`). A call that hangs never
   raises, so DBOS would wait forever.
3. **Make every action safe to repeat.** A retry runs the whole hook again. Setting the same tag
   twice is harmless; for a move, check the current folder first and skip if it's already
   there, because the first move may have worked even though its reply was lost.

Example, step by step: Outlook's `on_success` sets the tag, then the move returns `503`.
`raise_for_status()` raises; DBOS waits 30 s and calls the hook again; the tag is set again
(harmless), the move works, the hook returns, and DBOS saves the step as done. If all attempts
fail, the workflow records "hook failed" for the admin screen. If the worker crashes during the
move, nothing was saved for that step, so it runs again after the restart.

### 6.4 Outlook, pulled (`beacon/channels/outlook.py`)

```python
class OutlookChannel(PulledChannel):
    kind = "graph-mail"

    def check(self):
        self._graph.get(f"/users/{self.mailbox}/mailFolders/inbox")

    def start_cursor(self, since):
        return self._graph.delta_link_from(since)

    def fetch(self, cursor):
        pages = self._graph.delta(cursor)                     # every page, or raise
        msgs = [RawMessage(None, self.id, m["id"], m["conversationId"],
                           parse_dt(m["receivedDateTime"]), m)
                for m in pages.items if not m.get("@removed")]
        return Batch(msgs, pages.delta_link)

    def normalize(self, raw):
        mail = raw.payload
        for rule in self.noise_rules:
            if rule.matches(mail):
                return Noise(reason=rule.name)
        text = html_to_text(mail["body"]["content"])
        return Message(title=mail["subject"], text=strip_quotes_and_signature(text),
                       original_text=text,
                       reporter=mail["from"]["emailAddress"]["address"],
                       conversation_key=raw.thread_key,
                       has_external_party=self._any_external(mail))

    def on_start(self, raw):
        self._set_categories(raw.external_id, ["Beacon: Processing"])

    def on_success(self, raw, outcome):                       # ticket tag + dated folder
        self._set_categories(raw.external_id, [f"Beacon: {outcome['number']}"])
        self._move_if_needed(raw.external_id,
                             self._dated_folder(self.folders[outcome["ticket_type"]],
                                                raw.received_at))   # "Incidents/2026/12-December"

    def on_noise(self, raw, outcome):
        self._set_categories(raw.external_id, ["Beacon: Noise"])
        self._move_if_needed(raw.external_id, self._dated_folder("Noise", raw.received_at))

    def on_failure(self, raw, outcome):                       # stays in the Inbox
        self._set_categories(raw.external_id, ["Beacon: Error"])
```

### 6.5 Gmail, pulled (`beacon/channels/gmail.py`)

```python
class GmailChannel(PulledChannel):
    kind = "gmail"

    def fetch(self, cursor):
        history, new_cursor = self._gmail.history_since(cursor)    # CursorExpired on 404
        msgs = [RawMessage(None, self.id, m["id"], m["threadId"],
                           from_epoch_ms(m["internalDate"]), m)
                for m in self._gmail.get_full(history.added_message_ids)
                if "INBOX" in m["labelIds"]]
        return Batch(msgs, new_cursor)

    def normalize(self, raw):
        headers = {h["name"]: h["value"] for h in raw.payload["payload"]["headers"]}
        if headers.get("Auto-Submitted", "no") != "no":
            return Noise(reason="auto-reply")
        text = mime_to_text(raw.payload["payload"])
        return Message(title=headers.get("Subject", ""),
                       text=strip_quotes_and_signature(text), original_text=text,
                       reporter=parse_address(headers["From"]),
                       conversation_key=raw.thread_key,
                       has_external_party=self._any_external(headers))

    def on_start(self, raw):
        self._labels(raw.external_id, add=["Beacon/Processing"])

    def on_success(self, raw, outcome):                       # labels, then archive
        self._labels(raw.external_id,
                     add=[f"Beacon/{outcome['number']}",
                          self._dated_label(outcome["ticket_type"], raw.received_at)],
                     remove=["Beacon/Processing", "INBOX"])

    # on_noise not overridden: noise is left as it is.

    def on_failure(self, raw, outcome):
        self._labels(raw.external_id, add=["Beacon/Error"], remove=["Beacon/Processing"])
```

### 6.6 Monitoring alerts, pushed (`beacon/channels/alerts_api.py`)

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
        alert = json.loads(body)
        return [RawMessage(None, self.id,
                           external_id=alert["alert_id"],     # the sender's retry key
                           thread_key=alert["incident_key"],  # repeats run in order
                           received_at=utcnow(), payload=alert)]

    def normalize(self, raw):
        a = raw.payload
        if a["severity"] == "info":
            return Noise(reason="info-alert")
        return Message(title=f"[{a['severity']}] {a['app']}: {a['text'][:80]}",
                       text=a["text"], original_text=a["text"],
                       reporter="monitoring-tool", conversation_key=raw.thread_key,
                       has_external_party=False, hints={"service": a["app"]})

    # No hooks: nowhere to show progress. The POST reply says "accepted".
```

### 6.7 ServiceNow intake, pulled (`beacon/channels/servicenow_intake.py`)

The message already is a ticket. Beacon only routes it (support group and CI).

```python
class ServiceNowIntakeChannel(PulledChannel):
    kind = "servicenow-table"

    def fetch(self, cursor):                       # cursor = last sys_updated_on seen
        rows = self._snow.query(self.table,
                                f"{self.filter}^sys_updated_on>{cursor}"
                                f"^sys_updated_by!={self.beacon_user}",   # loop guard 2
                                order_by="sys_updated_on")
        msgs = [RawMessage(None, self.id, external_id=r["sys_id"], thread_key=r["sys_id"],
                           received_at=parse_dt(r["sys_created_on"]), payload=r)
                for r in rows]
        return Batch(msgs, rows[-1]["sys_updated_on"] if rows else cursor)

    def normalize(self, raw):
        t = raw.payload
        return Message(title=t["short_description"], text=t["description"],
                       original_text=t["description"], reporter=t["caller_id"],
                       conversation_key=raw.thread_key, has_external_party=False,
                       hints={"ticket_id": t["sys_id"], "ticket_number": t["number"]})

    def on_failure(self, raw, outcome):            # tell the intake team on the ticket
        self._snow.add_work_note(raw.external_id,
                                 f"Beacon could not route this ticket: {outcome['reason']}")
```

**Loop rules for this channel:**
1. Pull only tickets in the "Beacon Intake" group. Routing moves the ticket out of that group,
   so the next pull doesn't see it. Updates made by Beacon's own ServiceNow user are also
   skipped.
2. `route_ticket_step` re-reads the ticket and changes it only if it is still in "Beacon
   Intake". If an agent already moved it, the outcome is "already routed".
3. `external_id` is the ticket's `sys_id`, so each ticket is routed once. Routing it again if
   it returns to the intake group would need the ID to include a counter.

### 6.8 Registry (`beacon/channels/registry.py`)

```python
CHANNEL_KINDS = {"graph-mail": OutlookChannel, "gmail": GmailChannel,
                 "http-api": AlertsApiChannel, "servicenow-table": ServiceNowIntakeChannel}
CHANNELS: dict[str, Channel] = {}

def load_channels(settings):
    for entry in settings["channels"]:
        CHANNELS[entry["id"]] = CHANNEL_KINDS[entry["kind"]](entry)
```

Adding a channel = one class, one line here, one YAML entry. Nothing in `workflows/` changes
unless the channel needs a new kind of job.

## 7. Getting messages in

Every channel ends the same way: save the raw message once, then queue the channel's own workflow
on `messages:<channel>` with workflow ID `msg:<raw_id>`.

```python
# beacon/workflows/intake.py
def queue_message(channel_id: str, raw_id: int, thread_key: str | None):
    ch = CHANNELS[channel_id]
    with SetWorkflowID(f"msg:{raw_id}"):
        with SetEnqueueOptions(queue_partition_key=partition_key(channel_id, raw_id, thread_key)):
            DBOS.enqueue_workflow(f"messages:{channel_id}", WORKFLOWS[ch.workflow], raw_id)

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
        *[{"schedule_name": f"pull:{ch.id}", "workflow_fn": pull_channel,
           "schedule": ch.pull_schedule, "context": ch.id,
           "queue_name": f"pull:{ch.id}"}                     # runs on the owning worker
          for ch in CHANNELS.values() if isinstance(ch, PulledChannel)],
        {"schedule_name": "prune-runs", "workflow_fn": prune_runs,
         "schedule": "0 30 2 * * *", "context": None, "queue_name": "upkeep"},
        {"schedule_name": "requeue-orphans", "workflow_fn": requeue_orphans,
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
    ch = CHANNELS.get(channel_id)
    if not isinstance(ch, PushedChannel):
        raise HTTPException(404)
    body = await request.body()
    caller = ch.authenticate(dict(request.headers), body)           # 401 if wrong
    results = []
    for raw in ch.parse(body, caller):
        with db.begin() as tx:
            raw_id, is_new = repo.insert_raw_or_get(tx, raw)
        client.enqueue({"queue_name": f"messages:{ch.id}",
                        "workflow_name": ch.workflow,
                        "workflow_id": f"msg:{raw_id}",
                        "queue_partition_key": partition_key(ch.id, raw_id, raw.thread_key)},
                       raw_id)
        results.append({"external_id": raw.external_id,
                        "status": "accepted" if is_new else "duplicate"})
    return {"results": results}                  # answered once saved, not once processed
```

**Gap:** save and queue are two actions. If `beacon-web` dies between them, the message is
saved but not queued. Covered by the sender's retry (finds the row, queues the same ID) and by
`requeue_orphans` every 5 minutes (queues any message older than 5 minutes with no run;
queuing an existing ID does nothing).

## 8. Workflows: one per channel

Each channel names its workflow in YAML. A workflow is a short function that calls shared
steps in the order that channel needs, and may add steps only it uses. Two channels may name
the same workflow if they really are handled the same way; nothing requires it.

```python
# beacon/workflows/registry.py
WORKFLOWS = {
    "process_support_email":    process_support_email,     # outlook-support
    "process_automated_email":  process_automated_email,   # outlook-automated
    "process_partner_email":    process_partner_email,     # gmail-partners
    "process_monitoring_alert": process_monitoring_alert,  # monitoring-alerts
    "process_snow_intake":      process_snow_intake,       # snow-intake
}
```

* The key is the function's own name, which is also the name DBOS stores in each queued row.
  Renaming a workflow strands rows still carrying the old name, so names are fixed before
  go-live.
* The start-up check refuses a channel whose `workflow` is not in `WORKFLOWS`.
* Every workflow takes one argument, `raw_id`, so `queue_message` and the push endpoint can
  queue any of them the same way.
* **Kind and workflow are separate.** `kind` picks the class that talks to the source (fetch,
  normalize, hooks). `workflow` picks what Beacon does with each message. `outlook-support`
  and `outlook-automated` share `OutlookChannel` and its Graph code, with their own noise
  rules, folders and workflow.

### 8.1 The steps (`beacon/workflows/steps.py`)

The decorator sits on each step's own definition. Calling a decorated function from inside a
workflow is what makes it a checkpointed step: DBOS saves its result, and on a resume returns
the saved result instead of running it again. Steps take IDs and return plain dicts, because
DBOS stores their inputs and results in Postgres.

```python
HOOK_RETRIES = dict(retries_allowed=True, max_attempts=5, interval_seconds=30, backoff_rate=2)

# ---- channel hooks ----
@DBOS.step()
def on_start_step(raw_id: int) -> None:
    raw = repo.load_raw(raw_id)
    try:
        CHANNELS[raw.channel_id].on_start(raw)
    except Exception:
        DBOS.logger.warning("on_start failed for %s", raw_id)     # deliberate: not fatal

@DBOS.step(**HOOK_RETRIES)
def on_success_step(raw_id: int, outcome: dict) -> None:
    raw = repo.load_raw(raw_id); CHANNELS[raw.channel_id].on_success(raw, outcome)

@DBOS.step(**HOOK_RETRIES)
def on_noise_step(raw_id: int, outcome: dict) -> None:
    raw = repo.load_raw(raw_id); CHANNELS[raw.channel_id].on_noise(raw, outcome)

@DBOS.step(**HOOK_RETRIES)
def on_failure_step(raw_id: int, outcome: dict) -> None:
    raw = repo.load_raw(raw_id); CHANNELS[raw.channel_id].on_failure(raw, outcome)

# ---- shared work ----
@DBOS.step()
def normalize_step(raw_id: int) -> dict:
    raw = repo.load_raw(raw_id)
    return CHANNELS[raw.channel_id].normalize(raw).to_dict()

@DBOS.step()
def match_service_step(msg: dict) -> dict | None:
    s = match_service(Message.from_dict(msg))
    return s.to_dict() if s else None                    # None -> default triage group

@DBOS.step(retries_allowed=True, max_attempts=4, interval_seconds=5, backoff_rate=2)
def ai_triage_step(msg: dict, service: dict | None) -> dict:
    return ai_triage(Message.from_dict(msg), service).to_dict()   # kind, title, summary

@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=10, backoff_rate=2)
def create_ticket_step(raw_id: int, msg: dict, service: dict | None, triage: dict) -> dict:
    existing = servicenow.find_ticket_by_message_id(raw_id)       # guards against doubles
    return existing or servicenow.create_ticket(raw_id, msg, service, triage)

@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=10, backoff_rate=2)
def route_ticket_step(raw_id: int, msg: dict, service: dict | None) -> dict:
    t = servicenow.get_ticket(msg["hints"]["ticket_id"])
    if t["assignment_group"] != INTAKE_GROUP:
        return {"number": t["number"], "already_routed": True}    # an agent got there first
    return servicenow.route_ticket(t["sys_id"], service)          # group + CI only

# ---- Beacon's own tables (exactly once) ----
@ds.transaction()
def record_outcome_step(raw_id: int, outcome: dict) -> None:
    repo.save_outcome(ds.sql_session, raw_id, outcome)

@ds.transaction()
def record_hook_failed_step(raw_id: int, hook: str) -> None:
    repo.mark_hook_failed(ds.sql_session, raw_id, hook)

# ---- shared ending: record, then exactly one end hook ----
def finish(raw_id: int, outcome: dict):          # plain function, called from workflows
    record_outcome_step(raw_id, outcome)
    end_hook = {"ticket": on_success_step, "noise": on_noise_step,
                "error": on_failure_step}[outcome["kind"]]
    try:
        end_hook(raw_id, outcome)
    except Exception:
        record_hook_failed_step(raw_id, end_hook.__name__)
    if outcome["kind"] == "error":
        raise RuntimeError(outcome["reason"])    # so the run shows as ERROR in DBOS
```

### 8.2 `process_support_email` (`workflows/support_email.py`)

Mail written by people: AI reads it, decides incident or request, and writes the title.

```python
@DBOS.workflow(max_recovery_attempts=5)
def process_support_email(raw_id: int):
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
                       "ticket_type": triage["kind"]}         # "incident" or "request"
    except Exception as e:
        outcome = {"kind": "error", "reason": str(e)}         # a step ran out of retries
    finish(raw_id, outcome)
```

### 8.3 `process_automated_email` (`workflows/automated_email.py`)

Mail sent by machines in a fixed format. No AI: the subject is parsed with the channel's
`subject_pattern`, the app name finds the service, and repeats of one open alert add a note
instead of a new ticket.

```python
@DBOS.step()
def parse_subject_step(raw_id: int, msg: dict) -> dict:
    raw = repo.load_raw(raw_id)
    return CHANNELS[raw.channel_id].parse_subject(msg["title"])  # {"severity", "app", "text"}

@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=10, backoff_rate=2)
def find_open_alert_ticket_step(parsed: dict) -> dict | None:
    return servicenow.find_open_ticket(app=parsed["app"], text=parsed["text"])

@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=10, backoff_rate=2)
def add_repeat_note_step(raw_id: int, ticket: dict) -> dict:
    return servicenow.add_work_note_once(ticket["sys_id"], key=f"msg:{raw_id}",
                                         text="Alert repeated")      # safe to repeat

@DBOS.workflow(max_recovery_attempts=5)
def process_automated_email(raw_id: int):
    on_start_step(raw_id)
    try:
        msg = normalize_step(raw_id)
        if msg["type"] == "noise":
            outcome = {"kind": "noise", "reason": msg["reason"]}
        else:
            parsed  = parse_subject_step(raw_id, msg)
            open_t  = find_open_alert_ticket_step(parsed)
            if open_t:
                ticket = add_repeat_note_step(raw_id, open_t)
            else:
                service = match_service_step({**msg, "hints": {"service": parsed["app"]}})
                triage  = {"kind": "incident", "short_description": msg["title"],
                           "summary": parsed["text"]}           # fixed, no AI call
                ticket  = create_ticket_step(raw_id, msg, service, triage)
            outcome = {"kind": "ticket", "number": ticket["number"], "ticket_type": "incident"}
    except Exception as e:
        outcome = {"kind": "error", "reason": str(e)}
    finish(raw_id, outcome)
```

`parse_subject` is a private helper on `OutlookChannel` that only this workflow calls; it reads
`subject_pattern` from the channel's YAML. A channel-specific step like this calls into its own
channel class in the same way the hooks do.

### 8.4 `process_partner_email` and `process_monitoring_alert`

Today both look like `process_support_email`: normalize, match, AI triage, create ticket. They
are separate functions so each can change on its own later, for example partner mail getting a
contract check, or alerts skipping AI like 8.3.

### 8.5 `process_snow_intake` (`workflows/snow_intake.py`)

```python
@DBOS.workflow(max_recovery_attempts=5)
def process_snow_intake(raw_id: int):
    on_start_step(raw_id)
    try:
        msg = normalize_step(raw_id)
        service = match_service_step(msg)
        ticket  = route_ticket_step(raw_id, msg, service)     # no AI title rewrite
        outcome = {"kind": "ticket", "number": ticket["number"], "ticket_type": "existing"}
    except Exception as e:
        outcome = {"kind": "error", "reason": str(e)}
    finish(raw_id, outcome)
```

### 8.6 Rules for workflow code

* **The workflow body is not a step.** The `if`, the `try` and building the outcome run again
  on every resume, so they must make no outside calls and read no clock. Anything else goes in
  a step.
* **What a resume looks like:** if the worker crashes during `create_ticket_step`, the
  restarted worker runs `process_support_email(41)` from the top. `on_start_step`,
  `normalize_step`, `match_service_step` and `ai_triage_step` return saved results with no
  Outlook or Foundry call. `create_ticket_step` runs again, and its ServiceNow lookup finds the
  ticket if the first attempt had created it.
* **Changing a workflow's steps** while runs may be in progress needs `DBOS.patch` (section
  11.2). Because each channel has its own workflow, a patch to one never touches another
  channel's runs.
* **The cost of one workflow per channel:** the same order of steps is repeated in several
  short functions. The work itself (the duplicate-ticket check, the hooks, `finish`) lives in
  shared steps, so a fix there reaches every channel. A change to the order has to be made in
  each workflow that needs it.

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
  runs older than N days with `DBOS.delete_workflows`. N comes from YAML. Beacon's own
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

* `prune_runs` and `requeue_orphans` on `upkeep`.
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
│   │   ├── models.py             # raw_messages, outcomes, channel_cursors, services,
│   │   │                         #   held_changes, switches
│   │   ├── datasource.py         # ds = SQLAlchemyDatasource (created before launch)
│   │   └── repo.py
│   ├── channels/
│   │   ├── base.py               # Channel, PulledChannel, PushedChannel, RawMessage, Batch
│   │   ├── outlook.py
│   │   ├── gmail.py              # later
│   │   ├── alerts_api.py         # later
│   │   ├── servicenow_intake.py  # later
│   │   └── registry.py
│   ├── services/                 # base.py, servicenow_cmdb.py, registry.py, diff.py, matching.py
│   ├── triage/ai.py
│   ├── tickets/servicenow.py     # find_ticket_by_message_id, create_ticket, get_ticket, route_ticket
│   └── workflows/
│       ├── queues.py             # register_queues, queues_for, register_schedules
│       ├── intake.py             # queue_message, partition_key
│       ├── pull.py               # pull_channel
│       ├── steps.py              # shared steps, hooks, finish()
│       ├── registry.py           # WORKFLOWS: name -> function
│       ├── support_email.py      # process_support_email
│       ├── automated_email.py    # process_automated_email (later)
│       ├── partner_email.py      # process_partner_email (later)
│       ├── monitoring_alert.py   # process_monitoring_alert (later)
│       ├── snow_intake.py        # process_snow_intake (later)
│       ├── sync.py               # sync_services, apply_held_change
│       └── upkeep.py             # prune_runs, requeue_orphans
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
