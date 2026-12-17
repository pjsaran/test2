# Beacon: rough mock screens

* **Author:** pjsaran
* **Date:** 2026-12-15
* **Based on:** `concepts_brief.md` (decisions 1–29 and the recommended build
  path), plus the Phase 1 scope you set after it.
* **Status:** Rough wireframes for discussion. They show what each screen
  contains and does, not how it looks.

## How to read this

* Each screen has a **Phase** tag:
  * **P1** is the Phase 1 scope you set: read mail, drop noise, find the app
    by identifier, ask AI whether the mail is an incident or a request,
    create the ticket, and stop there.
  * **Later** covers screens from the full brief (drafts, knowledge,
    follow-ups, auto mode). They are drawn so Phase 1 leaves room for them,
    not because they should be built now.
* Each screen also lists the **roles** that can use it (decision 17):
  Read, Agent, Moderator, Admin. A higher role can do everything a lower one
  can.
* `[ Button ]` is a button, `( )` and `(•)` are radio buttons, `[ ]` and
  `[x]` are checkboxes, and `▾` is a dropdown.
* Data in the mocks is made up.

## Screen map

```
Beacon (Okta sign-in)
│
├── P1  Inbox log ........... every email Beacon read and what it did with it
│   └── P1  Email detail .... the decision record for one email
├── P1  Needs a look ........ tickets Beacon created with a weak decision
├── P1  Apps ................ app list, CSV import
│   └── P1  App detail ...... identifiers, support group, test against mail
├── P1  Noise rules ......... what Beacon ignores, with test against mail
├── P1  Admin
│   ├── P1  Settings & stop switch
│   ├── P1  Queue health
│   └── P1  Users & roles (read-only list, roles come from Okta groups)
│
└── Later
    ├── Triage workspace with AI drafts (approve / edit / reject / reply)
    ├── Waiting for user (follow-ups, propose resolve)
    ├── Knowledge mapping per app (pages, child pages, exclusions)
    ├── Rewrite review (moderator)
    ├── Knowledge health (nightly page check)
    ├── Learned from tickets (approval queue)
    ├── Possible duplicate or outage
    └── CMDB sync filters
```

---

## P1-1. Inbox log

**Roles:** Read and above. **Purpose:** one place to see every email Beacon
read and what it did. This replaces watching the mailbox.

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ BEACON   Inbox log | Needs a look (7) | Apps | Noise rules | Admin     S. Agent ▾    │
├──────────────────────────────────────────────────────────────────────────────────────┤
│ Mode: LIVE   Queue: 0 waiting, oldest 4s   Today: 241 read · 97 tickets · 144 noise   │
├──────────────────────────────────────────────────────────────────────────────────────┤
│ Search [ sender, subject, ticket no, app ...             ]  Date [ Today ▾ ]          │
│ Outcome ▾ [All]  App ▾ [All]  Type ▾ [All]  [ ] Only weak decisions                  │
├──────┬──────────────────────┬───────────────────────────┬──────────┬──────┬──────────┤
│ Time │ From                 │ Subject                   │ App      │ Type │ Outcome  │
├──────┼──────────────────────┼───────────────────────────┼──────────┼──────┼──────────┤
│ 09:42│ a.khan@corp.com      │ Payroll portal 500 error  │ PayPortal│ INC  │ INC00123 │
│ 09:40│ noreply@monitor.corp │ [OK] disk check srv-db-04 │ –        │ –    │ Noise    │
│ 09:38│ j.lee@corp.com       │ Need access to HR reports │ HRDash   │ REQ  │ REQ00456 │
│ 09:35│ m.ortiz@corp.com     │ Re: INC00098 still broken │ Timesheet│ –    │ Updated  │
│      │                      │                           │          │      │ INC00098 │
│ 09:31│ p.shah@corp.com      │ System is slow today      │ ⚠ none   │ INC  │ INC00122 │
│      │                      │                           │          │      │ (default │
│      │                      │                           │          │      │  group)  │
│ 09:30│ k.wu@corp.com        │ Out of office             │ –        │ –    │ Noise    │
│ 09:22│ r.das@corp.com       │ CRM and Billing both down │ ⚠ 2 apps │ INC  │ INC00121 │
├──────┴──────────────────────┴───────────────────────────┴──────────┴──────┴──────────┤
│ Showing 1–50 of 241                                              [ Export CSV ]       │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

