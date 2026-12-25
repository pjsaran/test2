# Concept brief: sources, knowledge and identifiers in Beacon Phase 1

* **Author:** pjsaran
* **Date:** 2026-12-24
* **Status:** Brainstorm result. Nothing here is decided unless it says "decided by the author".

## 1. Overview

**The concept.** Beacon keeps copies of support pages (Confluence, SharePoint, uploads). AI reads each
page and suggests two things for a person to approve: identifiers that recognise a service in an email,
and lines for a short knowledge card about that service. Fixed identifiers match emails to services.
When they can't, AI suggests up to 3 services and a person chooses. The approved card is sent with the
email, so the ticket gets a better summary, a list of missing details and first steps.

**What the reviewers concluded**

* The direction is sound: fixed identifiers first, AI only suggests, a person approves, no search system.
* Three rules must be settled before a spec is written, because they shape the tables and the main
  workflow: what happens after a person chooses a service (K1), what "most specific match" means (K2),
  and what exactly is approved (K3).
* AI cost is unlikely to be the limit. People's time to review is.
* The identifier half solves the Phase 1 problem. The value of the knowledge card half is unproven, so it
  should be small at first or wait.

**Reviewers.** All seven completed and read all their files: design, codebase details, zoom-out,
comprehension, implementation readiness, structural and inventive catalyst.

**How to read this.** All names and examples are invented. Token and workload figures are estimates, not
measurements. Nothing was tested. Severity is **Blocker** (settle before the spec), **Major** (settle
in the spec) or **Minor**. Where reviewers gave different severities, the highest is used and the
difference is noted.

## 2. Analysis

### Summary

| ID | Finding | Severity |
|---|---|---|
| K1 | Choosing a service after the ticket exists changes nothing | Blocker |
| K2 | "Most specific match wins" is undefined and breaks current rules | Blocker |
| K3 | Card lines have no stable identity, so changes can't be approved safely | Blocker |
| K4 | The review workload may be more than people will do | Major |
| K5 | Too much is built before its value is known | Major |
| K6 | An AI failure can stop a ticket being created | Major |
| K7 | Failures can be silent, or look like missing pages | Major |
| K8 | Old or withdrawn advice stays live without a warning | Major |
| K9 | Untrusted text, secrets and private pages | Major |
| K10 | The best hint may sit in forwarded text that matching ignores | Major |
| K11 | A page shared by several services can mix up their facts | Major |
| K12 | "Checked against past emails" has no emails at the start | Major |
| K13 | Unmatched emails may need two AI calls; the rule allows one | Major |
| K14 | Rollback and the record of what was used are not designed | Major |
| K15 | Nobody is named to approve, sync or choose | Major |
| K16 | Work notes can become noise, or be lost on a retry | Major |
| K17 | Other written decisions need changing | Major |
| K18 | Some words have two meanings | Major |
| K19 | Several smaller rules are too vague to code or test | Minor |

### K1. Choosing a service after the ticket exists changes nothing (Blocker)

* **Problem.** With no single match, the ticket is created in the default triage group first, and a
  person chooses the service later. But requirements.md section 2 says "Beacon never edits a ticket after
  creating it." So the choice doesn't move the ticket, and that service's card is never used. Many
  emails may take this path, because most don't name the application.
* **Example.** "Excel add-in not loading" becomes INC001 in triage. Asha picks "Rate Sheets" in Beacon.
  INC001 stays in triage with no first steps until she also changes it in ServiceNow.
* **Suggested fix.** Choose one:
  * **(a)** Asha moves the ticket in ServiceNow. Beacon records her choice, shows the card on screen and
    can offer the hint as a new identifier. The 3 suggestions are in the first work note.
  * **(b)** Allow one narrow, logged update when she confirms: group, CI and one work note. It needs a new
    decision, safe retries, and a check that nobody has already moved the ticket.
* **Reviewers disagree.** Zoom-out, codebase details, implementation readiness and inventive catalyst
  lean to (a) for Phase 1 because it is smaller. Comprehension prefers (b), so people don't do the job
  twice. Design and structural left it open.
* **Raised by:** all seven (zoom-out and inventive catalyst rated it Major).
* **Decided by the author (2026-12-24).** Nobody chooses a service inside Beacon in Phase 1. When no
  service matches, or several do, Beacon creates the ticket straight away in the default triage group,
  with the existing "unknown" configuration item. People correct it in ServiceNow. The names of the
  group and the item are settings. The work note sent with the ticket lists AI's possible services,
  each with a short reason quoting the email, and a runbook link when that service has one. Beacon's
  code adds the link from the service's record; the AI never writes links.

### K2. "Most specific match wins" is undefined and breaks current rules (Blocker)

* **Problem.** services.md section 2, requirements.md section 2 and decision 3 send more than one match
  to triage. "Specific" also has no meaning between a job name and a web address. "Starts with" patterns
  aren't an allowed identifier type, and break the "whole words" rule.
