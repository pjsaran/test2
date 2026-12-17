# Beacon: How I Would Build It

* **Author:** pjsaran (architecture proposal written with Claude)
* **Date:** 2026-12-14
* **Inputs:** [concepts_brief.md](./concepts_brief.md) (decisions 1–29) and
  [design_draft.md](./design_draft.md)

This is one concrete design. It drops the review discussion and says how the
app would be put together. The aim is the most agent time saved for a small
team, with the least code to build and run.

---

## 1. Design rules

1. **Save agent time first.** The first release removes mailbox reading and
   ticket typing for every email. AI answers come next, and only where they
   save more time than they cost to check.
2. **Code decides when it can, AI only when it must.** These are plain code:
   noise filtering, app matching, recipient checks, thread linking, timers and
   ticket updates. The AI does four things only, each returning structured
   output: sort the request, draft an answer, read a reply, rewrite a page.
3. **One codebase, two kinds of process.** A web process (the UI and its API)
   and worker processes (they run tasks). Both use the same code and the same
   Postgres database. No microservices and no message broker.
4. **Everything is a task.** An email arriving, a ServiceNow write, a
   follow-up timer, a page sync and a rewrite are all rows in a Postgres task
   table. Workers pick them up. If a worker crashes, nothing is lost.
5. **Adapters at the edges.** The core speaks only Beacon's own vocabulary.
   Outlook, ServiceNow, Confluence and the CMDB are adapters behind small
   interfaces. Adding SharePoint or ServiceNow-ticket intake means one new
   adapter.

---

## 2. The big picture

```text
                ┌──────────────────────── Beacon (one codebase) ─────────────────────────┐
                │                                                                         │
 Outlook ──▶ [Intake adapter] ──▶  tasks  ──▶  WORKERS ───────────────────────────────┐  │
 (later:      poll / delta        (Postgres     1 ingest & normalise                   │  │
  ServiceNow,                      queue)       2 noise rules                          │  │
  Teams)                                        3 link to existing case                │  │
                                                4 match app (identifiers)              │  │
                                                5 create/update ticket ─▶ [Ticketing]──┼──┼─▶ ServiceNow
                                                6 acknowledge ─────────▶ [Intake]──────┼──┼─▶ user
                                                7 AI: sort request                     │  │
                                                8 search knowledge (pgvector+FTS)      │  │
                                                9 AI: draft answer                     │  │
                                               10 gates ─▶ auto-send OR triage queue   │  │
                                               11 wait for user / follow-up timers     │  │
                                               12 AI: read reply ─▶ resolve / reopen   │  │
                                                                                       │  │
 Confluence ─▶ [Knowledge adapter] ─▶ page sync task ─▶ AI rewrite task ─▶ knowledge   │  │
 (later SharePoint)                                                         items      │  │
 CMDB ──────▶ [Registry adapter] ──▶ app sync task ─▶ apps + suggested identifiers     │  │
                                                                                       │  │
                ┌─────────── WEB APP (Okta sign-in) ───────────┐                       │  │
 Agents ──────▶ │ Triage page · Case view · Reply box          │◀── reads/writes ──────┘  │
 Moderators ──▶ │ Knowledge page · Rewrite review · Flags       │      Postgres            │
 Admins ──────▶ │ Apps · Identifiers · Settings · Queues · Kill │                          │
 Readers ─────▶ │ Dashboards (read only)                        │                          │
                └───────────────────────────────────────────────┘                          │
                └─────────────────────────────────────────────────────────────────────────┘
                                         Foundry (AI calls) ◀── workers only
```

---

## 3. Beacon's vocabulary (the core never uses Outlook or ServiceNow words)

