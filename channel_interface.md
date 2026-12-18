# Naming and functions for intake sources

* **Author:** pjsaran
* **Date:** 2026-12-16
* **Context:** Decision 33 says email is one kind of intake source, and every
  source implements a common interface with pull and push variants, feeding
  one gateway. This file proposes names and lists every function.

## 1. Is "intake" the right word?

**What the name has to cover, now and later:**

* Phase 1: Beacon *reads* from an Outlook mailbox.
* Later: Gmail, an API other systems post to, ServiceNow tickets, Teams.
* Later: Beacon also *replies* and sends follow-ups **through the same
  source**, because decision 29 makes the reply path belong to the source
  ("the user's reply comes back the way it arrived").

So the thing is **two-way**. "Intake" and "source" both mean one-way, inbound
only. The name will be wrong the day replies arrive.

**Candidates:**

| Name | For | Against |
| --- | --- | --- |
| `IntakeSource` (current) | Plain; matches "intake" in the brief | One-way. `IntakeSource.send_reply()` reads oddly. |
| `Inbound` / `InboundSource` | Very clear for Phase 1 | Same problem: replies are outbound. |
| `Connector` | Common industry word | Too vague: ServiceNow, CMDB and Foundry are all "connectors" too. |
| `Feed` | Fits pull sources | Wrong for push, and one-way. |
| `Ingress` | Precise | Network jargon, one-way. |
| **`Channel`** | Two-way. Matches how support teams talk ("which channel did it come in on: email, portal, phone?"). ServiceNow's incident form already has a **Channel** field (`contact_type`) with exactly these values, so Beacon's channel maps onto it. | "Channel" also means a Teams or Slack channel. Inside Beacon that's fine: a Teams intake would be *a* channel. |

**Recommendation: `Channel`.**

Matching names for the rest, so the code reads as one story:

| Concept | Proposed name | Was |
| --- | --- | --- |
| The interface | `Channel` | `IntakeSource` |
| Polled variant | `PolledChannel` | `PullSource` |
| Pushed variant | `PushedChannel` | `PushSource` |
| Exactly what the channel gave us | `RawMessage` | raw item |
| The cleaned, normalised item | `Message` | intake item |
| "This was noise" result | `Noise` | Noise |
| Where every message lands (one transaction) | `Inbox` | intake gateway |
| The queue | `inbox` | `live` / intake queue |
| The task that processes one message | `ProcessMessage` | `ProcessIntake` |
| The poller process | `ChannelPoller` | poller |

This gives "a **message** arrives on a **channel**, lands in the **inbox**, and
a **ProcessMessage** task handles it". It also matches the **Inbox log** screen
already in the mocks.

**About "Message":** an API post or a ServiceNow ticket isn't strictly a
message. But each is "something a person sent that Beacon must act on", and
`Message` is clearer in code than `Item` or `Submission`. If you prefer, use
`InboundMessage` to make the direction explicit.

## 2. The data types

```python
Cursor = str          # opaque to Beacon; only the channel understands it

class RawMessage:     # what the channel returned, before any rules
    channel_id: str           # which configured channel, e.g. "outlook-support"
    external_id: str          # the channel's own ID; with channel_id = unique key
                              #   Graph: internetMessageId
                              #   API: caller's idempotency key
    received_at: datetime
    payload: dict             # the original, any shape, stored as-is for replay
                              #   Outlook: the email as Graph returned it
                              #   API: the JSON body that was posted
                              # Beacon never reads it; only its channel does
    attachment_refs: list[AttachmentRef]   # names, sizes, types; content fetched later

class Message:        # what Beacon core works on; the same for every channel
    channel_id: str
    external_id: str
    title: str | None         # email subject; an API's "summary" field
    text: str                 # cleaned text that matching runs on
    original_text: str        # as received; goes on the ticket for people
    reporter: Party           # email address, or a user id from an API
    participants: list[Party] # everyone else on it (To, CC for email)
    conversation_key: str | None   # email conversation; an API's case id;
                              #   None if the channel has no conversations
    has_external_party: bool  # the channel decides what "external" means
    attachments: list[AttachmentRef]
    received_at: datetime
    hints: dict               # optional channel facts core may use, e.g. a CI
                              #   already chosen on a ServiceNow ticket (decision 29)

class Noise:          # the channel says "ignore this"
    rule: str                 # e.g. "out-of-office"
    reason: str               # shown in the Inbox log

class Batch:          # one poll result
    messages: list[RawMessage]
    next_cursor: Cursor
```

