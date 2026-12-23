# Beacon: decisions

* **Author:** pjsaran
* **Updated:** 2026-12-23

What was decided and why. Numbers are the original ones, so older notes and commits still make sense.
The full discussion is in git history (commit `0621870` and earlier, `concepts_brief.md`).

**Status:** *Active* applies now. *Later* is agreed for a later phase. *Replaced* no longer applies.

## 1. Decision list

| # | Decision | Status |
|---|---|---|
| 1 | The AI never changes applications or infrastructure. | Active |
| 2 | No automatic reply when any external address is present. | Later |
| 3 | The service is identified by configured identifiers, not AI. No match or several go to a person. | Active |
| 4 | Knowledge is fetched only after one service is identified. | Later |
| 5 | Approval mode and auto mode are set per service, under a global switch. | Later |
| 6 | Knowledge learned from tickets is used only after a person approves it. | Later |
| 7 | A nightly job finds changed and deleted knowledge pages. | Later |
| 8 | Noise is dropped by fixed rules. | Active |
| 9 | About 100 real emails a day out of 200 to 300. The design target is now 1,000 messages a day (2026-12-18). | Active |
| 10 | Beacon owns the mailbox. ServiceNow does not read it. | Active |
| 11 | Moderators set the answer threshold per service. | Later |
| 12 | No study of past emails first. Build, run, and adjust from the record. | Active |
| 13 | Every real user email gets its own ticket. Replies get none; updating the thread's ticket is replaced by 39 for Phase 1. | Active, amended |
| 14 | Possible duplicates are found by a fixed rule and confirmed by a person. | Later |
| 15 | One ticket per user, as a setting that is on by default. | Later |
| 16 | A ticket is resolved only when the user confirms, or after follow-ups and an agent's approval. | Later |
| 17 | Beacon has its own web app with Okta sign-in and four roles. | Active |
| 18 | Apps synced from the CMDB with admin filters. | Replaced by 30 |
| 19 | Moderators map services to Confluence or SharePoint pages. | Later |
| 20 | The AI answers from approved, AI-readable rewrites of those pages. | Later |
| 21 | Stale knowledge stays in use until a moderator acts. | Later |
| 22 | One Postgres database holds everything. The pgvector part is replaced by 32. | Active, amended |
| 23 | ServiceNow's own emails to users stay on. A ticket resolved there is accepted. | Active |
| 24 | Beacon keeps its own workflow state; ServiceNow keeps ticket state. | Active |
| 25 | One ServiceNow API account does all writes. Licence not confirmed. | Active |
| 26 | Agents reply from Beacon; attachments are copied to the ticket. | Later |
| 27 | All background work runs through a Postgres-backed queue. The engine is now 35. | Active, amended |
| 28 | Unapproved and flagged knowledge may drive automatic answers. Risk accepted. | Later |
| 29 | Tickets raised in ServiceNow become a second source of work. | Later |
| 30 | Services module: synced only, risky changes held, settings in YAML, never deleted. See section 2. | Active |
| 31 | Python with FastAPI. Say "task", not "job". Beacon's own queue engine and thread claim table are replaced by 35 and 39. | Active, amended |
| 32 | One AWS EC2 instance, Postgres on Amazon RDS, no pgvector and no embeddings. | Active |
| 33 | Every source of messages is a channel. Outlook is polled, tagged and filed into dated folders. The separate settle task is replaced by 35. | Active, amended |
| 34 | One AI call per email. Email clean-up stays in Python. The class naming is replaced by 38. | Active, amended |
| 35 | DBOS Transact runs queues, workflows, retries and schedules, without Conductor. | Active |
| 36 | Channels have `on_start`, `on_success` and other hooks. Only the name `PulledChannel` remains. | Replaced by 38 |
| 37 | Each channel names its own workflow and has its own queues. Workers are listed in YAML with fixed names. Phase 1 runs one. | Active |
| 38 | A channel class only talks to its system. Everything Beacon decides is in the workflow. | Active |
| 39 | Four fixes: replies, handled messages, stuck messages, ticket key. See section 3. | Active |

**Run ID.** Decision 35 used `message:<channel>:<id>` as the workflow ID. The design now uses
`msg:<raw_id>`, and the ticket key identifies the message to ServiceNow.

## 2. Why: services (decision 30)

| Choice | Reason |
|---|---|
| Called "service" | "App" is too narrow, and "catalog item" already means something in ServiceNow. |
| Synced only, never by hand or CSV | The source stays the one place services are defined. A wrong record is fixed in the CMDB. |
| Settings in YAML, no admin page, no live reload | Git gives review and history. |
| Change rules configurable, not fixed in code | Only a few senior developers change them, and they are tested in a lower environment first. |
| No preview on the pull request | CI can't get ServiceNow or production access. The held first sync shows the same list. |
| No "last good settings" copy | Production would run settings that git doesn't show. |
| No "Route to" override | The CMDB stays the only source of routing. |
| No manual retire | Beacon would disagree with the source. Removing identifiers does the job. |
| Support-group changes held; other changes not | Holding everything leads to approving without looking. |
| Removal raised on the first missing run | A failed or partial fetch is already treated as a failed run. |
| Alerts as a banner only | Email and Teams need permissions that are hard to get. |

## 3. Why: engine and message handling

| Choice | Reason |
|---|---|
| Python, not Rust | The team knows Python, and Microsoft has official Python packages for Graph and Foundry. |
| DBOS | It covers the queue, saved steps, retries and per-conversation limits, needs no extra server, is MIT and is in Artifactory. |
| One workflow per message, not two tasks | Finished steps are saved, so a filing failure never repeats ticket creation. |
| A workflow per channel | Two mailboxes can need different handling, for example people and automated mail. |
| One message per conversation at a time | Two emails on one thread could otherwise both create a ticket. |
| `handled_at` in Beacon's own table | DBOS's rows get cleaned up, so they can't be the record of what is done. |
| Ticket key from the source message ID | A database counter can repeat after a restore and match the wrong ticket. |
| Replies left in the Inbox | Phase 1 never edits a ticket, and a new ticket per reply would be noise. |

If DBOS fails its Postgres tests, look at Absurd next, then at building our own engine. The designs
for our own queue and engine are in git history (`queue_design.md`, `workflow_engine.md`).

## 4. Rejected alternatives

| Alternative | Why not |
|---|---|
| Our own queue and workflow engine | DBOS does the same with far less code to write and maintain. |
| Procrastinate | Not in Artifactory. |
| Celery | Needs Redis or RabbitMQ. |
| PgQueuer | No limit per conversation. |
| Hatchet, Temporal | Need a separate server or a paid service. |
| pg_durable | Needs a Postgres extension that RDS is unlikely to allow. |
| Absurd | Younger, with features we need not confirmed. First fallback. |
| Laravel or Rails | Used as inspiration only. |
| pgvector and embeddings | The service is already known, so search adds cost and nothing else. |
| An AI call to clean each email | Matching needs the original text, and it doubles the cost. |
| The AI choosing the service | Can't be audited or repeated. |
| ServiceNow owning the mailbox | Rejected by the author: Beacon owns the mailbox. |
| Outlook push notifications only | They can be missed and need a public endpoint. |
| Approving answers inside ServiceNow | Agents should have one place to work. |
| Searching original pages instead of rewrites | Confluence pages are written for people, not AI. |
| Setting aside knowledge when its page changes | It would leave gaps in answers. |
| Resolving a ticket as soon as the AI answers | Only the user knows whether it is fixed. |
| Message broker, microservices, plugin system | Far more than this volume needs. |