| Term | Meaning |
| --- | --- |
| **Intake item** | One message from a channel: an email now, a ServiceNow ticket or Teams message later. Stores the channel's unique ID (for email, the internet message ID). |
| **Case** | Beacon's unit of work. It has one ticket and collects every intake item in the conversation. Holds Beacon's workflow state. |
| **App** | An application from the registry, with identifiers, settings and knowledge. |
| **Identifier** | Something that points to an app: URL host, server name, app name, keyword, error-code pattern. Has a type, a weight and a "weak" flag. |
| **Knowledge item** | One rewritten piece of knowledge: symptom, cause, fix steps, warnings, user-safe or support-only. Points to its source page and version. |
| **Draft** | An AI answer for a case, with citations, check results and a score. |
| **Decision** | One logged step of what Beacon did to a case and why. Agents see this list on the case page. |
| **Task** | One unit of work in the queue. |

---

## 4. How one email flows

Each step is a task. A step finishes by queueing the next step. That keeps
every step small, retryable and visible on the admin queue page.

1. **Ingest.** The Outlook adapter polls the mailbox with Graph delta queries
   every minute. It stores each new message as an intake item, keyed on the
   internet message ID, so the same email can't be stored twice. Attachments
   are saved for copying to the ticket.
2. **Normalise.** Strip quoted history, signatures and disclaimers to get the
   new text. Mark every participant as internal or external, using the
   tenant's own domain list. Drop the service's own mail and auto-replies
   (loop protection).
3. **Noise rules.** Sender and subject rules for health checks, monitoring,
   newsletters and out-of-office replies. A matching message is logged as
   ignored and goes no further.
4. **Link to a case.** Look for an existing case in this order:
   1. Beacon's ticket token in the subject;
   2. a ticket number in the subject that matches an open ticket;
   3. reply headers that match a message Beacon sent;
   4. the Outlook conversation ID.

   If one matches, the item joins that case. If none matches, a new case
   starts.
5. **Match the app.** Run the identifiers over the new text only. One app is a
   match. Zero or several apps go to the triage queue as "needs app". On an
   existing case, the case's app breaks ties.
6. **Ticket.** For a new case, create a ServiceNow incident with the caller,
   app, short description, Beacon's case link and the attachments. For an
   existing case, add a work note. Writes go through the outbox (section 6),
   so a retry never creates a second ticket.
7. **Acknowledge.** Reply in the same thread with the ticket number, unless an
   external participant is present.
8. **AI: sort the request.** One call returns `{category: self_fix | info |
   needs_person | new_request, language, multiple_issues: bool, summary}`.
   `needs_person`, `new_request`, another language and multiple issues all go
   to the triage queue with a reason.
9. **Search knowledge.** Use pgvector plus Postgres full-text search over the
   app's user-safe knowledge items only. The top 5 items go forward.
10. **AI: draft.** One call returns `{answer_text, steps[], each step cites a
    knowledge item id, confidence_notes}`.
11. **Gates.** Code checks these:
    * exactly one app;
    * every step cites an item;
    * no secret patterns;
    * links only from the allowlist;
    * no external recipients;
    * the kill switch is off;
    * no outage pause on the app;
    * the score is above the threshold.

    If the app is in auto mode and every gate passes, Beacon sends the answer.
    Otherwise the draft goes to the triage queue for an agent to send, edit or
    reject.
12. **Wait.** The case moves to "waiting for user", and the ticket goes On
    Hold. Follow-up tasks are queued for +24h, +48h and +72h.
13. **Reply arrives.** It joins the case through step 4. One AI call reads it
    as `fixed | not_fixed | unclear | new_issue`.
    * Fixed: resolve the ticket.
    * Not fixed or a new issue: back to the triage queue.
    * Unclear: back to the triage queue.

    Any reply cancels the pending follow-ups.
14. **No reply.** After the last follow-up, the case appears in the agents'
    daily "propose resolve" list. One click resolves the ticket.
15. **Changed in ServiceNow.** A reconcile task polls ServiceNow every 2
    minutes for Beacon tickets changed by anyone other than Beacon's API
    account. If such a ticket was resolved or closed, Beacon ends the case and
    cancels its timers.

---

## 5. Adapters

Each adapter kind is a small interface. Version 1 has one implementation of
each.