## 3. `Channel`: what every channel implements

| Function | Phase 1 | Purpose |
| --- | --- | --- |
| `id`, `kind`, `display_name` (properties) | Yes | `id` is the configured instance (`outlook-support`), `kind` is the implementation (`graph-mail`). Two mailboxes = two channels of one kind. |
| `capabilities` (property) | Yes | What this channel can do: `has_threads`, `has_participants`, `can_reply`, `can_follow_up`. Core checks these instead of guessing from the kind. In Phase 1 Outlook says `can_reply = False`, since Beacon sends nothing. |
| `validate_settings(settings) -> list[Problem]` | Yes | Checks this channel's part of the YAML at startup. Invalid means this channel is switched off with an alert (same rule as A2 for service sync). Other channels keep running. |
| `check_health() -> Health` | Yes | Can we reach it and are credentials valid? Shown on the queue health screen. |
| `prepare(raw: RawMessage) -> Message \| Noise` | Yes | **All channel-specific rules:** noise rules, thread key, cleaning the body, deciding who is external. Called inside the `ProcessMessage` task, never in the poller. Must be a pure function of the raw message and the channel's settings, so it can be re-run over stored mail to test a rule change. |
| `fetch_attachment(raw, ref) -> bytes` | Yes | Gets attachment content on demand, so it can be copied to the ticket without storing large files in Beacon. |
| `link_to_original(raw) -> str \| None` | Yes | A URL to open the original (for example in Outlook on the web), shown on the email detail screen. |
| `can_reply_to(message) -> Allowed \| Blocked(reason)` | Later | The channel's own safety check before any reply, such as the external-address guard re-checked at send time. |
| `send_reply(message, body, attachments) -> SentRef` | Later | Sends a reply the channel's way: email reply-all minus external, ServiceNow additional comment, API callback. Its unique ID is stored for loop protection. |

## 4. `PolledChannel(Channel)`: Outlook, Gmail

| Function | Phase 1 | Purpose |
| --- | --- | --- |
| `poll_interval` (property, from YAML) | Yes | How often the `ChannelPoller` calls `fetch` (30 s for Outlook). |
| `start_cursor(since: datetime) -> Cursor` | Yes | Where to begin the very first time. Without it, the first poll would import the whole mailbox history. |
| `fetch(cursor: Cursor) -> Batch` | Yes | Everything new since `cursor`, plus the next cursor. **Returns the complete set or raises**: never a partial list (same contract as S1 for service sync). Pages internally. |
| raises `CursorExpired` | Yes | The channel can't continue from this cursor. Graph does this when a delta link is too old (HTTP 410). The poller then asks `start_cursor(since = last message seen − margin)`. Messages seen twice are dropped by the unique key, so overlap is safe. |

## 5. `PushedChannel(Channel)`: an API other systems post to

| Function | Phase 1 | Purpose |
| --- | --- | --- |
| `route` (property) | Later | The URL path Beacon exposes, for example `/inbox/<channel id>`. |
| `authenticate(request) -> Caller \| Rejected` | Later | Checks the caller (API key, OAuth client, signature). Each caller is named, so the Inbox log shows who posted. |
| `parse(request, caller) -> list[RawMessage]` | Later | Turns the request into raw messages. The caller's idempotency key becomes `external_id`, so a retried post isn't stored twice. |
| `respond(result) -> Response` | Later | Tells the caller what happened per message: accepted, duplicate or rejected. It answers once the message is stored, not after it's processed. |
| `rate_limit` (property, from YAML) | Later | Protects Beacon from one noisy caller. |

## 6. What Beacon owns (not part of the interface)

These are written once and shared by every channel. Adapters never touch the
database or the queue.

| Component | Does |
| --- | --- |
| `ChannelPoller` | One process. For each polled channel, on its interval: `fetch`, then hand the batch to the `Inbox`. Handles `CursorExpired`. Skips a channel that is paused or switched off. |
| API endpoint | One FastAPI route per pushed channel: `authenticate`, `parse`, hand to the `Inbox`, then `respond`. |
| `Inbox.accept(channel, raw_messages, next_cursor=None)` | **One transaction:** store each `RawMessage`, dispatch `ProcessMessage` with `unique_key = msg:<channel_id>:<external_id>`, save the cursor. Duplicates are skipped by the unique key, not an error. |
| `ProcessMessage` task (`inbox` queue) | Calls `channel.prepare(raw)`. Noise: record it and stop. Message: the Phase 1 pipeline (thread claim, service match, AI type, ticket), using `capabilities` and never email fields. |
| Channel registry | Built from the YAML at startup. `kind` picks the class, wired directly with no plugin system (the same rule as S27 for service sources). |

