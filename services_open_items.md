# Services module: open items to decide

* **Author:** pjsaran
* **Date:** 2026-12-16
* **Context:** These are the items from the third Goldfish review that are still
  open after your decisions on S1–S6, A1, A2, A3 and A6 (recorded as decision
  30 in `concepts_brief.md`). Each item explains the problem, the choices, what
  each choice costs, and the default I would record. Write your answer on the
  **Your decision** line, or tell me in chat.

How to read this:

* **Sync run** means one execution of the nightly job. It fetches all service
  records from the source, compares them with Beacon's stored services, and
  applies or holds the differences.
* **Held** means waiting in the admin's list for approve or reject.
* **Source** means ServiceNow CMDB today, or any system later through the
  `ServiceSource` adapter.

---

## Part 1. Alternatives that change your earlier decisions

### A4. Should support-group changes be applied automatically when the new group is valid?

**The problem.** Your YAML rule holds support-group changes for an admin.
While a change waits, every new ticket for that service goes to the **old**
group. If the old team was disbanded or the service moved teams, those
tickets land with the wrong people and have to be reassigned by hand. The
longer the admin takes, the more tickets go wrong. On a short-staffed team,
a held change can easily wait several days.

**Choice 1: keep holding (current design).** A person checks every routing
change before it takes effect.
* Good: a wrong CMDB edit (someone picks the wrong group by mistake) never
  reaches routing unseen.
* Cost: routing lags behind the CMDB until an admin acts.

**Choice 2: apply automatically if the new group exists and is active in
ServiceNow; hold only if the new group is empty or invalid.**
* Good: routing follows the CMDB the same night. Admins only see the broken
  cases.
* Cost: a valid but wrong group (a typo that happens to pick another real
  team) goes live without a person seeing it. The change log still records
  it.

**Note.** Because the rules are in YAML (your A3 decision), this is just a
setting value: `support_group: hold` or `support_group: apply`. The question is
only which value ships as the default.

**My default:** keep `hold`, and add an age alert so a held routing change
older than 1 working day raises an alert.

**Your decision:** Keep `hold`. Alert when a held routing change is older than 1 working day. (Answered 2026-12-16.)

---

### A5. Is the "Pause service sync" switch a new control, or the existing queue pause?

**The problem.** Decision 27 already gives every queue a pause button (for
example, pause the batch queue). The service sync runs as a task on the batch
queue. A separate "pause service sync" switch would be a second way to stop
the same thing. Admins then have to know which switch is on and why sync is not
running.

**Choice 1: separate switch for service sync only.**
* Good: you can stop service sync without stopping other batch work (later:
  knowledge rewrites, page sync).
* Cost: one more control and one more state to show and test.

**Choice 2: reuse the queue pause.**
* Good: nothing new to build.
* Cost: pausing the batch queue stops **all** batch work, not just service
  sync. In Phase 1 the only batch work is service sync, so today there is no
  difference. Later there will be.

**Choice 3: give service sync its own queue**, and use that queue's pause.
* Good: a separate pause with no new kind of control.
* Cost: one more queue to configure.

**What "paused" means, whichever you pick:** scheduled runs stop. Admins can
still approve or reject held changes already in the list.

**My default:** Choice 3. Service sync gets its own queue, paused with the
standard queue pause.

**Your decision:** Needs more detail first. See **Follow-up 1: queue design** at the end.

---

### A7. Should an admin be able to retire a service by hand ("Retire now")?

**The problem.** Under your decision, a service is retired only when the
source says so (it is marked inactive, deleted, or leaves the filter), and the
removal is approved. Imagine a service that has a bad identifier and is
catching mail meant for other services. Today the fix is: correct or remove
the identifier in Beacon. Retiring the whole service is not possible until
the CMDB changes.

**Choice 1: no manual retire (current design).**
* Good: the source stays the only truth about which services exist. Beacon
  never disagrees with the CMDB about a service's existence.
* Cost: none in practice, because the real fix for misrouting is to edit or
  remove the bad identifier, which admins can already do.

**Choice 2: allow "Retire now".**
* Good: a quick way to stop a service matching anything.
* Cost: Beacon and the source now disagree. On the next sync the source still
  shows the service as active, so Beacon must remember "retired by hand" and
  not raise it again, which is one more state.

