# Review: Beacon UI design canvas

* **Author:** pjsaran (review written with Claude)
* **Date:** 2026-12-14
* **Canvas reviewed:** "Beacon UI: Catalog, components and Datatable": the
  "Triage proposed", "Catalog proposed" and "Articles proposed" pages, about 70
  boards, plus the designers' notes and open questions.
* **Reviewed against:** the Phase 1 scope agreed on 2026-12-14 and the
  decisions in [concepts_brief.md](./concepts_brief.md).

---

## 1. Verdict

* **The canvas is detailed and consistent in look.** It already holds good
  ideas worth keeping:
  * a dry run ("Try a message");
  * "Prepare only" mode before going live, with a go-live check;
  * holding a mass catalog change for an admin;
  * shared hosts;
  * a decision record on each case.
* **It designs a product three to four times larger than Phase 1.** Articles
  (AI-written knowledge published to ServiceNow KB), Knowledge, suggested
  solutions, chat intakes and catalog relinking are all drawn as if they ship
  together.
* **Several screens contradict Phase 1 rules.**
  * The AI picks the app when two match.
  * "Unclear" cases go to a person instead of defaulting to incident.
  * There is no default triage group.
  * Requests (the single catalog item) are not shown anywhere.
* **Some screens can cause real damage with one keystroke.**
  * "Apply to the 5 alike cases" is ticked by default.
  * Undo is offered on ticket creation, which can't be undone.
  * "Mark done" has no reason or confirmation.
  * "Accept all 842" confirms 805 unchecked identifiers.

**Recommendation:** keep the canvas as the long-term vision. Cut a Phase 1
subset of about 12 screens from it (section 3), fix the issues in section 4,
and add the three missing admin screens (section 5).

---

## 2. What the canvas designs

| Module | What it does as drawn |
| --- | --- |
| **Triage** | Messages arrive from "intakes" (mailbox, chat channel, service-desk queue). Each message goes through these steps: readability check, noise rules, and linking to an existing ticket. Then the app is matched: an exact match, or "✦ AI choice from 2 candidates". The AI sets kind, priority, ticket title and text, and a suggested solution. A ticket is created; the email is tagged; a chat card is posted. Six reasons send a case to a person: Security report, Unreadable, Item unknown, Unclear, System trouble, AI limit reached. Each intake has a mode: Paused, Prepare only, or Live. A hold starts automatically when more than 100 messages are waiting or the oldest is over 4 hours old; it has release options. A go-live check samples the prepared cases. |
| **Catalog** | Syncs 842 ServiceNow records each day (790 applications, 52 services). A sync that would change more than 10% of items is held for an admin. Name, criticality and support-group changes wait in a Changes queue. "Same as" merges a new record into an existing item. Items can be relinked to a new catalog tool. Documents come from Confluence and SharePoint, with secrets removed. Identifiers have four types (host, alias, URL, keyword), each Suggested, Confirmed or Rejected, plus shared hosts. History is kept 90 days. |
| **Articles** | Up to two articles per item. "User help" has 7 sections and is published as 7 KB articles. "Technical support" is the runbook type, has 5 sections, and is "Read by Triage". A run at 06:00 every day rewrites articles whose sources changed. Moderators review a diff, then approve and publish to ServiceNow KB. There are 12 states, a block / warn / note check system, AI fix, touch-up and rewrite, flagged and retire actions, and a daily token cap. |

---

## 3. The Phase 1 cut

Phase 1 means: read the mailbox, filter noise, link replies, match the app by
identifiers, have the AI choose incident or request, create the ticket for the
app's group, and write a work note. Beacon sends no email.

