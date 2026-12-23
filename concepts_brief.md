# Support Mailbox Triage and Answering Service (working name: Beacon)

* **Author:** pjsaran
* **Date:** 2026-12-14
* **Updated:** 2026-12-16 (third review: Services module, decision 30)
* **Status:** Brainstorm, after the third Goldfish review. The design draft
  (`design_draft.md`) is newer and wins where the two differ.

## Overview

The company runs 100+ applications. Some are used only by internal staff, some
only by external users, and some by both. A shared Outlook mailbox receives
200–300 emails a day. Most are health-check, monitoring and auto-reply mail.
About 100 a day come from real users, including replies to old threads, some
of them years old. External users do not usually write to this mailbox. They
go through a separate Customer Service team, which emails the mailbox for them.

Today a support team does every step by hand:

1. Read the email.
2. Work out which app it is about.
3. Raise a ServiceNow incident or request.
4. Reply with the ticket number.
5. Work the issue, then resolve and close the ticket.

The service would automate the parts of this flow that need no change to any
system. It reads the mailbox, drops noise, identifies the app with configured
rules, creates the ticket, and uses Microsoft Foundry to draft an answer from
that app's knowledge. Two kinds of issue can be answered:

* a known issue the user can fix themselves;
* a question that only needs information.

Everything else goes to a person with a clear "needs a person" label and a
notification to a support group.

**The AI never changes any application or infrastructure.** It grants no
access, fixes no data, and does no restarts or deployments. Those always go to
a person.

Sources and destinations must be pluggable:

* **Input:** Outlook now; Teams, ServiceNow-originated items and others later.
* **Ticketing:** ServiceNow now; others later.
* **Knowledge:** Confluence now; SharePoint and others later, more than one at
  a time.

Each external system connects through an adapter. The adapter translates that
system's terms into the service's own vocabulary.

**Users.** End users get faster first answers. The support team spends less
time on triage and repeat questions.

**Value.** Most of the value comes from routine triage and ticket creation.
How much comes from AI answers depends on what share of emails the
documentation can answer. Nobody has measured that share yet (see Key
Decisions).

### Behaviour agreed during clarification

* **Noise filter.** Fixed rules ignore health checks, monitoring alerts,
  auto-replies, out-of-office replies, newsletters and general questions
  unrelated to any app. General questions about a specific app go to a person.
* **App identification without AI.** Each app has configured identifiers:
  URLs, server names, the app name, keywords. They are matched against the
  email before any AI call.
  * No match: the email always goes to a person.
  * Two or more matches: the email goes to a person.
* **Knowledge comes after the match.** Only after one app is identified does
  the service fetch that app's knowledge. The email and the knowledge are then
  sent to Foundry together.
* **External guard.** If any external address is in From, To or CC, the AI
  does not reply and a person takes over.
* **Approval vs auto mode.**
  * Approval mode: a person approves every AI reply before it is sent.
  * Auto mode: the reply is sent without review.
  * The mode is set per app, under a system-wide switch.
  * A threshold on answer quality also applies (see Analysis, item 2, for why
    this cannot be the model's own confidence).
* **Knowledge from Confluence.**
  * An admin maps each app to its runbook and other Confluence pages.
  * The service reads those pages and builds per-app knowledge in a database.
  * A nightly job finds edited and deleted pages, re-reads edited ones, and
    lists problems on a web page for people to fix.
  * A per-app switch decides whether extracted knowledge needs a person's
    approval before use.
* **Learning from tickets.** Each resolved incident is summarised (issue plus
  resolution steps) and stored against its app. A summary is used only after a
  person approves it.
* **Ticket lifecycle.**
  * An AI-answered ticket moves to Resolved, not Closed, so the user can
    reopen it by replying.
  * A reply on an open or recently resolved thread updates the existing ticket.
  * A reply on a thread whose ticket is long Closed creates a new ticket linked
    to the old one. App matching re-runs on the new message only.

## Analysis

Seven review lenses looked at the concept independently. They agreed on more
than expected. All seven, without prompting, concluded four things:

* the confidence threshold does not work as written;
* the order of the pipeline steps needs fixing;
* the service needs a shadow phase and gradual rollout;
* monitoring mail needs somewhere to go other than the bin.

Claims below about ServiceNow, Microsoft Graph, Foundry and Confluence come
from the reviewers' general knowledge. Nobody has checked them against current
vendor documentation. Items marked *(check)* need confirming before design.

### Third review (2026-12-16): the Services module

This review covered only the new **Services module** (decision 30). Seven
lenses reviewed it. None of the findings stop the design; they are rules the
design must write down before the Technical Plan. IDs S1–S34 are kept so
later documents can refer to them. ServiceNow claims marked *(check)* come
from reviewer knowledge and need testing on your instance.

**Glossary (new; "app" is now "service" everywhere).**

* **Service:** Beacon's own record of one thing users report problems about.
  Always synced, never created by hand. Not the same as a ServiceNow business
  or application service, though the sync table may be one of those.
* **Source:** a system that implements `ServiceSource` (ServiceNow CMDB now).
* **Source record:** one row the source returns.
* **source_key:** the record's stable ID in the source (`sys_id` for
  ServiceNow). Beacon identifies a service by *(source_id, source_key)*.
* **Retired:** view-only history. Never used for matching or routing.
* **Held change:** a change from the source that waits for an admin.
* **Request item:** the one ServiceNow catalog item used to raise requests.
  Unrelated to Services.

#### Must settle before the Technical Plan

*S1–S5 accepted by the author on 2026-12-16. S6: older designs are ignored;
decision 30 wins wherever they differ.*

* **S1. An empty or partial fetch looks like "everything was removed."**
  Paging errors, timeouts, expired credentials, ACLs or domain separation can
  drop rows without an error. Rule: the adapter returns the complete set or
  fails. It pages with a stable sort and checks the row count against the
  total the source reports. Beacon treats 0 rows, or a drop of more than X%
  since the last run, as a **failed run** with an alert, never as removals.
* **S2. A typo in the filter can return the whole table** *(check)*. By
  default ServiceNow ignores conditions on fields that don't exist, so
  `operational_staus=1` matches every row. Rule: check every filter and
  mapping field against the table's dictionary before fetching, and in
  validation and preview.
* **S3. Changing the source table changes every key.** A different CI class
  means new `sys_id`s: the diff becomes "all removed, all new", approving it
  retires every service, and the identifiers are stranded on retired
  services. Rule for Phase 1: validation refuses a change of source or table.
  A real move is a one-off migration that carries identifiers across.
