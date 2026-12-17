# Beacon: PDCA entry

Status as of 2026-12-17. Laid out like the Confluence PDCA table: one block per
column, ready to paste. `[ ]` in the text marks something only you can fill in.
Targets marked *(proposed)* come from the design documents and are not signed off.

---

## PLAN: Establish objectives

**BEACON: SUPPORT MAILBOX TRIAGE**

Enable the support team to turn shared-mailbox emails into correctly routed
ServiceNow tickets automatically, instead of reading, sorting and typing each
one by hand.

Owner: [your name]

**Problem**

* The shared Outlook mailbox gets 200–300 emails a day for 100+ applications.
  About 100 are from real users; most of the rest is monitoring, health-check
  and auto-reply mail.
* For every email, the team reads it, works out the application, and raises
  the incident or request manually.

**Scope (Phase 1)**

* Read the mailbox and drop noise using fixed rules.
* Identify the service from configured identifiers (URL, server name, service
  name, keyword). No AI is used for this step.
* Use AI (Microsoft Foundry) only to decide incident or request.
* Create the ServiceNow ticket with the assignment group and CI set.
* Tag the email and file it in a dated Outlook folder.
* Sync the service list from the ServiceNow CMDB.
* Out of scope: AI-written replies, editing tickets after creation, and any
  change to applications or infrastructure.

**Success criteria / KPIs** *(proposed)*

| KPI | Target |
| --- | --- |
| Real user emails lost | 0 |
| Duplicate tickets caused by retries | 0 |
| Service identified correctly | 90% or more |
| Real user mail wrongly dropped as noise (weekly sample) | Under 1% |
| Support hours spent on triage and ticketing | Lower than baseline; baseline not measured yet |

**Risks and assumptions**

* Access can take weeks: Microsoft Graph (mailbox read/write), the Okta app
  registration, the ServiceNow API account, and Foundry quota.
* ServiceNow licensing for one API account acting for many agents needs
  confirming.
* A wrong support group in the CMDB sends tickets to the wrong team. Group
  changes are therefore held for admin approval.
* Phase 1 runs on one server. If it is down, mail waits in the mailbox and is
  processed after restart.

**Checklist: before moving to Do**

| Item | Status | Note |
| --- | --- | --- |
| Problem statement and scope defined | ☑ Done | Phase 1 scope agreed |
| Current baseline documented | ☐ Partly | Email volumes known; triage hours and error rates not measured |
| Success criteria/KPIs defined | ☐ Partly | Proposed above, need sign-off |
| Risks and assumptions identified | ☑ Done | Listed above |
| Roles and ownership assigned | ☐ Open | Owners for identifiers, unmatched mail and settings not named |
| Communication plan defined | ☐ Open | Not started |
| Approval received to proceed | ☐ Open | [approver and date] |

---

## DO: Implement the plan

Status label: **Not Started** (design in progress, still in Plan)

**Design progress so far**

* Decided: Python with FastAPI, one AWS EC2 instance, Postgres on Amazon RDS.
* Decided: service list synced from the ServiceNow CMDB, with risky changes
  held for admin approval.
* Mostly designed: task queue with retries and duplicate protection, and the
  Outlook channel (polling, tagging, filing).
* Phase 1 screens mocked up; they need updating for the sync-only service list.

**Planned pilot**

1. Request the four access items above.
2. Build Phase 1 and test it in a lower environment.
3. Run the first service sync by hand and review it.
4. Run in shadow mode for 2 weeks *(proposed)*: Beacon records its decisions
   but creates no tickets.
5. Go live once the KPI targets are met.

**Checklist: before moving to Check**

| Item | Status | Note |
| --- | --- | --- |
| Approved plan executed | ☐ Open | Build not started |
| Change approvals completed | ☐ Open | |
| Pre-deployment checks completed | ☐ Open | |
| Testing/validation completed | ☐ Open | Lower environment, then shadow mode |
| Monitoring and alerts enabled | ☐ Open | Planned: queue health screen, failed-task list, alert banner in Beacon |
| Rollback plan confirmed | ☐ Open | Planned: stop switch, team returns to the manual process; runbook not written |
| Evidence and updates documented | ☐ Open | Design decisions are documented; no test evidence yet |

---

## CHECK: Measure results

**Key Takeaways:** none yet. Fill in after the shadow run.

**What will be reviewed**

* Beacon's service match compared with the service a person confirms.
* A weekly sample of mail dropped as noise.
* Emails received compared with tickets created, to find lost or duplicated
  ones.
* How many emails matched no service, or more than one.
* Triage hours before and after.

**Checklist: before moving to Act** (all ☐ Open)

| Item | Evidence to attach |
| --- | --- |
| Results verified | Shadow-run report |
| KPIs and performance validated | KPI table above, with actual values |
| Issues/variances documented | Wrong matches, wrong groups, failed tasks |
| Stakeholder feedback captured | Support team and receiving groups |
| Lessons learned documented | |
| Recommendation prepared | Go live, extend the shadow run, or stop |
| Approval received to proceed | [approver and date] |

---

## ACT: Standardize & refine

Nothing to report yet. Planned once results are reviewed:

* Correct identifiers and noise rules using the wrong matches found.
* Make Beacon the standard intake route for the mailbox and update the support
  runbook.
* Decide whether to start the next cycle: AI-drafted answers for the 10
  busiest applications, with a person approving every reply.

**Checklist: before closure or next cycle** (all ☐ Open)

| Item | Note |
| --- | --- |
| Final decision documented | |
| Process/runbook updated | Include what to do when Beacon is down |
| Knowledge articles updated | |
| Long-term owner assigned | [name] |
| Operational handover completed | |
| Improvement actions tracked | |
| PDCA cycle closed or next cycle initiated | Next cycle: AI-drafted answers |