**Notes**

* **Outcome** is one of: Ticket created, Ticket updated (reply on a known
  thread), Noise (with the rule that matched), Failed (with the error),
  Shadow (recorded only, no ticket).
* **Weak decisions** (⚠) are: no app matched, more than one app matched, AI
  unsure about incident vs request, or AI call failed. They also appear in
  *Needs a look*.
* The top bar shows the mode (LIVE, SHADOW or STOPPED) on every screen, so
  nobody forgets Beacon is stopped.

---

## P1-2. Email detail (decision record)

**Roles:** Read and above can view. Agent and above can act.
**Purpose:** show exactly why Beacon did what it did, step by step.

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ ← Inbox log      Payroll portal 500 error                      Ticket: INC00123 ↗    │
├───────────────────────────────────────────┬──────────────────────────────────────────┤
│ EMAIL                                     │ WHAT BEACON DID                          │
│ From:  a.khan@corp.com                    │                                          │
│ To:    support@corp.com                   │ 1 Read      09:42:03  msg-id <ab12@...>  │
│ CC:    –                                  │ 2 Noise     not noise (no rule matched)  │
│ Date:  15 Dec 2026 09:41                  │ 3 Thread    new thread, no ticket token  │
│ Attachments: screenshot.png (copied to    │ 4 App       PayPortal                    │
│              ticket)                      │    matched: URL host                     │
│                                           │      "payroll.corp.com"  (strong)        │
│ Hi team,                                  │    matched: keyword "payslip"  (weak)    │
│ When I open https://payroll.corp.com/     │    ignored: text in quoted reply and     │
│ payslips I get a 500 error since this     │      signature                           │
│ morning. Can you check?                   │ 5 AI type   INCIDENT   (sure)            │
│                                           │    reason: "reports an error on a page   │
│ Thanks, Aisha                             │    that used to work"                    │
│ ─ ─ quoted text hidden [show] ─ ─         │    model: beacon-live · 412 tokens       │
│                                           │ 6 Ticket    INC00123 created 09:42:07    │
│                                           │    group: Payroll Support                │
│                                           │    caller: a.khan@corp.com               │
│                                           │    work note written ✓                   │
├───────────────────────────────────────────┴──────────────────────────────────────────┤
│ Wrong? Fix it in ServiceNow, then tell Beacon so it learns:                           │
│ [ Wrong app… ]   [ Wrong type… ]   [ Should have been noise… ]                        │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

**Notes**

* The work note Beacon writes on every ticket (draft wording):

  > Created by Beacon from email "<subject>" from <sender> at <time>.
  > App: PayPortal (matched by URL host payroll.corp.com).
  > Type: Incident (AI: reports an error on a page that used to work).
  > Original email and attachments attached.

* **In Phase 1, Beacon does not change a ticket after it creates it.** The
  three "Wrong …" buttons do not touch ServiceNow. They record the
  correction in Beacon. Admins use those records to fix identifiers and
  noise rules, and they give you the app-match accuracy number the build
  path needs (slice 1 gate: 90% or more).
* "Wrong app…" asks for the right app and offers "Add an identifier from
  this email" (for example, a URL host or server name found in the text).
* There is no Undo on ticket creation. A ticket cannot be un-created.

---

## P1-3. Needs a look