* **S4. Service states need a small state machine.**
  `active → retire_pending (held) → retired`, and
  `retired → source shows it again → reactivation_pending (always held) →
  active` (same record, same identifiers). `active=false` and "left the
  filter" both lead to `retire_pending`, with the cause recorded. A pending
  value does nothing until approved, so a service whose retirement is held
  still matches. Retired services are removed *before* matching, so an email
  that also matches an active service routes normally. (This replaces the
  canvas's "un-retire" button: reactivation only comes from the source.)
* **S5. A held, empty or invalid support group must not stall mail.** While
  a group change is held, tickets still go to the old group, which may be
  inactive. About 4% of CMDB records have no group. Rules: at sync, check
  each group exists through the ticketing adapter and flag services whose
  group is empty or unknown; at ticket creation, an invalid group falls back
  to the default triage group and the reason is recorded; held routing
  changes sit at the top of the queue with an age alert.
* **S6. Older text contradicts the new design.** Decision 18, R14, the build
  path (slice 1 CSV import, slice 5 CMDB sync), open question 9, the mocks
  (P1-4 Import CSV / Add app, P1-5 editable group and Retire button, L-8 filter
  editor) and `beacon_architecture.md` (AppRegistry) describe manual apps.
  Decision 30 lists them as superseded. The mocks need a **Held changes**
  screen and a read-only **Sync settings in effect** panel instead.

#### Major

* **S7. Sync health.** Keep one `sync_run` row per run: config commit and
  fingerprint, rows fetched vs source total, counts of new / changed / held /
  removed / errors, and the outcome (applied, held, failed, paused). Alert on a
  failed run, no successful run in 2 intervals, a whole-sync hold, old held
  items, and a pause longer than X days.
* **S8. Pending and rejected values.** One open pending row per (service,
  field) with the old and proposed values. A newer source value replaces it;
  if the source goes back, it is cancelled. Approval checks the old value is
  still current. A rejection stores the rejected value and is raised again
  only if the source moves to a third value. Services that differ from the
  source because of a rejection are shown as such.
* **S9. "Hold the whole sync" needs defining.** Only one held batch at a time;
  each later run replaces it with fresh data. Approval is per item, with
  filtered bulk actions (no "accept all"). N counts only risky changes (group
  changes and removals). Sync and approvals share one lock: sync is a
  single-key task on the batch queue (decision 27).
* **S10. The first sync always trips the guards.** It is a defined
  "first fill" run: held once, approved as a set, exempt from N.
* **S11. Fingerprint scope.** Hash only source, table, filter, mapping, active
  rule and change rules, not schedule or alert target. Compare with the last
  *approved* fingerprint.
* **S12. "Keep last good config" conflicts with "deploy only".** Keeping a
  last-good copy means production runs something git doesn't show (see A2).
* **S13. A preview on the pull request needs production access.** It needs
  ServiceNow credentials and Beacon's production service table from CI
  (see A1).
* **S14. No alert channel is chosen.** Phase 1 sends no email; adding Graph
  Mail.Send is a new, broad permission with a long approval wait. Smallest
  option: a banner in the admin UI plus Azure Monitor alerts.
* **S15. Too much is configurable.** Each option adds validation, tests and
  docs (see A3). Invariants that no setting may change: removals held,
  reactivation held, retired never matched.
* **S16. Renames must not change matching.** The synced name is display only.
  Name identifiers are Beacon-owned copies a rename never changes.
* **S17. Three kinds of "not syncing".** Pause, fingerprint hold and threshold
  hold look the same to an admin. Show one status with a reason ("Paused by X
  since…", "Held: settings changed", "Held: 23 changes", "Failed"). Pause can
  be the existing per-queue pause from decision 27.
* **S18. Scope grew.** The build path had a one-time import in slice 1 and
  sync in slice 5. Phase 1 now has the diff engine, held queue, approval UI,
  fingerprint, preview, threshold, rejection memory, alerts and pause, while
  new services still route nothing until someone adds identifiers. Suggest
  scoping the filter to the services that will get identifiers in Phase 1.
* **S19. The table choice affects tickets** *(check)*. Under CSDM, incidents
  should reference application services or service offerings, not business
  applications. "Active" and "owner" live in different fields per class.
  Decide whether Phase 1 tickets carry a CI; express "active" as a rule in
  YAML (`active_when`).
* **S20. "Service" collides with other meanings.** Handled by the glossary.
* **S21. The routing group couples two adapters.** For Phase 1, store it as
  an opaque value and check it exists. Resolve the route in this order:
  override (if A6 is accepted) → source group → default triage group.
* **S22. One home for the module.** Give "Services" its own section in the
  design: contract, field-ownership table, invariants, state machine,
  configuration, UI, retirement, failures.
* **S23. Traceable routing.** Each email's decision record stores the service
  and identifier IDs and their state at that moment (for example "retired,
  skipped"). Rebuild the matcher's index after every applied sync or approval.

#### Minor

* S24. Identifier uniqueness applies to active services only.
* S25. Nothing in Phase 1 reads owner or description; drop `attributes` or
  make it a closed list in YAML.
* S26. Optional `lookup(keys)` for missing keys tells "retired in source",
  "left the filter" and "deleted" apart.
* S27. Interface = `fetch_entries` + `validate_settings`; one adapter wired in
  directly, no plugin registry.
* S28. Config never reloads, but secrets are read when used, so rotation
  needs no restart *(check)*. Prefer OAuth client credentials.
* S29. Schedule: cron syntax, time zone, skip if running, catch up one run.
* S30. Tests: contract tests with a fake source; table-driven diff tests
  (add, rename, group change, removal, reappearance, revert while pending,
  re-raise after rejection, over N, empty fetch, duplicate key); retired
  excluded from matching; fingerprint hold; preview read-only.
* S31. Expand/contract migrations; a code rollback never auto-applies a held
  batch; finish the app→service rename before the first migration.
* S32. ServiceNow fetch: `sysparm_display_value=all` returns both IDs and
  display names, so held changes are readable.
* S33. "Routes nothing until identifiers are added" is not a mode; show
  "0 identifiers" as a warning.
* S34. Keep `sync_run` rows and the change log (before, after, who, when,
  why) with a set retention period.

#### Offered alternatives (each conflicts with an author decision; not applied)

* **A1. Drop the preview on the pull request.** The fingerprint hold already
  shows the full diff in the UI before anything applies. The PR runs only a
  schema check that needs no credentials.
* **A2. Drop "keep last good config".** CI stops an invalid file from
  merging. At startup an invalid sync config disables only the sync, with an
  alert; mail keeps flowing on stored services.
* **A3. Fixed change rules in code for Phase 1.** Name applies; group changes
  and removals are held; new services are added. The YAML keeps only source,
  table, filter, mapping, schedule, N and alert target.
* **A4. Auto-apply a group change when the new group exists and is active**
  (logged). Avoids routing stalls.
* **A5. Pause = the existing queue pause** from decision 27, or no pause
  switch at all.
* **A6. A Beacon-owned "Route to" override** for services with no or a wrong
  group. It is not a source field, so arguably still "synced only".
* **A7. A manual "Retire now"** for a service that misroutes mail.
* **A8. Stage it:** first a sync run by hand through the same diff and
  approval path; turn on the schedule once the queue is proven.
* **A9. Hold every change except new services** until there is data on real
  changes.
* **A10. Interface of four fields only:** source_key, name, routing_group,
  active.
* **A11. Raise a removal only after 2 missed runs.** Probably not needed if
  S1's failed-fetch rule is in place.

**Ideal Final Result.** The source owns the facts about a service. Beacon
stores only the key, the fields it owns (identifiers, and possibly a route
override) and a log of runs and changes. Each sync applies harmless changes
itself, refuses a failed or suspicious fetch rather than diffing it, and puts
only risky changes in one list for a person. A held change never stalls mail,
because ticket creation falls back to triage. Settings in git cannot take
effect unless valid. Retired services are visible and never matched.

### Second review (round 2): decisions made while drafting

The second review read this brief and the partial design draft
(`design_draft.md`, which wins where the two differ). It tested the decisions
made after the first review: Key Decisions 13–22.

**The main finding.** Beacon is no longer only a ticket creator. It is now:

* a long-running workflow running alongside ServiceNow (follow-ups, waiting
  states, outage parents, write-backs);
* a knowledge product of its own (rewrites, moderators, page trees).

Most of the new risk sits where Beacon and ServiceNow meet:

* who emails the user;
* who owns which state;
* who is recorded as having acted;
* what happens when a write fails.

The draft says little about any of these.

Platform claims below come from the reviewers' general knowledge. Items marked
*(check)* need confirming on your own ServiceNow, Confluence and Okta setup.

#### Blockers (decide before the Technical Plan)

**R1. ServiceNow will email users behind Beacon's back.** *(Decisions 13, 14,
16)*

Only inbound email and the "incident opened" notification are switched off.
Beacon will now write comments, On Hold, Resolved and parent links through
the API. ServiceNow's standard notifications email the caller and watch list
on those events, from ServiceNow's own address *(check per instance)*. That
causes three problems:

* Users get two streams of mail.
* Their replies go to ServiceNow's mailbox, which Beacon never reads.
* ServiceNow's standard "update child incidents" rule can resolve every child
  ticket when the parent outage is resolved, without asking any user *(check)*.
  That breaks "resolve only on user confirmation".

Fix:

* Decide which system emails the user for each event.
* Add a condition to ServiceNow's incident notifications so they skip Beacon
  tickets. This is a notification setting, not a screen change, so the
  non-goal must allow it.
* Write everything as work notes, never as additional comments.
* Define what Beacon does when a parent outage resolves its children.

**R2. Beacon now keeps workflow state, but the draft says it doesn't.**
*(Decisions 14, 15)*

The draft's non-goal says "Beacon does not keep its own copy of ticket state".
But waiting-for-user, follow-up counts and timers, propose-resolve, pending
drafts and outage-child status all live in Beacon.

Fix:

* Reword the non-goal: ServiceNow owns ticket state; Beacon owns conversation
  and workflow state.
* Write a state table covering each kind of reply against each state. The
  reply kinds are fixed, not fixed, unclear, new issue, out-of-office, and
  from someone not on the ticket.
* Decide which ServiceNow changes count as "changed outside Beacon".
  Otherwise Beacon's own writes, SLA jobs and auto-close will cancel
  everything. Ignore changes made by Beacon's own integration account.
* Re-read the ticket immediately before every send.

**R3. Write-backs: failures, who acted, and licensing.** *(Decision 15)*

Every agent action in Beacon becomes a ServiceNow write.

* **Retries.** A retried work note is written twice.
* **Partial failure.** If the email is sent but the On Hold write fails, it is
  not defined whether the follow-up clock starts.
* **Who acted.** One integration account means ServiceNow's history shows that
  account for every agent's action.
* **Licensing.** Many agents doing support work through one ServiceNow account
  may break ServiceNow's per-user licence terms ("indirect use") *(check with
  procurement)*. Assigning tickets to named agents also needs each agent to be
  a ServiceNow user.

Fix:

* Send every outside change through an outbox with a duplicate-protection key.
* Show a "not yet synced to ServiceNow" marker in the triage page.
* Put the acting person's name in every work note.
* Get a licensing answer before building the agent workspace.

**R4. How does an agent talk to the user after taking over?** *(Decision
15)*

Agents no longer read the mailbox. Each way of replying breaks something:

* Replying from Outlook breaks Beacon's thread tracking.
* Replying from ServiceNow splits the conversation across two mailboxes (R1).

Attachments and screenshots, which agents used to see in the mailbox, are now
seen by nobody.

Fix:

* A reply box in Beacon that uses the same outbound path and checks as
  automatic mail.
* Copy every attachment to the ServiceNow ticket when the email arrives.

**R5. "Knowledge approval off" lets unreviewed AI rewrites drive automatic
answers.** *(Decisions 18, 19)*

For apps with knowledge approval switched off, any Confluence edit produces a
new rewrite that goes live with no person in the chain. Anyone who can edit
that Confluence space can then put text into automatic replies. All seven
reviewers raised this.

Fix: remove the setting. If it stays, apps with it may never use auto mode.

**R6. Early phases now need almost the whole build.** *(Decisions 15, 17, 18,
21)*

* Phase 2 needs the web app (for handoffs) and the CMDB sync.
* Phase 3 needs the full rewrite pipeline, plus moderator approval for every
  app, before draft quality can be measured.

"Run for a few months and adjust" only works if those months are cheap. They
now come after most of the build. The stop/go question is still open, and the
draft promises numeric phase gates but lists none.

Fix:

* A table mapping each component to the earliest phase that needs it.
* Numbers for entering and leaving each phase.
* Onboard only the busiest N apps first, chosen from shadow-mode volume.

**R7. Cutover and rollback.**

* **Cutover.** Open tickets created by hand get replies with "INC…" in the
  subject. The rule "threads from before go-live are new" turns each of those
  into a duplicate ticket. Fix: match ticket numbers in the subject against
  open ServiceNow tickets.
* **Fallback.** If Beacon or Okta is down, agents go back to the mailbox. When
  Beacon catches up, it creates second tickets. Fix: an Outlook category such
  as "Handled-Manual" that Beacon skips.
* **Rollback.** Switching Beacon off leaves tickets On Hold, follow-ups
  half-sent, and approved rewrites stranded in Beacon. So "switching off
  leaves the team as today" is not true. Fix: a hand-back runbook and a
  knowledge export.

#### Major issues

* **R8. Keeping stale or deleted knowledge.** *(Decision 20)*
  * The rule also covers "no longer visible" pages. Those are often restricted
    because they hold secrets.
  * Confluence may return the same error for restricted and deleted pages
    *(check)*.
  * A suggested middle ground that still keeps answering: a flagged item
    leaves auto mode but stays usable in approval mode, with a "source changed"
    banner for the approver; and "no longer visible" stops the item at once.
    This keeps your choice for availability, but means a wrong item can't reach
    a user unseen.
* **R9. Follow-ups.**
  * Timers must survive restarts. If Beacon is down for three days, it must
    not send three follow-ups at once when it restarts.
  * Decide calendar hours or business days.
  * An out-of-office reply means "away", not "no reply".
  * Follow-ups should be fixed templates, not AI-written.
  * Each answered ticket can now send up to four emails, so the loop limits
    must allow for that.
  * The reply classifier is as uncalibrated as the answer score. Better:
    one-click "Fixed" and "Still broken" links in every answer and follow-up.
  * If no agent approves a propose-resolve item, the ticket sits On Hold with
    the SLA paused forever. It needs a time limit.
  * At rough volumes, expect about 15 propose-resolve items a day. Batch them
    into one daily list.
* **R10. Outages react late.**
  * With a trigger of 3, users 1 and 2 already got self-fix answers that can't
    work.
  * Pause automatic answers from the moment of the flag, not from a person's
    confirmation.
  * After one confirmation, link later candidates automatically.
  * Suspend children's follow-ups while the outage is open.
  * Count tickets raised outside Beacon too (phone, portal).
  * Re-use ServiceNow Major Incident and outage records if licensed.
  * The draft now discards monitoring mail. The first review used it as the
    earliest outage signal.
* **R11. "One ticket per user = off" merges unrelated people.** It merges
  users on the same app inside the window, even when their problems differ.
  User B's details then land on user A's ticket. Drop the setting until
  someone needs it, or require a person to confirm each merge.
* **R12. Moderator time is the largest cost of rewrites.**
  * 100+ apps at 5–15 pages each is about 500–1,500 side-by-side reviews before
    apps can answer.
  * Every edit, even a typo fix, forces a full re-review.
  * Fix: rewrite and store per item, track which source section each item
    came from, and re-review only changed items, shown as a diff.
  * Have each rewritten field quote its source, and let code check that the
    quote exists. Then only unquoted text needs a person.
* **R13. Per-app thresholds won't have enough data.** About 100 emails a day
  across 100+ apps is under one a day for most apps. After a few months, maybe
  10–20 apps have enough drafts. Fix:
  * Start with a global threshold, and allow a per-app override only above a
    minimum sample.
  * Log every part of the score for every draft from day one.
  * Give moderators a "what if" view: at this threshold, how many drafts would
    have been sent, and how many of those were approved unchanged.
  * Keep the hard checks as pass/fail gates, not score inputs: single app, all
    instructions cited, user-safe only, external guard.
  * Use full-text search alongside pgvector, so error codes and URLs are
    found.
* **R14. CMDB sync can do harm in bulk.**
  * One filter typo drops dozens of apps to approval mode at once. Hold any
    sync that changes more than X% of apps for an admin to confirm.
  * Require two missed syncs before acting on a missing app.
  * Accepted identifiers should be Beacon's own copies, so a CMDB edit does not
    silently change matching.
  * Business applications and the service records used on incidents are
    different CMDB tables *(check under your CSDM setup)*.
* **R15. Settings ownership conflicts.**
  * The draft gives "settings" to Admin, but auto mode and thresholds to
    Moderators.
  * Follow-up settings and knowledge approval have no owner.
  * The Read role may see personal data in email bodies.
  * Fix: one settings table (setting, scope, default, owning role, whether it
    can loosen safety), plus the layered presets from item 12.
  * Provide a way to reach the kill switch when Okta is down.
* **R16. Agents now watch two places.** Handoffs are assigned in ServiceNow
  and the fix work happens there. One option: Beacon is the workspace until a
  person takes over, then the agent works in ServiceNow, with links both ways.
* **R17. Support-only knowledge in user replies.** The draft never says that
  only user-safe items are searched for user-facing drafts. Add it.
* **R18. Page trees are a Confluence-only idea.** SharePoint pages are flat.
  Keep the tree logic inside the Confluence adapter.
* **R19. The caller may not exist in ServiceNow.** Subsidiary senders and
  guests may have no ServiceNow user. Define the lookup and a fallback caller.
* **R20. Testing.** The plan needs:
  * a ServiceNow sub-production instance whose configuration is checked
    against production;
  * a fake mailbox;
  * timer tests that move the clock forward;
  * race and loop tests;
  * a regression set built from the approval record.

#### First-review findings changed by the new decisions

* **Settled.** The knowledge form, where approval happens, and what approval
  covers.
* **Made worse.**
  * The cost of owning the mailbox (R1, R3, R4).
  * Uncalibrated cutoffs: three now instead of one (answer score, reply
    classifier, outage trigger).
  * Untrusted input from Confluence (R5).
  * Outbound mail volume and loop limits (R9).
  * Stale knowledge (R8).
  * Review-queue load: five new queues.
  * Settings sprawl: seven new per-app settings.
  * Rollback (R7).

#### Updated Ideal Final Result

1. Every automatic action follows from approved, versioned knowledge and
   settings. It passes one outbound check, which re-reads the kill switch and
   the ServiceNow ticket at send time.
2. Every human action completes the case and records a label (approved,
   edited, rejected with a reason, fixed, still broken). The approval record
   is the study.
3. Trust is earned and lost per knowledge item and per app, from evidence.
4. Stale knowledge leaves auto mode at once and stays available to people.
   Only changed items need re-review.
5. Users close their own tickets with one click. Agents handle exceptions,
   batches, and one confirmation per outage.
6. Beacon owns workflow state and ServiceNow owns ticket state. Exactly one
   system emails the user. Switching Beacon off leaves ServiceNow complete
   and the knowledge exportable.

#### Simplifications offered (each conflicts with an author decision, so each is offered, not applied)

1. **Search passages directly from the source pages in version 1.** Add
   rewrites later, only for pages that search poorly. This removes most of
   R8 and R12.
2. **Agents approve inside ServiceNow.** Keep Beacon's web app for admins and
   moderators only. This removes most of R3, R4 and R16.
3. **One-time CMDB import** instead of a scheduled sync.
4. **One follow-up instead of three,** plus the daily propose-resolve list.
5. **Three Okta groups on day one** instead of four roles scoped per app.
6. **Keep AI rewrites and learned items in ServiceNow Knowledge** as draft
   articles. Its approval, versioning and retirement are reused, and the
   knowledge outlives Beacon.

### First review

### 1. The biggest unresolved question: who owns the mailbox?

ServiceNow can already do much of steps 1, 5 and 10 by itself:

* turn inbound email into incidents (Inbound Email Actions or Flows);
* send the ticket-number acknowledgement (notifications);
* thread replies to the right ticket (watermarks);
* reopen a ticket when the user replies;
* move Resolved tickets to Closed after a set time (`glide.ui.autoclose.time`).

If ServiceNow already reads this mailbox, or will, and the new service reads it
too, every email produces two tickets and two acknowledgements. There are two
clean options:

* **(a) The service owns the mailbox.** ServiceNow's inbound email processing
  and "incident opened" notifications are switched off for it. The service
  rebuilds threading, reopening and acknowledgements itself.
* **(b) ServiceNow owns the mailbox.** ServiceNow creates tickets and sends
  acknowledgements as it does by default. The service is a smaller worker that
  starts when a ticket is created. It reads the email, matches the app, drafts
  the answer and updates the ticket. This also gives the planned
  "ServiceNow-originated items" input at no extra cost. The trade-off is that
  some email header data (needed for the loop and external checks) may be
  harder to reach from inside ServiceNow *(check)*.

This decision changes the size of the build more than any other.

**Resolved by author: option (a)** (see Key Decisions 10 and 13). The service owns the mailbox. ServiceNow's inbound email is not switched on for it, so there is no risk of duplicate tickets. The cost is that the service must build what ServiceNow would otherwise do: acknowledgements, linking replies to tickets, reopening, and the per-message state table (items 5 and 6 below). The author chose a ticket for every real user email (Key Decision 13).

### 2. "Confidence threshold" has no real source

A language model's own rating of how sure it is does not track how often it is
right. Foundry does not return a calibrated score. The threshold should instead
be a set of checks the service computes itself:

* exactly one app matched;
* the knowledge search found a passage marked as safe to show users, with a
  relevance score above a set floor;
* every instruction in the draft cites an approved knowledge item;
* the email falls into an allowed category ("user can fix it" or "information
  only").

These checks are then tuned against the approval-mode record of drafts
approved unchanged, edited, or rejected.

**Author decision: the threshold is configurable per app, and moderators set
it.** Reviewer caution: a configurable threshold is only useful if the number
behind it means something. The score should be built from the computed checks
above (single app match, relevance score of the knowledge found, share of
instructions with a citation). It should not be the model's opinion of itself.
Moderators then set the level per app, using the approval-mode record to
choose it.

A stronger form is **earned autonomy**: auto mode is granted per app, or per
knowledge item, once that item has been approved unchanged N times. It is
withdrawn automatically when a ticket it answered is reopened or a reviewer
overrides it. The per-app and global switches then act as upper limits, not
the main control.

### 3. The email body is untrusted input

Someone can write an email that tells the model to include runbook content in
its reply: hostnames, service-account names, connection strings, and sometimes
passwords that were pasted into Confluence. "The AI never changes systems"
does not stop it from telling someone how to change them. Controls:

* The model has no tools and no credentials. It returns a structured draft.
  The service's code, not the model, builds the email and chooses who it goes
  to.
* Knowledge is scanned for secrets when it is read in.
* Each knowledge item is tagged "safe to show users" or "support staff only".
  Only the first kind reaches the drafting prompt.
* Azure AI Content Safety's Prompt Shields check for hidden instructions in
  emails and documents.
* An output check blocks drafts that contain uncited instructions, URLs not on
  an allowlist, or anything that looks like a secret.
* A draft that fails any check goes to a person, never to automatic sending.

### 4. Pipeline order

As written, some steps depend on later ones:

* The noise filter (step 2) is asked to separate "general question about an
  app" from "general question about nothing" before app matching (step 3) has
  run.
* "Never reply to external addresses" (step 4) conflicts with "reply with the
  ticket number" (step 5).

The reviewers proposed this order:

1. Ingest, and drop exact duplicates.
2. Check for mail loops and the service's own messages.
3. Normalise: strip quoted history and signatures, and mark each participant
   internal or external.
4. Link to an existing ticket if this is a reply.
5. Noise filter, using sender and header rules only.
6. App identification.
7. Sort the request: user can fix it, information only, needs a person.
8. Create or update the ticket.
9. Outbound check: external participants, app policy, kill switch.
10. Acknowledge.
11. Search knowledge.
12. AI draft.
13. Automated checks, or human approval.
14. Re-check recipients and the kill switch at send time.
15. Send.

Policy is something every step consults, not a step of its own.

**Every real user email should get a ticket**, including those stopped by the
external guard. Today people ticket every real email, so doing less would be a
step backwards. The external guard then controls only what the service sends
automatically.

### 5. Duplicate side effects and mail loops

* **Duplicates.** Microsoft Graph can deliver the same notification more than
  once. ServiceNow's Table API has no built-in protection against creating the
  same ticket twice. If the service crashes between creating a ticket and
  recording that it did, a retry creates a second ticket. A sent email cannot
  be taken back. Controls:
  * Track each message through a state table, keyed on its `internetMessageId`.
    The Graph item ID changes when a message moves folder, so it cannot be the
    key.
  * Write every outgoing action to an outbox before doing it.
  * Store the message ID in the ticket's `correlation_id` field, and check for
    it before creating a ticket.
  * On restart, compare against Sent Items.
* **Loops.** Some ways a loop can start:
  * an out-of-office reply answers the service's acknowledgement, and the
    service reopens the ticket;
  * ServiceNow's own notifications land in the same mailbox and become tickets
    about tickets;
  * the service reads its own sent or CC'd mail;
  * two auto-responders reply to each other.

  One loop can create hundreds of tickets in an hour. Controls:
  * The service recognises its own messages.
  * Honour the standard auto-reply headers: `Auto-Submitted`,
    `X-Auto-Response-Suppress`, `Precedence` and `List-Id`.
  * Mark the service's own outgoing mail as automated.
  * Cap replies per thread and per sender.
  * Stop all sending automatically if outbound volume spikes.
  * Test for loops on purpose before go-live.

### 6. Linking replies to tickets

No single signal is reliable:

* Outlook's `conversationId` breaks on forwards, edited subjects and other
  mail clients.
* `In-Reply-To` headers are sometimes removed.
* Threads from before the service existed have no record at all.

A wrong link puts one user's issue on another user's ticket. That leaks data
and loses the issue. Proposed order of checks:

1. A ticket token the service inserted into its own mail, in the same format as
   ServiceNow's watermark.
2. `In-Reply-To` and `References` headers, compared with the IDs of messages
   the service sent.
3. `conversationId`.
4. If none match, create a new ticket.

Two more rules:

* Treat any thread from before the service went live as new.
* If a reply comes from someone who is not on the ticket, send it to a person.

Replies to Resolved tickets need sorting too. "Thanks, that worked" should not
reopen the ticket, and counting it as a reopen would make the success measure
look worse than it is. Sort replies into three kinds: thanks, still broken,
and new issue. Send anything unclear to a person.

### 7. The external guard needs more than a domain list

Checking addresses against a list of company domains misses:

* subsidiaries and acquired companies on other domains;
* guest accounts and mail contacts;
* distribution lists and Microsoft 365 groups that include external members;
* BCC, which the service cannot see;
* a forged internal From address;
* customer text forwarded or quoted in the body;
* someone added to the thread by "reply all" between drafting and sending.

Controls:

* Take the list of internal domains from the tenant (Graph `/domains` and
  Exchange accepted domains) instead of a hand-kept list.
* Treat any list or group recipient as unknown and send the email to a person.
* Check the `Authentication-Results` header for forged senders.
* Flag a quoted "From:" block from an external address in the body.
* The service's code picks the recipients: the original sender plus internal
  CCs, never a raw "reply all".
* Re-check everything immediately before sending.

**An open policy question.** Customer Service writes on behalf of external
users from internal addresses. So the AI could answer Customer Service, and
that answer would reach an external person second-hand. This needs an explicit
yes or no.

### 8. App identification

Deterministic matching before any AI call is the right base: it is
predictable, cheap and auditable, and the AI never picks which runbook it
reads. To make it work in practice:

* **Match only the new text.** Use Graph's `uniqueBody`, or a reply-parsing
  library, then strip signatures and disclaimers. Otherwise quoted history
  causes false matches on two or more apps.
* **Give each identifier a type and a weight.** Match on word boundaries.
  Normalise URLs and hostnames. An exact hostname counts for more than a
  keyword.
* **Mark weak words.** Generic words like "portal" or "login" cannot match an
  app on their own.
* **Check identifiers when an admin saves them.** Reject ones that are too
  short, used by another app, or common across past mail.
* **Use the ticket for replies.** On a reply, the app already on the ticket
  breaks ties.
* **Seed from the CMDB.** Business application and service records, with their
  server links, reduce drift as servers and URLs change.
* **Report match failures.** Publish the no-match and multi-match rates per
  app each week. Store every human routing decision; each one can suggest a
  new identifier, or an identifier to remove, for an admin to approve.
* **Attachments are not read.** Screenshots and attachments are ignored. The
  brief should say so plainly.

### 9. What "knowledge map" should mean

If it means summaries written by the AI from Confluence pages, it adds a step
where the AI can get things wrong before any answer is drafted. It also makes
stale knowledge hard to spot. The reviewers preferred **search over passages
taken directly from the source pages**:

* Each passage stores its page ID, page version and a content hash, so every
  answer can cite the passage and version it used.
* AI extraction is kept only for labels, such as "safe to show users" vs
  "support staff only".

Change detection has gaps:

* Confluence page versions do not change when content pulled in from another
  page (an include) changes.
* Searching Confluence does not return purged pages. Finding deletions needs a
  full comparison of page IDs.
* A permission change looks the same as a deletion. Report "can no longer see
  this page" separately from "deleted".
* A Confluence outage must not mark every page deleted. Require two missed
  checks in a row.

When a source page changes, any knowledge that depends on it is set aside at
once. The last approved version stays visible to people but is not used by
the AI until someone approves the change.

Knowledge from pages with restricted Confluence permissions must not appear in
replies to users.

### 10. Learning loop

Approval before use is required, but not enough on its own. Ticket summaries
pick up three kinds of unsafe content:

* personal data;
* steps only support staff can do (grant access, fix data);
* guesses that turned out wrong.

Each summary therefore needs:

* personal data removed;
* each step marked "user can do this" or "support staff only";
* a record of where it came from, and a way to withdraw it.

No app may switch off approval for learned knowledge.

ServiceNow Knowledge Management can already create knowledge articles from
incidents, with an approval workflow. Writing approved items into the
ServiceNow knowledge base, and searching it through the same path as
Confluence, may avoid a separate store.

### 11. Review queues land on one team

Approval mode, knowledge approval, learning approval and the "needs a person"
queue all fall on the same support team. If those queues back up, the service
is slower than today. Controls:

* A time limit for each queue. When an item times out, it goes to a person; it
  is never sent automatically.
* Cancel a pending draft when a new message arrives on its thread.
* Show the cited source next to each draft.
* Track time-to-approve and how much reviewers edit, per reviewer. Very fast
  approvals with no edits suggest approval without reading.
* Make queue size a check that must pass before each rollout phase.
* Review clusters of near-duplicate items together. Propose a learned item only
  after the same resolution has come up several times.

### 12. Settings across 100+ apps

* Use layers: global settings, then a named policy preset ("strict",
  "trusted"), then per-app overrides.
* Store only the overrides, each with a reason and an owner.
* The global kill switch always wins. Otherwise the most restrictive setting
  wins.
* Provide a page showing each app's effective settings.
* New apps start in approval mode with knowledge approval on.
* Version all configuration with an audit history.
* Each processed message records which configuration version it used.

### 13. Monitoring mail is a signal, not just noise

Dropping monitoring mail silently loses the earliest sign of an outage. During
an outage, 30 users write in about the same problem. Each gets a self-fix
answer that cannot work, and there is no parent incident tying them together.
Controls:

* Classify monitoring mail instead of discarding it.
* Count alerts per app, and raise an alert on bursts.
* Add an outage mode per app: pause automatic answers, link new tickets to a
  parent incident, notify a person once.
* Give the drafting step the list of current major incidents.

The root fix is to send monitoring alerts to ServiceNow Event Management or
another alerting tool instead of the support mailbox.

### 14. Adapters: keep the idea, defer the framework

The pluggable design is sound. But if the core is designed only from Outlook
and ServiceNow, it will assume email-only fields:

* Teams has no subject or CC, and threads differently.
* A ServiceNow-originated item already has a ticket.

Approach:

* Define the core vocabulary on paper first: Message, Participant,
  Conversation, Ticket, App, KnowledgeItem, Draft, Decision, Handoff. Check it
  against Outlook, Teams and ServiceNow input before coding.
* Keep channel-specific work inside each adapter: loop headers, quote
  stripping, recipient rules.
* Define the adapter interfaces in the core and register adapters when the
  service is built. A plugin system that loads adapters at run time is not
  needed.
* Build only three adapters in version 1: Outlook, ServiceNow and Confluence.

Teams is a known long lead item. App-only access to Teams chat is a protected
Microsoft API. It needs an approval request and may be billed per use
*(check)*.

### 15. Operations

* **Volume.** About 300 emails a day is far below any scaling concern. One
  service with a Postgres-backed job table and a scheduled nightly job is
  enough. No message bus, no microservices.
* **Tokens.** Drafting costs about 1–2.5 million tokens a day. The real quota
  risk is batch work: the first full read of Confluence, or a large page
  reorganisation, can use up Foundry's per-minute limits and block live
  drafting. Give batch work its own deployment or quota, re-read incrementally,
  and log tokens per app. Pin model versions, because Foundry model retirements
  change behaviour.
* **Ingestion.**
  * Graph change notifications can be missed, and subscriptions expire. Use
    Graph delta queries as the source of truth, and treat notifications as a
    prompt to check early.
  * Handle the subscription lifecycle events.
  * Consider Azure Event Hubs as the notification target, so the service needs
    no public endpoint.
* **Tracing.** Use one ID per inbound message, carried through every step,
  the ServiceNow `correlation_id`, the Foundry call and the reply. Keep an
  append-only decision record linked from the ticket, so an agent can see why
  the service did what it did. It records:
  * the rule that fired;
  * the identifiers matched, and where they matched;
  * the external-check result;
  * the settings in force;
  * the knowledge passages used;
  * model and prompt versions;
  * who approved;
  * what was sent.
* **Replay.** Re-run any single message without side effects, under current
  rules or under the rules in force at the time.
* **Outages.**
  * ServiceNow down: queue the message. Never acknowledge without a ticket
    number.
  * Foundry down, throttled or content-filtered: hand the email to a person
    after a timeout.
  * Alert when messages wait too long at any step.
* **Kill switch.** Three levels: stop all sending; read and log only; people
  only. The switch is re-read before every send. Keep a runbook to reopen, in
  one batch, every ticket resolved in a time window, and send a correction.
  Switching the service off must leave the team working exactly as today.
* **Access.**
  * Graph mail permissions cover every mailbox in the tenant unless limited.
    Limit them to this mailbox with Exchange RBAC for Applications. Tenant
    admin approval can take weeks.
  * The ServiceNow account can resolve tickets but not close them.
  * Confirm Foundry's data region, prompt retention and abuse-monitoring
    settings.
  * Encrypted or sensitivity-labelled mail is never sent to Foundry.
  * Set a retention period for each kind of data.
* **Environments.** A test mailbox, a ServiceNow sub-production instance and a
  separate Foundry deployment. Configuration prevents replay from ever pointing
  at production.

### 16. Success measures

The measures in the working hypothesis can be gamed:

* An automatic acknowledgement makes time to first response near zero.
  Measure time to first *useful* response instead.
* "Resolved without reopen" also counts users who gave up.

Better measures:

* app identification accuracy;
* how often the noise filter drops real mail;
* draft accepted, edited and rejected rates per app;
* reopen rate, plus "same user, same app, within N days" as a soft reopen;
* a sampled audit of automatic answers;
* support hours saved.

Hard safety measure: zero automatic replies to external addresses.

None of these have a baseline today.

### Ideal Final Result

* Every automatic action follows from approved, versioned artefacts:
  identifiers, knowledge items and policies.
* Every automatic action passes through one outbound check.
* Every action a person takes updates one of those artefacts.
* People review changes and exceptions selected by evidence, instead of
  reading every email.

## Goals vs. Non-Goals

* **In-Scope Goals:**
  * Read the shared Outlook mailbox and create a ServiceNow ticket for every
    real user email, with an acknowledgement that includes the ticket number.
  * Drop noise using fixed sender and header rules, logged and searchable.
    Classify monitoring mail rather than discarding it.
  * Identify the app with configured, typed identifiers before any AI call.
    No match or several matches go to a person.
  * Never reply automatically when any external or unknown recipient is
    present. Re-check at send time.
  * Draft answers with Foundry only from approved knowledge for the matched
    app, with citations. Automated checks decide whether the draft may be sent.
  * Approval mode first. Auto mode only for apps or knowledge items with a
    proven record.
  * Read mapped Confluence pages nightly, and set aside knowledge whose source
    changed or disappeared.
  * A clear handoff to a person: reason, target group, notification, and the
    service's decision record.
  * Adapter interfaces in the core for input, ticketing and knowledge sources,
    with one implementation each in version 1.
  * Kill switch, replay, a decision record per message, and shadow mode.
* **Out-of-Scope Non-Goals:**
  * Any change to applications or infrastructure by the AI: access, data
    fixes, restarts, deployments.
  * Automatic replies to external users, directly or through a reply-all.
  * The AI choosing the app on its own. It may suggest an app to a person.
  * Reading attachments and screenshots in version 1.
  * In version 1: Teams, SharePoint, a second ticketing system, and
    ServiceNow-originated input (unless option 1(b) is chosen).
  * A plugin system that loads adapters at run time, a message bus, or
    microservices.
  * Choosing between incident and request automatically in version 1, if the
    data shows requests are rare. Create incidents and let people re-classify.
  * Emails with several issues, and non-English emails: sent to a person.

## Alternatives Weighed

* **ServiceNow owns the mailbox; the service starts when a ticket is
  created.** Under consideration (Analysis, item 1). It removes custom
  ingestion, threading, reopening and acknowledgement. The cost is less direct
  access to email headers.
* **ServiceNow Now Assist / Virtual Agent instead of Foundry.** Considered
  only if those licences exist and the Foundry mandate allows it. It overlaps
  answering and the learning loop. ServiceNow's Generative AI Controller may
  be able to call Foundry models *(check)*.
* **AI decides the app.** Rejected as the decider: not auditable or
  repeatable. Kept as a suggestion to a person when matching finds no app or
  several.
* **AI-written knowledge map built from Confluence pages.** Not preferred.
  Search over source passages with citations avoids a layer that can invent
  content, a review queue and nightly token cost. AI extraction is kept only
  for labels.
* **Putting whole runbook pages in the prompt.** Rejected beyond a prototype:
  high token cost, and it fails on large runbooks.
* **A separate approval web app.** Not preferred. Approving inside ServiceNow
  keeps the team in one queue.
* **AI draft as an internal ServiceNow work note before any user-facing
  reply.** Proposed as the first AI phase. Users are never exposed to a draft,
  it measures draft quality, and it needs no new screen.
* **Per-app on/off switches as the main safety control.** Not preferred over
  earned autonomy or an explicit allowlist. Switches spread across 100+ apps
  and give a false sense of control.
* **Checking "external" with a hand-kept domain list.** Rejected. Use tenant
  domain data, treat groups as unknown, and check sender authentication.
* **Message bus or microservices.** Rejected. About 300 emails a day.
* **Run-time plugin framework for adapters.** Rejected. Use interfaces defined
  in the core, with adapters registered at build time.
* **Graph change notifications only.** Rejected. Delta queries are the source
  of truth.
* **Checking external participants before creating a ticket.** Rejected.
  Create the ticket first, then apply the external guard to outgoing mail
  only.
* **A separate store for learned knowledge.** Not preferred over the
  ServiceNow knowledge base, read back through the same search path.
* **Do nothing beyond Exchange rules plus ServiceNow's built-in email
  handling.** Kept as a valid result if the labelling study shows few emails
  can be answered from documentation.

* **Approving drafts inside ServiceNow instead of a Beacon web
  workspace.** Rejected by author. Agents should watch one page instead of
  the mailbox, with every manual step in one place. Second-review cost of
  this choice: R3, R4 and R16. It is still offered as a simplification.
* **Searching the original page passages instead of AI rewrites.** Rejected
  by author. Confluence pages are not written for AI and need restructuring.
  Second-review cost of this choice: R8 and R12. Rewrites are still offered as
  a later, per-page opt-in.
* **Setting aside knowledge as soon as its source page changes.** Rejected by
  author, to avoid gaps in answers while moderators catch up. Second-review
  cost of this choice: R8.
* **Resolving a ticket as soon as the AI answers.** Rejected by author. A
  ticket resolves only on user confirmation, or on follow-ups plus agent
  approval.
* **Beacon setting Closed directly.** Rejected by author. Beacon sets
  Resolved, so the user can still reopen during ServiceNow's grace period.
* **Learned knowledge and rewrites in the ServiceNow knowledge base.** Not
  chosen: the draft keeps them in Postgres. No reason is recorded yet. The
  second review asks for one, because ServiceNow Knowledge gives approval,
  versioning and retirement, and outlives Beacon.

* **Creating services by hand, or by CSV import.** Rejected by author
  (2026-12-16). Services are synced only, so the source system stays the one
  place they are defined. Cost: a missing or wrong CMDB record can only be
  fixed in the CMDB.
* **Calling the module "Catalog" and its entries "apps" or "catalog items".**
  Rejected by author. "App" is too narrow for a reusable Beacon, and "catalog
  item" clashes with the ServiceNow catalog item used for requests.
* **Sync settings in an admin UI page.** Rejected by author in favour of a
  YAML file in git: review and history through pull requests, and one admin
  page fewer to build.
* **Live reload of the settings file.** Rejected by author. Settings change
  only through a deployment.
* **A Beacon-owned "Route to" override per service (A6).** Rejected by
  author. The CMDB stays the only source of routing; a service with no group
  goes to the default triage group.
* **A dry-run preview on the pull request.** Dropped by author (A1): CI
  cannot get ServiceNow or production database access. The held first sync
  after a settings change does the same job.
* **Keeping the last good sync settings when a new file is invalid.**
  Dropped by author (A2): production would run settings git does not show.
  The sync switches off with an alert instead.
* **Fixed change rules in code for Phase 1 (A3).** Rejected by author: the
  rules stay configurable in YAML, changed only by senior developers and
  tested in a lower environment first.
* **A manual "Retire now" (A7).** Rejected by author: the source stays the
  only truth about which services exist.
* **Waiting for 2 missed runs before raising a removal (A11).** Rejected by
  author: the failed-run rule (S1) already covers glitches.
* **Rust instead of Python.** Considered by author, not chosen: the team
  knows Python, and Python has official Microsoft SDKs for Graph, Azure and
  Foundry and a mature Postgres job library.
* **Building Beacon on Laravel or Rails** to get their queues directly.
  Rejected by author: Laravel Queues is used as inspiration only.
* **Procrastinate as the queue engine.** Not possible: the package is not
  in the internal Artifactory. Also weighed: Celery (needs Redis or
  RabbitMQ), PgQueuer (no grouped locks), Hatchet (a separate workflow
  server).
* **pgvector, embeddings and knowledge search.** Rejected by author
  (2026-12-16). The service is found by identifier, so the whole knowledge of
  that one service is sent to the AI as context. No embeddings are made or
  stored.
* **A separate AI call to clean each email.** Rejected by author: service
  matching and the safety checks must read the original text, and one AI
  call means one place to defend against hidden instructions.
* **Lifecycle hooks on the Channel (`on_process_start`, `on_process_retry`).**
  Rejected by author: task events belong to `Task`; adapters expose verbs.
* **Building Beacon's own queue and workflow engine.** Not chosen by author:
  DBOS covers the same design and passed the crash, per-key and
  deduplication trials. Kept as the fallback.
* **pg_durable (Microsoft).** Rejected: a Postgres extension that must be
  preloaded on the server, which Amazon RDS is unlikely to allow; workflows
  are written in SQL; it also needs a separate runtime process.
* **Absurd (Earendil Works).** Not chosen for now: younger, and per-key
  limits and schedules are unconfirmed. First fallback after DBOS.
* **Temporal.** Rejected by author: needs a separate server cluster or the
  paid cloud service.
* **Deleting services.** Rejected by author. Services are only retired, and
  retired services are view-only.
* **Holding every sync change for approval.** Rejected by author after
  review: it causes approval fatigue and holds routing fixes. Only routing
  changes, removals and large syncs are held.

## Key Decisions & Staging for Next Steps

### Decided during ideation

1. The AI never changes applications or infrastructure. It answers from
   knowledge or hands off to a person.
2. No automatic reply when any external address is present. External users are
   normally served through Customer Service.
3. App identification uses configured identifiers, not AI. No match or several
   matches go to a person.
4. Knowledge is fetched only after a single app is identified.
5. Approval mode and auto mode are set per app, under a global switch.
6. Learned ticket knowledge is used only after a person approves it.
7. A nightly job detects changed and deleted Confluence pages and lists
   problems on a web page.
8. Noise (health checks, monitoring, auto-replies, out-of-office, newsletters,
   unrelated general questions) is ignored. App-related general questions go
   to a person.
9. Volume is about 100 real user emails a day, out of 200–300 in total.
10. The service owns the mailbox (option a). ServiceNow does not read it.
    Today a person creates a ticket only when one is needed.
11. The answer threshold is set per app by moderators.
12. No study of past emails before building. The service is built, run for a
    few months, and adjusted. Reviewer condition: start every app in approval
    mode or shadow mode, so those months produce the accepted, edited and
    rejected record that later decisions need. Running in auto mode first
    would produce no such record.
13. Every real user email gets its own ticket, including duplicates. During
    an outage, five users writing about the same down app get five tickets.
    Emails that get no ticket: the noise list; replies on an existing thread,
    which update that thread's ticket; and "thanks"-type replies. Reviewer
    condition: duplicate tickets for one outage are linked to a parent
    incident (ServiceNow's parent incident field), so they can be resolved
    together and each user gets the outage update. While a parent outage is
    open, automatic self-fix answers for that app are paused.
14. Possible duplicate check during triage. Before drafting, the service looks
    for other tickets on the same app within a time window the admin sets (for
    example the last hour). If it finds them, the email is marked "possible
    duplicate or outage" and goes to a person, who confirms and links it to a
    parent incident. Reviewer notes:
    * Start with a fixed rule, not AI: same app, inside the window, at least
      N tickets. The window and N are set per app. A busy app can get several
      unrelated emails in an hour, and a single shared threshold would flag it
      all day.
    * AI text similarity can be added later to tell "same symptom" apart from
      "same app, different problem". It should only advise the person.
    * Record each person's confirm or reject, so the window and N can be tuned
      from evidence.
15. One ticket per user is an admin setting, per app with a global default.
    * On (default): every user gets their own ticket, linked to the parent.
    * Off: later reporters are added to the existing ticket, as a comment and
      on the watch list, so they still get updates.
    Reviewer caution: in "off" mode one user's details become visible to
    everyone on the shared ticket, and the per-user audit trail is lost. Turn
    it off only for internal-only apps.

16. **Resolution needs the user.** Sending an answer does not resolve the
    ticket. It is resolved only when:
    * the user confirms it is fixed; or
    * a set number of follow-ups go unanswered (3 by default, at least 24
      hours apart, both configurable) and an agent approves.

    Beacon sets Resolved and never Closed (ServiceNow's auto-close does that).
    This replaces the first-review rule that AI-answered tickets go straight
    to Resolved.
17. **Beacon has its own web workspace,** signed in through Okta, with four
    roles:
    * Read.
    * Agent: the triage page.
    * Moderator: knowledge.
    * Admin: everything else.

    Agents watch Beacon instead of the mailbox. Every manual step happens in
    Beacon and is written back to ServiceNow. This replaces the first-review
    preference for approving inside ServiceNow.
18. **Apps are synced from the CMDB** using admin filters. The CMDB owns some
    fields and Beacon owns the rest. Retired apps drop to approval mode.
19. **Moderators map apps to Confluence or SharePoint pages,** optionally with
    their child pages, and can exclude pages.
20. **The AI answers from AI-readable rewrites of mapped pages.** The rewrites
    are stored in Beacon and approved by moderators. This replaces the
    first-review preference for searching the original passages.
21. **Stale knowledge stays in use.** When a source page is edited or deleted,
    the AI keeps using the last approved rewrite until a moderator replaces or
    removes it. The author accepts the risk. This replaces the first-review
    rule that changed knowledge is set aside at once.
22. **One Postgres database,** with pgvector for search, holds all of Beacon's
    data.

23. **ServiceNow's own user emails are accepted (R1).**
    * ServiceNow's standard notifications to callers stay on. Users rarely
      reply to them, so Beacon ignores that stream.
    * ServiceNow's parent/child rule may resolve child tickets when a parent
      is resolved.
    * A ticket resolved or closed directly in ServiceNow by a person is
      accepted.
    * In all these cases Beacon follows ServiceNow: it ends its own case for
      that ticket, cancels follow-ups and drafts, and records the outcome as
      "resolved in ServiceNow", not "user confirmed".
    * Accepted risk: users get mail from two addresses, and the occasional
      reply to a ServiceNow email never reaches Beacon.
    * G7a ("resolve only on user confirmation") applies to Beacon's own
      resolutions only.
24. **Beacon stores its own case state (R2).** Per case it keeps:
    * the ticket number and the last ServiceNow state it read;
    * the unique ID of every inbound and outbound email (the internet message
      ID), used for duplicate protection and thread linking;
    * its workflow state: waiting for user, follow-up count, pending draft,
      and so on.

    ServiceNow stays the record of ticket state. The design draft's non-goal
    "no copy of ticket state" is reworded to match.
25. **One ServiceNow API account does all writes (R3).** Tickets are assigned
    only to real agents. Every work note Beacon writes names the agent who
    acted in Beacon. Still open: the licence check on one account doing
    work for many agents. The author accepts it for now. Procurement has not
    confirmed it.
26. **Agents reply from Beacon (R4).** The triage page has a reply box. It uses
    the same outbound path and checks as automatic mail: outbox, recipient
    re-check, kill switch, ticket token. Every inbound attachment is copied to
    the ServiceNow ticket when the email arrives.
27. **Everything runs through a Postgres-backed task queue.** Each intake (an
    email now; a ServiceNow ticket or a Teams message later) becomes a task in
    a queue, and workers take tasks and process them. Sync jobs go through it
    too: CMDB sync, page sync, rewrites, follow-up timers and ServiceNow
    reconciliation. There is no separate message broker. Requirements the
    queue must meet:
    * **Leases.** A worker claims a task with `SELECT … FOR UPDATE SKIP LOCKED`
      and a lease time. A task whose worker crashed becomes available again.
    * **Duplicate protection.** Each task has a unique key (for example the
      email's internet message ID), so the same email cannot be queued twice.
    * **Retries.** Retries back off over time. After N failures the task moves
      to a dead-letter state that admins can see and retry.
    * **Delayed tasks.** Follow-up timers are tasks with a "run after" time.
      There is a catch-up rule, so three overdue follow-ups are not sent at
      once after downtime.
    * **One task at a time per case.** Two workers must never act on the same
      ticket at the same moment, for example a user reply and a follow-up.
    * **Separate queues and worker limits.** Live email work is kept apart from
      batch work (rewrites, re-embedding, CMDB sync), so batch jobs can't use
      up the Foundry quota or delay live emails.
    * **Pause and kill switch.** Queues can be paused per queue, and the kill
      switch is honoured.
    * **Visibility.** Queue depth, age of the oldest task, failures and dead
      letters are shown on the admin page and raise alerts.

    Reviewer caution: these are the hard parts of a queue. Use an existing
    Postgres-backed job library rather than writing one. The library depends
    on the language Beacon is written in (examples: Procrastinate for Python,
    pg-boss or Graphile Worker for Node, River for Go, or the pgmq extension).
    The language is not yet chosen.

28. **Unapproved and flagged knowledge may drive automatic answers (R5,
    R8).** For apps in auto mode, Beacon may send answers automatically when
    they are built from:
    * rewrites in apps whose knowledge approval is switched off;
    * rewrites flagged because their source page was edited, deleted or is no
      longer visible.

    The author chose this over limiting such answers to approval mode.
    Accepted risks, recorded so reviewers see them as decisions and not
    oversights:
    * Anyone who can edit a mapped Confluence space can put text into
      automatic replies for apps with knowledge approval off.
    * A procedure deleted or corrected because it was wrong keeps reaching
      users until a moderator acts.
    * Content from pages later restricted (often because they hold secrets)
      can keep reaching users.

    Guards that remain:
    * the output checks from Analysis item 3 (secret patterns, URLs not on the
      allowlist, uncited instructions);
    * the user-safe label;
    * the age alert on flagged items;
    * the kill switch.

    Suggested for the design: record on every sent answer whether it used
    unapproved or flagged knowledge, so the record shows how often this
    happens.

29. **Future intake: tickets raised directly in ServiceNow.** Beacon will
    later triage and answer tickets that users create in ServiceNow (portal,
    phone, agent-created), as another task queue. Not in version 1, but the
    version 1 design must not block it. Implications:
    * **The reply channel belongs to the intake adapter.** For a
      ServiceNow-originated ticket, the user is not on Beacon's mailbox. The
      answer must go out as a ServiceNow additional comment, which ServiceNow
      delivers through the portal or its own email. The user's reply comes back
      as a ServiceNow comment, not as an email. So "send reply", "follow-up"
      and "read reply" must be operations of the intake channel, not
      hard-wired to Outlook. Decision 23's "ignore ServiceNow's emails" holds
      only for email-originated tickets.
    * **Beacon must not pick up its own tickets.** Tickets Beacon creates
      from email would otherwise come back as new ServiceNow intake. Filter
      them out by creator (Beacon's API account) or by a Beacon marker on the
      ticket.
    * **The guards change shape.** There is no To/CC list. The external guard
      relies on the caller's ServiceNow record (internal user or not) and on
      ticket visibility.
    * **App identification has a head start.** The ticket may already carry a
      configuration item or service. Use it as a strong identifier, but
      callers often pick it wrongly, so still run identifier matching on the
      text.
    * **Volume is unknown.** Portal tickets may far outnumber the ~100 emails
      a day. Cost, Foundry quota, approval queues and agent load must be
      re-estimated before this intake is switched on.
    * **Duplicate tickets already exist.** The ticket already exists, so the
      "one ticket per user" and duplicate rules become "link to a parent",
      never "create".

30. **Services module (Phase 1), decided 2026-12-16.**
    * **Naming.** "App" is now **service** everywhere. Not "catalog" or
      "catalog item", which clash with ServiceNow's Service Catalog.
    * **Synced only.** Services are never created by hand. They come through
      a Beacon-owned `ServiceSource` adapter interface that is not specific to
      ServiceNow. ServiceNow CMDB is the first implementation; the CI table
      (business applications or another class) and filter are configurable.
      Other systems may implement the interface later.
    * **Settings in a YAML file in git.** Source, table, filter, schedule,
      field mapping and change rules. They change only through a new
      deployment, never by live reload. Secrets stay in the secrets store
      (Key Vault was assumed; hosting is now AWS, see decision 32).
    * **Change rules.** New services are added automatically (they route
      nothing until someone adds identifiers). Low-risk field changes apply
      automatically and are logged. Support-group changes are held for an
      admin. More than N changes holds the whole sync and alerts admins.
    * **Locked rules (not configurable).** Removals, retirement and leaving
      the filter are always held.
    * **Guards.** A dry-run preview on the pull request; a fingerprint of the
      sync settings, so the first run after a settings change is held for
      review; a runtime "pause service sync" switch in the UI.
    * **Held changes** are approved or rejected in the admin UI. Rejections are
      remembered.
    * **Never deleted, only retired.** A retired service is view-only history.
      It is never used for identifying, matching, routing or anything else.
      Mail that would have matched it is treated as unmatched.
    * **Identifiers** stay Beacon-owned and are edited in the UI.

    **Supersedes:** decision 18 (admin filters in the UI; "retired apps drop
    to approval mode"); the build path's "hand-loaded or one-time CMDB import"
    in slice 1 and "scheduled CMDB sync" in slice 5 and the deferred list;
    open question 9; second-review R14's "two missed syncs"; mock screens P1-4
    (Import CSV, Add app), P1-5 (editable support group, Retire button) and
    L-8 (filter editor in the UI); the AppRegistry wording in
    `beacon_architecture.md`.

    **Accepted from the third review (2026-12-16):**
    * S1: the adapter returns the complete set or fails. Zero rows or a
      sharp drop since the last run is a failed run with an alert, never a
      list of removals.
    * S2: filter and mapping fields are checked against the source's
      dictionary before fetching, and in validation and preview.
    * S3: Phase 1 refuses a change of source or table. A real move is a
      one-off migration that carries identifiers across.
    * S4: the service state machine (active, retire_pending, retired,
      reactivation_pending). Pending values do nothing until approved.
      Retired services are removed before matching. Reactivation comes only
      from the source and is always held.
    * S5: a missing, empty or invalid support group falls back to the
      default triage group, with the reason recorded. Groups are checked at
      sync, and held routing changes have an age alert.
    * S6: older designs are ignored rather than rewritten. Where any older
      decision, mock or document differs, decision 30 wins.

    * A6 rejected: there is no Beacon-owned "Route to" override. A service
      with no support group always goes to the default triage group. A service
      with a wrong but valid group routes to that group until the CMDB is
      fixed; the agents there reassign in ServiceNow.

    * A1 accepted: no preview on the pull request (CI cannot get production
      access). The pull request runs only a credential-free check of the
      YAML format and allowed values. The first sync after a deploy that
      changes the sync settings is held, and admins review the full list of
      changes in the UI. This replaces the "dry-run preview on the pull
      request" guard above.

    * A2 accepted: if the sync settings are invalid at startup, or a field
      name fails the pre-fetch check, Beacon switches off only the service
      sync and raises an alert. Mail intake and matching keep running on the
      stored services. No "last good" copy is kept, so git always shows what
      runs. This replaces "keep last good config".

    * A3 rejected: per-field change rules stay configurable in the YAML
      file. Only a few senior developers change them, and changes are tested
      in a lower environment before production. Guards kept: removal and
      reactivation holds stay locked in code, and the admin UI shows the
      change rules in effect, so a weakened rule is visible.

    * Decided 2026-12-16 (details in `services_open_items.md`):
      * A4: support-group changes stay held; a held routing change older than
        1 working day raises an alert.
      * A7: no manual retire.
      * A8: Beacon ships with `schedule: off`; the first sync is always run
        by hand from the command line.
      * A9: the YAML rules apply as designed from day one.
      * A11: a removal is raised on the first missing run.
      * S7: one record per sync run, with alerts on failure, staleness, whole-
        sync holds, old held changes and long pauses.
      * S8: one held change per service and field; a newer value replaces it;
        a revert cancels it; approval checks the value is still current; a
        rejection is raised again only for a different value.
      * S9: N counts only risky changes and is configurable in YAML. While a
        batch is held nothing from that run applies; only one held batch at a
        time; approve per item, no "accept all".
      * S10: the first fill is held once and approved as a set. The command-
        line run has an argument that skips the N limit; it exists only on the
        command line.

      * S11: the fingerprint covers only source, table, filter, mapping,
        `active_when` and change rules, and is compared with the last
        approved run.
      * S14: alerts are a banner in the Beacon UI only. No email, no Teams.
      * S16: the synced name is display only; name identifiers are
        Beacon-owned.
      * S17: one sync status line with a named reason.
      * S19: the synced table is the one incidents already use as CI
        (applications; the author confirms with the ServiceNow team).
        "Active" is an `active_when` rule in YAML. Phase 1 tickets set the CI
        and the assignment group.
      * S23–S34: accepted as written, including S26.

    **Still open:** A5 (pause and queue design), A10 (adapter fields), and
    whether the S10 command-line argument skips only the N limit. and the major and minor
    findings S7–S34.

31. **Language and queue direction (2026-12-16).**
    * Beacon is written in **Python with FastAPI**, because the team knows
      Python. Rust was weighed and not chosen. This answers open question 20.
    * The queue module is **inspired by Laravel Queues**: job classes,
      `dispatch()`, named queues, tries, backoff and timeout, a lease
      (`retry_after`), a failed-jobs table with retry, unique jobs, "without
      overlapping" per key, delays and a scheduler. It is not built with
      Laravel.
    * Phase 1 copies only those features. Batching, chaining, rate limiting,
      events and swappable drivers other than Postgres are left out; only the
      driver seam is designed.
    * Rule: jobs run at least once, never exactly once. Every job that
      changes an outside system must be safe to run twice. Ticket creation
      looks up the email's unique ID on the ticket before it creates one.
    * Rule: a job's timeout must be shorter than its lease (`retry_after`).
      The queue enforces this in code.
    * **Beacon writes its own Postgres queue engine** (decided 2026-12-16).
      Procrastinate, the most established Postgres-only Python queue, is not
      in the company's internal package registry (Artifactory), so it cannot
      be used. Beacon owns the lease, crash, retry and lock edge cases, and
      the queue needs its own design and test plan.
    * **Naming:** Beacon says **task**, not job (task classes, `queue_tasks`
      table, failed tasks, `dispatch()` of a task). Design notes are in
      `queue_design.md`.
    * Uniqueness has two kinds, as in Laravel: unique while waiting, and
      unique until finished. Service sync and per-email tasks are unique until
      finished: a second request while one is waiting or running is refused
      and recorded, never queued behind it.
    * **Two emails from one thread are never processed at once** (decided
      2026-12-16; options in `thread_concurrency_options.md`). Two layers:
      * In the queue: mail tasks carry `overlap_key = thread:<conversationId>`.
        The worker takes a Postgres advisory lock on it before running. If it
        is taken, the task goes back to the queue after 10 seconds without
        using an attempt, with its own limit (alert after 30 minutes of
        bouncing). The worker keeps one database connection while it holds the
        lock; Postgres releases the lock if the worker crashes, times out or
        loses its connection.
      * At ticket creation: a `mail_threads` table with a unique thread key.
        A task claims the thread (`state = creating`) in a short transaction
        before calling ServiceNow. A second task sees the claim and waits or
        links. A `creating` claim older than the task's lease can be taken
        over, and the ServiceNow lookup by message ID stops a duplicate ticket.
      * Thread key: Graph `conversationId`, with `In-Reply-To`/`References`
        matched against stored message IDs as a fallback.

32. **Hosting for Phase 1 (2026-12-16).** Beacon runs on **one AWS EC2
    instance**. Only one copy of Beacon runs at a time in Phase 1.
    Consequences:
    * Earlier Azure hosting assumptions (Container Apps, Key Vault, App
      Insights, Azure Monitor) no longer hold. Foundry (Azure) and Microsoft
      Graph are still called over the internet from AWS. Where secrets live
      on AWS is still open (decision 30's "Secrets stay in Key Vault" is
      reworded to "secrets stay in the secrets store").
    * No container platform restarts processes, so a process supervisor
      (systemd, like Laravel's use of Supervisor) runs the web app, the
      workers, the scheduler and the mail poller, and restarts any that exit.
      The queue's timeout design (a worker exits on timeout) depends on this.
    * With one instance the scheduler can't fire twice from two machines. It
      still uses a unique key per scheduled run, so a restart or a second
      instance later can't double-fire.
    * One instance is a single point of failure. While it is down, mail waits
      in the mailbox and is read on restart. Queue state is only as safe as
      the Postgres it lives in.
    * **Postgres runs on Amazon RDS**, separate from the EC2 instance. Backups
      and point-in-time restore come from RDS, so losing the instance loses no
      queue or service data. Workers must
      reconnect after an RDS restart or failover, and a task whose connection
      dropped is retried like any other failure.
    * **No pgvector** (author, 2026-12-16). This replaces decision 22's
      "with pgvector for search". Phase 1 is not affected: its only AI call
      classifies incident or request and searches no knowledge. For the later AI-answer phase it is already
      decided: **no embeddings and no search.** Once one service is matched
      by identifier, all of that service's knowledge (its rewritten runbook
      and pages) is sent to the AI as context. Reasons: the service is
      already known, so search adds nothing, and embedding and storing all
      knowledge is extra work and cost.
      Consequences to manage in that phase:
      * every AI call carries the whole knowledge of one service, so token
        cost grows with knowledge size; Foundry prompt caching on the
        repeated knowledge prefix should reduce it *(check)*;
      * a per-service knowledge size limit, with a warning when a service
        goes over it, because very long context can exceed the model limit
        and lowers answer quality;
      * the moderator-approved AI-readable rewrites (decision 20) keep each
        service's knowledge short.

33. **Intake sources behind one interface (2026-12-16).** Email is one kind
    of intake source. Beacon defines an `IntakeSource` interface that is not
    specific to Outlook. Phase 1 builds one implementation: the Outlook
    mailbox through Microsoft Graph. Later sources may be another mailbox
    (for example Gmail), an API that other systems post to, ServiceNow
    tickets (decision 29) or Teams.
    * **Two shapes of source.** *Pull* sources (Graph, Gmail) are polled by
      Beacon. *Push* sources (an API) send items to a Beacon endpoint. Both
      end the same way: a normalised **intake item** is stored and a task is
      dispatched to the intake queue with
      `unique_key = intake:<source>:<item id>`.
    * **Pull sources** keep a cursor (for Graph, the delta link). The cursor
      is saved in the same transaction as the new items and tasks, so a crash
      never loses or doubles an item.
    * **Outlook in Phase 1 is polled only**, using a Graph delta query. No
      push notifications (they need a public endpoint and subscription
      renewal, and still need polling as a backup). Proposed interval: 30
      seconds, set in YAML.
    * The adapter does no business logic: it reads, translates to an intake
      item, and (later) sends replies through its own channel (decision 29).
      Matching, classification and ticket creation are Beacon core.
    * **Marking and filing in the channel** (author, 2026-12-16). After a
      message is processed, a `SettleMessage` task asks the channel to show
      the outcome its own way, where it can (`can_mark`, `can_file`). For
      Outlook: a category (for example `Beacon: INC0012345`) and a move out of
      the Inbox into a dated folder from a YAML template (for example
      `Incidents/{yyyy}/{mm}-{Month}`). Marks and folders are for people only;
      Beacon never reads them back. Needs `Mail.ReadWrite` on the support
      mailbox and Graph immutable IDs. Details: `channel_interface.md`
      sections 9–11.
    * **Decided outcomes for Outlook:** needs a person → stays in the Inbox,
      tagged `Beacon: Needs a person` plus the ticket number if one was
      created. Failed → stays in the Inbox, tagged `Beacon: Error`. All other
      outcomes are filed after processing. A later successful retry replaces
      Beacon's own earlier tags.
    * **Queue tasks carry only an ID** (the stored message's ID). The worker
      calls the channel at named stages: `on_processing`, `prepare` (noise,
      threading, cleaning), `on_retrying`, `on_processed` (tags and filing)
      and `on_failed`. `on_processed` and `on_failed` run in their own
      `SettleMessage` task, so a filing failure never re-runs ticket
      creation. All channel rules live in the channel; the queue and the core
      know nothing about email. Details: `channel_interface.md` section 12.
    * The interface is named **`Channel`** (`PolledChannel`,
      `PushedChannel`), as the author's "Outlook channel" wording adopts.
    * **Source-specific rules live inside each intake source** (author,
      2026-12-16). Each source has its own noise configuration. For email
      that means noise rules on headers, threading (`conversationId`,
      `In-Reply-To`), the external-address check on To and CC, and stripping
      quoted text and signatures. Beacon core works only on the normalised
      intake item and never reads email fields.

34. **Class naming and AI calls (2026-12-18).**
    * `Task` (framework) has lifecycle hooks with Celery names: `on_start`,
      `run`, `on_success`, `on_retry`, `on_failure`, `on_finish`.
    * `Channel` and `ServiceSource` (adapters) have verbs only. Channel:
      `check`, `fetch` (polled), `normalize`, `update_status(raw, status,
      outcome)`. ServiceSource: `check`, `fetch_all`.
    * Email clean-up stays in Python. One AI call per email, after service
      matching, returns the kind, the ticket title and a summary. The ticket
      also carries the original email text.
    * Details and an example: `channel_interface.md` section 15.

35. **Workflow engine: DBOS Transact (2026-12-18).** Beacon uses the `dbos`
    Python package (MIT, in Artifactory), without DBOS Conductor, for queues,
    workflows, saved steps, retries, schedules and waits. It replaces Beacon's
    own queue engine (`queue_design.md`) and `workflow_engine.md`, which stay as
    the fallback design. See `dbos_comparison.md`.
    * One message is one workflow. Its ID and every idempotency key use
      Beacon's own IDs (`message:<channel>:<id>`), never `DBOS.workflow_id`,
      because a forked workflow gets a new ID.
    * One email per thread: a partitioned queue with
      `partition_concurrency=1`, keyed by the conversation key (the message's
      own ID when it has none).
    * One service sync at a time: `deduplication_id`.
    * Each worker process has a fixed `executor_id`; systemd restarts it and
      it recovers its own work.
    * `application_version` is set by Beacon, not the default code hash. The
      deploy runbook drains work first, or forks stranded runs onto the new
      version afterwards.
    * Every outside call has its own timeout. The stop switch and "service
      sync enabled" stay Beacon's own flags. Step results use a JSON
      serializer.
    * Still to test: Postgres on the RDS version, two worker processes,
      schedules, table growth and clean-up.
    * Fallback, if DBOS fails those tests: Absurd (Earendil Works), after
      checking its per-key limit, deduplication, schedules, licence and
      Artifactory availability; then Beacon's own engine.

36. **Channel naming and hooks (2026-12-18). Hooks superseded by decision 38.** Replaces the "verbs only" part of decision 34
    for channels. `PolledChannel` is renamed `PulledChannel`, to pair with `PushedChannel`.
    Channels keep verbs for what Beacon asks of them (`check`, `fetch`, `start_cursor`,
    `normalize`, `authenticate`, `parse`) and gain `on_` hooks for what has happened:
    `on_start`, `on_success`, `on_noise`, `on_failure`. They default to doing nothing, and
    exactly one end hook runs per message. `update_status` is removed. There is no `on_retry`,
    because DBOS retries inside a step. See `dbos_patterns_for_beacon.md` section 9.

37. **Workflows, queues and workers (2026-12-18).** Each channel names its own workflow in
    YAML (`workflow: process_support_email`), so two Outlook mailboxes can be handled
    differently; `kind` still picks the class that talks to the source. Workflows are short and
    call shared steps. Each channel has its own
    queues, `pull:<channel>` and `messages:<channel>`, so one channel can't take another's
    slots. Workers are listed in YAML with the channels they serve; each has a fixed, unique
    name from its systemd unit and listens only to its channels' queues. Every queue has
    exactly one worker, checked at start-up. Phase 1 runs one worker. Recovery works per
    worker by name on one machine; more than one machine means revisiting Conductor. See
    `dbos_patterns_for_beacon.md`.

38. **Channels only talk to their system (2026-12-18).** Replaces decision 36's hooks. A
    channel class wraps one outside system and holds only calls to it: `OutlookChannel` reads,
    searches, tags, creates and removes folders, and moves mail. No `on_start` / `on_success` /
    `on_noise` / `on_failure`, no `normalize`, no noise rules. Everything Beacon decides is in
    the channel's workflow, which calls thin steps around channel methods and ends with its own
    explicit actions. Pulled channels share only `start_cursor` and `fetch`; pushed channels
    share `authenticate` and `parse`. See `dbos_patterns_for_beacon.md` sections 6 and 8.

39. **Four fixes to the DBOS design (2026-12-23).** They resolve the review's four blockers
    (`dbos_design_review.md` R1 to R4). Details are in `dbos_patterns_for_beacon.md`.
    * **Replies (R2, section 8.3).** A reply on a thread that already has a ticket creates no
      new ticket and makes no AI call. It is tagged "Beacon: Reply to INC…" and stays in the
      Inbox for a person. In Phase 1 this replaces "update that thread's ticket" in decision 13,
      because Phase 1 never edits a ticket. Someone has to watch the Inbox for replies.
    * **Handled messages (R1, section 7.3).** `raw_messages.handled_at`, in Beacon's own schema,
      records that a message is done. The orphan check and the cleanup both use it, so deleting
      old DBOS runs can't cause email to be processed again.
    * **Stuck messages (R3, section 7.4).** A message with no outcome after 30 minutes is flagged.
      If its run is over, it gets an error outcome and the "Beacon: Error" tag; if the run is
      still waiting or running, it only shows in the banner. The banner works when the worker
      is down.
    * **Ticket key (R4, section 8.2).** `beacon:<env>:` plus a hash of the channel and the
      Outlook immutable message ID, saved in ServiceNow's `correlation_id`. To confirm with the
      ServiceNow team: field length, index, other users of the field, and business rules.

**Superseded first-review text:** Analysis items 2 (per-app threshold
location), 9 (setting changed knowledge aside), 11 (approval inside
ServiceNow), and 13 (monitoring mail is now treated as noise in the draft;
second review R10 asks to revisit this).

### Open questions for the author (in priority order)

Re-ranked after the second review. R-numbers refer to the second review in the
Analysis section.

1. **Stop/go and phase gates.** What are the stop/go criteria, the exit
   numbers for each phase, and the components each phase needs? (R6)
2. **Reconciliation.** How often does Beacon read ServiceNow, and which
   changes count as "outside Beacon"? (R2)
3. **ServiceNow licensing.** Is a single integration account acceptable under
   the ServiceNow licence? Procurement needs to confirm this. (R3)
4. **ServiceNow instance facts.**
   * Is there an "Awaiting Caller" state, and does it pause the SLA?
   * Are there reminder or auto-resolve jobs?
   * What is the auto-close setting?
   * Which close codes are used?
5. **Outage parent.** Who creates the parent incident? When does the pause
   start? What happens to children's follow-ups? Are tickets raised outside
   Beacon counted? (R10)
6. **Settings ownership.** Who owns each setting? What may the Read role see?
    Who handles unmatched mail? (R15)
7. **Moderators.** How many moderators are there, and roughly how many pages
    does each app have? Is a re-rewrite after an edit automatic or on request?
    (R12)
8. **Thresholds.** What minimum sample size allows a per-app threshold, and
    which embedding model is used and pinned? (R13)
9. **CMDB.** Which class, which key, which relationships give servers and
    URLs, and what guard against mass changes? (R14)
10. **Cutover and rollback.** What are the runbooks, and how does shadow mode
    get its copy of the mail? (R7)
11. **Follow-ups.** Fixed templates or AI-written? Business days? One-click
    "Fixed" / "Still broken" links? (R9)
12. **Dropped on purpose?** Were monitoring mail and information-only answers
    dropped deliberately? When does the learning loop ship?
13. **Merged reporters.** Keep the "one ticket per user = off" setting, and if
    so, with a person confirming each merge? (R11)
14. **Data and recipients.** Do emails with an external participant get a
    ticket and an acknowledgement? Can the AI answer Customer Service when it
    writes for an external user?
15. **Incident vs request.** Does version 1 create incidents only?
16. **Moving monitoring alerts.** Can monitoring alerts move off the support
    mailbox?
17. **Ownership and data rules.** Who owns identifiers and queues per app?
    What are the data rules (retention, personal data, region, encrypted
    mail)?
18. **ServiceNow licences.** Which are held: Now Assist, Predictive
    Intelligence, Major Incident Management, Knowledge Management?
19. **Second systems.** Does any second system (Teams, SharePoint, another
    ticketing tool) have a date?
20. **Language.** What language and runtime is Beacon written in? This
    decides the queue library.
21. **Reply wording.** What does a user-facing AI reply say, and how does a
    user reach a person?

### Recommended build path (replaces "Proposed staging" below)

The author asked how to build this given the review findings. This section is
that recommendation.

**Most "blockers" are not reasons to stop.** They are questions a design must
answer. After decisions 23–28:

* R1–R4 are decided.
* R5 and R8 are accepted risks.
* R6 is answered by the build order below.
* R7 is a runbook written before go-live.

**What really blocks.** Only two things can stop the project, and neither is
design work:

1. **Access with long lead times.**
   * Graph mail access limited to the support mailbox.
   * The Okta app registration.
   * The ServiceNow API account.
   * Foundry quota.

   Request all four now. They can take weeks.
2. **ServiceNow licensing for one API account acting for many agents.** Ask
   procurement now. If the answer is no, approvals move into ServiceNow, which
   changes the triage page.

**Build in thin slices.** Each slice works on its own, gives the team some
value, and produces the numbers that decide the next slice. Build only what
the current slice needs.

| Slice | What gets built | Value to the team | What it measures | Gate to the next slice |
| --- | --- | --- | --- | --- |
| **1. Triage without AI** | Outlook intake into the Postgres task queue; noise rules; app identifiers (a hand-loaded or one-time CMDB import of the apps); ServiceNow ticket and acknowledgement; triage page with handoff queue and reply box; Okta sign-in with simple roles; kill switch; decision record. Runs 2 weeks in shadow mode first (records only), then live. | Nobody reads the raw mailbox or types tickets. | Volume per app, noise-filter misses, app-match accuracy (agents correct the app), no-match and multi-match rates. | App match accuracy of 90% or more; noise misses under 1% in the weekly sample; agents use the triage page instead of the mailbox. |
| **2. AI drafts, people send** | Knowledge mapping and AI rewrites for the **10 busiest apps** from slice 1 data only; moderator approval; drafts shown to agents in the triage page; agents approve, edit or reject with a one-click reason. Nothing is sent to users without an agent pressing send. | Agents start each answer from a draft instead of a blank page. | Approved-unchanged, edited and rejected rates per app; reasons; moderator hours per app. | **Stop/go point (proposed default):** after 3 months, if fewer than 20% of drafts for those 10 apps are approved unchanged, stop the AI-answering part and keep slice 1. |
| **3. Waiting for the user** | "Waiting for user" state; template follow-ups; one-click "Fixed" / "Still broken" links; propose-resolve list for agents; ServiceNow reconciliation. | Tickets close on evidence, not on guesswork. | Confirmation rate; soft reopens within 7 days. | Follow-up and confirmation flow runs a month without duplicate sends or stuck tickets. |
| **4. Auto mode, earned** | Auto mode per app, switched on only for apps that pass the bar; outage pause; the rest of the settings layer. | The routine questions for the best-documented apps need no agent time. | Auto-sent answers, reopens, audited samples. | **Proposed bar per app:** at least 50 drafts, 90% or more approved unchanged, and no rejected draft for "wrong or unsafe" in the last 30 days. |
| **5. Widen** | More apps (onboarded in batches by volume); scheduled CMDB sync; learning loop; SharePoint adapter; ServiceNow-ticket intake (decision 29); Teams. | More coverage. | Same measures, per intake. | Each new intake re-estimates volume, Foundry quota and agent load first. |

**Deferred until a slice needs it:**

* scheduled CMDB sync (slice 1 uses a hand-loaded or one-time import);
* per-app thresholds (one global threshold until an app has 50 or more
  drafts);
* "one ticket per user = off";
* the learning loop;
* child-page discovery for SharePoint;
* the AI app suggestion for unmatched mail.

**Why this order.**

* Slice 1 removes the manual triage and ticketing work. That is the most
  certain saving, and it needs no AI.
* Slice 2 is the cheapest way to learn whether AI answers are worth it. It
  costs moderator time on 10 apps, not 100. Agents see every draft, so a bad
  draft costs a click, not a wrong email to a user.
* Your decisions on stale and unapproved knowledge (decision 28) carry the
  least risk in this order. They only start to matter in slice 4, and only for
  apps that have already shown a strong record.

**The numbers in this table are proposals.** The 90%, 20%, 50 drafts and 3
months are starting points for the author to confirm or change.

### Proposed staging (first review, superseded by the build path above)

Each phase has numeric exit checks and a named approver.

* **Phase 0, no new code.**
  * Exchange rules move noise into a folder.
  * Monitoring alerts move off the mailbox where possible.
  * Labelling study and baseline measurements.
  * Request Graph and Foundry access (long lead time).
* **Phase 1, shadow.** Read a copy of the mail; normalise, link, filter and
  match. Only record decisions, and compare them with what people did.
* **Phase 2.** Tickets and acknowledgements, app identification, the external
  guard, and a decision record on each ticket.
* **Phase 3.** AI draft posted as an internal ServiceNow work note, using
  search over mapped pages.
* **Phase 4.** User replies in approval mode for an allowlist of apps.
* **Phase 5.** Auto mode for apps or knowledge items with a proven record.
* **Phase 6.** Learning loop, Teams and SharePoint adapters.

### Suggested document split for `/egm-draft`

The concept is too large for one design document:

1. An overview document.
2. The case pipeline: ingestion, linking, matching, ticketing, guards, the
   handoff, the settings screen.
3. The knowledge system: mapping, sync, change detection, search.
4. AI answering and the learning loop.