| Screen | Phase 1? | Change for Phase 1 |
| --- | --- | --- |
| Triage: overview | Yes, trimmed | Counts for arrived, filtered, ticket created, linked to existing, and needs a person. Drop the AI-usage and knowledge tiles. |
| Needs a person: list | Yes | Reasons become: Security report, Unreadable, System trouble, Reply to closed or unknown ticket. Drop "Item unknown" and "Unclear", because those go to the default triage group or default to incident. "AI limit reached" falls back to incident plus the default triage group automatically. |
| Case page: closed case | Yes | Add a "Written to ServiceNow" block: type (INC or REQ), number with a link, assignment group, and the work-note text. Drop the ✦ Suggested solution. |
| Case page: review mode | Yes, simplified | Untick "Apply to alike" and "Remember name" by default. Replace Undo with a confirmation that names the count and the group. |
| Case page: correct decision | Yes | Kind is only Incident or Request. Relation takes a ticket number. Tick "Also update the ticket" by default. Say plainly what changes in ServiceNow. |
| Case page: reasons and states | Yes, reduced | Match the reduced reason list. |
| Cases: filtered view | Yes | Ask for a reason before Mark done. Explain what "Mark not noise" does next. Add "Mark as noise". |
| Intakes: list | Yes, one intake | Add a global Stop all for admins. Make the Mode wording match the overview. |
| Intake page: on hold, release preview | Yes | "Skip everything" produces a list for people and asks for confirmation. |
| Intake page: go-live check | Yes | This is Phase 1's shadow mode. Add a bulk "Confirm right" for the sample. |
| Try a message | Yes | Use it to test identifiers and noise rules too. |
| Catalog: Items, Item: OVERVIEW, Item: IDENTIFIERS, History | Yes | See section 5. |
| Identifiers: SUGGESTED, Items: CHANGES queue, Sync page: held catalog sync, First fill | Only if the CMDB sync is in Phase 1 | If Phase 1 loads apps by CSV (the earlier plan), defer all four. |
| Knowledge, Knowledge source page, Item: DOCUMENTS, Add source, Relink review, every Articles screen | **No** | Defer to Phase 2 or later. Keep the Articles and Knowledge tabs out of the AppHeader for Phase 1. |

---

## 4. Problems to fix (most serious first)

1. **One keystroke creates several tickets.** In "Case page: review mode",
   Enter on a pre-chosen default with "Apply to the 5 alike cases" ticked
   creates 6 tickets. Both options should start unticked, and the button
   should name the count.