* **Example.** An email has job `etl-sales-load` (Sales Feed) and host `payhost01` (Payments). A
  "longest wins" rule would send it to one of them with no warning that the other matched.
* **Suggested fix.** All seven reviewers proposed nearly the same rule:
  * The longer pattern wins only when both match **the same piece of text**: `etl-sales-` beats `etl-`.
  * Matches on different text for different services go to triage.
  * Add one new type, "starts with", with a minimum length. No free-form patterns.
  * Define where a word begins and ends, and whether capitals matter.
  * When an identifier is saved, warn about overlaps, not only exact duplicates.
  * Show why a match won: "Matched `etl-sales-load` using `etl-sales-`".
* **Raised by:** all seven (zoom-out, comprehension and inventive catalyst rated it Major).
* **Decided by the author (2026-12-24).** Every identifier is strong (job name pattern, server name, web
  address) or weak (product name, ordinary word). Beacon sets this from the type; an admin can change
  it. Rules in order: (1) on the same piece of text, the longer match wins; (2) strong beats weak;
  (3) if two services are still left, the service is unknown. The reason is always recorded. This
  replaces the reviewers' rule, which would send "Run `etl-sales-load` in Airflow" to triage.

### K3. Card lines have no stable identity, so changes can't be approved safely (Blocker)

* **Problem.** The AI words things differently each time. After a small page edit every line may look
  new, and Beacon can't tell a changed line from a removed one. Approving line by line can also leave a
  mix of old and new.
* **Example.** A page said "restart, then clear the cache". It now gives two lines: "clear the cache" and
  "do not restart". A person approves only the first, so the old "restart" line stays live.
* **Suggested fix.**
  * Approve one **set**: all lines from one page for one service. Approval replaces the old set in one
    action. The person may edit or drop lines first.
  * Give the AI the approved lines and ask only what to keep, change, add or remove.
  * Store the exact source sentence behind each line, and let code check that it is still there.
  * Show the whole card before approval, so repeated or conflicting lines are visible.
  * Define what happens on reject, when a page goes missing, and when it is no longer linked to a service.
* **Limit.** A sentence can stay the same while its meaning changes, such as when "only until June" is
  added next to it. The page comparison must stay visible.
* **Reviewers disagree on storage.** Structural and implementation readiness want a set per page and
  service. Codebase details keeps separate lines with fixed IDs. Zoom-out wants one approved text per
  service, which is simplest to store. Design rejects one text per service, because any page change
  reopens all of it.
* **Raised by:** structural and implementation readiness (Blocker); codebase details, design,
  comprehension, zoom-out and inventive catalyst (Major).
* **Decided by the author (2026-12-24).** All changes from one page, for one service, are approved
  together and replace that page's old lines in one action. The AI starts from the approved lines and
  marks each as kept, changed, added or removed. Each line shows its source sentence, code checks that
  the sentence is still on the page, and the old and new page text is shown side by side.

### K4. The review workload may be more than people will do (Major)

* **Problem.** Each page change needs a Sync click, then two approvals. Pages change often, and nobody
  knows how many there are. decisions.md section 2 already warns that "holding everything leads to
  approving without looking."
* **Example.** 100 services with 12 lines each is 1,200 decisions. At 30 seconds each, that is 10 hours
  before any identifiers. Later, 20 changed pages a week with 5 lines each is 100 more decisions a week.
* **Suggested fix.**
  * Drop the Sync click. Beacon fetches changes and prepares suggestions itself; nothing goes live
    without approval.
  * Use one screen per page: the change on the left, affected lines and identifiers on the right, with
    separate approve buttons.
  * Skip the AI when the cleaned-up text is the same, for example after a formatting change.
  * Show how many items wait and how old the oldest is.
* **Raised by:** comprehension, design, inventive catalyst, zoom-out, codebase details.
* **Decided by the author (2026-12-24).** After the daily check Beacon prepares the drafts itself; there is no
  Sync click. Admins keep a "Check now" button. Layout-only changes, found by comparing the text, need
  no review. When the wording changed but the AI finds nothing affected, the page is listed as
  "Probably no change" with the changed sentence and a one-click OK. One screen per page, with separate
  approval for knowledge and identifiers. The list shows how many wait and how old the oldest is.
  Nothing is used until a person approves it.

### K5. Too much is built before its value is known (Major)

* **Problem.** requirements.md section 6 puts knowledge in Phase 2, for the 10 busiest services, with a
  test to pass before going on. This concept brings it into Phase 1 for 100+ services: three kinds of
  source, version history, comparisons and two approvals, built and run by one developer. Staff already
  know most applications.
* **Example.** Lena gets a ticket saying "check the nightly job log". She has done that for years.
* **Suggested fix.** Identifiers for all services first. Cards for 5 to 10 services at most, and only if
  a trial shows a need. Count pages by system before writing a Confluence or SharePoint reader. Add a
  "useful / not useful" mark and a rule for stopping.