**Roles:** Agent and above. **Purpose:** a short daily list of tickets
Beacon created on a weak decision, so a person checks them in ServiceNow.

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ Needs a look (7)                                    Reason ▾ [All]   [ ] Mine only   │
├──────────┬────────────────────────────┬───────────────────────────┬──────────────────┤
│ Ticket   │ Subject                    │ Why it's here             │                  │
├──────────┼────────────────────────────┼───────────────────────────┼──────────────────┤
│ INC00122 │ System is slow today       │ No app matched → default  │ [ Open ] [Done…] │
│          │                            │ triage group              │                  │
│ INC00121 │ CRM and Billing both down  │ 2 apps matched: CRM,      │ [ Open ] [Done…] │
│          │                            │ Billing → default group   │                  │
│ INC00119 │ Can you change my manager  │ AI unsure: incident or    │ [ Open ] [Done…] │
│          │ in HRDash?                 │ request → made incident   │                  │
│ INC00117 │ Re: old issue from 2024    │ Reply to a closed ticket  │ [ Open ] [Done…] │
│          │                            │ → new ticket, linked      │                  │
│ INC00115 │ (no subject)               │ AI call failed → made     │ [ Open ] [Done…] │
│          │                            │ incident, default group   │                  │
└──────────┴────────────────────────────┴───────────────────────────┴──────────────────┘

  Done… opens:
  ┌───────────────────────────────────────────────────┐
  │ Mark INC00121 as checked                          │
  │ What did you do?                                  │
  │ ( ) Beacon was right, nothing changed             │
  │ (•) I changed the app in ServiceNow to: [Billing▾]│
  │ ( ) I changed the type in ServiceNow              │
  │ ( ) It was noise, I closed the ticket             │
  │ [ ] Add identifier from this email: "billing-     │
  │     api.corp.com" → Billing       (unticked)      │
  │                         [ Cancel ]  [ Mark done ] │
  └───────────────────────────────────────────────────┘
```

**Notes**

* "Done" always needs an answer. The answer feeds the accuracy numbers.
* "Add identifier" starts unticked. Adding an identifier changes routing for
  all future mail, so it is never the default.
* **Open question:** is this list needed in Phase 1, or does the default
  triage group in ServiceNow already do this job? If the default group works
  the no-app tickets in ServiceNow anyway, this screen can shrink to a filter
  on the Inbox log.

---

## P1-4. Apps

**Roles:** Read and above can view. Admin can import and edit.

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ Apps (104)                         [ Import CSV ]  [ Export CSV ]  [ + Add app ]      │
│ Search [                    ]   Status ▾ [Active]                                     │
├────────────────┬─────────────────────┬─────────────┬───────────┬────────┬────────────┤
│ App            │ Support group       │ Identifiers │ Mail (30d)│ Match  │ Status     │
│                │                     │             │           │ fixes  │            │
├────────────────┼─────────────────────┼─────────────┼───────────┼────────┼────────────┤
│ PayPortal      │ Payroll Support     │ 6           │ 212       │ 2      │ Active     │
│ HRDash         │ HR Systems          │ 4           │ 180       │ 9 ⚠    │ Active     │
│ CRM            │ Sales Apps          │ 8           │ 150       │ 1      │ Active     │
│ Timesheet      │ Workforce Apps      │ 3           │ 96        │ 0      │ Active     │
│ LegacyFax      │ Infra Support       │ 0 ⚠         │ 0         │ 0      │ Active     │
│ ...            │                     │             │           │        │            │
└────────────────┴─────────────────────┴─────────────┴───────────┴────────┴────────────┘

  Import CSV (preview before anything changes):
  ┌──────────────────────────────────────────────────────────────────┐
  │ apps.csv — 104 rows                                              │
  │   98 unchanged · 4 new · 2 changed · 0 removed · 1 error         │
  │                                                                  │
  │   NEW      Expenses       group: Finance Apps                    │
  │   CHANGED  HRDash         group: HR Systems → HR Platform        │
  │   ERROR    row 57: support group "Fin Apps" not in ServiceNow    │
  │                                                                  │
  │ Rows with errors are skipped.          [ Cancel ]  [ Apply 6 ]   │
  └──────────────────────────────────────────────────────────────────┘
```

**Notes**

