# Beacon: requirements

* **Author:** pjsaran
* **Updated:** 2026-12-23
* **Status:** Phase 1 scope agreed. Targets marked *(proposed)* still need sign-off.

## 1. The problem

A shared Outlook mailbox supports more than 100 applications. It gets 200 to 300 emails a day. About
100 are from real users; the rest is mostly monitoring, health checks and auto-replies.

For every email, the support team reads it, works out which application it is about, raises a
ServiceNow incident or request, and replies with the ticket number. This is slow and repetitive, and
depends on who reads the email.

External users rarely write in directly. A Customer Service team emails the mailbox for them.

## 2. What Phase 1 does

1. Reads the mailbox and drops noise using fixed rules.
2. Works out the service from configured identifiers, without AI.
3. Makes one AI call (Microsoft Foundry) that returns incident or request, a ticket title and a
   summary.
4. Creates the ServiceNow ticket with the assignment group and CI set, and include the original
   email text.
5. Tags the email and files it in a dated Outlook folder.
6. Keeps the service list in sync with the ServiceNow CMDB ([services.md](services.md)).

**Rules**

* Every real user email gets its own ticket, even when several people report the same problem.
* A reply on a thread that already has a ticket gets no new ticket. It is tagged with that ticket's
  number and stays in the Inbox, **so someone must watch the Inbox for replies.**
* No service, or more than one, sends the ticket to the default triage group.
* All requests use one ServiceNow catalog item.
* The AI never chooses the service and never changes any system.
* The design must handle 1,000 messages a day.

**Not in Phase 1**

* Beacon sends no email: no acknowledgement and no AI answers. ServiceNow's own notification gives the
  user the ticket number.
* Beacon never edits a ticket after creating it. Corrections are recorded in Beacon and made by people
  in ServiceNow.
* No reading of attachments or screenshots.
* No other channels (Gmail, Teams, ServiceNow tickets, an API).

## 3. Success measures *(proposed)*

| Measure | Target |
|---|---|
| Real user emails lost | 0 |
| Duplicate tickets caused by retries | 0 |
| Service identified correctly | 90% or more |
| Real mail wrongly dropped as noise (weekly sample) | Under 1% |
| Support hours spent on triage | Lower than today; today's figure isn't measured yet |

## 4. Users and screens

Sign-in is through Okta. Okta groups map to four roles: **Read**, **Agent**, **Moderator** (knowledge,
later phases) and **Admin**. Roles are managed in Okta, not in Beacon.