**My default:** Choice 1, no manual retire. To stop a service matching,
remove its identifiers.

**Your decision:** No manual retire.

---

### A8. Should the first sync be run by hand before turning on the schedule?

**The problem.** The first time the sync runs against production, it creates
100 to 800 services at once. If the filter or mapping is wrong, that shows up
here. If the schedule is already on, the job keeps running every night while
you are still sorting out the first result.

**Choice 1: schedule on from day one.**
* Good: nothing extra.
* Cost: if the first fill is wrong, every night produces a new held batch
  until someone fixes the YAML and redeploys.

**Choice 2: ship with `schedule: off`, run the first sync with a command
(`beacon service-sync run`), review and approve, then deploy with the schedule
on.**
* Good: the first fill is a controlled event. The same diff and approval code
  is used, so nothing extra is built except a command.
* Cost: one more deployment.

**My default:** Choice 2.

**Your decision:** Agree. Beacon ships with `schedule: off`. The first sync is always run by hand.

---

### A9. Should every change except new services be held at first?

**The problem.** Nobody knows yet how often the CMDB changes or how good its
data is. The reviewer suggested holding everything (names, owners, groups,
removals) for the first few weeks, then loosening the rules once you have seen
real changes.

**Choice 1: use the YAML rules as designed** (names apply, groups and removals
held).
* Good: less admin work from day one.
* Cost: you learn about CMDB data quality only from mistakes.

**Choice 2: set every rule to `hold` in the first production YAML**, and change
to `apply` after a few weeks.
* Good: admins see every kind of change at least once. This needs no new
  code, because it is just YAML values.
* Cost: more clicks in the first weeks.

**My default:** Choice 1. Because the rules are in YAML, you can still choose
Choice 2 at deploy time without any design change.

**Your decision:** Choice 1. Use the YAML rules as designed.

---

### A10. What fields does the `ServiceSource` adapter return?

**The problem.** The proposed interface returns `source_key`, `name`,
`routing_group`, `active`, and an open `attributes` bag ("anything else"). In
Phase 1 nothing reads anything beyond the first four. An open bag tends to
fill up with source-specific data, and then Beacon code starts reading
ServiceNow field names out of it. That is the ServiceNow coupling you said
you don't want.

**Choice 1: four fixed fields plus an open bag.**
* Good: flexible.
* Cost: nothing stops source-specific data leaking into Beacon.

**Choice 2: four fixed fields plus a closed list of extra fields declared in
the YAML mapping** (for example `owner`, `description`). Beacon only stores
and compares fields that are declared.
* Good: every field Beacon holds has a name in Beacon's own terms, and the
  YAML says where it comes from.
* Cost: adding a field means a YAML change and a deploy.

**Choice 3: four fields only.** Add more when a screen or rule needs them.
* Good: the smallest possible interface.
* Cost: admins see less information about a service (no owner, no
  description).

**My default:** Choice 2.

**Your decision:** Needs more detail first. See **Follow-up 2: adapter fields** at the end.

---

### A11. Should a removal be raised only after a service is missing on 2 runs in a row?

**The problem.** A service can disappear from one run for a passing reason
(a CMDB edit in progress, a short ServiceNow glitch). Waiting for a second
missing run filters these out.

**Choice 1: raise on the first missing run.**
* Good: simple. The removal is held anyway, so an admin can reject it.
* Cost: occasional false removals to reject.

**Choice 2: raise only after 2 missing runs.**
* Good: fewer false removals.
* Cost: real removals take one extra day, and Beacon has to count missing
  runs per service.

**Why this matters less now.** Your S1 decision already turns a failed or
partial fetch into a failed run, which handles the most common cause.

**My default:** Choice 1.

**Your decision:** Choice 1. Raise on the first missing run.

---

## Part 2. Findings that need a rule written down

### S7. How do we know the sync is healthy?

**The problem.** If the sync fails quietly (expired password, ServiceNow
down, bad deploy), Beacon keeps routing with old data, and nobody notices
until tickets start going to the wrong teams.