## 7. Example YAML

```yaml
channels:
  - id: outlook-support
    kind: graph-mail
    mailbox: support@corp.com
    poll_interval: 30s
    start_from: "2027-01-10T00:00:00Z"
    internal_domains: [corp.com, corp.co.uk]
    noise_rules:
      - { name: auto-replies,  header: Auto-Submitted, not_equals: "no" }
      - { name: out-of-office, subject_starts: "Automatic reply" }
      - { name: monitoring,    sender_in: [noreply@monitor.corp] }
```

Noise rules belong to the channel, as you decided. A second mailbox gets its
own list.

## 8. Things this shape settles, and one it leaves open

* **Settled:** a new channel is one class plus YAML. The poller, endpoint,
  inbox, queue, uniqueness and retries don't change.
* **Settled:** the Phase 1 pipeline can't depend on email, because it only
  sees `Message`.
* **Open:** where raw messages are stored. Small ones fit in Postgres
  (`jsonb`). Full email bodies with inline images can be large. The simplest
  option is Postgres for the message and its text, with attachments fetched on
  demand from the channel and not stored. Store them in S3 only if retention
  rules require Beacon to keep copies.

## 9. Marking messages in the channel (for example Outlook categories)

**The need.** Beacon writes something back onto the original message so people
looking at the source can see what happened. In Outlook that's a category on
the email, for example `Beacon: INC0012345`, `Beacon: Noise` or
`Beacon: Needs a look`. Other channels do it their own way: a Gmail label, a
status sent back to an API caller, a work note on a ServiceNow ticket. Some
channels have nothing to mark.

**Shape.** Beacon decides *what* the outcome is, in its own terms. The channel
decides *how* to show it.

```python
class Mark:                      # Beacon's own outcome vocabulary
    kind: Literal["ticket_created", "linked", "noise",
                  "needs_a_look", "failed"]
    ticket: str | None           # e.g. "INC0012345"
    service: str | None          # e.g. "HRDash"

class Channel:
    capabilities.can_mark: bool
    def mark(self, raw: RawMessage, mark: Mark) -> None: ...   # only if can_mark
```

Each channel maps `Mark` to its own form, set in that channel's YAML:

```yaml
channels:
  - id: outlook-support
    kind: graph-mail
    marks:
      ticket_created: "Beacon: {ticket}"     # category name template
      linked:         "Beacon: {ticket}"
      noise:          "Beacon: Noise"
      needs_a_look:   "Beacon: Needs a look"
      failed:         "Beacon: Failed"
```

**Rules:**

1. **Marks are for people, never for Beacon's logic.** Whether a message was
   processed is decided by the unique key in Beacon's database, not by reading
   a category back. People can add, remove or rename categories in Outlook, and
   Beacon must not change behaviour because of that.
2. **Marking is its own task** (`MarkMessage`, on the `inbox` queue), queued in
   the same transaction that records the outcome. If Graph is slow or the mark
   fails, the ticket is still created; the mark retries on its own.
3. **Marking must be safe to repeat.** Setting the same category twice gives
   the same result.
4. **Add Beacon's category, never replace the others.** People may use their
   own categories on the same email.

**Costs to know:**

* **Permission.** Reading needs `Mail.Read`; writing a category needs
  `Mail.ReadWrite` on the mailbox. That's a broader grant, so it goes into the
  same access request as the mailbox read, scoped to the one support mailbox.
* **Marking an email makes it "changed".** The Graph delta query returns
  changed messages as well as new ones, so every email Beacon marks comes back
  in the next poll. The unique key drops it (already stored), but the poller
  should skip messages it has already seen, rather than storing them again.

## 10. Filing processed messages (for example Outlook dated folders)

**The need.** Once Beacon has dealt with an email, it moves it out of the Inbox
into a folder by type and date, for example:

```
Incidents/2026/01-January
Incidents/2026/02-February
Requests/2026/01-January
Noise/2026/01-January
```

