# Review: Beacon on DBOS (workers, queues, channels and workflows)

* **Target:** `dbos_patterns_for_beacon.md` (rewrite of 2026-12-18)
* **Mode:** Brainstorm. Seven reviewers, each with its own lens, read the target and its supporting files.
* **Supporting files read:** `dbos_comparison.md` (sections 4 to 7), `dbos-trial/` (app.py, worker.py,
  cli.py, settings.py, README.md), `concepts_brief.md` (decisions 13 and 30 to 37), and
  `channel_interface.md` (headings and section 15).
* **Fixed constraints, not challenged:** Python 3.11+ and FastAPI; one EC2 instance under systemd;
  Postgres on RDS; about 1,000 messages a day; free MIT DBOS core 3.8.x only; Artifactory packages
  only; no pgvector; one AI call per message; Phase 1 is one Outlook mailbox, creates tickets only and
  runs one worker process.

> **Update 2026-12-23:** the four blockers (R1 to R4) are resolved in the design by decision 39 in
> `concepts_brief.md`. See `dbos_patterns_for_beacon.md` sections 7.3 (R1), 8.3 (R2), 7.4 (R3) and
> 8.2 (R4). The fixes are designed, not yet built or tested. The findings below are kept as written.

## Reviewer status

| Reviewer | Lens | Status |
| --- | --- | --- |
| `egm-design` | Architecture and failure modes | completed |
| `egm-codebase-details` | DBOS API accuracy against the trial | completed |
| `egm-zoom-out` | Simplicity and scope | completed |
| `egm-comprehension` | New engineer reading it cold | completed |
| `egm-implementation-readiness` | Can Phase 1 be built and run from it | completed |
| `egm-structural` | Document organisation | completed |
| `egm-inventive-catalyst` | Contradictions and how to remove them | completed |

Severity breakdown after removing duplicates: **4 blockers, 21 major, 16 minor** (41 findings).

---

## 1. Overview

The core of the design holds up, and all seven reviewers say so. These parts should stay:

* one checkpointed workflow per message, calling shared steps;
* a queue per channel, and a partition key per conversation;
* a fixed `executor_id` set in systemd;
* `beacon-web` that only queues work through `DBOSClient`;
* sync on a deduplicated queue that never waits inside a workflow;
* a ServiceNow lookup before every ticket is created;
* adapters that never import `dbos`.

At 1,000 messages a day (under one a minute on average, perhaps ten a minute at peak), one worker with
a concurrency of 3 has more than ten times the capacity it needs.

The problems fall into four groups:

1. **DBOS run rows are used as the record of whether a message was handled.** Those rows are pruned
   by `prune_runs`, tied to a version, tied to one worker's name, and can end with no end hook. This
   one choice causes the worst findings: R1 (pruning makes old messages look like orphans), R3 (runs
   that end with no end hook) and R6 (the stop switch).
2. **Decided behaviour has been dropped without saying so.** Decision 13 says replies on a thread do
   not get a new ticket. Decision 31 had a `mail_threads` claim. Decision 33 had a separate settle task
   and a "needs a person" outcome. The new design has none of these, and nothing says they were
   removed on purpose (R2, R21).
3. **Phase 1 builds the multi-worker machinery and future channels before they are needed.** That
   machinery is `workers.yaml`, `listen_queues`, the assignment checks, five registered workflows and
   the push endpoint. It rests on DBOS behaviour the trial never tested: schedules, `listen_queues`,
   recovery with two workers, and the concurrency cap on partitioned queues. The trial also ran on
   SQLite, not Postgres. (R10, R13, R14, R20)
4. **Too little on how Phase 1 is run.** Missing: replaying failed messages, deploys and rollback,
   first pull and go-live, alerts, secrets and schema migrations, and a test plan for Beacon itself
   (R7, R11, R15, R18, R22, R23).

---

## 2. Analysis: findings

Each finding gives its severity, the section of the target, the reviewers that raised it, the problem,
a failure scenario and a suggested fix. Where reviewers disagreed on severity, this report uses the
highest severity that the failure scenario supports.

### Blockers

**R1. Blocker. Pruning old runs makes old messages look like orphans, so they are processed again.**
* *Section:* 7.2 (`requeue_orphans`), 11.1 and 11.4 (`prune_runs`). *Raised by:* design,
  codebase-details, implementation-readiness, inventive-catalyst, zoom-out.
* *Problem:* `requeue_orphans` queues "any message older than 5 minutes with no run". `prune_runs`
  deletes finished runs older than N days. Once a run is deleted, its ID `msg:<raw_id>` is free again.
  Forks make this worse, because they get new workflow IDs (trial, comparison section 7).
* *Failure:* On night N+1, `prune_runs` deletes `msg:41`. Within 5 minutes, `requeue_orphans` sees raw
  message 41 with no run and queues it again. That means:
  * a second Foundry call;
  * `on_start` tags archived mail "Beacon: Processing" again;
  * the mail is moved again;
  * a second ticket, if `find_ticket_by_message_id` misses (see R4).

  This happens to every message past the retention window, every night.
* *Fix:* Decide whether a message is done from Beacon's own tables, never from whether a DBOS row
  exists.
  * An orphan is a `raw_messages` row with no `outcomes` row, received within a window much shorter
    than the prune age, and with no DBOS run in a live status.
  * Store the current workflow ID on `raw_messages`, so a fork can update it.
  * Requeue only through `queue_message`, so the partition key is always set.
  * Test: prune, then run `requeue_orphans`, and nothing is queued.

**R2. Blocker. Replies in a thread each get a new ticket. The thread claim and the reply rule are gone.**
* *Section:* 1 (decision 5), 8.2, 13 (`models.py`). This contradicts `concepts_brief.md` decision 13
  (line 1212) and decision 31 (`mail_threads`, line 1545). *Raised by:* design, structural.