**Proposal.** Each run writes one record:
* when it ran, and which settings it used (git commit, fingerprint);
* rows fetched, compared with the total the source reported;
* counts: new, changed, held, removed, errors;
* outcome: applied, held, failed, or paused.

Alerts fire when:
* a run fails;
* no run has succeeded in 2 scheduled intervals (sync is stale);
* a whole sync is held;
* a held change is older than X days;
* the sync has been paused for more than X days.

**Choices.** Accept as is, change the alert list, or change the X values.

**My default:** accept, with X = 2 working days for held changes and 3 days for
pause.

**Your decision:** Accept the proposal.

---

### S8. How are held and rejected changes tracked?

**The problem.** Several cases need a defined answer:
1. A group change is held. The next night the CMDB changes the group **again**.
   Do we now have two held changes for the same field?
2. A group change is held. The next night the CMDB changes it **back**. Is the
   held change still there?
3. An admin approves a change, but meanwhile the CMDB moved on. Does the
   approval apply an out-of-date value?
4. An admin rejects a change. The next night the CMDB still shows the same
   value. Is it raised again every night?

**Proposal.**
1. Only one held change per service per field. A newer value replaces the
   held one.
2. If the source goes back to the current value, the held change is cancelled.
3. Approving checks that the value is still the one shown. If the source moved
   on, the approval fails with "this changed again, review the new value".
4. A rejection remembers the rejected value. It is raised again only if the
   source moves to a **different** value. The service shows a marker "differs
   from source (rejected on <date> by <admin>)".

**My default:** accept all four.

**Your decision:** Agree with all four.

---

### S9. What does "hold the whole sync" mean in practice?

**The problem.** The rule "more than N changes holds the whole sync" leaves
these questions open:
* What counts toward N: all changes, or only risky ones?
* While the sync is held, do safe changes (renames) still apply?
* If the next night's run also has many changes, do batches pile up?
* Can an admin approve the whole batch with one click?

**Proposal.**
* N counts only **risky** changes: held fields (support group) and removals.
  Fifty renames in one night do not trip the guard.
* While a batch is held, **nothing** from that run applies, including safe
  changes. Something big happened, and a person should look first.
* Only one held batch exists at a time. The next run fetches fresh data and
  **replaces** the held batch, so batches never pile up.
* Approve or reject per item, with filters ("approve all renames"). No single
  "accept all" button. The canvas review flagged "Accept all 842" as dangerous.

**Choices.** You might prefer safe changes to keep applying during a hold, or
N to count every change.

**My default:** accept the proposal.

**Your decision:** Accept the proposal. N stays configurable in the YAML.

---

### S10. How does the very first sync work?

**The problem.** The first run has nothing to compare against. Every service
is "new", so it exceeds N, and there is no previous fingerprint. Without a
rule, the guards treat the first run as an emergency.

**Proposal.** Define a **first fill** run. It is always held as one batch. An
admin reviews it (filters, counts, a sample) and approves it as a set. It is
exempt from N. After that, normal rules apply. This fits with A8 (first run by
hand).

**My default:** accept.

**Your decision:** Accept, plus: the command-line run takes an argument that skips the N limit. It exists only on the command line, never in the UI or YAML.

---

### S11. What exactly does the settings fingerprint cover?

**The problem.** The fingerprint is a hash of the sync settings. If it
changes, the next run is held. If it covers everything in the file, harmless
edits (changing the schedule time or the alert group) also hold the sync,
and admins learn to approve held syncs without looking.

**Proposal.**
* The fingerprint covers only what changes **which services exist or how they
  route**: source, table, filter, field mapping, `active_when` rule, and change
  rules.
* It does **not** cover schedule, threshold N or alert target.
* It is compared with the fingerprint of the last **approved** run, so a held
  run that was never approved does not reset it.

**My default:** accept.

**Your decision:** Accept the proposal.

---

### S14. Where do alerts go?

**The problem.** Phase 1 sends no email. To send alert emails, Beacon would
need Microsoft Graph permission to send mail, which is a new and broad
permission with a long approval wait (the same kind of access you said is hard
to get).

**Choices.**
1. **Banner in the Beacon admin UI plus Azure Monitor alerts.** Azure Monitor
   can notify by email, SMS or Teams through Azure's own action groups, with no
   Graph permission. Nothing new to approve.