Other channels may have their own way (a Gmail label works like a folder), or
none (ServiceNow, an API).

**Shape.** Same split as marking: Beacon gives the outcome, and the channel
decides where it goes.

```python
class Channel:
    capabilities.can_file: bool
    def file(self, raw: RawMessage, outcome: Outcome) -> None: ...   # only if can_file
```

`Outcome` is the same Beacon value used for marking: the kind (incident,
request, linked, noise, needs a look, failed), ticket number and service.
Marking and filing run together in one task, `SettleMessage`, which runs after
the outcome is recorded: mark first, then move.

**Folder paths come from a template in the channel's YAML**, so either layout
you described works without code changes:

```yaml
channels:
  - id: outlook-support
    kind: graph-mail
    filing:
      date_from: received          # received | processed
      time_zone: Europe/London
      folders:
        incident:     "Incidents/{yyyy}/{mm}-{Month}"    # Incidents/2026/01-January
        request:      "Requests/{yyyy}/{mm}-{Month}"
        linked:       "Incidents/{yyyy}/{mm}-{Month}"    # replies go with their ticket type
        noise:        "Noise/{yyyy}/{mm}-{Month}"
        needs_a_look: null                               # null = leave in the Inbox
        failed:       null                               # null = leave in the Inbox
      # alternative layout: "{yyyy}/{mm}-{Month}/Incidents"
```

**Rules:**

1. **Move only after the outcome is saved.** A crash before that leaves the
   email in the Inbox, where it is processed again (the unique key stops a
   second ticket). With this rule **the Inbox becomes the list of emails
   Beacon hasn't finished**, which people can see at a glance.
2. **Missing folders are created on first use** (2027 gets created on 1
   January). Beacon stores folder IDs in its database after the first lookup.
   If two tasks try to create the same folder at once, the loser looks it up
   instead of failing.
3. **Safe to repeat.** If the message is already in the target folder, do
   nothing.
4. **Filing reflects Beacon's decision at the time.** If someone later changes
   an incident to a request in ServiceNow, Phase 1 doesn't move the email
   again (Phase 1 never acts after creating a ticket).
5. **The date is the received date in one stated time zone**, so an email
   received at 23:30 on 31 January doesn't land in February because of UTC.

**Things that break if they're missed:**

* **Graph message IDs change when an email moves.** Exchange gives a moved
  message a new `id`. Any stored Graph `id` (used for attachments and the
  "open original" link) then points nowhere. Fix: request **immutable IDs**
  from Graph (`Prefer: IdType="ImmutableId"`) on every call, so the ID
  survives moves. The unique key uses `internetMessageId`, which never
  changes.
* **The delta query watches one folder.** Graph's mail delta query works per
  folder. Polling the Inbox only is what we want: when Beacon moves an email
  out, the next delta reports it as removed from the Inbox, and the poller
  ignores that. It also fixes the "marked email comes back on the next poll"
  issue from section 9, because filed emails are no longer in the Inbox.
* **A person moves an email before Beacon finishes.** Then the email has left
  the Inbox before it was processed. The raw message is already stored, so
  processing continues, and filing finds the email wherever it is (immutable
  ID) and moves it. If someone moves an email before the poller even sees it,
  Beacon never sees it. That's expected: people can always take an email out of
  Beacon's hands this way.
* **Permission.** Moving and creating folders need `Mail.ReadWrite`, the same
  grant as marking. One request covers both.
* **Mailbox size.** Filed mail stays in the mailbox. Exchange mailbox limits
  and any retention or archive policy on the support mailbox apply as before.

## 11. Decided: who does what, step by step (2026-12-16)

**Author decisions:**

* An email that **needs a person** (for example, no service matched) stays in
  the **Inbox**. It gets the category `Beacon: Needs a person`, plus
  `Beacon: <ticket number>` if a ticket was created.
* An email that **failed** (for example, ServiceNow was down and all retries
  ran out) stays in the **Inbox** with the category `Beacon: Error`.
* Everything else is filed into its dated folder after processing.
* **All of these rules live inside the channel** (here, the Outlook channel).
  The queue knows nothing about email.

**The queue task holds only an ID.** The task payload is
`{"message": <Beacon's stored message id>}`. The worker loads the stored raw
message and calls the channel's functions at fixed points:

```
ProcessMessage task (payload: message id only)
│
├─ 1. channel.before_process(raw)  -> Message | Noise
│       Outlook: noise rules, thread key, clean body, external check
│
├─ 2. Beacon core (only if Message): thread claim, service match,
│       AI type, create ticket  -> Outcome
│       (Noise also produces an Outcome: kind = noise)
│
├─ 3. save the Outcome, and queue SettleMessage (same transaction)
│
└─ if all retries run out:
      save Outcome(kind = failed, error), and queue SettleMessage

SettleMessage task (payload: message id only)
└─ channel.after_process(raw, outcome)
        Outlook: add categories, then move to the folder for that outcome,
        or leave in the Inbox (needs a person, failed)
```

So the channel interface's processing functions are:

| Function | When the worker calls it | Outlook does |
| --- | --- | --- |
| `before_process(raw) -> Message \| Noise` | Start of `ProcessMessage` | Noise rules, thread key, cleaning, external check (this is `prepare()` from section 3, renamed) |
| `after_process(raw, outcome)` | `SettleMessage`, after any outcome, including failed | Categories, then move to the dated folder or leave in the Inbox (this replaces `mark()` and `file()` from sections 9 and 10) |

A channel with nothing to do after processing (an API, or ServiceNow in
Phase 1) leaves `after_process` empty.

**One rule this adds.** If a failed email is later retried and succeeds (an
admin retries it from the failed list), `after_process` runs again with the
new outcome. It must **replace Beacon's own earlier categories** (those
starting with `Beacon:`, such as `Beacon: Error`) while keeping everyone
else's, and then file the email as normal.

**Not covered in Phase 1:** emails left in the Inbox (needs a person) stay
there until a person moves them. Beacon doesn't come back to them.

## 12. Decided: processing stages and channel hooks (2026-12-16)

*Superseded by section 15: method names have changed. Kept for history.*

*This replaces the two-function table in section 11. The author asked for named
stages, with the channel able to act at each one (mark, move, anything else),
and left the naming to this design.*

### Naming

The names follow Laravel's queue events (`JobProcessing`, `JobProcessed`,
`JobReleasedAfterException`, `JobFailed`), in Beacon's words. Hooks that only
react to a stage start with `on_`. The one hook that changes the message is
called `prepare`.

### The stages of one message

```
            ┌──────────────────── ProcessMessage task ──────────────────────┐
received → │ processing → prepare → (core: thread, service, type, ticket)  │ → processed
            │      │                                                         │
            │      └── an attempt fails, retries left ──► retrying ──┐     │
            │                                   (back to processing) ◄─┘     │
            │      └── an attempt fails, no retries left ──────────────────►│ → failed
            └────────────────────────────────────────────────────────────────┘
                                          │
                     SettleMessage task ──┴── calls on_processed or on_failed
```

| Stage | Hook the worker calls | Runs in | What Outlook does (example) | Default if the channel doesn't override |
| --- | --- | --- | --- | --- |
| **processing**: a worker has picked the message up | `on_processing(ctx)` | `ProcessMessage`, at the start of every attempt | Nothing in Phase 1. Could add `Beacon: Processing`. | Do nothing |
| **prepare**: turn the raw message into something core understands | `prepare(ctx) -> Message \| Noise` | `ProcessMessage`, after `on_processing` | Noise rules, thread key, clean the body, external check | **Required**, no default |
| *(core)*: thread claim, service match, incident or request, ticket | *(no hook, Beacon's own steps)* | `ProcessMessage` | – | – |
| **retrying**: this attempt failed and another will follow | `on_retrying(ctx, error, attempt, next_try_at)` | `ProcessMessage`, in its error handling | Nothing in Phase 1. Could tag `Beacon: Retrying`. | Do nothing |
| **processed**: there is an outcome (ticket, linked, noise, needs a person) | `on_processed(ctx, outcome)` | **`SettleMessage`** | Tags, then move to the dated folder, or leave in the Inbox (needs a person) | Do nothing |
| **failed**: no retries left | `on_failed(ctx, error)` | **`SettleMessage`** | Tag `Beacon: Error`, leave in the Inbox | Do nothing |

`ctx` (a `StageContext`) gives the hook what it needs and nothing else: the
stored raw message, the channel's settings, the outcome so far (ticket number,
service, type), and a logger. **Hooks can't touch Beacon's database or the
queue directly.** They act only on their own channel (Graph for Outlook).

### Why `on_processed` and `on_failed` run in their own task