```text
IntakeChannel            (Outlook now; ServiceNow tickets, Teams later)
  fetch_new() -> [IntakeItem]
  send_reply(case, text, kind: ack|answer|followup|agent) -> message_id
  participants(item) -> [Participant{address, is_internal}]
  attachments(item) -> [File]

Ticketing                (ServiceNow)
  create(case, fields) -> ticket_ref
  add_note(ticket_ref, text, visible_to_user: bool)
  set_state(ticket_ref, state: in_progress|waiting|resolved, reason)
  attach(ticket_ref, file)
  changed_since(time) -> [TicketChange]
  link_parent(child_ref, parent_ref)

KnowledgeSource          (Confluence now; SharePoint later)
  list_pages(root_ref, include_children) -> [PageRef{id, title, version, parent}]
  fetch(page_ref) -> {html_or_text, version, last_modified, visible: bool}

AppRegistry              (CMDB)
  list_apps(filter) -> [AppRecord{key, name, owner, support_group, hosts[], urls[]}]

Notifier                 (Teams or email to a group)
  notify(group, message, link)
```

The "reply goes back the same way it came" rule from decision 29 sits in
`IntakeChannel.send_reply`:

* For Outlook it sends an email.
* For a future ServiceNow intake it adds a comment the user can see.

The core does not know which.

---

## 6. Task queue and outbox (in Postgres)

* **One `task` table:** id, queue name, kind, payload, unique key, run-after
  time, attempts, status, lease-until, last error, case id.
* **Workers claim tasks** with `SELECT … FOR UPDATE SKIP LOCKED`, which takes
  a row and skips rows other workers already hold. A crashed worker's lease
  runs out and the task becomes free again.
* **One task at a time per case.** A worker takes a short lock on the case
  row, so a reply and a follow-up for the same ticket never run together.
* **Queues and their worker counts:**
  * `intake`: 2 workers;
  * `outbound`: 1 worker, rate-limited;
  * `ai_live`: 2 workers;
  * `ai_batch` (rewrites, embeddings): 1 worker, with its own Foundry
    deployment;
  * `sync`: 1 worker;
  * `timers`: 1 worker.

  Batch work can never starve live email.
* **Outbox.** Every outside change (send an email, write to ServiceNow) is
  first saved as an outbox row with a unique key, then carried out by the
  `outbound` worker. The worker looks for an existing result before acting.
  That is what stops duplicate tickets and duplicate emails after a crash.
* **Failures.** Retries back off exponentially. After 5 failures the task
  moves to "dead". Dead tasks are listed on the admin page with a Retry
  button.
* **Downtime catch-up.** When overdue follow-ups pile up, only the latest one
  per case is sent.
* **Library:** use an existing Postgres job library rather than writing one
  (see section 10).

---

## 7. Data model (main tables)

| Table | Holds |
| --- | --- |
| `app` | registry key, name, owner, support group, audience (internal / external / both), mode (shadow / approval / auto), settings overrides |
| `identifier` | app, type, value, weight, weak flag, source (cmdb / admin), active |
| `intake_item` | channel, channel unique id, case, sender, participants, subject, new text, raw reference, received at |
| `case` | ticket ref, app, state, last ServiceNow state, follow-up count, external flag, outage parent |
| `decision` | case, step, outcome, reason, rule or model version, time |
| `draft` | case, text, citations, check results, score, outcome (sent / edited / rejected), reason, agent |
| `source_page` | app, source, page id, include-children flag, excluded flag, last version, status (ok / changed / deleted / hidden) |
| `knowledge_item` | app, source page and version, fields (symptom, cause, steps, warnings), user_safe, status (proposed / approved / flagged / removed), embedding, embedding model |
| `task` / `outbox` | as in section 6 |
| `setting` | scope (global / preset / app), key, value, owner, reason, version |
| `audit` | who did what in the web app |

---

## 8. Where the AI is used

There are exactly four AI calls, each with a fixed JSON output, a versioned
prompt and a pinned model deployment.