2. **A ServiceNow incident** raised to the Beacon admin group, using the
   ticketing adapter Beacon already has.
   * Good: alerts are tracked like any other work.
   * Cost: a sync failure caused by ServiceNow being down cannot raise its
     own incident.
3. **A Teams webhook.**
   * Good: fast and visible.
   * Cost: Teams is out of Phase 1 scope, and it needs its own approval.

**My default:** Choice 1.

**Your decision:** Banner in the Beacon UI only. No email, no Teams message.

---

### S16. Can a rename in the CMDB change how mail is matched?

**The problem.** A service's name can also be an identifier (an email that
says "HRDash" matches HRDash). If the name identifier follows the synced name,
then a rename in the CMDB, which is applied automatically, silently changes
what mail matches. For example, renaming "HRDash" to "HR Platform" stops
matching every email that says "HRDash".

**Proposal.** The synced name is for **display only**. Name identifiers are
Beacon-owned and edited only in Beacon, like URLs and server names. When a
service is renamed, the service shows "renamed in source: HRDash → HR
Platform", so an admin can decide whether to add the new name as an
identifier.

**My default:** accept.

**Your decision:** Accept.

---

### S17. How does an admin see why the sync is not running?

**The problem.** Four different things can stop changes applying: paused,
held because the settings changed, held because of too many changes, and
failed. If they all look like "not syncing", admins guess.

**Proposal.** One status line at the top of the Services page, always showing
one state and its reason:
* `Running normally · last run 01:00, 3 changes applied`
* `Paused by A. Admin since 14 Dec · "CMDB migration in progress"`
* `Held: settings changed in deploy 1.4.2 · review 640 changes`
* `Held: 23 risky changes (limit 10) · review`
* `Failed: ServiceNow returned 0 rows · sync is off until fixed`

**My default:** accept.

**Your decision:** Accept.

---

### S19. Which CMDB table, and does the ticket carry a CI?

**The problem.** This has two parts.

1. **The table decides what "active" means.** Business applications use a
   lifecycle stage and status. Application services use an operational status.
   Owner fields also differ by table. So "active" cannot be hard-coded. It
   must be a rule in the YAML, for example
   `active_when: "operational_status=1"`.
2. **Ticket CI.** ServiceNow's recommended data model (CSDM) says incidents
   should point at an application service or service offering, **not** a
   business application. If you sync business applications and Beacon puts
   that record on the incident's "Configuration item" field, it may break
   reporting or assignment rules your ServiceNow team relies on. This needs
   checking with them.

**Choices for the ticket CI:**
* Phase 1 tickets set **no CI** and only set the assignment group.
* Phase 1 tickets set the synced record as the CI (only safe if the table is
  application services or the ServiceNow team agrees).

**My default:** add `active_when` to the YAML. Phase 1 tickets set **no CI**
until the ServiceNow team confirms which table is right.

**Your decision:** The synced table will be the one incidents already use as CI (applications); the author confirms this with the ServiceNow team. Phase 1 tickets set the CI **and** the assignment group.

---

## Part 3. Smaller items (S23–S34)

These have one sensible answer. I'd accept them all, but each is explained so
you can object.

* **S23. Traceable routing.** Each email's decision record stores which
  service and which identifier matched, and their state at that moment (for
  example "service retired, skipped"). The matcher reloads its identifier list
  after every applied sync or approval, not only when Beacon restarts. Without
  this, "why did this email go to triage?" can't be answered a week later.
* **S24. Identifier uniqueness for active services only.** Two active services
  cannot share the same strong identifier. Retired services are left out of
  this check, so a retired service never blocks an identifier from being reused
  by its replacement.
* **S25.** Covered by A10 above.
* **S26. Why did a service disappear?** When a key goes missing, the adapter
  can optionally look it up directly. The answer is one of: "still there but
  inactive", "still there but no longer matches the filter", or "deleted".
  The held removal shows that reason, which helps the admin decide. Optional:
  it adds one call for missing keys only.