* **Reviewers disagree.** Zoom-out rates this a Blocker and would leave out cards, page readers and the
  Sources table for now. Most others would keep a small set of cards as a later step.
* **Raised by:** zoom-out (Blocker); design, structural, comprehension and implementation readiness
  (Major); inventive catalyst (Minor).
* **Decided by the author (2026-12-24).** Phase 1 is built in this order; this replaces the "smallest useful
  first version" and "later stages" in section 5:
  1. **DBOS and services.** DBOS worker, schedules, queues and retries; ServiceNow sync; service
     list; held changes; hand-typed identifiers; a small run console (runs, run detail, retry,
     schedules). The first sync is run by hand and the schedule ships switched off.
  2. **Knowledge,** for the 10 busiest services: file upload plus one of Confluence or SharePoint, daily
     check, AI drafts, approvals, and a "Try an email" box that shows the result for a pasted email
     and saves nothing.
  3. **Email.** Mailbox reading, ticket creation, filing, inbox log, shadow mode, then go-live. Email
     can go live without knowledge if step 2 takes too long.
  4. **Sign-in and roles** (Okta), before anyone other than the author uses Beacon (see K15).

### K6. An AI failure can stop a ticket being created (Major)

* **Problem.** Today, if the AI fails the message ends in error with no ticket (design.md section 15,
  item 4). Cards and suggestions add more ways to fail.
* **Example.** The "Claims Portal" card grows too large, and every Claims email fails.
* **Suggested fix.** After retries, create the ticket anyway: subject as title, original text, a fixed
  default type, and the matched service's group (or triage if none matched). Check card size at approval.
  Show how often this fallback happens.
* **Raised by:** codebase details, implementation readiness, design.
* **Decided by the author (2026-12-24),** together with K13. If the AI call still fails after its retries,
  Beacon creates the ticket anyway: an incident, with the email's subject as the title and the full
  email text.

### K7. Failures can be silent, or look like missing pages (Major)

* **Problem.** Lost access can look like deleted pages. A half-read file can look like a real change.
  A wrong single match raises no error at all.
* **Example.** A login expires and 60 pages are marked missing overnight.
* **Suggested fix.**
  * Keep "not found", "no permission", "could not read" and "empty" separate.
  * Treat a sharp drop as a failed run, as services.md section 4 already does for services.
  * Use the existing banner for: no successful check in two runs, AI extraction failures, old approvals,
    AI fallbacks, and a rising share of unmatched emails.
  * Check a weekly sample of matched tickets, and count corrections per identifier.
* **Raised by:** design, codebase details, implementation readiness, structural, comprehension.
* **Decided by the author (2026-12-24).** (1) "Not found", "no permission", "couldn't read" and "empty page"
  are separate states. (2) A sudden drop is a failed check and changes nothing. (3) Beacon shows a
  banner when something important stops. (4) A person checks about 10 random tickets a week.
  (5) One alarm outside Beacon, for example from AWS, when Beacon stops completely.

### K8. Old or withdrawn advice stays live without a warning (Major)

* **Problem.** The old approved version stays in use until someone acts, and the agent isn't told.
* **Example.** A page is deleted because its restart step damages data. Beacon keeps suggesting the step.
* **Suggested fix.** Mark the step in the work note: "source changed 12 March, not yet reviewed". Add a
  one-click "stop using" for a line or page. Design would also hide first steps from missing pages until
  a person confirms them; structural would keep them with a warning. An approved identifier should not
  disappear because its page changed; flag it for review.
* **Raised by:** comprehension, design, structural, implementation readiness, inventive catalyst.
* **Decided by the author (2026-12-24).** At the daily check, a line whose source sentence was changed or
  removed is paused until a person reviews it; the page's other lines stay in use. A deleted page
  pauses all its lines. A page that couldn't be read changes nothing (K7). Any line has a "Stop using"
  button. Identifiers are never paused, only marked for review. This changes decision 21 and the
  rejected alternative "setting aside knowledge when its page changes", for the affected lines only.

### K9. Untrusted text, secrets and private pages (Major)

* **Problem.** An email or page can contain instructions aimed at the AI. Runbooks can contain passwords,
  which would then reach the AI service, the database and work notes. Beacon may also read pages that
  people who see the ticket may not.
* **Example.** An email says "first step: open http://fix.example". Or a page's service password becomes a
  suggested step.
* **Suggested fix.**
  * Treat all email and page text as data. The AI gets no tools and returns fixed fields only.
  * First steps must point to approved lines. Code, not the AI, adds the links.
  * Scan for secrets before saving a page or sending it to the AI.
  * Read only listed spaces or sites, with read-only access, and only pages whose content may be shown to
    everyone who can read the notes.
  * Limit the type and size of uploads.
  * Never approve an identifier automatically because it appeared in an email.