If moving the email failed *inside* `ProcessMessage`, the retry would run the
whole message again, including the AI call and the ServiceNow lookup, just to
retry a folder move. Instead, `ProcessMessage` saves the outcome and queues
`SettleMessage` in the same transaction. `SettleMessage` has its own retries.
A Graph failure while filing then only retries the filing.

### Rules for every hook

1. **Safe to run twice.** Any hook can run again after a crash or retry. Adding
   a tag that's already there, or moving a message that's already in the right
   folder, must do nothing.
2. **A hook can't change the outcome.** A ticket that was created stays created
   even if tagging fails.
3. **`on_processing` and `on_retrying` are best effort.** If they fail, Beacon
   logs it and carries on. Showing "processing" in Outlook is never worth
   blocking the message.
4. **`on_processed` and `on_failed` must succeed eventually.** They retry in
   `SettleMessage`, and if they still fail they go to the failed-tasks list
   like any other task, so the person sees "processed, but filing failed".
5. **Beacon's own tags replace each other.** Each `on_processed` or `on_failed`
   removes earlier tags starting with `Beacon:` and keeps everyone else's
   (section 11).

### The Python shape

```python
class Channel:
    # identity, capabilities, validate_settings, check_health,
    # fetch_attachment, link_to_original  (sections 3-5)

    def prepare(self, ctx: StageContext) -> Message | Noise: ...      # required

    def on_processing(self, ctx: StageContext) -> None: pass
    def on_retrying(self, ctx: StageContext, error: Exception,
                    attempt: int, next_try_at: datetime) -> None: pass
    def on_processed(self, ctx: StageContext, outcome: Outcome) -> None: pass
    def on_failed(self, ctx: StageContext, error: Exception) -> None: pass

class OutlookChannel(PolledChannel):
    def prepare(self, ctx): ...          # noise, thread, clean, external check
    def on_processed(self, ctx, outcome): ...   # tags, then folder from YAML
    def on_failed(self, ctx, error): ...        # tag "Beacon: Error", stay in Inbox
```

`mark()` and `file()` from sections 9 and 10 become private helpers inside the
Outlook channel. They're no longer part of the shared interface, because
"mark" and "file" are Outlook ideas, not Beacon ideas.

## 13. Where the email data comes from, and how tasks are named (2026-12-16)

### Graph is read once per email, at poll time

* The poller reads each new email **once** from Graph, including body,
  headers, recipients and attachment list, and stores it in Beacon's
  `messages` table as the `RawMessage`. Graph's delta query may not return
  everything needed (for example the full internet headers), so the poller
  fetches each new message in full before storing it *(check which fields
  delta returns)*.
* Tasks carry **Beacon's** message ID (`{"message": 5001}`), not Outlook's.
  `message.process` and `message.settle` load the email from Postgres. They
  never read it from Graph again.
* Graph is called again only to **act**:
  * `message.settle` → `on_processed` / `on_failed`: set categories (one
    PATCH) and move (one POST), using the stored immutable Graph ID. No GET.
  * Copying attachments to the ticket: `fetch_attachment` reads the attachment
    content once, when it's needed.

So one email costs: 1 read (poll) + attachment reads (if any) + 1–2 writes
(settle).

### Task names: `<area>.<action>`, the same for every channel

| Task name | Python class | Payload | Does |
| --- | --- | --- | --- |
| `message.process` | `ProcessMessage` | `{"message": 5001}` | `on_processing`, `prepare`, core (thread, service, type, ticket), save outcome, queue `message.settle` |
| `message.settle` | `SettleMessage` | `{"message": 5001}` | `on_processed` or `on_failed` |
| `services.sync` | `SyncServices` | `{"source": "servicenow-cmdb"}` | Nightly service sync |
| *(later)* `message.follow_up` | `FollowUpMessage` | `{"case": …}` | Follow-up reminders |

* The task name says **what** is done, not **which channel**. There is no
  `outlook.process_message`, because that would mean copying the same task for
  every channel.
* **Which channel** comes from the message: message 5001 belongs to
  `outlook-support`, and the worker loads that channel and calls its hooks.