* **S27. One adapter, wired in directly.** No plugin system that discovers
  adapters at run time. The interface is two calls: `fetch_entries` and
  `validate_settings`. The ServiceNow adapter is chosen in code by the
  `source:` value in YAML. A second source later is a new class plus one line.
* **S28. Password and secret rotation.** Settings never reload, but the
  ServiceNow credential is read from Key Vault each time it is used (with a
  short cache). Rotating it then needs no restart or deploy. Prefer the OAuth
  client-credentials login for the ServiceNow API account over a plain
  password. *(Check with the ServiceNow team.)*
* **S29. Schedule details.** Use cron format with a stated time zone. If a run
  is still going when the next one is due, skip the new one. After downtime,
  run once to catch up, not once per missed night.
* **S30. Tests.**
  * a contract test suite any adapter must pass, with a fake in-memory source;
  * table-driven tests of the comparison logic: new, renamed, group changed,
    removed, reappeared, changed back while held, raised again after
    rejection, over N, empty fetch, duplicate key;
  * a test that retired services never match;
  * a test that a settings change holds the next run.
* **S31. Database changes and rollback.** Change the database in two steps:
  add the new structure first, remove the old later. Then a code rollback
  still works with the database. A rollback must never apply a held batch
  automatically. Finish renaming "app" to "service" before the first database
  table is created, so the old name never reaches the schema.
* **S32. ServiceNow fetch details.** Ask ServiceNow for both the ID and the
  display name of reference fields such as group and owner, in one call. Held
  changes then read "HR Systems → HR Platform", not two unreadable IDs.
* **S33. Wording.** A service with no identifiers is not a special mode. It
  simply matches nothing. Show "0 identifiers" as a warning on the services
  list.
* **S34. Keep the history.** Keep every run record and every applied change
  (before value, after value, who: system or which admin, when, why) for a set
  period. Suggested: 2 years.

**My default:** accept S23–S34 as written, with S26 included.

**Your decision:** Agree with all of S23–S34, including S26.

---

## Follow-up 1: queue design, and where service sync fits (for A5)

### What the queue is for

You're right that a queue spreads load. In Beacon it does four other jobs as
well, and for service sync those four matter more than load:

1. **Survives a restart.** A task is a row in Postgres. If Beacon crashes or is
   redeployed halfway through, the task is still there. Another worker picks
   it up when its lease runs out (decision 27). A plain timer inside the app
   loses the job.
2. **Only one at a time.** Each task has a unique key. Two sync runs can't run
   at once: for example, the nightly run and a manual run, or two Beacon
   instances both firing the nightly timer. Two overlapping runs would
   compare against each other's half-written results.
3. **Retries and dead letters.** If ServiceNow is down at 01:00, the task
   retries with growing delays. After N failures it lands in the dead-letter
   list that admins already watch (screen P1-8). Nothing new to build.
4. **One place to see background work.** Queue depth, oldest task and failures
   are on one screen for all background work.

So service sync doesn't need a queue because it's busy. One run a night is
nothing. It uses the queue to get these four behaviours without writing them
again.

### The queues Beacon would have in Phase 1

| Queue | What runs on it | Why it's separate |
| --- | --- | --- |
| `live` | Each incoming email: noise check, matching, AI type, ticket creation | Must never wait behind slow work. Users are waiting. |
| `batch` | Service sync (Phase 1). Later: knowledge rewrites, page sync, follow-up timers | Slow or large jobs. Must never use up the Foundry quota or workers the `live` queue needs. |

Phase 1 has only one kind of batch work, service sync. That's why your
instinct is right: a queue just for service sync would hold one task a night.

### The real question behind A5: what does "pause service sync" switch off?

The pause has to stop service sync and nothing else. Three ways to do it:

**Choice 1: pause the whole `batch` queue.**
* Good: uses the queue pause that already exists. Nothing new.
* Cost: today only service sync runs there, so it's the same thing. Later,
  pausing service sync would also stop knowledge rewrites and follow-up
  timers. Users would stop getting follow-ups because an admin paused the
  CMDB sync.

**Choice 2: a separate `service-sync` queue.**
* Good: pausing it touches nothing else, using the standard pause.
* Cost: a queue with one task a night. That's the overhead you questioned.