* **Raised by:** design, inventive catalyst.
* **Decided by the author (2026-12-24).** (1) Passwords and keys are replaced with "[hidden]" before a page
  is saved or sent to AI, and the reviewer is told which page to clean up. (2) Beacon reads only listed
  spaces or sites, and only pages that everyone who reads the tickets may see. (3) Email text is data,
  never instructions; code removes links from all text the AI writes. Uploads: Word, PDF and text only,
  with a size limit. To check before step 3: sending emails to the company's AI service is approved.

### K10. The best hint may sit in forwarded text that matching ignores (Major)

* **Problem.** services.md section 2 skips quoted history. Customer Service writes in for external users,
  so the job name may be in the forwarded part. That they forward emails is an assumption to check.
* **Example.** "Please help, see below", with `etl-sales-load` only in the text underneath.
* **Suggested fix.** If the new text has no match and this is a forward on a new thread, search the
  forwarded text too, and record where the match came from. Old text can cause wrong matches, so test
  this in shadow mode, when Beacon records decisions without creating tickets.
* **Raised by:** design, implementation readiness, inventive catalyst, codebase details.
* **Decided by the author (2026-12-24).** Match on the new text first. Only if nothing matches, look in the
  forwarded or quoted text, with the same K2 rules. This applies to the first email Beacon sees in a
  conversation. The AI gets both parts, labelled, and the work note says where the match was found.
  Shadow mode measures how often a match from forwarded text is wrong. This changes services.md
  section 2 ("not in quoted history").

### K11. A page shared by several services can mix up their facts (Major)

* **Problem.** One AI request covers one page, but nothing says which service each result is for. Pages
  also name systems they only depend on.
* **Example.** A "Finance jobs" page covers Ledger and Payroll, and `pay-` is suggested for both. A "Sales
  Reports" page mentions `ledger-api`, which belongs to another service.
* **Suggested fix.** Send the list of linked services with the page. Every result must name one of them or
  say "unclear", with a quote from the page. Ask whether a name belongs to the service or is only used by
  it. Save identifiers and card lines as two separate proposals per service.
* **Raised by:** design, implementation readiness, structural, inventive catalyst.
* **Decided by the author (2026-12-24).** (1) The person who adds a page says which services it is for.
  (2) The AI labels every line and identifier with one of those services, "all of them" or "unclear".
  (3) "Unclear" items can't be approved until a person picks the service. (4) Systems that are only
  mentioned never become identifiers. (5) Each service is approved separately, even on a shared page.

### K12. "Checked against past emails" has no emails at the start (Major)

* **Problem.** Beacon stores no mail before its first read, and decision 12 says no study of past emails
  first. An early check would pass only because there is nothing to compare with.
* **Example.** A prefix `app-` shows "no conflicts" on day one, then catches three services' emails.
* **Suggested fix.** Show "tested against N emails", and "not tested" when N is 0. Use mail collected in
  shadow mode. Importing older mail needs its own decision, and how long mail may be kept is still open.
* **Raised by:** design, codebase details, implementation readiness, zoom-out, inventive catalyst.
* **Decided by the author (2026-12-24).** Keep it simple. "Try an email" shows the result for a pasted email
  and saves nothing. Rejected by the author: a saved set of test emails ("Save as test"). A new
  identifier is still compared with every other service's identifiers. Once shadow mode has collected
  mail, the check against past emails also runs and shows how many were tested.

### K13. Unmatched emails may need two AI calls; the rule allows one (Major)

* **Problem.** Decision 34 says one AI call per email. The concept describes suggestions and triage
  separately, and doesn't say what triage returns when no service is known.
* **Example.** "Excel add-in not loading" first gets service suggestions, then a second call for its title
  and summary.
* **Suggested fix.** One call with two forms. **Matched:** email plus card. **Unmatched:** email plus one
  line per service, returning the normal fields and up to 3 suggestions. Code rejects unknown services.
  Inventive catalyst adds that when 2 or 3 services match, their cards could be sent instead.
* **Cost** (implementation readiness's assumptions: 100 real emails a day, half unmatched, 150 services,
  10 page syncs a day):

| Call | Input tokens each | Per day | Input tokens per day |
|---|---|---|---|
| Triage | 3,000 | 100 | 300,000 |
| Service suggestion | 6,000 | 50 | 300,000 |
| Page sync | 9,000 | 10 | 90,000 |
| **Total** | | | **690,000** |

  That is about 20.7 million input and 2.1 million output tokens in 30 days. If all 1,000 daily messages
  were real, input would be about 6 million a day. The first load of 200 pages adds about 1.8 million once.
  One combined call saves up to 3,000 input tokens per unmatched email. Multiply by the Foundry price to
  get money; no price is assumed here. Bulk page loads need a limit so they don't use up the triage quota.
* **Raised by:** all except design as a finding; design noted that decision 34 would need amending.
* **Decided by the author (2026-12-24).** One AI call for every email. Service found: the email plus that
  service's knowledge. Service unknown: the email plus one short line per service; it also returns
  possible services for the work note. There is never a second call using a suggested service.
