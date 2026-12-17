# Beacon: Support Mailbox Triage and Answering Service

*   **Author:** pjsaran
*   **Status:** Draft
*   **Date:** 2026-12-14
*   **Predecessor:** [concepts_brief.md](./concepts_brief.md)

--------------------------------------------------------------------------------

## Overview

Beacon is an internal service that takes over the routine part of the support
team's work on the shared support mailbox. It does six things:

*   reads each incoming email;
*   discards noise using fixed rules;
*   works out which application the email is about, using identifiers an admin
    has configured;
*   raises a ServiceNow ticket;
*   acknowledges the email with the ticket number;
*   drafts an answer with Microsoft Foundry from that application's approved
    knowledge.

The answer is sent without review only when the application's settings allow
it and every automated check passes. Otherwise a person approves the draft, or
takes the whole email over.

Sending an answer does not resolve the ticket. The ticket waits for the user,
and is resolved in one of two ways:

*   the user confirms the issue is fixed;
*   the user has not replied after a set number of follow-ups (3 by default, at
    least 24 hours apart, both configurable), and a support agent approves
    resolving it.

The AI never changes any application or infrastructure. It cannot grant
access, fix data, restart services or deploy anything. Every one of those
actions goes to a person.

**Web workspace.** Beacon has its own web application, signed in through
Okta, with four roles:

*   **Read:** sees what is happening.
*   **Agent:** works the triage page: approves drafts, takes over handoffs,
    confirms outages, approves "no response; propose resolve".
*   **Moderator:** manages knowledge: page mappings, AI-readable rewrites,
    out-of-sync pages, learned items.
*   **Admin:** manages everything else: apps, CMDB sync, identifiers,
    settings, the kill switch, role assignments.

Agents watch the triage page instead of the mailbox. Every manual step in the
flow happens in that page, and Beacon writes the outcome back to the ServiceNow
ticket.

**Apps and knowledge.**

*   The list of apps is synced from the CMDB, using admin-defined filters.
*   Moderators map each app to knowledge-source pages, optionally including
    their child pages.
*   For each mapped page, a moderator can have the AI rewrite it into an
    "AI-readable" version (a fixed structure: symptoms, causes, fix steps,
    warnings, user-safe or support-only). The rewrite is stored in Beacon,
    tied to the source page version, and approved by a moderator. The
    answering AI searches these approved rewrites.

**Pluggable.** Beacon talks to the outside world through three kinds of
adapter:

*   **input channels:** Outlook now; Teams and ServiceNow-originated items
    later;
*   **ticketing systems:** ServiceNow now; others later;
*   **knowledge sources:** Confluence now; SharePoint and others later.

Each adapter translates its system's terms into Beacon's own vocabulary.
Adding a system means writing one adapter. Beacon's core does not change.

**Rollout.** This document covers the whole service. Beacon goes live in
phases:

1.  Shadow mode: decisions are recorded, nothing is sent.
2.  Tickets and acknowledgements.
3.  AI drafts posted as internal ticket notes.
4.  Replies to users after a person approves them.
5.  Automatic replies for apps with a proven record.

Each phase has numeric exit checks, so later phases are gated on evidence from
earlier ones.

## The Problem

The company runs 100+ applications. Some are used only by internal staff, some
only by external users, and some by both. A shared Outlook mailbox receives
200–300 emails a day.

*   **Noise.** Most of that mail is health checks, monitoring alerts,
    auto-replies and newsletters.
*   **Real user mail.** About 100 emails a day come from real users. These
    include new issues, requests, questions, replies to recent threads, and
    replies to threads that are years old.
*   **External users.** External users rarely write in directly. They report
    to a separate Customer Service team, which emails this mailbox for them
    and sometimes copies the external user.

Today a support team handles every email by hand:

1.  Read it and decide whether it needs action.
2.  Work out which application it is about.
3.  Raise a ServiceNow incident or request.
4.  Reply with the ticket number.
5.  Work the issue.
6.  Resolve and close the ticket.