* *Problem:* Decision 13 says replies on an existing thread, and "thanks"-type replies, get no ticket.
  Decision 31 adds a `mail_threads` claim to stop a second ticket for one thread. The target drops both
  without saying so. The partition key only puts messages in one conversation in order; it does not
  link a reply to the ticket already made. Meanwhile Phase 1 "never edits a ticket after creating it",
  so "update the thread's ticket" is not possible either.
* *Failure:* A user writes in, gets INC0012345, then replies "any update?" and later "thanks". Each
  reply gets AI triage and a new ticket. The brief puts real user mail at about 100 a day, including
  replies to old threads, so this means dozens of unwanted tickets a day. The service desk gets
  duplicates that the brief promised would not happen.
* *Fix:* Decide what Phase 1 does with a reply on a thread that already has a ticket.
  * Options: treat it as noise and leave it in the Inbox tagged "Beacon: Reply to INC…", or make it a
    new outcome kind such as "needs a person".
  * Add a `find_thread_ticket_step` before AI triage, which looks the thread up in Beacon's own
    outcomes by `conversation_key`.
  * Either restore the `mail_threads` claim or state why the partition key plus the lookup replaces it.
  * Record the change against decisions 13 and 31.

**R3. Blocker. "Exactly one end hook always runs" is false, and the cases where it fails are invisible.**
* *Section:* 6.2, 8.1 (`finish`), 11.3 (`max_recovery_attempts`), 11.4 (metrics). *Raised by:*
  codebase-details, inventive-catalyst, implementation-readiness, comprehension.
* *Problem:* An end hook runs only if the workflow body reaches `finish()`. These cases never get
  there:
  * a run that crashes the worker 5 times and ends in DBOS's too-many-recoveries status;
  * a run cancelled by an admin or by the `stuck` fork procedure;
  * a run stranded on an old `application_version`;
  * a run sitting ENQUEUED on a queue nobody listens to;
  * a partitioned run with no key.

  Section 11.4 watches only `status="ERROR"`.
* *Failure:* An email with an odd attachment crashes the worker in `normalize` five times. It stays in
  the Inbox tagged "Beacon: Processing" forever, with no ticket, no outcome row and no alert. Nobody
  finds out until a user complains.
* *Fix:*
  * Reword 6.2 to "at most one end hook, when the workflow body completes".
  * Add an upkeep check: messages with `on_start` but no outcome after X minutes, whose run is in a
    finished status other than SUCCESS or ERROR, or has no run at all. For each, queue a settle with
    outcome `{"kind": "error", "reason": "abandoned"}`. Never act on PENDING runs.
  * Show these on the admin page and alert on them (R15).

**R4. Blocker. The ticket idempotency key is not specified, and a Postgres serial number is not safe to use as one.**
* *Section:* 8.1 (`create_ticket_step`, `find_ticket_by_message_id`), 13 (`tickets/servicenow.py`).
  Compare decision 35 and `dbos_comparison.md` section 7 (`message:<channel>:<id>`). *Raised by:*
  design, implementation-readiness, codebase-details, structural.
* *Problem:* The only guard against duplicate tickets is a lookup by `raw_id`. The document does not
  say:
  * which ServiceNow field holds the key;
  * how the key is written when the ticket is created;
  * whether the field is indexed;
  * whether a business rule could clear it.

  `raw_id` is also a serial number: it goes backwards after an RDS point-in-time restore, and it
  collides with a staging database that points at the same ServiceNow instance. The target uses
  `msg:<raw_id>` while decision 35 uses `message:<channel>:<id>`.
* *Failure:* After a restore, re-fetched email 57 finds the ticket that the old email 57 created. The
  new email gets no ticket, is tagged with someone else's ticket number, and nothing reports an error.
  Separately, if the key field is cleared by a business rule, a create whose reply was lost makes two
  tickets.
* *Fix:*
  * Use `beacon:<env>:<channel_id>:<external_id>` (Graph immutable ID, see R17) as the correlation key.
  * Name the field (for example `correlation_id`) and the exact query, and confirm both with the
    ServiceNow team.
  * Reconcile the workflow ID format with decision 35.
  * Test: create, drop the reply, retry, and exactly one ticket exists.

### Major

**R5. Major. Portable JSON is chosen, but the step inputs and outputs contain datetimes, and the serializer is not in the config.**
* *Section:* 11.3, 10.1, 6.1 (`RawMessage.received_at`), 7.1 (`pull_channel(scheduled_at, …)`),
  14 test 7. *Raised by:* codebase-details, implementation-readiness.
* *Problem:* Section 11.3 says portable JSON. Two problems follow:
  * The `DBOS(config=…)` in 10.1 sets no serializer, and neither do the `DBOSClient` instances in
    `beacon-web` and `cli.py`.
  * `Batch.to_dict()` carries a `datetime`, and the scheduled workflow takes a `datetime`. Plain JSON
    has no datetime type.
* *Failure:* Either:
  * every pull fails while saving its input or output (an ERROR row every 30 seconds and no mail
    taken in); or
  * datetimes come back as strings and are written into timestamp columns; or
  * the worker ships with pickle, and switching later leaves rows in flight that can't be read back.
* *Fix:*
  * Put the exact serializer setting in 10.1 and in every `DBOSClient`.
  * Convert datetimes to ISO-8601 UTC in `to_dict`/`from_dict`.
  * Make test 7 a go-live gate.
  * Never change the serializer while runs are in flight.

**R6. Major. The stop switch breaks the replay rule, can lose messages, and does not stop pushed intake.**
* *Section:* 7.1 (`pull_channel`), 11.4, 8.6. *Raised by:* all of design, comprehension,
  codebase-details, implementation-readiness and inventive-catalyst.
* *Problem:*
  * `switches.is_stopped()` is a database read in the workflow body, which 8.6 forbids.
  * 11.4 says message workflows check the switch, but none of 8.2 to 8.5 does.
  * A message workflow that returns early ends as SUCCESS with no outcome, and its ID is used up.
  * `apply_schedules` runs at every upkeep start-up, so it may unpause schedules that
    `pause_schedule` had paused.
  * `pause_schedule` has no effect on pushed channels.