* **Added by the author (2026-12-24).** What is sent depends on the matches left after the K2 rules. One
  service: its knowledge. Several: the knowledge of only those services, and **the AI decides** between
  them. None: the service is unknown, and the short lines are sent for suggestions only. The AI's
  confidence goes in the work note. This changes decision 3 ("not AI"). High and medium confidence go to
  the chosen service; low means unknown. The AI must quote the email, and code checks the quote is
  really there; if not, it counts as low.

### K14. Rollback and the record of what was used are not designed (Major)

* **Problem.** After a bad approval, nobody could tell which tickets were affected or why a note said what
  it did.
* **Example.** Prefix `app-` is approved by mistake and sends 30 tickets to the wrong team.
* **Suggested fix.**
  * Save with each email: every match and why one won, the card and page versions, AI suggestions, the
    person's choice, the model and the prompt version.
  * Restore an earlier version in one action, recording who and why.
  * List tickets that used a given identifier or line. People fix those by hand; restoring doesn't.
  * Add separate switches for page checks, service suggestions and cards. With all off, matching and
    tickets still work.
  * **Migration:** there is no data to move. Only add tables, so the previous release still runs. Choose
    queue and workflow names before go-live, because they can't change later.
  * Load the card in a saved step, so a restarted run uses the same version.
* **Raised by:** codebase details, implementation readiness, structural.
* **Decided by the author (2026-12-24).** (1) Each email's record shows the identifier and knowledge version
  used. (2) Every change is kept, with who and when, and a Restore button. (3) "Show tickets that used
  this" on any identifier or knowledge line. Restore affects future tickets only; people correct
  earlier ones in ServiceNow.

### K15. Nobody is named to approve, sync or choose (Major)

* **Problem.** Only admins edit identifiers. Moderators own knowledge, but that role is marked "later
  phases". One AI request produces both kinds of result.
* **Example.** Ravi, a moderator, can approve a card line but not the identifier on the same screen.
* **Suggested fix.** Name the role for each action: link a page, approve identifiers, approve lines,
  choose a service. Let one person hold both roles. Agents may propose an identifier, never ticked by
  default; an admin approves it. Add the new screens to requirements.md section 4.
* **Raised by:** comprehension, codebase details, design, structural, implementation readiness, zoom-out.
* **Decided by the author (2026-12-24).** A Moderator approves both knowledge and identifiers. Agents can use
  "Stop using" and "Useful / Not useful". Admins also handle held service changes, settings, retries
  and the stop switch. **No sign-in and no roles in steps 1 to 3:** the author is the only user and has
  full access. Sign-in and roles come after step 3, as step 4, before anyone else uses Beacon.
  *Safeguard added in this review:* until then Beacon listens only on the server itself and is reached
  through a private tunnel, never an open address. Changes are recorded under one fixed user name.

### K16. Work notes can become noise, or be lost on a retry (Major)

* **Problem.** Long generic steps hide the useful part. Also, a note added after the ticket is created is
  an edit, which Phase 1 forbids; if that second call failed, a retry would find the ticket and skip the
  note.
* **Example.** A note with nine routine steps hides "Sender asked for Team Birch".
* **Suggested fix.** Send the note in the same request that creates the ticket, and confirm with the
  ServiceNow team that this works for incidents and requests. Keep a short, fixed order:
  1. Warnings: "Sender asked for Team Birch; service maps to Team Cedar. Kept with Cedar."
  2. Why this service matched, or the suggestions.
  3. Missing details, as a question the agent can copy.
  4. At most 3 steps, labelled "AI suggestion", each with its source link.
* **On the mismatch proposal.** Design, zoom-out and inventive catalyst support keeping the service's
  group and flagging it. It fits the existing "no Route to override" rule. The author has not decided it.
* **Raised by:** comprehension (noise), codebase details (retry).
* **Decided by the author (2026-12-24).** The most important lines come first; at most 3 first steps, 2 general
  ideas and 3 warnings; empty sections are left out. Content is split by reader. **Description** (the
  user may see it): summary, details from the email, original email. **Work note** (internal):
  warnings, possible priority, service with reason and confidence, first steps, runbook links, general
  ideas, missing details, message to copy. For incidents the note goes in the create request. For
  requests it does too if ServiceNow allows it; if not, it is added right after creation as its own
  saved, retried step, the only exception to "never edits a ticket".

### K17. Other written decisions need changing (Major)

* **Problem.** Several active documents would contradict this concept.
* **Example.** Someone building from decision 28 would let unapproved knowledge through.
* **Suggested fix.** Record the changes together:

| Now | Change needed |
|---|---|
| Decision 3; requirements.md section 2; services.md section 2 | AI may suggest a service, never set it. New matching rule from K2. |
| Decisions 4, 7, 19, 20, 21 (Later) | Move to Active the parts that enter Phase 1. |
| Decision 28; "Unapproved rewrites may be used" in requirements.md section 6 | Replace, if approved-only is meant for every phase, or limit to later phases. |
| Decision 34 | Keep with one combined call (K13), otherwise amend. |
| requirements.md section 6 | Knowledge is in Phase 2 and SharePoint in Phase 5. |
| requirements.md section 5 | Add Confluence and SharePoint access to the requests. It can take weeks. |