ServiceNow does not read the mailbox. People create every ticket.

This has four costs:

*   **Triage and ticketing are repetitive.** Separating noise, working out the
    app, and typing the ticket take time on every email, including the many
    with an obvious answer.
*   **Known issues are answered again and again.** Many emails describe
    problems the runbooks already cover. Answers depend on which team member
    reads the email and whether they know where the runbook is.
*   **Knowledge is scattered and not machine-readable.** Runbooks live in
    Confluence pages written for people. Nothing links an app to its pages,
    and nothing tells anyone when a page goes stale or is deleted.
*   **Lessons from resolved tickets are lost.** A fix worked out on one ticket
    stays in that ticket's notes and is not reused.

**Proposed solution.** Automate the parts of this flow that need no change to
any system:

*   noise filtering;
*   app identification;
*   ticket creation;
*   acknowledgement;
*   answers to known, self-fixable issues.

Everything else stays with people. People also get four supports:

*   a clear handoff record for each email;
*   approval queues for AI drafts and new knowledge;
*   a report of stale or broken knowledge sources;
*   settings to widen or narrow automation per app, based on each app's record.

**Value.** Unknown today. Nobody has measured what share of real emails the
existing documentation could answer. The author chose to build Beacon, run it
in approval mode for a few months, and adjust from the record it produces.
The design must therefore record that evidence from the first day.

## Goals

**Mailbox and tickets**

*   **G1 – Every real user email is tracked.** Each real user email produces
    exactly one ServiceNow ticket, or updates the ticket of the thread it
    belongs to.
    *   Duplicates from separate users get their own tickets (configurable per
        app).
    *   Target: 0 lost emails, and 0 duplicate tickets caused by retries,
        measured weekly against the mailbox.
*   **G2 – Fast acknowledgement.** Each new ticket's reporter gets an
    acknowledgement with the ticket number within 5 minutes of the email
    arriving. Exception: emails the external guard has blocked from automatic
    replies (see G5).
*   **G3 – Noise never reaches people or tickets, and real mail is never
    silently dropped.**
    *   Every discarded email is logged with the rule that discarded it.
    *   A weekly sample of discarded mail is audited.
    *   Target: under 1% of sampled discarded mail was real user mail.