* **To make the channel visible** on screens and in logs without opening the
  message, each task row also stores a small `labels` field, filled by
  `dispatch()`:

  ```
  queue_tasks
   id   task_name        payload            labels
   101  message.process  {"message": 5001}  {"channel": "outlook-support"}
   102  message.settle   {"message": 5001}  {"channel": "outlook-support", "outcome": "incident"}
   301  services.sync    {}                 {"source": "servicenow-cmdb"}
  ```

  Labels are for filtering and display only ("show me failed tasks for
  `outlook-support`"). The worker never makes decisions from them.
* Logs and the queue health screen show a readable line, built by each task
  class: `message.process #5001 · outlook-support · "Payroll portal shows
  error 500"`.

## 14. Proposal: every task has its own lifecycle (replaces section 12's hook layout)

*Superseded by section 15: method names have changed. Kept for history.*

*The author found section 12 confusing: `message.process` called only
`on_processing`, while `message.settle` called `on_processed` and `on_failed`.
They asked for each task to have its own complete lifecycle.*

### Layer 1: every task has the same five steps (queue level)

This is Laravel's job shape (`handle()`, `failed()`, plus the processing,
processed and retrying events), made into methods on Beacon's `Task` base
class:

| Step | When | Default |
| --- | --- | --- |
| `before(ctx)` | Start of every attempt | nothing |
| `handle(ctx)` | The work | **required** |
| `after(ctx, result)` | `handle` succeeded | nothing |
| `retrying(ctx, error, attempt, next_try_at)` | `handle` failed, retries left | nothing |
| `failed(ctx, error)` | `handle` failed, no retries left | nothing |

Every task (message tasks, `services.sync`, later ones) follows these five
steps. The worker calls them; the task decides what each does.

### Layer 2: each message task calls the channel inside its own steps

**`process` task** (work: understand the message and create the ticket)

| Step | What it does | Channel hook it calls |
| --- | --- | --- |
| `before` | – | `channel.before_process(ctx)` |
| `handle` | prepare, then core: thread, service, type, ticket | `channel.prepare(ctx) -> Message \| Noise` |
| `after` | save the outcome, queue the `settle` task (one transaction) | – |
| `retrying` | – | `channel.on_process_retrying(ctx, error)` |
| `failed` | save outcome = failed, queue the `settle` task (one transaction) | – |

**`settle` task** (work: show the outcome in the channel)

| Step | What it does | Channel hook it calls |
| --- | --- | --- |
| `before` | – | – |
| `handle` | apply the outcome, whatever it is (incident, request, noise, needs a person, **failed**) | `channel.settle(ctx, outcome)` |
| `after` | – | – |
| `retrying` | – | – |
| `failed` | appears on the failed-tasks list: "outcome saved, settling failed" | – |

### What changes from section 12

* `on_processed` and `on_failed` become **one** channel hook, `settle(ctx,
  outcome)`. "Failed" is just one more kind of outcome, so the Outlook channel
  handles all outcomes in one place: tag and move for tickets and noise, tag
  and keep in the Inbox for "needs a person" and "failed".
* `on_processing` is renamed `before_process`, and `on_retrying` is renamed
  `on_process_retrying`, so each name says which task it belongs to.
* The channel interface is now: `prepare` (required), `settle` (required for
  channels that can show outcomes, otherwise does nothing),
  `before_process` and `on_process_retrying` (optional).

## 15. Decided: final class shapes, with one example (2026-12-18)

This section replaces the names in sections 12 and 14. The code in
`sketches/lifecycle_sketch.py` matches it.

### The rule behind the names

There are two kinds of class, and each uses one naming style:

* **`Task` is the framework.** Only the framework has lifecycle hooks
  ("something happened"). They use Celery's names, which most Python
  developers already know.
* **`Channel` and `ServiceSource` are adapters.** An adapter only has verbs
  ("do this"). This is the usual rule for adapter interfaces in
  "ports and adapters" designs: Airbyte connectors have `check`, `discover`,
  `read`; queue clients have `receive`, `ack`.

So the Channel no longer has `on_process_start` or `on_process_retry`. Those
were task events. The task hooks now call one channel verb instead.

### `Task` (framework): lifecycle hooks

| Hook | When the worker calls it | Required? |
| --- | --- | --- |
| `on_start(ctx)` | Start of every attempt | No (best effort) |
| `run(ctx)` | The work | **Yes** |
| `on_success(ctx, result)` | `run` finished without an error | No |
| `on_retry(ctx, error, next_try_at)` | `run` failed, attempts left | No (best effort) |
| `on_failure(ctx, error)` | `run` failed, no attempts left | No |
| `on_finish(ctx)` | At the very end, after success or failure | No |