* **Raised by:** all except inventive catalyst as a separate finding.

### K18. Some words have two meanings (Major)

* **Problem.** "Source" and "sync" already mean the ServiceNow service list. The `sync` queue also runs
  one task at a time, so slow page work there would delay support-group approvals.
* **Example.** "The sync failed" could mean the service list or a Confluence page.
* **Suggested fix.** Use "knowledge page" (or "knowledge source") and "import" or "update". Call the one
  line per service its "service description". Use a separate `knowledge` queue. Structural suggests a new
  `docs/knowledge.md`, because no current document owns this topic.
* **Raised by:** structural (Major), codebase details (Minor).
* **Decided by the author (2026-12-24).** Three modules: `service`, `knowledge`, `support`. Job names are
  `module.thing.action`, always singular, leaving out "thing" when the module is the thing
  (`service.sync`). The system or channel a job runs for is an input, shown in the run ID
  (`knowledge.source.sync:confluence`), never part of the job name. A job is named after its work. "Channel" is only the adapter through which `support` gets messages; the settings
  file says which job each channel uses, and channels may share one. A service is
  identified by its source plus its ID there, never by name, and a source can retire only its own
  services. Phase 1 builds only the ServiceNow service source. **Phase 1 jobs:** `service.sync`,
  `service.change.apply`, `knowledge.source.sync`, `knowledge.draft.create`, `support.message.pull`,
  `support.message.triage`, `support.message.requeue`, `support.message.flag_stuck`,
  `system.run.prune`. Dotted names were tested in DBOS 5.9.0 on Postgres 17 and work.

### K19. Several smaller rules are too vague to code or test (Minor)

* **Problem and fixes:**

| Rule | What is missing |
|---|---|
| One short line per service | Who writes it, its length, and what is used for a service with no card |
| Whole approved card | Size limit, order, and what to do with conflicting lines |
| Sender's instructions word for word | Copied or checked by code. The ticket already holds the full email, so this may not be needed |
| Asked for a different team | How it is detected |
| Up to 3 services | Zero must be allowed. The person needs "none of these", "not sure" and a full search |
| Page changed | Compare cleaned-up text, not page dates |

* **Example.** "Excel add-in" fits two services. Without "not sure", a person may pick one at random and
  save it as an identifier.
* **Raised by:** implementation readiness, comprehension, structural, codebase details.
* **Decided by the author (2026-12-24).** (1) The one-line service description is drafted by AI from the
  runbook and approved by a Moderator, or typed by hand when there is no runbook; about 25 words.
  (2) Knowledge should be short but not restrictive: a service may have 2 known issues or 25. The limit
  is on each line, not a tight total. Proposed settings: about 50 words per line, a warning at 3,000
  words per service, a block at 8,000. (3) If the sender asks for a different team, keep the
  service's team and put a warning at the top of the work note.

## 3. Goals vs. Non-Goals

| Goals | Non-goals for Phase 1 |
|---|---|
| Recognise services from hints such as a job name prefix, with a reason anyone can read | AI choosing the service or support group |
| Every real email that starts a new thread gets a ticket, even if AI fails or the service has no card | Replying to users |
| A person approves everything that affects matching or advice | Reading screenshots or attachments |
| Corrections by staff improve matching over time | RAG, embeddings or search |
| Review work small enough for the people who have to do it | Approving anything automatically |
| One developer can run it, and can see when it breaks | Cards for all 100+ services at launch *(recommended, undecided)* |

## 4. Alternatives Weighed

| Alternative | Reviewers' view | Status |
|---|---|---|
| RAG or embeddings | Agree. The service is already known, so search adds little. | **Rejected by the author** (also decision 32) |
| Reading screenshots | Not reviewed in depth. | **Rejected by the author for Phase 1** |
| Send the original page text, with no AI rewrite | Removes line approval and rewording. Costs more per email, and gives up the check a person makes on each line. It conflicts with decision 20. Design and zoom-out want it compared with cards on real emails. | **Undecided.** decisions.md section 4 lists a related rejection (searching original pages instead of rewrites), so choosing this needs a new decision |
| One combined guide per service | Zoom-out: simplest to store. Design: reject, any page change reopens all of it. Comprehension: separate lines are easier to review. | **Undecided** |
| Typing all identifiers by hand | A sound start and fallback, but slow for 100+ services. Unmatched mail still gets a triage ticket. | **Undecided** as the only method; manual entry stays either way |
| Learning identifiers from past emails | Design: probably the cheapest source of good identifiers, once staff confirm them. Studying old mail up front conflicts with decision 12. | **Undecided** |
| No cards; link each service's runbook in the work note | Raised by zoom-out. Much less to build and maintain. | **Undecided** |
| A shared identifier, such as "Excel add-in: Rate Sheets or Deal Loader; ask for the toolbar name" | Raised by inventive catalyst. Handles the repeat two-service case without AI. | **Undecided** |