* *Failure:* An operator stops `outlook-support` during a ServiceNow incident. Queued messages start,
  see "stopped" and return SUCCESS, and are then lost, because `msg:<id>` is taken and
  `requeue_orphans` only looks for messages with no run. Or a deploy restarts the worker and pulls
  resume while the switch is still on.
* *Fix:* Use the switch only to control intake, never inside a message workflow.
  * Pulled channels: pause the schedule, and have `register_schedules` keep paused schedules paused.
  * Pushed channels: save the message but don't queue it.
  * If a check stays anywhere in a workflow, make it a step.
  * Better still, see alternative A: a dispatcher that skips stopped channels.

**R7. Major. Short retry budgets turn brief outages into ERROR messages, and nothing says how to replay them.**
* *Section:* 8.1 (retry settings), 8.2, 11.4 (admin page), 13 (`cli.py`). *Raised by:* design,
  implementation-readiness, inventive-catalyst, comprehension.
* *Problem:*
  * `ai_triage_step` gives up after about 35 s and `create_ticket_step` after about 150 s. After that
    the message is ERROR, and the delta cursor has already moved past it.
  * The document doesn't say what "resume" does to an ERROR run (it replays the saved error), or which
    step "fork" should start from.
  * It doesn't say whether `record_outcome_step` upserts when a fork records a second outcome.
  * The trial's `stuck` command counts steps, and that count changes with each branch.
* *Failure:* Foundry has trouble for two minutes at 10:00, and several emails end in ERROR with no
  ticket. A 2-hour ServiceNow maintenance window leaves about 80. Each one has to be found and forked
  by hand, with no tool to do it.
* *Fix:*
  * Size retry budgets to real outages: 10 to 15 minutes for ServiceNow and Foundry, and honour
    `Retry-After`.
  * If AI fails for good, create the ticket for the default triage group, using the subject as the
    title, and record `ai_failed`. This still makes only one AI call per message.
  * Add `beacon messages retry <raw_id> | --since T --status error`. It forks from the first failed
    step, found by step name rather than by count.
  * Make `save_outcome` an upsert.
  * Optionally, upkeep re-forks runs that failed for a passing reason, with a cap per message.

**R8. Major. End hooks retry for up to 7.5 minutes while holding the conversation's partition and a channel slot, and the reversal of the settle task is not explained.**
* *Section:* 1 (decision 5), 8.1 (`HOOK_RETRIES`, `finish`). Compare `dbos_comparison.md` 4.2 and
  decision 33. *Raised by:* structural, zoom-out, codebase-details, inventive-catalyst, comprehension,
  implementation-readiness.