2. **Undo on ticket creation can't work.** The toast offers "Undo (Z)" for
   "Ticket INC… will be created". Either creation is delayed (the design
   doesn't say so) or undo is impossible. Use a confirmation instead.
3. **"Mark done" can lose a user's email.** It has no reason and no
   confirmation, and it works in bulk on System trouble cases. Require a reason
   and keep the case in a "Closed without ticket" view.
4. **"Remember name" changes matching for everyone.** One click, ticked by
   default, adds a permanent identifier that can't be removed from there. It
   should be unticked by default, show the identifier it will add, and link to
   the app's Identifiers tab, where it can be removed.
5. **"Accept all 842" confirms unchecked identifiers.** The "First fill" screen
   offers only all or one by one. Add a scope filter (kind, support group,
   status). Load identifiers as Suggested, never Confirmed.
6. **The AI chooses the app** ("✦ AI choice from 2 candidates"). This breaks
   the rule that app matching is deterministic. Two candidates should go to the
   default triage group, and the AI may only suggest.
7. **Replies may be dropped as noise.** The noise rule "Automatic notification
   from the service desk" filters "Ticket INC… was updated". A user replying on
   that thread could be filtered out and never linked. Noise rules should check
   the sender and headers, not only the subject.
8. **Writes to ServiceNow show no preview or result.** This applies to
   Continue, Retry all, bulk Retry, "Also update the ticket" and Go live. Each
   needs the target group before the write and the ticket link after it.
9. **Support-group changes wait in the Changes queue.** Until someone accepts
   "HR Apps → People Systems", tickets keep going to the old group. Either
   apply support-group changes directly, or mark them "affects routing" and put
   them first.
10. **"Same as" has no undo**, and Retire sits one click away in a row menu.
    Add a Split action in History within 90 days, and move Retire into the
    item page.
11. **Roles are not drawn.** The canvas uses "viewer"; your roles are Read,
    Agent, Moderator and Admin. The canvas doesn't say who may:
    * change Mode;
    * release a hold;
    * go live;
    * Remember name;
    * accept Changes;
    * confirm identifiers.

    Add one role table and hide controls by role.
12. **The same things have different names.** Examples:
    * Raise ticket / Open form / Record ticket / Continue;
    * Ticket prepared / Ticket drafted;
    * Item / Application / Kind;
    * Accept / Confirm / Apply / Mark done;
    * Inactive / Retired / Missing.

    One glossary should apply across all three modules.
13. **The sample data contradicts itself.**
    * INC0041237 is reused on two different cases.
    * Billing Engine's criticality differs between Changes and the held sync.
    * An Access Portal change appears both rejected and pending.
    * hrprd01 appears in the Edit page but not in the Review diff.

    These will mislead whoever builds from the canvas.

---

## 5. Missing for Phase 1

* **A default triage group.** Phase 1 sends unmatched mail, multi-match mail
  and "AI unsure" mail there. Put it on the Settings screen.
* **A routing-group override per app.** About 4% of CMDB records have no
  support group ("Support group 96%" on First fill). Add a Beacon-owned
  "Route to" field on Item: OVERVIEW, which defaults to the support group.
* **Requests.** Every sample ticket is an INC. Show the single catalog item:
  the REQ and RITM numbers, and what correcting incident to request does to a
  ticket that already exists.
* **A screen to manage identifiers** that can:
  * add and remove identifiers;
  * test against the last 30 days of mail ("would match N emails");
  * warn on short or generic keywords (the canvas confirms "payslip" with no
    warning) and on hosts that match more than N apps;
  * show the last match.
* **A screen to manage noise rules**, with add, edit and test against recent
  mail. Today rules can only be seen per case.
* **CSV import** for apps, groups and identifiers, if Phase 1 loads by CSV.
* **A global stop for all intakes,** next to the per-intake Pause.
* **The work-note text** Beacon writes to each ticket, shown on the case page.

---

## 6. Where the canvas and the concept brief disagree

These need a decision from you. The canvas is not wrong just because it
differs from the brief.

| Topic | Concept brief | Canvas | Decision needed |
| --- | --- | --- | --- |
| App matching | Identifiers only. No match or several go to a person or triage group. | AI picks between candidates. | Keep it deterministic, or let the AI choose? |
| Unsure kind | Unsure means incident. | "Unclear" goes to a person. | Which one? |
| Knowledge | AI rewrites stored in Beacon, read by the answering AI. | Articles published to ServiceNow KB, including user-facing "User help". | Where does AI-written knowledge live, and may end users read it? |
| Source deleted | Last approved version stays in use. | Article flagged "may be wrong", with Rewrite or Retire. | Keep your rule, or the canvas's? |
| Email | Phase 1 sends nothing and changes nothing in the mailbox. | Tags emails and posts chat cards. | Is tagging emails in Phase 1? (It needs write access to the mailbox.) |
| Intakes | Mailbox only in Phase 1. | Mailbox, chat and service-desk queue. | Phase 1: mailbox only? |
| Catalog source | CSV for Phase 1; CMDB sync later. | Daily CMDB sync of 842 records from day one. | CSV or CMDB sync in Phase 1? |

---

## 7. The designers' open questions, with suggested answers

* **Catalog**
  * Display label: set in configuration, "Application" for now.
  * Editable fields: no CMDB field, plus a Beacon-owned "Route to" group.
  * Who prefills a catalog or discards a held sync: admin only.
  * Same as: undoable within 90 days. Un-retire: allowed.
  * Document versions: not now.
  * History: show before and after.
  * Read role: sees the Changes views read-only.
  * Syncing one document: moderators.
* **Articles** (Phase 2+)
  * Link to the Catalog's Identifiers tab rather than repeating it.
  * STOP a run: any moderator. START RUN of all items and bulk retire: admin
    only.
  * Decline (formerly Send back) needs a one-line reason.
  * KEEP EDIT returns the article to review and never publishes on its own.
  * Drop the FAQ (ART-12) for now.
  * Start with the runbook type only, stored in Beacon, with about five states
    instead of 12.