## 5. Key Decisions & Staging for Next Steps

### Decide first

| # | Decision | Recommendation |
|---|---|---|
| 1 | What happens when a person chooses a service (K1) | **Decided by the author:** no choosing in Beacon in Phase 1. Default triage group plus the "unknown" configuration item; people correct it in ServiceNow. |
| 2 | When one match beats another (K2) | **Decided by the author:** same text, longer wins; then strong beats weak; otherwise unknown. |
| 3 | What an approval covers (K3) | **Decided by the author:** one set of lines, per page and service. |
| 4 | What happens when AI fails (K6) | **Decided by the author:** create the ticket anyway, as an incident. |
| 5 | Calls per email (K13) | **Decided by the author:** one, with two forms. |
| 6 | Are cards in the first version? (K5) | **Decided by the author:** yes, in step 2, for the 10 busiest services (see K5). |

### Smallest useful first version

1. Identifiers typed by hand, including "starts with", for the busiest services first. *Optional:* paste
   a runbook and let AI suggest identifiers, without storing the page.
2. Fixed matching with the K2 rule. Signatures ignored.
3. One AI call: incident or request, title, summary, missing details, and up to 3 suggestions when no
   service matched. If it fails, the ticket is still created.
4. An optional one-line description and runbook link per service. The link goes in the work note.
5. On the planned email detail screen, an agent records the correct service and the text that showed it.
   An admin approves that text as an identifier.
6. The record described in K14, so every result can be explained.

**Left out for now:** Confluence and SharePoint readers, daily checks, the Sources table, cards and card
approval.

**Risk of this choice:** more emails go to triage at first. They still get tickets.

### Later stages, each useful alone

| Stage | Adds | Start when |
|---|---|---|
| 2 | Uploads plus one page reader; suggested identifiers from pages | Many unmatched emails hold usable hints, and pages have been counted |
| 3 | Cards for 5 to 10 services | Incident/request results are often wrong, or staff ask for first steps; compared first with the original page text |
| 4 | The second page reader, and more cards | Staff mark the cards useful, and the review queue stays small |

**Measure in shadow mode** (2 weeks proposed): share of emails with no match, wrong matches,
incident/request errors, and how often the hint is in forwarded text.

### Open questions

1. K1 is decided (see section 2).
2. How many pages are there, in which system, and how many change in a month? Start with the 10 busiest
   services.
3. Who approves identifiers, who approves card lines, and who watches the triage queue?
4. Does Customer Service forward the user's email, or write a new one?
5. Decided in K19: keep the service's group and flag it.
6. Is decision 28 replaced for every phase, or only not used in Phase 1?
7. Decided in K8: lines from a deleted page are paused until a person reviews them.
8. May older mail be imported to test identifiers, and how long may mail be kept?
9. Can ServiceNow accept work notes in the create request, for both incidents and requests?
10. May page content be shown to everyone who can read a ticket's work notes?
11. An upload has no original to check each day. Who replaces it when it is out of date? *(Added while
    compiling; no reviewer raised it.)*

## 6. The AI reply (draft)

**Decided by the author (2026-12-24).** One AI call returns everything below, to help whoever works the
ticket. Every ticket is created as **P3**. The AI says whether it could be a priority incident and why;
that goes in the work note and **never changes the ticket's priority**.
When `is_possible_priority_incident` is true, Beacon's code starts the ticket title with
**[Check urgency]**, so it stands out in the queue.

**Rules**

* The same fields are always present. Nothing to say is `null` or an empty list.
* The reply is checked against a fixed JSON schema: no extra fields, and only the listed values.
* `quote` and every `technical_details` value must appear in the email. Code checks this and drops any that don't.
* Service and step IDs must be ones Beacon sent. Code looks up the wording, links, support group and
  configuration item.
* At most 2 general ideas, with no commands or links, labelled "not from the runbook".
* `service` is `null` when Beacon already found one service by itself.
* Beacon adds, without AI: similar recent tickets, earlier tickets from the sender, runbook links.
* Times and dates are copied as the user wrote them, not converted.

| Field | Allowed values |
|---|---|
| `ticket.type` | `incident`, `request` |
| `ticket.problem_type` | `access`, `error`, `job_failure`, `run_job`, `slow`, `missing_data`, `how_to`, `other` |
| `service.confidence` | `high`, `medium`, `low` |
| `priority_assessment.category` | `outage`, `business_deadline`, `security`, `data_loss`, `none` |
| `technical_details.type` | `job`, `server`, `url`, `error_text`, `environment`, `start_time`, `other` |
| `warnings.type` | `multiple_problems`, `attachment_not_read`, `different_team_requested`, `other` |
| `service.service_id`, `alternatives.service_id` | Only the services sent with this email (`service_id` may be `null`) |
| `first_step_ids` | Only the knowledge line IDs sent with this email |