| Call | When | Output | If it fails |
| --- | --- | --- | --- |
| Sort request | every new case with one app | category, language, multi-issue, summary | triage queue |
| Draft answer | category is self-fix or info | answer, steps, citations | triage queue |
| Read reply | reply on a waiting case | fixed / not fixed / unclear / new issue | triage queue |
| Rewrite page | moderator asks, or a source page changed | knowledge items with source quotes | page flagged |

Two more rules:

* The email body is passed as data, never as instructions.
* The model has no tools. Code builds every email and every recipient list.

---

## 9. The web app

Sign-in is Okta (OIDC). Each Okta group maps to a role.

| Page | Who | What it does |
| --- | --- | --- |
| **Triage** | Agent | One queue of everything that needs a person: needs app, needs person, draft to approve, unclear reply, possible outage, propose resolve. Each row shows the reason and how long it has waited. Filter by app and group. |
| **Case** | Agent | The conversation, Beacon's decisions, the draft next to its cited knowledge, a reply box, and buttons: send, edit and send, reject with reason, take over, change app, link to outage, resolve. |
| **Knowledge** | Moderator | Per app: mapped pages (with child pages and exclusions), rewrite status, a side-by-side review of each rewrite against its source, and flags for changed, deleted or hidden pages, with their age. |
| **Apps** | Admin | Registry, CMDB sync and filter, identifiers with a "test against last 30 days of mail" button, mode and settings per app, with the effective settings shown. |
| **Operations** | Admin | Queues, dead tasks, kill switch (3 levels), noise rules, dashboards. |
| **Dashboards** | Everyone | Volume, match accuracy, draft outcomes per app, time to first useful answer, waiting cases, reopens. |

---

## 10. Technology choice (proposal)

| Part | Choice | Why |
| --- | --- | --- |
| Language | **Python 3.12** | Microsoft Graph, Azure, Foundry/OpenAI and Okta all have maintained Python SDKs. It is a common choice for AI work, and one language covers web and workers. |
| Web API | FastAPI | Typed, small, OpenAPI out of the box. |
| UI | React (Vite) with a component library, or server-rendered pages with HTMX if the team has no front-end developer | The triage page needs live lists and side-by-side views. |
| Database | Azure Database for PostgreSQL with `pgvector` | One store for data, queue, search and audit. |
| Queue | Procrastinate (a Postgres-backed job library for Python) | Leases, retries, scheduled tasks and locks are already built. |
| AI | Microsoft Foundry: one deployment for live calls, a second for batch work | Batch work can't use up live quota. |
| Hosting | Azure Container Apps (one web app, one worker app, scaled separately) | Fits the Microsoft estate. Graph and Foundry are reached through managed identity. |
| Secrets | Azure Key Vault | |
| Logs and traces | OpenTelemetry to Application Insights | One trace ID per case, from email to ticket to reply. |

If the team already has a stronger language (C#/.NET, for example), use that.
The design does not depend on Python.

---

## 11. Time saved for the agent

| Today, per email | With slice 1 (no AI) | With AI drafts | With auto mode |
| --- | --- | --- | --- |
| read the mailbox, decide if real, find the app, type the ticket, reply with the number, research, answer | open the triage item (already ticketed, app found, acknowledged), research, answer from the reply box | open the item, check the draft against its cited source, send | nothing, for routine questions on proven apps |

---

## 12. Build order

The order is the same as the build path in the brief.

1. **Triage without AI:** steps 1–7, the triage and case pages, Okta, the kill
   switch. Two weeks in shadow mode, then live.
2. **AI drafts, people send:** steps 8–11 in approval mode, with knowledge and
   rewrites for the 10 busiest apps.
3. **Waiting and follow-ups:** steps 12–15.
4. **Auto mode** for apps with a proven record.
5. **Widen:** more apps, scheduled CMDB sync, learning loop, SharePoint,
   ServiceNow-ticket intake, Teams.

Start the access requests on day one: Graph mailbox access, the Okta app, the
ServiceNow API account, Foundry quota, and the licence question.