The visual designs are on the [Beacon canvas](https://claude.ai/artifact/PfNZ4GgCngMhRD72TwqPgh)
(private; ask pjsaran for access). The older screens on "Page 1" predate some decisions. Where they
differ, these documents are right.

| Screen | Roles | Purpose |
|---|---|---|
| Inbox log and email detail | Read and above | Every email and exactly why Beacon did what it did. Agents record corrections here. |
| Needs a look | Agent | Tickets created on a weak decision. May become a filter on the inbox log. |
| Services and service detail | Read; Admin edits identifiers | Service list, identifiers, and a test against past mail. |
| Held changes | Admin | Approve or reject changes from the sync. |
| Sync status and settings in effect | Admin | Read-only settings, run history, pause switch. |
| Noise rules | Read; Admin edits | Rules, a test against past mail, and dropped mail with "Create ticket". |
| Settings and stop switch | Admin | Default triage group, shadow mode, stop switch. |
| Tasks, queues and schedules | Admin | What is running, waiting or failed; retry; schedules. |

**Rules for screens**

* No undo on ticket creation. No bulk action ticked by default. No "Done" without a reason.
* "Add identifier" is never ticked by default, because it changes routing for all future mail.
* Identifier and noise rule changes are tested against past mail before saving.
* Any button that writes to ServiceNow shows the target group first and the ticket link afterwards.

## 5. Going live

1. Request access now; it can take weeks:
   * Microsoft Graph `Mail.ReadWrite`, limited to the support mailbox;
   * the Okta app registration;
   * the ServiceNow API account;
   * Foundry quota.
2. Build and test in a lower environment.
3. Run the first service sync by hand and review it.
4. Run in shadow mode for 2 weeks *(proposed)*: Beacon records its decisions and creates no tickets.
5. Go live when the measures in section 3 are met.

**Write before go-live:** a runbook for switching over (what happens to mail already in the Inbox and
tickets raised by hand), and one for going back to the manual process.

**Risks**

* A wrong support group in the CMDB sends tickets to the wrong team. Group changes are held for an
  admin.
* Beacon runs on one server. If it is down, mail waits in the mailbox.
* Using one ServiceNow API account for many agents may need a licence check.
* Personal data: how long emails are kept, and who may read them, is not decided.

## 6. Later phases

Not designed in detail. Each phase starts only when the one before has shown results. The numbers are
proposals.

| Phase | Adds | Gate to continue |
|---|---|---|
| 2. AI drafts, people send | Knowledge for the 10 busiest services; an agent approves every reply | After 3 months, stop if under 20% of drafts are approved unchanged |
| 3. Waiting for the user | Follow-ups, "Fixed" and "Still broken" links, a daily list of tickets to resolve | One month with no duplicate sends or stuck tickets |
| 4. Automatic answers | Only for services with a proven record | 50 drafts or more, 90% approved unchanged, none rejected as wrong or unsafe in 30 days |
| 5. More coverage | More services, SharePoint, Teams, tickets raised in ServiceNow, learning from resolved tickets | New estimate of volume and cost for each |

**Already agreed for later phases**

* **Safety.** No automatic reply when any external or unknown recipient is present, checked again just
  before sending. Email text is data, never instructions. The AI has no tools; code writes the email
  and picks the recipients. Drafts with uncited steps, unknown links or anything like a secret go to a
  person.
* **Approval.** Every service starts in approval mode. The score behind a threshold comes from checks
  Beacon computes, not the AI's opinion of itself.
* **Knowledge.** Moderators map Confluence or SharePoint pages to a service. The AI uses rewritten
  versions that moderators approve. All of a service's knowledge is sent with the email: no
  embeddings and no search. A size limit per service keeps cost down.
* **Stale knowledge** stays in use until a moderator acts, with an age alert. Unapproved rewrites may
  be used for services whose knowledge approval is off. The author accepted the risk of wrong or withdrawn
  content reaching users.
* **Resolving.** Only when the user confirms, or after 3 unanswered follow-ups at least 24 hours apart
  and an agent's approval. Beacon sets Resolved, never Closed.
* **Outages.** Several tickets for one service in a set time are flagged for a person, who links them
  to a parent incident. Automatic answers pause meanwhile.
* **Agents** work and reply from Beacon. Attachments are copied to the ticket.
* **ServiceNow** stays the record of ticket state, and Beacon follows changes made there. Its own
  emails to users stay on.
* **Mail loops.** Beacon must recognise its own mail, honour auto-reply headers and cap replies per
  thread before it sends anything.
* **Tickets raised in ServiceNow** will reply through ServiceNow comments, and Beacon must not pick up
  tickets it created itself.

## 7. Open questions

**Phase 1**

1. The catalog item for requests: which fields are required, and does it have an approval step?
2. Does ServiceNow's own notification reliably give the user the ticket number?
3. Who owns the identifiers, the default triage queue and watching the Inbox?
4. How long is email data kept, and who may read it?
5. Who approves the go-live, and are the targets in section 3 right?
6. What does Beacon use as the caller when the sender has no ServiceNow user?
7. Can monitoring alerts move off this mailbox?

**Later phases**

8. Is one ServiceNow account for many agents allowed by the licence?
9. Which ServiceNow state means "waiting for the user", and does it pause the SLA?
10. May the AI answer Customer Service when it writes for an external user?
11. Who creates the parent incident in an outage?
12. How many moderators are there, and how many pages does each service have?
13. What does an AI reply say about being written by AI, and how does the user reach a person?

Technical open issues are in [design.md](design.md) section 15, and service sync ones in
[services.md](services.md) section 8.