*   **G4 – App identification is deterministic and measured.**
    *   The app is chosen by configured identifiers, never by the AI.
    *   No match, or several matches, goes to a person.
    *   App match accuracy (the human-confirmed app on the ticket equals
        Beacon's match) is reported per app weekly. Target: 95% or more for
        apps in auto mode.

**Safety**

*   **G5 – No automatic reply ever reaches an external address.** Hard safety
    requirement: zero violations.
    *   The check runs when the email arrives and again immediately before
        every send.
    *   It covers From, To, CC, distribution lists, and external text quoted
        in the body.

**AI answers**

*   **G6 – AI answers only from approved knowledge, with citations.**
    *   Every instruction in a draft cites an approved knowledge item for the
        matched app.
    *   A draft with any uncited instruction is never sent automatically.
*   **G7 – Automation is earned per app.**
    *   Every app starts in approval mode.
    *   Moderators move an app to auto mode using its recorded rates: approved
        unchanged, edited, rejected, and reopened.
    *   The answer threshold is computed by Beacon (not the model's opinion of
        itself) and set per app by moderators.
*   **G7a – No ticket is resolved on Beacon's word alone.** After an answer
    is sent, the ticket stays open, waiting for the user. It moves to Resolved
    only in one of two ways:
    *   the user replies with a clear confirmation that the issue is fixed;
    *   the follow-up limit is reached with no reply (default 3 follow-ups, at
        least 24 hours apart, both configurable per app), and a support agent
        approves resolving it.

    Beacon never sets Closed. ServiceNow's auto-close timer does that later.
*   **G8 – Clear human handoff.** Every email Beacon does not complete goes to
    the triage page, assigned to a named support group, with a reason code and
    a record of Beacon's decisions.
    *   The group is notified.
    *   An item left unhandled past its queue's time limit raises an alert.

**Knowledge**

*   **G9 – Current knowledge.** Mapped knowledge-source pages, including
    mapped child pages, are checked at least nightly.
    *   When a source page is edited, deleted or no longer visible, its
        approved rewrite is flagged "source changed" on the moderators' page.
        For edited pages, a new rewrite is proposed.
    *   **The AI keeps using the last approved rewrite** until a moderator
        approves a new rewrite or removes the old one (author decision).
        Beacon's own Postgres database is the knowledge the AI uses. Source
        pages only feed it through moderators.
    *   Each flag shows how long it has been open. Flags open longer than a
        set number of days raise an alert to the app's moderators.
    *   Known risk, accepted by the author: a page deleted or corrected
        because it was wrong keeps being used until a moderator acts.
    *   Child pages newly found under a mapped parent enter as "discovered,
        not mapped". They are not used until a moderator includes them.
    *   All of these appear on the moderators' knowledge page.
*   **G9a – AI-readable rewrites.**
    *   A moderator can ask the AI to rewrite any mapped page into Beacon's
        fixed knowledge structure.
    *   The rewrite is shown next to the source, so the moderator can check
        that nothing was dropped (especially warnings).
    *   Only moderator-approved rewrites are used by the answering AI. The
        exception is apps whose "knowledge approval" setting is off, where
        rewrites are used as soon as they are produced.
    *   Every rewritten item cites the source page and version it came from.
*   **G10 – Learning with review.** Resolved tickets produce proposed
    knowledge items (issue plus resolution steps). These are used only after a
    person approves them.

**Outages and adapters**

*   **G11 – Outage-aware triage.** Several tickets for one app inside an
    admin-set time window mark new emails as "possible duplicate or outage".
    *   A person confirms, and the tickets are linked to a parent incident.
    *   Automatic self-fix answers for that app pause while the parent is open.
*   **G11a – App registry from the CMDB.**
    *   Apps are imported from the CMDB on a schedule, using filters the admin
        defines (for example class, operational status, support group).
    *   CMDB-owned fields (name, owner, support group, related servers and
        URLs) are refreshed on every sync.
    *   Beacon-owned fields (identifiers, settings, knowledge mapping,
        thresholds) are never overwritten by the sync.
    *   An app that leaves the filter, or is retired in the CMDB, is flagged to
        admins and drops to approval mode. It is never deleted silently.
    *   Server names and URLs from the CMDB are offered to the admin as
        suggested identifiers.
*   **G12 – Pluggable integrations.** Input channels, ticketing systems and
    knowledge sources connect through adapter interfaces defined in Beacon's
    core.
    *   Version 1 ships one adapter of each kind: Outlook, ServiceNow,
        Confluence.
    *   A second adapter of any kind needs no change to the core.

**Operations**

*   **G12a – Web workspace with role-based access.**
    *   Okta sign-in.
    *   Okta groups map to Read, Agent, Moderator or Admin. Agent and
        Moderator can be limited to a list of apps.
    *   Every action taken in the page is logged with the user who took it.
    *   Beacon reads ticket state back from ServiceNow. When a ticket was
        changed outside Beacon, Beacon cancels that ticket's pending drafts,
        follow-ups and approvals.
*   **G13 – Operable and reversible.** Beacon has:
    *   a kill switch with three levels: stop sending; read and log only;
        people only;
    *   a replay tool that runs any message with no side effects;
    *   a decision record per message, linked from its ticket.

    Switching Beacon off leaves the team working exactly as today.

**Success after the first months** (baselines are collected in shadow mode,
because none exist today):

*   time to first useful response, not just the acknowledgement;
*   share of real emails resolved by Beacon and not reopened (including a
    "soft reopen": same user, same app, within 7 days);
*   draft approved-unchanged, edited and rejected rates per app;
*   support hours spent on triage and ticketing.

## Non-Goals

*   **The AI changing systems.** No access grants, data fixes, restarts,
    deployments, or any write to an application or infrastructure.
*   **Automatic replies to external users,** directly or through reply-all.
*   **The AI choosing the app.** The AI may suggest an app to a person only
    when matching finds zero or several apps.
*   **Reading attachments, screenshots or images.** Text only in version 1.
*   **Automatic handling of non-English emails and emails raising several
    separate issues.** These go to a person.
*   **Second adapters in version 1:** Teams, SharePoint, ServiceNow-originated
    input, other ticketing systems. Only the interfaces are built.
*   **Automatic choice between incident and request.** Assumed: version 1
    creates incidents only, and people reclassify (see Open Questions).
*   **Replacing ServiceNow's ticket lifecycle.** ServiceNow stays the record of
    ticket state. Beacon does not keep its own copy of ticket state, and it
    never moves a ticket to Closed. It uses ServiceNow's auto-close setting.
*   **A run-time plugin system, message bus or microservices.** About 300
    emails a day does not need them.
*   **Customer Service's own tools and processes.**
*   **Editing Confluence or SharePoint.** Beacon reads source pages and never
    writes to them. AI-readable rewrites live only in Beacon.
*   **Customising ServiceNow's screens.** Beacon only creates and updates
    tickets through ServiceNow's API.
*   **Search outside Postgres.** Beacon's data, including the rewrite
    embeddings for search (pgvector), lives in one Postgres database.
*   **Managing users inside Beacon.** People and group membership are managed
    in Okta.

## Open Questions

These are carried over from the concepts brief. Assumptions used in this draft
are marked and will change if the author decides otherwise.

*   **OQ1 – Stop/go criteria:** After the first months of running, which
    result would lead to stopping or narrowing the AI answering part?
*   **OQ2 – Answer score inputs:** Which computed checks make up the per-app
    score that moderators set a threshold on? *Draft assumption:* single app
    match, retrieval relevance score, share of instructions with a citation,
    and allowed answer category.
*   **OQ3 – Knowledge source details:** Is Confluence Cloud or Data Center?
    What is the largest runbook page (it decides whether one rewrite call can
    cover a whole page)? *Decided:* the AI searches moderator-approved
    rewrites stored in Beacon (G9a).
*   **OQ4 – External participants and Customer Service:** Does an email with
    an external participant still get a ticket and acknowledgement? May the AI
    answer Customer Service when it writes for an external user? *Draft
    assumption:* the ticket is always created; there is no acknowledgement or
    reply while any external address is present; Customer Service emails are
    handled like any internal email unless the external guard trips.
*   **OQ5 – Incident vs request:** Who decides between incident and request?
    *Draft assumption:* version 1 creates incidents only.
*   **OQ6 – Approval scope:** In approval mode, what is approved: the reply
    only, or the move to Resolved as well? Who approves, in which screen, and
    what happens when the time limit runs out? Resolution is now a separate
    step (see G7a), so approval covers the reply only.
    *Decided:* approval happens in Beacon's triage page (G12a). *Draft
    assumption:* on timeout the item goes to the handoff queue.
*   **OQ6a – Reading the user's confirmation:** "Thanks, fixed" resolves the
    ticket. "Thanks, I'll try tomorrow" does not. "Still broken" reopens it to
    a person. *Draft assumption:* the AI sorts the reply into confirmed, not
    fixed, or unclear. Only a high-scoring "confirmed" resolves the ticket
    without a person; anything unclear goes to an agent. Should a user
    confirmation also need agent approval for some apps?
*   **OQ6b – ServiceNow waiting state:** Which state and sub-state hold a
    ticket while Beacon waits for the user? *Draft assumption:* On Hold with
    reason "Awaiting Caller", which pauses SLA timers on most instances
    *(check)*.
*   **OQ7 – Human takeover:** When a person takes over a ticket, does Beacon
    stop drafting on that thread? Can agents correct the matched app? *Draft
    assumption:* yes to both. Corrections are recorded as identifier
    feedback.
*   **OQ8 – Monitoring mail:** Can monitoring alerts move off the support
    mailbox?
*   **OQ9 – Ownership:** Who owns, per app: the identifiers, the knowledge
    mapping, the review queues, and the problems report? Is the CMDB good
    enough to seed identifiers?
*   **OQ9a – CMDB filters and fields:** Which CMDB class holds the apps
    (business application, business service, or application service)? Which
    filters define "our apps"? Which relationships give servers and URLs?
*   **OQ9b – Okta groups:** Do the four roles map to existing Okta groups, or
    are new groups needed? Is per-app limiting needed on day one?
*   **OQ10 – Data rules:** Retention per data type; removing personal data
    before Foundry and before knowledge storage; data region; encrypted or
    labelled mail; deletion requests.
*   **OQ11 – ServiceNow licences:** Now Assist, Predictive Intelligence, AI
    Search, ITSM Pro or Enterprise.
*   **OQ12 – Second systems:** Does any second system (Teams, SharePoint,
    another ticketing tool) have a date?
*   **OQ13 – User-facing reply:** What does an AI reply look like? Does it say
    it was written by AI, and how does the user reach a person?

## Critical User Journeys (CUJs)

### CUJ 1: Known issue answered automatically

*   **Given:**
    *   App A is in auto mode.
    *   App A's runbook has an approved, user-safe knowledge item for "password
        reset link expired".
    *   The sender and all recipients are internal.
*   **When:** A user emails "App A reset link says expired", with App A's URL
    in the body.
*   **Then:**
    *   Beacon matches App A only.
    *   It creates an incident and acknowledges with the ticket number.
    *   It drafts an answer that cites the knowledge item. The draft passes
        every check and scores above App A's threshold.
    *   Beacon re-checks the recipients and sends the answer.
    *   The ticket moves to "waiting for user", with the decision record
        attached.
    *   The user replies "that fixed it". Beacon reads this as a confirmation
        and moves the ticket to Resolved.
    *   If the user instead replies "still broken", the ticket goes back to
        In Progress and to a person.

### CUJ 2: Draft approved by a person

*   **Given:** App B is in approval mode.
*   **When:** A user emails about a known App B issue.
*   **Then:**
    *   Beacon creates the ticket, acknowledges, and posts the draft and its
        cited sources to the approval queue.
    *   A support member approves it unchanged, edits it, or rejects it, and
        the outcome is recorded against App B.
    *   On approval Beacon re-checks recipients, sends, and moves the ticket
        to "waiting for user". From there it follows the same confirmation and
        follow-up rules as CUJ 1 and CUJ 2a.
    *   If the user writes again before approval, the draft is cancelled and
        rebuilt.

### CUJ 2a: User does not reply

*   **Given:**
    *   Beacon sent an answer on an App B ticket.
    *   App B's follow-up settings are 3 follow-ups, 24 hours apart.
*   **When:** The user does not reply.
*   **Then:**
    *   Beacon sends a follow-up after 24, 48 and 72 hours, each asking whether
        the issue is fixed. Every follow-up passes the same recipient and
        kill-switch checks as an answer.
    *   24 hours after the third follow-up, the ticket goes to the support
        agents' queue as "no response; propose resolve".
    *   An agent approves, and Beacon moves the ticket to Resolved. Or the
        agent takes the ticket over.
    *   A reply at any point stops the follow-ups and is handled as in CUJ 1.

### CUJ 3: Needs a person

*   **Given:** Any app.
*   **When:** The email asks for access, a data fix or a restart. Or it
    matches no app, or several apps. Or no approved knowledge covers it.
*   **Then:**
    *   Beacon creates the ticket and acknowledges.
    *   It marks the ticket "needs a person" with a reason code, assigns it to
        the app's support group (or a default triage group if there is no
        app), and notifies that group.
    *   Beacon sends no AI answer.