### `Channel` (adapter): verbs only

| Method | What it does | Required? |
| --- | --- | --- |
| `check()` | Tests the connection and permissions. Used by the CLI and the health screen. | Yes |
| `normalize(raw) -> Message \| Noise` | Applies the channel's own rules: noise, thread key, clean-up, external check. **No AI.** | Yes |
| `update_status(raw, status, outcome=None)` | Shows where the message is, inside the channel. `status` is `processing`, `retrying` or `finished`. `outcome` is given only with `finished`. | No: does nothing by default |
| `fetch(cursor)` | `PolledChannel` only: everything new since the cursor | Yes, for polled channels |

The `PushedChannel` verbs (`authenticate`, `parse`, `respond`) are unchanged
from section 5.

`ServiceSource` follows the same rule: `check()` and `fetch_all()`, no hooks.

Renamed from earlier sections:

| Old | New |
| --- | --- |
| `prepare` | `normalize` |
| `on_process_start` / `before_process` | `update_status(raw, "processing")` |
| `on_process_retry` / `on_process_retrying` | `update_status(raw, "retrying")` |
| `settle(raw, outcome)` | `update_status(raw, "finished", outcome)` |

### One AI call per email

Email clean-up stays in Python. The AI is called **once**, after the service
is matched, and returns three things:

* `kind`: incident or request (unsure means incident);
* `short_description`: the ticket title;
* `summary`: the user's problem, without signatures or old replies.

The ticket gets the AI title and summary, **with the original email text
below them**, so a person can always check what the user actually wrote.

Why not a second AI call to clean the email first:

* Service matching looks for exact URLs, server names and service names. If
  the AI rewrote or dropped one, the match would fail, and AI would decide the
  service without anyone noticing.
* Noise rules and the external-address check must read the original email,
  never an AI-edited one.
* The email body is untrusted text. One AI call is one place to defend
  against instructions hidden in an email.
* If Foundry is slow or down, noise filtering and service matching keep
  working, because they don't need it.

### Example: Aisha's email, from Inbox to folder

Aisha writes to the support mailbox:

> **Subject:** PayPortal error
> Hi team, https://payportal.corp.com/login gives error 500 since 9am.
> Thanks, Aisha
> *(signature, then a quoted older email)*

**1. The poller reads it.** `OutlookChannel.fetch(cursor)` returns the email.
Beacon stores it as message 5001 and adds one row to the queue:
`channel.message.process` with payload `{"message": 5001}`. The poller is done.

**2. A worker picks up the task.** The worker calls the task's hooks in order.

| Step | Code | What happens in Outlook / ServiceNow |
| --- | --- | --- |
| `on_start` | `channel.update_status(raw, "processing")` | Email tagged **Beacon: Processing** |
| `run` | `channel.normalize(raw)` | Not noise. Python cuts the signature and the quoted email. Thread key = Outlook conversation ID. No external address. |
| `run` | Beacon core: claim thread, `match_service` | The URL `payportal.corp.com` matches the **PayPortal** service. No AI used. |
| `run` | `ai_triage(msg, service)` | The one AI call returns: incident; "PayPortal login returns error 500 since 9am"; a two-line summary |
| `run` | `create_ticket(...)` | **INC0012345** created, assigned to PayPortal's support group, CI = PayPortal. Description = summary + Aisha's original text |
| `on_success` | Save the outcome and queue `channel.message.settle`, in one transaction | – |

**3. A worker picks up the settle task.**

| Step | Code | What happens in Outlook |
| --- | --- | --- |
| `run` | `channel.update_status(raw, "finished", outcome)` | "Beacon: Processing" removed, **Beacon: INC0012345** added, email moved to `Incidents/2026/12-December` |

**If ServiceNow was down at step 2 (Raj's email instead):**

| Attempt | What happens |
| --- | --- |
| 1 fails | `on_retry` → `update_status(raw, "retrying")`: tagged **Beacon: Retrying**. Tried again in 10 seconds. |
| 2–4 fail | Same, with longer waits: 1 min, 5 min, 15 min |
| 5 fails | `on_failure` saves outcome = failed and queues the settle task |
| Settle | `update_status(raw, "finished", failed)`: tagged **Beacon: Error**, left in the Inbox for a person |

**A channel that can't show status** (for example an API other systems post
to) doesn't override `update_status`. Every call does nothing, and the same
tasks work unchanged.