**Choice 3: one "service sync enabled" switch, checked before the task is
added to the `batch` queue.**
* The scheduler reads the switch at 01:00. If sync is paused, it doesn't add
  the task and records "skipped: paused by A. Admin since 14 Dec".
* A run already in progress finishes. Admins can still approve or reject held
  changes.
* Good: no extra queue. Pausing affects only service sync, now and later. The
  task still gets all four queue behaviours above.
* Cost: one small switch (a row in the settings table) and the UI to toggle it.

**My revised default:** Choice 3. Service sync runs on the shared `batch`
queue, and the pause is a separate switch that stops new sync tasks being
added.

**Your decision:**

---

## Follow-up 2: what the adapter returns (for A10)

### Background: what the adapter does

The `ServiceSource` adapter sits between Beacon and the source system. Beacon
calls it once per run and gets back a list of records, one per service. Beacon
then compares that list with its own stored services and applies or holds the
differences.

Every field in that record matters three ways:
* Beacon stores it.
* Beacon compares it each night, so a change can be applied or held.
* Some Beacon code or screen may read it.

### The fields everyone agrees on

| Field | Meaning | Used for |
| --- | --- | --- |
| `source_key` | The record's stable ID in the source (`sys_id` in ServiceNow) | Knowing it's the same service from night to night |
| `name` | Display name | Showing it on screens. Display only (S16). |
| `routing_group` | Which team tickets go to | Ticket assignment |
| `active` | Whether the source considers it in use | Retirement (via your `active_when` rule) |

### The problem: anything beyond those four

Admins will want to see more on a service page: owner, description, perhaps
the business criticality. The original proposal returned an open
**`attributes`** bag: "any other fields, as name/value pairs".

The risk with an open bag, step by step:
1. The ServiceNow adapter puts in whatever ServiceNow has: `u_tier`,
   `business_criticality`, `owned_by`, `sys_class_name`, and so on.
2. Someone builds a screen or a rule that reads `attributes["owned_by"]`.
3. That name is a ServiceNow field name. Beacon's core now depends on
   ServiceNow without anyone deciding it should.
4. Later a second source (say, an asset register) calls its owner field
   `ownerEmail`. The screen shows nothing for those services, or the rule
   quietly breaks.

This is exactly the ServiceNow coupling you said you want to avoid: "The code
should never be specific to ServiceNow, but it should be specific to Beacon."

A second, smaller problem: if every field in the bag is compared nightly, a
change to a field nobody uses (for example a `sys_updated_on` timestamp)
counts as a "change". It fills the change log with noise, and with the S9
rule it can even push risky counts higher if it's set to `hold`.

### The choices

**Choice 1: four fixed fields plus an open bag.**
* How it works: the adapter returns anything extra it likes.
* Good: flexible. Nothing to change when someone wants another field.
* Cost: source-specific names leak into Beacon code (steps 1 to 4 above), and
  unused fields create noise in the change log.

**Choice 2: four fixed fields plus extra fields declared in the YAML mapping.**
* How it works: the YAML names each extra field in **Beacon's** terms and says
  where it comes from in this source:

  ```yaml
  mapping:
    name:          { field: name,              on_change: apply }
    routing_group: { field: support_group,     on_change: hold }
    owner:         { field: owned_by,          on_change: apply }
    description:   { field: short_description, on_change: apply }
  ```

  Beacon stores and compares only the declared fields. Beacon code says
  `owner`, never `owned_by`. A second source maps its own `ownerEmail` to
  `owner`, and every screen keeps working.
* Good: no ServiceNow names in Beacon code. Every field has an `on_change`
  rule (your A3 decision), and no undeclared field can create noise.
* Cost: showing a new field means a YAML change and a deploy, and possibly a
  small code change if a screen needs to display it.

**Choice 3: four fields only.**
* How it works: no extra fields at all in Phase 1.
* Good: the smallest interface. Nothing to map or compare beyond what routing
  needs.
* Cost: the service page shows only name, group and status. Admins look up
  the owner in ServiceNow.

**My default:** Choice 2. It keeps the flexibility you want, keeps Beacon free
of ServiceNow names, and fits the YAML mapping you've already decided on.

**Your decision:**