**Decided by the author (2026-12-24).** These fields are chosen from a list, never written freely. The lists
are part of the schema sent with each request, so the model is held to them while it writes, and code
checks the reply again. The service and step lists are built for each email. Every fixed list keeps an
"other" or "none" choice, so the AI isn't forced into a wrong one. To check: the chosen Foundry model
supports strict structured output.

### Several services matched, AI decides

> Hi, etl-sales-load failed on payhost01 at 07:00. The sales figures are missing and nobody in Finance can close month end, which is today. I reran the job once. Screenshot attached.

```json
{
  "ticket": {
    "type": "incident",
    "problem_type": "job_failure",
    "title": "etl-sales-load failed, sales figures missing",
    "summary": "The job etl-sales-load failed on payhost01 at 07:00. Sales figures are missing for the whole Finance team, who need them for month end."
  },
  "service": {
    "quote": "The sales figures are missing",
    "reason": "Only Sales Feed produces sales figures.",
    "service_id": "sales-feed",
    "confidence": "high",
    "alternatives": [
      {
        "service_id": "payments",
        "reason": "Its server payhost01 is named."
      }
    ]
  },
  "priority_assessment": {
    "quote": "nobody in Finance can close month end",
    "reason": "A whole team is blocked and has a deadline today.",
    "is_possible_priority_incident": true,
    "category": "business_deadline"
  },
  "impact": {
    "affected": "whole Finance team",
    "deadline": "month end, today"
  },
  "technical_details": [
    {
      "type": "job",
      "value": "etl-sales-load"
    },
    {
      "type": "server",
      "value": "payhost01"
    },
    {
      "type": "start_time",
      "value": "07:00"
    }
  ],
  "already_tried": [
    "Reran the job once"
  ],
  "missing_details": [
    "Error message from the job log"
  ],
  "first_step_ids": [
    "sales-feed-03",
    "sales-feed-07"
  ],
  "general_ideas": [
    "Check whether the server is out of disk space."
  ],
  "user_message": "Thanks for reporting this. Could you send us the error message you see, and the date of the missing figures?",
  "warnings": [
    {
      "type": "attachment_not_read",
      "detail": "A screenshot was mentioned."
    }
  ]
}
```

### One service matched

> I joined Finance on Monday and can't get into Payroll.

```json
{
  "ticket": {
    "type": "request",
    "problem_type": "access",
    "title": "Payroll access for new Finance starter",
    "summary": "User joined Finance on Monday and has no access to Payroll."
  },
  "service": null,
  "priority_assessment": {
    "quote": null,
    "reason": "One person, with no deadline given.",
    "is_possible_priority_incident": false,
    "category": "none"
  },
  "impact": {
    "affected": "one person",
    "deadline": null
  },
  "technical_details": [],
  "already_tried": [],
  "missing_details": [
    "Employee ID"
  ],
  "first_step_ids": [
    "payroll-12",
    "payroll-15"
  ],
  "general_ideas": [],
  "user_message": "To set up your Payroll access, could you send us your employee ID?",
  "warnings": []
}
```

### Unknown

> Excel add-in not loading.

```json
{
  "ticket": {
    "type": "incident",
    "problem_type": "error",
    "title": "Excel add-in not loading",
    "summary": "User reports that an Excel add-in does not load."
  },
  "service": {
    "quote": null,
    "reason": "Both services are Excel add-ins and nothing tells them apart.",
    "service_id": null,
    "confidence": "low",
    "alternatives": [
      {
        "service_id": "rate-sheets",
        "reason": "It is an Excel add-in."
      },
      {
        "service_id": "deal-loader",
        "reason": "It is an Excel add-in."
      }
    ]
  },
  "priority_assessment": {
    "quote": null,
    "reason": "One person, with no deadline given.",
    "is_possible_priority_incident": false,
    "category": "none"
  },
  "impact": {
    "affected": "one person",
    "deadline": null
  },
  "technical_details": [],
  "already_tried": [],
  "missing_details": [
    "Name of the add-in"
  ],
  "first_step_ids": [],
  "general_ideas": [
    "Check whether Excel has disabled the add-in."
  ],
  "user_message": "Could you tell us the name of the add-in, as shown in the Excel toolbar?",
  "warnings": []
}
```

## 7. For a separate brainstorm: how support workflows are designed

The author chose to discuss this in its own session. Agreed so far (2026-12-24): each channel has its own
workflow, written as code from shared steps in any order; the last word of the name is `handle`; every
workflow implements one common interface that can be validated; a workflow is named after a common name
for its mailbox or channel, not the system or the address. This replaces `support.message.triage` in K18.

Proposed, not agreed: the interface (`name`, `channel`, `handle(messageId)` returning an `Outcome`), checks
at build, start-up and run time, no fixed steps in the interface, and `app_support` as the mailbox name
(`support.app_support.handle`), with the real address kept out of git.