### CUJ 4: External participant present

*   **Given:** Customer Service emails about App C and CCs an external
    customer.
*   **When:** Beacon processes the email.
*   **Then:**
    *   Beacon creates the ticket.
    *   It sends no acknowledgement and no answer.
    *   It hands the ticket to a person with reason "external participant".

### CUJ 5: Possible outage

*   **Given:** App D's duplicate window is 60 minutes and its threshold is 3
    tickets.
*   **When:** Five users email "App D is down" within 20 minutes.
*   **Then:**
    *   Each user gets their own ticket and acknowledgement.
    *   From the third ticket on, Beacon marks each as "possible duplicate or
        outage" and routes it to a person.
    *   The person confirms the outage and links the tickets to a parent
        incident.
    *   Self-fix answers for App D pause until the parent incident is
        resolved.

### CUJ 6: Reply on an old thread

*   **Given:** A thread whose ticket was Closed two years ago.
*   **When:** A user replies on it describing a new problem.
*   **Then:**
    *   Beacon creates a new ticket that references the old one.
    *   It runs app matching on the new text only, ignoring the quoted
        history.

### CUJ 7: Runbook page changed or deleted

*   **Given:** App E maps to three Confluence pages.
*   **When:** One page is edited and another is deleted.
*   **Then:**
    *   The nightly sync sees the new version of the edited page. It flags
        that page's approved rewrite "source changed" and proposes a new
        rewrite.
    *   After two missed checks in a row, it flags the deleted page's rewrite
        "source deleted".
    *   The AI keeps answering from both old rewrites in the meantime.
    *   Both pages appear on the moderators' knowledge page.
    *   A moderator compares the proposed rewrite with the changed source and
        approves it, which replaces the old one. The moderator also removes the
        deleted page's rewrite, or keeps it as standalone knowledge.