* Phase 1 loads apps from a CSV, as in the build path ("hand-loaded or
  one-time CMDB import"). Scheduled CMDB sync (decision 18) comes later.
  **This is still your open decision** from the canvas review.
* CSV columns (draft): app name, ServiceNow support group, ServiceNow
  configuration item (optional), identifiers (optional, `type:value`
  separated by `;`).
* The import never deletes an app. A missing row is reported, and an admin
  retires the app by hand.
* "Match fixes" counts "Wrong app" corrections in the last 30 days. A high
  count points at a bad or missing identifier.

---

## P1-5. App detail

**Roles:** Read and above can view. Admin can edit.

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ ← Apps    HRDash                                                   [ Retire app ]    │
├──────────────────────────────────────────────────────────────────────────────────────┤
│ Support group        [ HR Systems                ▾ ]   (from ServiceNow groups)      │
│ Configuration item   [ HRDash Prod               ▾ ]   (optional, set on ticket)     │
│ Request catalog item   uses the global one (see Settings)                            │
├──────────────────────────────────────────────────────────────────────────────────────┤
│ IDENTIFIERS                                                         [ + Add ]        │
├──────────────┬──────────────────────────┬──────────┬──────────────┬──────────────────┤
│ Type         │ Value                    │ Strength │ Hits (30d)   │                  │
├──────────────┼──────────────────────────┼──────────┼──────────────┼──────────────────┤
│ URL host     │ hrdash.corp.com          │ Strong   │ 120          │ [Edit] [Remove]  │
│ Server name  │ srv-hr-app-01            │ Strong   │ 14           │ [Edit] [Remove]  │
│ App name     │ HRDash, HR Dashboard     │ Strong   │ 41           │ [Edit] [Remove]  │
│ Keyword      │ manager change           │ Weak     │ 30           │ [Edit] [Remove]  │
├──────────────┴──────────────────────────┴──────────┴──────────────┴──────────────────┤
│ Weak identifiers match only when no strong identifier from another app matches.      │
│ Shared hosts (for example sso.corp.com) cannot be added; they are on the shared list.│
├──────────────────────────────────────────────────────────────────────────────────────┤
│ TEST BEFORE SAVING                                                                    │
│ [ Test my changes against the last 30 days of mail ]                                  │
│                                                                                      │
│   Result:  +12 emails would now match HRDash                                          │
│             3 of them currently match Timesheet → would become "2 apps" ⚠             │
│            −2 emails would no longer match HRDash                                     │
│            [ Show the 17 emails ]                                                     │
│                                                    [ Discard ]  [ Save changes ]      │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

**Notes**

* Identifier changes are saved together, after the test, not one field at a
  time.
* The test runs against stored past mail. It creates no tickets.
* Strength is set per identifier. The brief's rule: weak matches (keywords)
  are flagged, and text in quoted replies and signatures is ignored.

---

## P1-6. Noise rules

**Roles:** Read and above can view. Admin can edit.

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ Noise rules                                                      [ + Add rule ]      │
├────┬──────────────────────┬────────────────────────────────────┬──────────┬──────────┤
│ On │ Name                 │ Matches when                       │ Hits(7d) │          │
├────┼──────────────────────┼────────────────────────────────────┼──────────┼──────────┤
│ ✓  │ Auto-replies         │ header Auto-Submitted ≠ "no"       │ 210      │ [Edit]   │
│ ✓  │ Out of office        │ header X-Auto-Response-Suppress    │ 95       │ [Edit]   │
│    │                      │ or subject starts "Automatic reply"│          │          │
│ ✓  │ Monitoring           │ sender in monitor list (12)        │ 580      │ [Edit]   │
│ ✓  │ Newsletters          │ header List-Unsubscribe present    │ 40       │ [Edit]   │
│ ✓  │ Thanks-only replies  │ reply on known thread and body is  │ 33       │ [Edit]   │
│    │                      │ only thanks (short-text rule)      │          │          │
├────┴──────────────────────┴────────────────────────────────────┴──────────┴──────────┤
│ Rules never drop a reply on a thread that has an open ticket, except "Thanks-only".  │
│ [ Test all rules against the last 30 days ]   [ Show what was dropped today (144) ]  │
└──────────────────────────────────────────────────────────────────────────────────────┘

  Dropped mail, with a way back:
  ┌──────────────────────────────────────────────────────────────────────────────┐
  │ 09:30  k.wu@corp.com   "Out of office"   rule: Out of office                 │
  │ 08:12  ops@vendor.com  "Login broken?"   rule: Newsletters ⚠ looks like a    │
  │                                          real question  [ Create ticket… ]   │
  └──────────────────────────────────────────────────────────────────────────────┘
```

**Notes**

* "Create ticket…" sends the email back through the normal flow (app match,
  AI type, ticket) and records a "noise miss" for the slice 1 gate (under 1%
  missed).
* Noise rules are fixed rules, not AI (decision 8).

---

## P1-7. Settings and stop switch

**Roles:** Admin only (Read can view).

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ Settings                                                                              │
├──────────────────────────────────────────────────────────────────────────────────────┤
│ RUN MODE                                                                              │
│   ( ) LIVE     read mail and create tickets                                           │
│   (•) SHADOW   read mail and record what would happen; create no tickets              │
│   ( ) STOPPED  read nothing; mail waits in the mailbox                                │
│   Changing mode asks for a reason, and the change is logged.                          │
├──────────────────────────────────────────────────────────────────────────────────────┤
│ TICKETS                                                                               │
│   Default triage group (no app, or 2+ apps)  [ Service Desk Triage      ▾ ]          │
│   When AI is unsure or fails, create         (•) Incident  ( ) Request               │
│   Request catalog item                        [ General IT Request       ▾ ]          │
│     Required variables filled from the email:                                        │
│       short_description ← subject                                                    │
│       description       ← email body (quoted text removed)                           │
│       requested_for     ← sender                                                     │
│   Reply to a closed ticket older than        [ 30 ] days → new linked ticket          │
├──────────────────────────────────────────────────────────────────────────────────────┤
│ RECIPIENT GUARD                                                                       │
│   Internal domains   [ corp.com, corp.co.uk                     ]                     │
│   (Phase 1 sends no replies, so this only labels mail as "has external address".)    │
├──────────────────────────────────────────────────────────────────────────────────────┤
│ AI                                                                                    │
│   Foundry deployment  beacon-live      Daily token cap [ 2,000,000 ]                  │
│   Used for: incident vs request only.  Prompt version: v3  [ View prompt ]            │
├──────────────────────────────────────────────────────────────────────────────────────┤
│                                                         [ Discard ]  [ Save… ]        │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

**Notes**

* The catalog item comes from your answer: one specific catalog item is used
  for all requests. Its required variables and any approval workflow still
  need checking in ServiceNow.
* Shadow mode is how slice 1 starts: two weeks of records only, then live.
* "Save…" shows a summary of what changes before saving.

---

## P1-8. Queue health

**Roles:** Admin. Read can view.

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ Queue health                                                    Last refresh 09:45   │
├─────────────────┬──────────┬────────────┬──────────┬───────────┬─────────────────────┤
│ Queue           │ Waiting  │ Oldest     │ Running  │ Failed 24h│                     │
├─────────────────┼──────────┼────────────┼──────────┼───────────┼─────────────────────┤
│ mail-intake     │ 0        │ –          │ 1        │ 0         │ [ Pause ]           │
│ ticket-create   │ 2        │ 6s         │ 2        │ 1         │ [ Pause ]           │
│ batch           │ 0        │ –          │ 0        │ 0         │ [ Pause ]           │
├─────────────────┴──────────┴────────────┴──────────┴───────────┴─────────────────────┤
│ DEAD LETTERS (gave up after 5 tries)                                                  │
│ 08:03  ticket-create  "VPN not working"  ServiceNow 503 Service Unavailable            │
│        [ View email ]  [ Retry ]  [ Mark handled by hand… ]                           │
├──────────────────────────────────────────────────────────────────────────────────────┤
│ Mail watermark: last read 09:44:58 · Graph delta OK · ServiceNow API OK · Foundry OK  │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

**Notes**

* A dead letter means a real email has no ticket yet. Alerts fire when one
  appears or when the oldest waiting task is older than a set time.
* "Retry" is safe because ticket creation uses the email's unique ID as the
  duplicate key (decision 27).

---

## P1-9. Users and roles

**Roles:** Admin.

```
┌──────────────────────────────────────────────────────────────┐
│ Users (from Okta)                                            │
├──────────────────┬───────────────┬──────────────────────────┤
│ Name             │ Role          │ From Okta group          │
├──────────────────┼───────────────┼──────────────────────────┤
│ S. Agent         │ Agent         │ beacon-agents            │
│ M. Moderator     │ Moderator     │ beacon-moderators        │
│ A. Admin         │ Admin         │ beacon-admins            │
└──────────────────┴───────────────┴──────────────────────────┘
  Roles are managed in Okta. This page is read-only.
```

---

# Later screens (from the full brief, not Phase 1)

These are rougher. They show where the full concept puts things, so Phase 1
choices (navigation, case record, queue) don't block them.

## L-1. Triage workspace with AI draft

**Roles:** Agent. **Slice:** 2 (AI drafts, people send). Decisions 16, 20, 26.

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ ← Queue   INC00130  Can't download payslip          PayPortal · Incident · Approval   │
├───────────────────────────────────────────┬──────────────────────────────────────────┤
│ EMAIL                                     │ AI DRAFT                     ⚠ uses 1     │
│ From: b.ng@corp.com                       │                              flagged item │
│ "Download button does nothing in Edge."   │ Hi Ben,                                   │
│                                           │ This is a known issue with Edge's pop-up  │
│ RECIPIENTS ✓ all internal                 │ blocker. To fix it: [1]                   │
│                                           │  1. Click the blocked pop-up icon ...     │
│ KNOWLEDGE USED                            │  2. Choose "Always allow" ...             │
│ [1] PayPortal: Payslip download in Edge   │ If this doesn't help, reply to this email │
│     approved · source edited 3 days ago ⚠ │ and a person will pick it up.             │
│                                           │                                           │
│ CHECKS ✓ no secrets ✓ links allowed       │ [ Edit ]                                  │
│        ✓ every step cited                 │                                           │
├───────────────────────────────────────────┴──────────────────────────────────────────┤
│ [ Send ]   [ Reject… ] (reason required: wrong / unsafe / incomplete / not answerable)│
│ [ Write my own reply ]   [ Hand to group… ]                                           │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

## L-2. Waiting for user

**Roles:** Agent. **Slice:** 3. Decision 16.

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ Waiting for user                                           Ready to resolve (4)      │
├──────────┬──────────────────────────┬──────────────┬─────────────┬───────────────────┤
│ Ticket   │ Subject                  │ Answer sent  │ Follow-ups  │                   │
├──────────┼──────────────────────────┼──────────────┼─────────────┼───────────────────┤
│ INC00101 │ Payslip download         │ 10 Dec       │ 3 of 3, no  │ [ Resolve… ]      │
│          │                          │              │ reply       │ [ Keep waiting ]  │
│ INC00108 │ Timesheet locked         │ 12 Dec       │ 1 of 3      │ next: 16 Dec 09:00│
│ INC00110 │ Report export empty      │ 13 Dec       │ user said   │ auto: Resolved    │
│          │                          │              │ "Fixed" ✓   │ (user confirmed)  │
└──────────┴──────────────────────────┴──────────────┴─────────────┴───────────────────┘
  Beacon sets Resolved, never Closed. ServiceNow auto-close does the rest.
```

## L-3. Knowledge mapping per app

**Roles:** Moderator. Decision 19.

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ PayPortal › Knowledge sources                                     [ + Map a page ]   │
├──────────────────────────────────────────┬──────────────┬──────────┬─────────────────┤
│ Page                                     │ Child pages  │ Rewrites │ Status          │
├──────────────────────────────────────────┼──────────────┼──────────┼─────────────────┤
│ Confluence › PAY › Runbook               │ [x] include  │ 14       │ OK              │
│   └ PAY › Runbook › Old 2019 notes       │ excluded     │ –        │ –               │
│ SharePoint › Payroll › FAQ.docx          │ n/a          │ 6        │ edited 3d ago ⚠ │
└──────────────────────────────────────────┴──────────────┴──────────┴─────────────────┘
  Knowledge approval for this app:  (•) On   ( ) Off  (decision 28 risk applies if off)
```

## L-4. Rewrite review

**Roles:** Moderator. Decision 20.

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ Rewrite 6 of 14 · PayPortal · "Payslip download in Edge"                             │
├───────────────────────────────────────────┬──────────────────────────────────────────┤
│ SOURCE (Confluence, v12)                  │ AI REWRITE (stored in Beacon)            │
│ ...long runbook text, with internal       │ Problem: download button does nothing    │
│ server names and admin steps...           │ in Edge.                                 │
│                                           │ Who can fix it: the user.  [User-safe ✓] │
│                                           │ Steps: 1 ... 2 ...                       │
│                                           │ Not for users: admin cache reset (kept   │
│                                           │ out of answers)                          │
├───────────────────────────────────────────┴──────────────────────────────────────────┤
│ [ Approve ]  [ Edit ]  [ Reject… ]  [ Re-run rewrite ]                                │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

## L-5. Knowledge health (nightly check)

**Roles:** Moderator. Decisions 7, 21.

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ Knowledge health · last check 02:00 today                                             │
├────────────┬──────────────────────────────┬──────────────┬───────────┬───────────────┤
│ App        │ Page                         │ Problem      │ Still     │               │
│            │                              │              │ used?     │               │
├────────────┼──────────────────────────────┼──────────────┼───────────┼───────────────┤
│ PayPortal  │ Payroll FAQ.docx             │ edited       │ yes (old  │ [Re-rewrite]  │
│            │                              │              │ version)  │ [Keep] [Drop] │
│ HRDash     │ HR › Access guide            │ deleted      │ yes ⚠ 9d  │ [Keep] [Drop] │
│ CRM        │ CRM › Admin notes            │ no access    │ yes ⚠     │ [Keep] [Drop] │
└────────────┴──────────────────────────────┴──────────────┴───────────┴───────────────┘
  Flagged items keep being used until a moderator acts (decision 21). The age column
  is the alert.
```

## L-6. Learned from tickets

**Roles:** Moderator. Decision 6.

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ Learned from resolved tickets (12 waiting)                                            │
│ INC00090 · Timesheet · "Week locked after submit"                                     │
│   Issue: user can't edit a submitted week.                                            │
│   Resolution: manager rejects the week, user edits and resubmits.                     │
│   [ Approve ]  [ Edit ]  [ Reject ]                                                   │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

## L-7. Possible duplicate or outage

**Roles:** Agent. Decisions 13, 14, 15.

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ ⚠ CRM: 6 tickets in the last 60 min (rule: 5 in 60 min)                               │
│   INC00140  "CRM won't load"        a.b@corp.com   09:10                              │
│   INC00141  "CRM error 502"         c.d@corp.com   09:12                              │
│   ...                                                                                 │
│   [ ] INC00145  "CRM export slow"   (looks different — unticked)                      │
│                                                                                      │
│ Link ticked tickets to parent:  ( ) new parent incident  ( ) existing [ INC____ ]    │
│ While the parent is open, self-fix answers for CRM are paused.                        │
│                                     [ Not an outage ]   [ Link 5 tickets ]            │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

## L-8. CMDB sync filters

**Roles:** Admin. Decision 18. Replaces the CSV import when it ships.

```
┌──────────────────────────────────────────────────────────────────────────────────────┐
│ CMDB sync · daily 01:00                                                               │
│ Class [ cmdb_ci_service_discovered ▾ ]  Filter [ operational_status=1 ^ support... ] │
│ CMDB owns: name, support group, status.   Beacon owns: identifiers, modes, knowledge.│
│ Guard: hold the sync if more than [ 10 ] apps would change; an admin reviews them.   │
│ Last run: 104 apps · 0 new · 1 changed · held: no                [ Run preview ]      │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

---

## What these mocks decide for you, and what they leave open

**Choices baked into the Phase 1 mocks** (change any of them):

1. Phase 1 never changes a ticket after creating it. Corrections are recorded
   in Beacon, and people fix the ticket in ServiceNow.
2. No-app and two-app emails still get a ticket, in a default triage group
   (decision 13: a ticket for every real email).
3. When AI is unsure or fails, Beacon creates an incident.
4. Apps come from a CSV import, not a CMDB sync.
5. Identifier and noise-rule changes are tested against past mail before
   saving.
6. There is no Undo on ticket creation, no default-ticked bulk action, and
   no "Done" without a reason.

**Still open:**

* CSV or CMDB sync in Phase 1 (from the canvas review).
* Whether *Needs a look* is a separate screen or just a filter (P1-3).
* Whether Phase 1 sends the acknowledgement with the ticket number, or leaves
  it to ServiceNow's own notification. Your Phase 1 scope says Beacon stops
  at ticket creation, so these mocks assume ServiceNow sends it.
* The catalog item's required variables and approval workflow.