* *Problem:* `max_attempts=5`, interval 30 s and backoff 2 gives waits of 30+60+120+240 s. The
  comparison document offered two options and the target picked "accept it" without saying so. It also
  reverses decision 33 (a separate `SettleMessage` "so a filing failure never re-runs ticket
  creation") without the reason: steps are checkpointed, so retrying a hook never re-runs ticket
  creation.
* *Failure:* Graph writes are throttled while reads work. All three `outlook-support` slots spend about
  7.5 minutes per message on folder moves. Throughput falls below the arrival rate, ticket creation
  (which doesn't need Outlook) waits behind filing, and follow-up emails in those conversations wait as
  well.
* *Fix:* Pick one of these and write the choice and the worst-case wait under decision 5:
  * (a) cut hook retries to about 3 attempts and 2 minutes, since hooks only change what people see;
  * (b) make the last step queue `settle:<raw_id>` on an unpartitioned `settle:<channel>` queue.
    DBOS saves the enqueue as a step, so it runs once.

  Option (b) also moves `finish()` out of every channel workflow's replay path (see R39).

**R9. Major. `fetch_step` saves every email body in the DBOS tables, and empty pulls drive table growth.**
* *Section:* 7.1 (`fetch_step`, `save_batch_step`), 6.1 ("complete or raise; never partial"), 14
  test 1. *Raised by:* zoom-out, design, implementation-readiness, codebase-details,
  inventive-catalyst.
* *Problem:*
  * The full Graph payload is the checkpointed output of `fetch_step`, and it is stored again as the
    input of `save_batch_step`. So personal data sits in the `dbos` schema, outside Beacon's data
    rules, until pruned.
  * "Never partial" puts no cap on batch size.
  * A pull every 30 s makes 2,880 pull runs a day per channel, each with 3 or more step rows, mostly
    empty.
  * With `worker_concurrency=1`, pulls queue up rather than overlap. After an hour-long outage,
    about 120 queued pulls run back to back.
* *Failure:* A delta reset after a weekend returns thousands of messages. A single step output of
  hundreds of MB is slow or fails, and the whole pull retries on every tick.
* *Fix:*
  * Fetch, insert (skipping existing rows) and save the cursor in one step. Return only
    `[{raw_id, thread_key}]`, as `dbos_comparison.md` 4.5 proposed.
  * Cap a batch and use the Graph `nextLink` as an intermediate cursor.
  * Drop ticks whose `scheduled_at` is more than two intervals old.
  * Have `prune_runs` delete pull runs after a day.
  * Size test 14.1 on about 1,000 message runs plus 2,880 pull runs per channel per day.

**R10. Major (over-design). Phase 1 builds machinery for several workers, which it does not need and the trial has not tested.**
* *Section:* 1 (decision 3), 2, 3 (`workers.yaml`, the `sync` and `upkeep` flags, start-up checks),
  5 (`queues_for`), 10.1 (`listen_queues`), 10.3. *Raised by:* zoom-out, inventive-catalyst,
  implementation-readiness; design accepts a one-entry `workers.yaml`.
* *Problem:* A second process on the same machine adds no throughput for I/O-bound work. Its only gain
  is keeping one crash from affecting the other channels, and running several processes is the setup
  the DBOS FAQ warns about when Conductor is absent. The trial never called `listen_queues`. Rule 5 of
  10.3 says "To test". Also, `listen_queues` may keep a worker off DBOS's internal queue, which admin
  resume and fork may use (unverified).
* *Failure:* An admin fork lands on a queue that no worker listens to, and sits ENQUEUED forever with
  no error. Or a channel added to `channels.yaml` but not `workers.yaml` stops both web and worker
  from starting.
* *Fix:* In Phase 1, run one worker that takes every queue: no `listen_queues`, and at most a
  one-entry `workers.yaml`. Fix now only the names stored in DBOS rows (R25). Write "adding worker 2"
  as a short procedure with a clear trigger: a measured need to keep channels apart, such as an alert
  storm starving email, not throughput. Add `listen_queues` together with tests 14.2 to 14.4.

**R11. Major. A pinned `application_version` plus `DBOS.patch` depends on people remembering to patch; draining is cheaper at this volume.**
* *Section:* 11.2, 8.6, 1 (decision 7). *Raised by:* zoom-out, design, inventive-catalyst,
  implementation-readiness.
* *Problem:* With one pinned version for the life of the system, every change to a workflow body
  needs a patch. Message runs take seconds, or minutes while hooks retry, so draining before each
  deploy is cheap. The document has no deploy order, no rollback rule, and doesn't say whether 3.8
  needs a config flag before `DBOS.patch` works.
* *Failure:* A developer adds a step to `process_support_email` without a patch. A run in flight
  resumes under the same version and its replay no longer matches the saved steps, so the run ends in
  ERROR, or a saved result is returned to the wrong call. Separately, rolling back to code without a
  patch replays a step history the old code doesn't recognise.
* *Fix:*
  * Set `application_version` to the release number and drain on every deploy: pause intake, wait up
    to about 15 minutes for nothing to be PENDING or ENQUEUED, deploy, then fork any leftovers.
  * Keep `DBOS.patch` for the later phase with long waits.
  * Write a deploy runbook: order, `dbos migrate`, Beacon migrations, SIGTERM behaviour, and the rule
    "roll back past a patch only after draining".
  * Take an RDS snapshot before any `dbos` package upgrade.

**R12. Major. `DBOSClient.enqueue` never sets `app_version`.**
* *Section:* 7.2 (push endpoint), 9 (`beacon sync run`, the Approve button), 14 test 6. *Raised by:*
  codebase-details, comprehension, design, inventive-catalyst.
* *Problem:* The trial's CLI passes `app_version` explicitly (`trial/cli.py` lines 27-28). The target
  never does. This affects Phase 1 now, through the sync CLI and the Approve button, not only future
  push channels.
* *Failure:* Rows that `beacon-web` queues carry a version the worker doesn't serve, or no version.
  Syncs and approvals then wait in ENQUEUED and nothing reports an error, or old-version rows are taken
  after a version change.
* *Fix:* Always pass `"app_version": settings.application_version`. Test both cases in 14.6.

**R13. Major. Several DBOS behaviours are stated as fact but are unverified.**
* *Section:* 5 ("documented behaviour"), 7.1 (`apply_schedules`), 10.1, 10.2, 10.3 rule 5, 11.2.
  *Raised by:* codebase-details, design, inventive-catalyst, implementation-readiness.
* *Problem:* These calls are not in the trial:
  * `enqueue_workflow` and `SetEnqueueOptions(queue_partition_key=…)`;
  * `listen_queues`;
  * `apply_schedules` and its dict keys;
  * `pause_schedule`;
  * `patch` and `deprecate_patch`;
  * `SQLAlchemyDatasource`, `@ds.transaction` and `ds.sql_session`;
  * `delete_workflows`;
  * the setting for the portable serializer.

  The trial ran on SQLite with one worker. These behaviours are also unknown:
  * which process fires schedules, and whether missed ticks are backfilled;
  * whether the `(scheduled_at, context)` signature is right;
  * what happens to recovered runs between `launch()` and `register_queues()`;
  * whether forks keep their queue and partition key;
  * what a restarted worker does with a recovered run whose queue it no longer listens to.

  Section 10.2 still says "It resumes email 41".
* *Failure:*
  * A wrong name or signature breaks start-up or the first pull.
  * If only the upkeep worker fires schedules, its crash stops pulls on every channel.
  * A forked run may run outside the conversation lock.
* *Fix:* Add one trial module that calls each API exactly as written, on Postgres at the RDS version.
  Until then, mark these snippets "unverified against 3.8.0". Label 10.2 and rule 5 "expected; verify
  in 14.3 and 14.4". Add these tests:
  * the upkeep worker is down: do other channels still get pulled?
  * a fork keeps its queue and partition key;
  * a crash during a pull, then restart, and the enqueue succeeds.

**R14. Major. It is untested whether `worker_concurrency` caps the whole partitioned queue, and the connection budget assumes it does.**
* *Section:* 5 ("under about 15"), 11.3. *Raised by:* codebase-details, design,
  implementation-readiness.
* *Problem:* The trial showed one run per key at a time. It did not show that the total across many
  keys is capped. The connection budget is also counted per worker. The datasource pool, the web pool
  and the web `DBOSClient` pool are not counted, and neither is RDS `max_connections`.
* *Failure:* If the limit applies per partition, a storm across 400 conversations starts 400 runs at
  once. That exhausts the 20-connection pool and makes 400 Foundry calls together, so the runs hit
  rate limits and end in ERROR.
* *Fix:* Test 10 or more distinct keys with `worker_concurrency=3` and assert that at most 3 are
  PENDING. Write one connection budget for the whole instance, set each pool explicitly, and choose
  the RDS class from that total.

**R15. Major. No metrics, alerts or liveness checks are defined.**
* *Section:* 11.4. *Raised by:* codebase-details, implementation-readiness, comprehension.
* *Problem:* "Metrics and alerts from outcomes plus `list_workflows(status="ERROR")`" names no
  measure, no threshold and no place to send alerts. App Insights was dropped in decision 32.
  Watching only ERROR misses runs stuck ENQUEUED, PENDING runs on an old version, runs over their
  recovery limit, and hung threads.
* *Failure:* A call with no timeout hangs, or a schedule stops firing. systemd sees a live process,
  no mail is processed for hours, and nobody is told.
* *Fix:* Set a minimum alert set:
  * no successful pull for a channel in 5 minutes;
  * oldest ENQUEUED run older than 10 minutes;
  * any run PENDING for more than 30 minutes;
  * PENDING runs grouped by `app_version` and `executor_id`;
  * any ERROR or too-many-recoveries runs;
  * a count of hooks that failed;
  * messages with `on_start` but no outcome;
  * `prune_runs` did not run.

  Name where alerts go (for example CloudWatch through journald) and who is paged. Log
  `workflow_id`, `channel_id` and `executor_id` on every line.

**R16. Major (future channel break). The partition key is fixed by the channel class, so `process_automated_email` can create duplicate tickets.**
* *Section:* 8.3, 6.4 (`thread_key = conversationId`), 7 (`partition_key`). *Raised by:*
  codebase-details, design.
* *Problem:* `find_open_alert_ticket_step` followed by `create_ticket_step` is a check-then-create.
  Automated alert mails usually start a new conversation each time, so repeats of one alert run in
  different partitions at the same time.
* *Failure:* An alert fires 5 times in a minute. With `concurrency: 2`, two runs find no open ticket
  and both create one. In an alert storm this happens many times over.
* *Fix:* Let a channel's YAML choose how its key is derived before queuing, for example
  `thread_key_from: subject_pattern.app`. Phase 1 needs no change, but the interface should not
  assume `conversationId` is the only option.

**R17. Major. The Outlook hooks rely on Graph immutable IDs and on how categories are replaced, and the target states neither.**
* *Section:* 6.3 rule 3, 6.4, 6.5. *Raised by:* design, implementation-readiness, comprehension.
* *Problem:*
  * Decision 33 requires `Prefer: IdType="ImmutableId"`. Without it, a message's ID changes when it
    is moved.
  * `_set_categories(id, [...])` looks like it replaces the whole list, which would wipe categories
    people set on the shared mailbox.
  * The document never states that every end hook must remove the mark `on_start` added. Gmail's
    `on_noise` is not overridden, so noise keeps "Beacon/Processing" for good.
* *Failure:* `on_success` moves the mail but the reply is lost. The retry uses the old ID, gets 404
  five times over 7.5 minutes, and records "hook failed" for a message that was filed correctly.
  `external_id`, and so dedupe and the R4 key, stops being stable.
* *Fix:*
  * State that every Graph call sends the immutable-ID header and that `external_id` is the immutable
    ID.
  * Write the tag rule once: Beacon replaces only its own `Beacon: *` marks, every end hook clears
    `on_start`'s mark, and other people's categories stay.
  * Fix the Gmail example.

**R18. Major. First pull and go-live are undefined.**
* *Section:* 7.1 (`load_cursor_step`), 6.1 (`start_cursor`). *Raised by:* implementation-readiness,
  codebase-details.
* *Problem:* Nothing says what `load_cursor_step` returns when there is no cursor yet. `start_cursor`
  is only called after `CursorExpired`. There is no go-live time, and no rule for mail already in the
  Inbox or for the overlap with people triaging by hand.
* *Failure:* The first delta returns the whole Inbox, and Beacon makes a ticket for every old email,
  duplicating tickets agents already raised by hand. The batch is also one very large step output
  (R9).
* *Fix:*
  * Add `go_live_at` to the channel YAML; with no cursor, call `start_cursor(go_live_at)`.
  * Define the `channel_cursors` table: `channel_id`, `cursor`, `updated_at`, `last_success_at`.
  * Write a cutover runbook.

**R19. Major. The DBOS licence quote in 11.1 contradicts decision 6 and is left unanswered.**
* *Section:* 11.1, 1 (decision 6), 10.2. *Raised by:* structural (blocker), codebase-details,
  implementation-readiness.
* *Problem:* 11.1 quotes "For production use, the Software License requires applications to connect
  to DBOS Conductor" as a limit. Decision 6, decision 35 and the comparison document all say "MIT,
  without Conductor." The document doesn't say which licence the sentence comes from.
* *Failure:* A licence or procurement review reads the quote as making the design non-compliant, and
  go-live stalls. Or the opposite: an Enterprise or Conductor licence term really does apply to
  something Beacon uses, and nobody checks.
* *Fix:* Record it as an open risk. Quote the exact source and say which licence governs the `dbos`
  package as installed from Artifactory. Name who confirms it before go-live. Rated major, not a
  blocker, because the MIT core licence is already recorded in decision 35. It only blocks if the
  check finds otherwise.

**R20. Major (over-design and structure). Phase 1 scope is not marked, and future channels are written as code to build.**
* *Section:* whole document, especially 2, 3, 6.5 to 6.7, 7.2, 8 (the `WORKFLOWS` registry),
  8.3 to 8.5, 13. *Raised by:* structural, zoom-out, comprehension, implementation-readiness, design.
* *Problem:*
  * About a third of the document is full code for Gmail, alerts, ServiceNow intake and four future
    workflows. Two of those are said to be the same as `process_support_email`.
  * "Later" appears only in comments.
  * Section 3's YAML puts later channels on `beacon-worker-1`.
  * The registry lists five workflows, so the start-up check would refuse to start with Phase 1 code.
  * `route_ticket_step`, which edits tickets, sits in the shared `steps.py`.
  * `web/inbox.py` is not marked "later".
* *Failure:* Phase 1 ships stub files for five workflows and four channel classes, and reviewers
  maintain code that never runs. Or an engineer builds `route_ticket_step` and breaks the "never
  edit" rule.
* *Fix:*
  * Add a "Phase 1 build" section after section 1, with the exact `channels.yaml` and `workers.yaml`
    (one channel, one worker with sync and upkeep), the files to build, and `process_support_email`
    as the only registered workflow.
  * Move the other channels and workflows to an appendix titled "Interface fit check: not built".
  * Future channels that match an existing workflow should name it rather than copy it.

**R21. Major. Decisions in the brief are reversed without saying so, and old documents still read as final.**
* *Section:* header (Status), 1. *Raised by:* structural, comprehension.
* *Problem:* These reversals are not marked:
  * workflow ID `msg:<raw_id>` instead of `message:<channel>:<id>` (decision 35);
  * no `SettleMessage` (decision 33);
  * no `mail_threads` (decision 31; R2);
  * no "needs a person" outcome (decision 33).

  Other documents are out of step as well:
  * `channel_interface.md` section 15 is headed "Decided: final class shapes" but defines
    `update_status`, `PolledChannel`, `on_retry`/`on_finish` and `respond`.
  * Decision 36 points to "section 9" for hooks, but section 9 is now service sync.
  * The target says "Proposal" while decision 37 treats it as decided.
* *Failure:* An engineer working from the brief builds `update_status`, a settle task or the wrong ID
  format.
* *Fix:*
  * Add a "Supersedes" list under section 1.
  * Put a "superseded" banner on `channel_interface.md` section 15.
  * Correct the references in decisions 33 to 36.
  * Set the Status line.

  These are edits for the author. This review changed none of those files.

**R22. Major. Secrets, Beacon's schema migrations and the datasource tables are unspecified.**
* *Section:* 10.1, 13, 3 (`load_channels`). *Raised by:* implementation-readiness, design,
  inventive-catalyst.
* *Problem:*
  * Where secrets live on AWS is still open (decision 32), and the systemd unit loads none.
  * No migration tool is named for `raw_messages`, `outcomes`, `channel_cursors` and the other Beacon
    tables, or how it runs alongside `dbos migrate`.
  * With `run_migrations=False`, nobody creates whatever tables `SQLAlchemyDatasource` needs.
  * Every process builds every channel, so it needs every channel's secrets.
* *Failure:* When Gmail is added, a missing Gmail secret stops the Outlook worker from starting.
  `beacon-web` holds Graph credentials it never uses.
* *Fix:*
  * Name the secrets store and how it is loaded.
  * Name the migration tool (for example Alembic) and its order relative to `dbos migrate`.
  * Confirm in the trial what the datasource needs.
  * Build only the channels a process serves; web builds only pushed channels.

**R23. Major. The test plan covers DBOS behaviour only; Beacon has no tests.**
* *Section:* 14. *Raised by:* implementation-readiness, structural, design.
* *Problem:* Section 14 lists trials of DBOS itself. It has no harness and no Beacon cases. Missing
  harness: pytest against Postgres, DBOS reset between tests, and fake Graph, ServiceNow and Foundry
  clients. Also not tested: RDS failover, which matters because `@ds.transaction` steps have no
  retries.
* *Fix:* Add these cases:
  * happy path for a ticket and for noise;
  * a crash at each step, with no repeated side effects;
  * a lost create reply (R4);
  * a hook that fails 5 times;
  * the `CursorExpired` fallback;
  * a prune followed by the orphan check (R1);
  * the retry CLI (R7);
  * start-up checks rejecting bad YAML;
  * serializer round trip (R5);
  * RDS failover in the middle of a workflow;
  * a reply in a thread that already has a ticket (R2).

  Link each test to the risk it settles.

### Minor

**R24. Minor. `except Exception` in workflow bodies may catch DBOS's cancellation exception.** Sections
8.2 to 8.5. Raised by five reviewers; not checked against 3.8. If it does, a cancelled run goes on to
`finish()`, runs `on_failure` and records an error for a message whose fork is still running. Fix:
re-raise DBOS's own exceptions before turning an error into an outcome, and confirm the exception
hierarchy in the trial.

**R25. Minor. The names stored in DBOS rows are scattered across sections.** Sections 4, 5, 7, 8 and
10.3. These names can never change after go-live:
* workflow names (pin them with `@DBOS.workflow(name=…)` if 3.8 supports it);
* queue, worker and schedule names;
* the workflow ID and partition key formats;
* `application_version`.

Put them in one "never rename" list and point other sections to it.

**R26. Minor. The outcome has no defined shape.** Sections 6.2, 8.1, 8.3, 8.5.
* The kinds `ticket`/`noise`/`error` don't match the hooks `on_success`/`on_noise`/`on_failure`.
* `already_routed` is thrown away.
* `ticket_type: "existing"` would raise KeyError in `OutlookChannel.on_success`.
* `add_work_note_once` must return `number`.

Fix: define an `Outcome` type in one place, with the allowed kinds and `ticket_type` values.

**R27. Minor. Workflows and channel kinds are not checked against each other, and the "add a channel" recipe leaves steps out.**
Sections 3, 6.8, 8.3.
* Nothing checks that a workflow and a channel kind fit. For example, `process_automated_email` on a
  Gmail channel, or one with no `subject_pattern`, passes start-up and then fails on every message.
* The recipe leaves out `workers.yaml`, `WORKFLOWS` and channel-specific methods.

Fix: have each workflow declare what it needs, check that at start-up, and give a full checklist.

**R28. Minor (future). Removing a channel strands its work.** Sections 6.8, 7.1.
* `CHANNELS[raw.channel_id]` raises KeyError when a recovered run's channel has been removed.
* `apply_schedules` never deletes a schedule for a channel that is no longer in the YAML, so that
  schedule keeps queuing rows nobody runs.

Fix: retire a channel by stopping and draining it first, and remove schedules that are not in the
YAML at start-up.

**R29. Minor (future). There is no procedure for retiring or moving a worker.** Section 10.3 rules 2
and 5. PENDING runs owned by a name that never starts again are stranded. Fix: a start-up and upkeep
check that groups PENDING and ENQUEUED runs by `executor_id` and version and flags unknown ones, plus
a "re-home" command that forks them.

**R30. Minor. A sync run that never finishes keeps the deduplication ID, so every later sync is refused.** Section 9.
* *Failure:* A sync run stranded by a version change or a missing worker keeps its deduplication ID,
  and every later sync is refused.
* *Also unclear:*
  * whether `scheduled_sync` waits for `sync_services` (a deadlock on a queue with concurrency 1) or
    catches `DBOSQueueDeduplicatedError`;
  * where refused syncs are recorded (decision 31);
  * whether a sync while a held change is pending holds the same change again.

Fix: upkeep alerts when the deduplication holder is too old, refusals are recorded, and `plan_step`
skips items that already have an open held change.

**R31. Minor. The systemd unit can stop restarting.** Section 10.1. `Restart=always` with no `RestartSec`
or start-limit setting makes systemd give up after a quick crash loop, for example a poison message
or RDS being down at boot. Add `RestartSec`, `StartLimitIntervalSec=0`, `After=network-online.target`
and `TimeoutStopSec`, and state how SIGTERM is handled.

**R32. Minor (future). Problems in the push endpoint.** Section 7.2.
* Synchronous `db.begin()` and `client.enqueue` inside an `async def` block the event loop.
* Nothing shows how `Unauthorized` is turned into a 401.
* The body has no size limit.

Fix: use a sync endpoint or the async client, and add the exception handler and a body limit.

**R33. Minor (future). Alert storms can drive up AI cost, and Beacon can loop on its own ServiceNow notifications.** Sections 8.4, 12.
* Alerts routed through AI triage cost one Foundry call each.
* Mail from ServiceNow's notification address could become a ticket made from a ticket.

Fix: a per-channel `limiter=` and a daily cap that trips the stop switch; a fixed noise rule for
ServiceNow's notification sender; and a check that no ServiceNow inbound email action reads the same
mailbox.

**R34. Minor (future). Two problems in the ServiceNow intake cursor.** Section 6.7.
* `sys_updated_on > cursor` misses rows that share the boundary timestamp when results are paged. Use
  `>=` and rely on `external_id` dedupe.
* An `on_failure` work note makes Beacon the last updater, which hides that ticket from later pulls.
  Confirm this is intended.

**R35. Minor. The volume figure is out of date.** Section 12 (rate limiter row) says "~300 messages a
day", and so does `dbos_comparison.md` section 5 test 4. The figure is about 1,000. Update it, and
recheck the pool and growth numbers.

**R36. Minor. Some terms are unclear.**
* "Thread" means both an email conversation (the "1 per thread" comment in 5) and a Python thread
  (4, 11.1). Use "conversation" for the email meaning.
* `thread_key`, `conversation_key` and `queue_partition_key` hold the same value; say so once.
* Define these terms in one short glossary:
  * channel versus kind versus workflow;
  * register versus listen;
  * worker versus executor;
  * `Message`, `Noise` and `msg["type"]`;
  * the three decorators.
* Say that `on_success` means a ticket was created or routed, not "finished without error".
* Explain how a schedule's `context` becomes the second argument, and that queuing a workflow from a
  workflow body is allowed.

**R37. Minor. Some wording in the target is wrong.**
* 7.1: a second enqueue with the same workflow ID returns the existing run; it does not "refuse".
* 7.1: with `worker_concurrency=1`, pulls queue up rather than overlap.
* 8.6: "a patch to one never touches another channel's runs" is false while `finish()` is shared
  control flow called from every workflow body. Adding a step to it changes every channel's replay.
* 6.2: "exactly one end hook always runs" (see R3).

**R38. Minor. `on_start` could be optional in Phase 1.** Sections 6.2, 6.4. It adds a Graph write per
message to show a tag for a few seconds, and its failure is ignored on purpose. Keep the hook in the
interface, and add it to Outlook only if agents watch the mailbox while messages are processed.

**R39. Minor (structure). The document is hard to navigate.**
* No "Open risks" section links risks to tests.
* Sections are out of order: 4 uses names before 5 defines them, and decision 7 depends on 11.2.
* Section 9 uses the codes S1, A2 and A8 without defining them.
* "From the examples, not to copy" belongs in 6.3 and 8.6.
* Firm choices are missing from the decision table:
  * web never launches DBOS;
  * schedules run on per-channel queues;
  * the serializer;
  * `max_recovery_attempts`.
* The diagram in section 2 does not match the YAML in section 3.
* The Date line is vague.

Fix: add a risks section and reorder to: Decisions and Supersedes, Phase 1 build, Shape,
Configuration, Workers, Queues and pickup, Intake, Channels, Workflows, DBOS rules, Risks, Tests,
Layout, Appendices.

---

## 3. Goals vs Non-Goals

**Goals the design should meet in Phase 1**
* Every real user email gets exactly one ticket, and replies do not get new ones (R2, R4).
* No message is lost or processed twice by routine events: pruning, deploys, the stop switch, crash
  loops, brief outages (R1, R3, R6, R7, R11).
* An operator can see a stuck or failed message within minutes and retry it with one command (R7,
  R15).
* Phase 1 builds one channel, one workflow and one worker. The names stored in DBOS rows are fixed
  now, so later channels and workers can be added without changing those names (R10, R20, R25).
* Every DBOS behaviour the design depends on is shown in the trial on Postgres before build (R13,
  R14, R5).

**Non-goals for Phase 1**
* Running more than one worker, `listen_queues`, moving channels between workers, and retiring
  workers. Design the names for them now; build them when a measured need appears.
* Push endpoints, Gmail, automated mail and ServiceNow intake code. Keep them as an interface check
  in an appendix.
* `DBOS.patch` as the routine deploy path. Drain instead.
* Editing tickets after creation, including routing (`route_ticket_step`) and adding notes to a
  thread's ticket.
* `recv`/`send` waits, debouncer, events and streams (already deferred in section 12).

---

## 4. Alternatives weighed

**A. Beacon's tables as the record of what is done, with a dispatcher (inventive-catalyst; supported by design and implementation-readiness).**
* *How it works:*
  * Intake, pulled or pushed, only inserts `raw_messages` rows with state `new`.
  * A per-channel dispatch step, on the existing pull tick or a short schedule, queues `new` rows as
    `msg:<raw_id>[:<attempt>]` and marks them `queued`.
  * The stop switch, circuit breakers and drains simply skip dispatch.
  * The upkeep reconcile loop looks only at Beacon state.
* *What it removes:*
  * R1: pruning can't revive work;
  * R6: the stop switch loses nothing;
  * the save-then-queue gap and `requeue_orphans` in 7.2;
  * the version stamped on rows that web queues for intake (R12, intake part);
  * the drain problem for pushed channels.
* *Cost:* a state column and its transitions, and up to one tick of extra delay (5 to 30 s, which
  doesn't matter at 1,000 a day). Beacon owns a small state machine again, but no leases or locks.
* *Assessment:* this is the most effective change in the review. It turns DBOS into an execution
  engine whose rows can be thrown away, which is what pruning without Conductor needs anyway.

**B. A separate settle workflow, or keep filing in the message workflow (R8).**
* *Settle as its own workflow:* frees the conversation partition and the slot as soon as the ticket
  exists. It moves `finish()` out of the channel workflows' replay path, and gives upkeep something to
  queue for abandoned runs (R3). Cost: two DBOS rows per message.
* *Keep one workflow:* simpler, but hook retries must be cut to about 2 minutes, and the cost must be
  written down.
* Either is acceptable once the choice is written down.

**C. Pulling as a scheduled DBOS workflow, or as a plain loop thread in the worker (design).** A loop
thread that fetches, saves rows and cursor in one transaction, then queues, removes:
* the question of which process fires schedules (R13);
* the `pull:<channel>` queues;
* the pile-up of ticks (R9);
* about 85% of the rows DBOS writes.

A crash between saving and queuing is covered the same way as for pushed channels: by
`requeue_orphans`, or by alternative A. If the workflow is kept, the fixes in R9 are the minimum.

**D. Pinned version plus `DBOS.patch`, or a release-number version plus drain (R11).** Draining costs
a few minutes per deploy at this volume, and nothing depends on someone remembering a patch. Keep
patching as the fallback for the later phase with long waits.

**E. One worker listening to every queue, or `listen_queues` with `workers.yaml` (R10).** One worker
avoids the untested `listen_queues` interaction with admin resume and fork, and the start-up failures
over a missing assignment. The names stored in DBOS rows are the only thing that must be right now.

**F. AI failure: end in ERROR, or create the ticket with a default triage (R7).** A default triage
(default group, subject as title, `incident`) keeps tickets flowing during a Foundry outage. It still
makes one AI call per message, and it records `ai_failed` for review.

---

## 5. Key Decisions and staging for next steps

**Decide before any Phase 1 code is written**
1. What happens to replies in a thread that already has a ticket, given "never edit after create".
   Record it against decisions 13 and 31. (R2)
2. Where "handled" lives: Beacon's tables (alternative A) or DBOS rows. Then redefine orphans, the stop
   switch and the abandoned-run check on that basis. (R1, R3, R6)
3. The ticket correlation key: format, ServiceNow field, and query. Reconcile the workflow ID with
   decision 35. (R4)
4. Settle as its own workflow, or shorter hook retries. (R8)
5. Deploy model: drain plus a release-number version, or pinned plus patch. (R11)
6. Phase 1 worker model: one worker on every queue, or `listen_queues`. (R10)
7. Who confirms the DBOS licence position. (R19)

**Prove in `dbos-trial/` on Postgres at the RDS version before build**
* Every DBOS call in the target, exactly as written (R13).
* Portable JSON with Beacon's step inputs and outputs, including datetimes (R5).
* The `worker_concurrency` cap across many partition keys (R14).
* Which process fires schedules, the scheduled workflow's signature, and behaviour when the upkeep
  worker is down (R13).
* `DBOSClient.enqueue` with and without `app_version` (R12).
* Whether forks keep their queue and partition key; how resume behaves on an ERROR run (R7, R13).
* Whether a cancelled run's exception is caught by `except Exception` (R24).
* Whether `DBOS.patch` needs a config flag in 3.8 (R11).
* Table growth at about 1,000 messages and 2,880 pulls per channel per day, with `prune_runs`
  (R9, R35).

**Changes to the target document**
* Add "Phase 1 build", "Supersedes", "Names stored in DBOS rows (never rename)" and "Open risks"
  sections. Move future channels to an appendix. (R20, R21, R25, R39)
* Rewrite `fetch_step` to save and return IDs only, and define the first-run cursor and `go_live_at`.
  (R9, R18)
* Add the outcome type, the tag rule, the immutable-ID requirement and the AI fallback. (R26, R17, R7)
* Add the alert set, the retry CLI, the deploy and cutover runbooks, the secrets and migration choices,
  and the Beacon test plan. (R15, R7, R11, R18, R22, R23)
* Correct the wording errors and the volume figure. (R35, R37)

**Later, when a second worker or channel is actually added**
* `listen_queues`, `workers.yaml` assignments, and tests 14.2 to 14.4 (R10, R13).
* Retiring and re-homing workers (R29); removing channels and their schedules (R28).
* A partition key chosen per channel, for automated alerts (R16).
* Fixes to the push endpoint (R32), cost caps for alert storms (R33), and the ServiceNow intake
  cursor (R34).
* Building only the channels a process serves, so each process needs only its own secrets (R22).

**Other documents to update (author's action; this review changed none of them)**
* `concepts_brief.md`:
  * decisions 13 and 31 (replies and threads);
  * decision 33 (settle task, "needs a person");
  * decision 35 (ID format);
  * decision 36 (wrong section reference).
* `channel_interface.md` section 15: mark it superseded.
* `dbos_comparison.md`: the volume figure, and its status line.