### CUJ 7a: Onboarding an app

*   **Given:** The admin has set a CMDB filter, for example "business
    applications, operational, support group in the support team's groups".
*   **When:** The scheduled CMDB sync runs.
*   **Then:**
    *   New apps appear in Beacon in approval mode, with no identifiers active.
    *   The admin accepts or edits the suggested identifiers taken from the
        CMDB's servers and URLs.
    *   A moderator maps the app's runbook page in Confluence, with "include
        child pages" switched on, and excludes two child pages that are
        meeting notes.
    *   The moderator runs the AI rewrite on the included pages, compares each
        rewrite with its source, and approves them.
    *   The app now answers in approval mode.

### CUJ 8: Learning from a resolved ticket

*   **Given:** A person resolves an App F incident after Beacon handed it off.
*   **When:** The ticket reaches Resolved.
*   **Then:**
    *   Beacon writes a proposed knowledge item: issue and resolution steps,
        personal data removed, each step marked "user can do this" or "support
        staff only".
    *   The item enters App F's knowledge review queue.
    *   It is used in drafts only after a person approves it.

### CUJ 9: Emergency stop

*   **Given:** Beacon is sending wrong answers for App G.
*   **When:** An admin sets the kill switch to "stop sending" (globally or for
    App G).
*   **Then:**
    *   No further message is sent. The switch is re-read before every send.
    *   Ticket creation continues.
    *   Pending drafts stay queued.
    *   The admin can list every ticket Beacon answered or resolved in a time
        window, reopen them in one batch, and stop their follow-ups.

--------------------------------------------------------------------------------

*Technical Plan, Alternatives Considered, Non-Functional Requirements and
Detailed Implementation Plan follow in later drafting steps.*
