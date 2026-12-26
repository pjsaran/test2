# Goldfish Review Report

**Target:** `workflow_brief.md` (whole file, lines 1-317)

**Date:** 2026-12-26

> **Note added after the review:** this report describes the brief as it was before the review, so its line
> numbers no longer match. The author's decisions and the fixes are now in [workflow_brief.md](workflow_brief.md).

## Summary

The basic shape is sound: three levels, two files per channel, and explicit wrappers. No reviewer asked to
change an item under "Decided by the author".

The problems are mostly missing rules. The code that joins the pieces is not described well enough to build,
and several gaps would lose emails or create wrong tickets.

| Severity | Count |
| --- | --- |
| 🔴 Blocker | 1 |
| 🟡 Major | 12 |
| 🟢 Nit | 10 |

**Settle first:** findings 1, 2 and 3, because they shape the shared types and the worker.
**Settle before connecting to real systems:** findings 4 to 10.

## Reviewer Status

| Reviewer | Status |
| --- | --- |
| `egm-design` | completed |
| `egm-codebase-details` | completed |
| `egm-zoom-out` | completed |
| `egm-comprehension` | completed |
| `egm-implementation-readiness` | completed |
| `egm-structural` | completed |
| `egm-inventive-catalyst` | completed |

One instance of each reviewer ran. All of them only read files; nobody ran any code.

**Short names used for evidence**

* `SDK` = `dbostrial/node_modules/@dbos-inc/dbos-sdk/dist/src`
* `DEMO` = `dbostrial/src`

**Three DBOS terms**

* A **run** is one message going through one workflow.
* A **step** is one call whose result DBOS saves.
* After a crash, DBOS starts the workflow function again from the top. Finished steps return their saved
  result instead of running again.

## Prioritized Findings (Blockers -> Major -> Nits)

### 1. The worker code that joins everything is not described - Severity: 🔴 Blocker

* **Reviewer Lens:** `egm-implementation-readiness` (Blocker), `egm-comprehension` (Major), `egm-structural`
  (Major), `egm-codebase-details` (Nit), `egm-design` (Nit)
* **Affected Scope:** 2.2 (lines 54-56), 2.6 (199-200), 2.7 (225-238), Suggested order (312-317)
* **Discrepancy Description:** How the worker runs channels is a stated goal (lines 271-272), but the brief
  gives only a few sentences about it. These parts are missing:
  * The database tables for messages, failures, bookmarks and outcomes.
  * The files that hold the pull job, the handle job and the database code. They are also missing from the
    suggested order, as is the real ServiceNow class.
  * How a "saved but never started" message is found. `pull(bookmark)` cannot return it, because the bookmark
    has already moved past it.
  * Whether `pull()` is itself a saved step with retries. `durable.ts` does not wrap it.
  * What happens when a pull is still running and the next one is due.
  * Where a workflow gets its `{ channel, tickets }` from.
* **Example:** The developer marks a message as started and then puts it in the queue. The worker dies between
  the two actions. The next pull sees "started" and skips it. The email is lost and there is no error.
* **Rationale & Recommendation:** Add a short section with the table columns, the file names, and about 25
  lines of code for the two jobs:
  1. **Pull job:** skip if an earlier pull is still running, read the bookmark, call `pull()`, save, ask
     Beacon's own database what has not started, queue it, and only then mark it as started.
  2. **Handle job:** wrap the channel and tickets, call the channel's workflow, save the outcome or the error.

  Say that the handle job is the DBOS workflow, and that `workflow.ts` is a plain function it calls. Add these
  files and the real ServiceNow class to the suggested order.
* **Evidence:** `DEMO/worker/pull.ts:21-52` already queues first and marks second. `DEMO/shared/db.ts:115-154`
  has the saving code, but no storage for failures.

### 2. A real workflow cannot be written with what it is given - Severity: 🟡 Major

* **Reviewer Lens:** `egm-design`, `egm-zoom-out`, `egm-implementation-readiness`, `egm-structural`,
  `egm-inventive-catalyst` (all Major)
* **Affected Scope:** 2.2 (lines 50, 61-62), 2.3 (77-83, 102-110), weak point 4 (264-265)
* **Discrepancy Description:** A workflow receives only `channel` and `tickets`. Matching a service, asking the
  AI and finding an earlier ticket have no allowed way to become saved steps, because `workflow.ts` and
  `steps/` may not import DBOS. The `reply` outcome needs a ticket number, but nothing can look one up.
  `NewTicket` also has no place for the matched service or group. Weak point 4 admits part of this, but it is
  not in the Open list, and step 1 of the plan builds these types.
* **Example:** A workflow calls the AI directly. The AI says "reply", and the email is moved. The worker
  crashes. After the restart the AI says "new ticket", so the workflow asks for `createTicket` where `move`
  was saved. DBOS stops the run with an error.
* **Rationale & Recommendation:** Decide this before building `types.ts`. There are two options, and the
  reviewers disagree (see "Where reviewers disagree"):
  * **A.** Add more items to `use`, such as `findTicketForConversation`, `matchService` and `askAI`, and wrap
    them in `durable.ts`. `steps/` receives `use` and stays free of DBOS.
  * **B.** Let `steps/` import DBOS and save its own steps. `workflow.ts` files still do not mention DBOS.

  Then show one realistic workflow in the brief, with a reply check, a match and an AI call.
* **Evidence:** DBOS compares step names when it replays a run: `SDK/dbos-executor.js:696-704`. The demo uses
  option B: `DEMO/support/steps.ts:16-54`.

### 3. An email and its quick reply can create two tickets - Severity: 🟡 Major

* **Reviewer Lens:** `egm-zoom-out` (Major); also raised by `egm-design`, `egm-structural` and
  `egm-implementation-readiness` inside finding 2
* **Affected Scope:** 2.4 (line 131), 2.5 (line 186), 2.7
* **Discrepancy Description:** `concurrency: 2` lets two messages from one conversation run at the same time.
  The brief does not say whether that is allowed.
* **Example:** Priya sends an email, then "forgot the screenshot" on the same thread. One pull finds both. Both
  runs look for an existing ticket, both find none, and both create one. The ticket key does not help, because
  the two emails have different IDs.
* **Rationale & Recommendation:** The simplest fix is one message at a time per channel, oldest first. 1,000
  messages a day is about one every 86 seconds. If parallel work is needed later, run messages of one
  conversation one at a time, using a DBOS queue partition. Nobody could check how long one real message takes,
  so measure that in step 2.
* **Evidence:** `SDK/wfqueue.d.ts:33-37` shows the queue options.

### 4. A short outage makes emails fail for good, with no way to retry them - Severity: 🟡 Major

* **Reviewer Lens:** `egm-design`, `egm-codebase-details`, `egm-zoom-out`, `egm-implementation-readiness`,
  `egm-structural`, `egm-inventive-catalyst` (all Major)
* **Affected Scope:** 2.6 (lines 208-209), 2.7 items 2, 3 and 6, Open list (307-310)
* **Discrepancy Description:** DBOS doubles the wait after each try. Mail calls give up after waiting 3 seconds
  in total (1 + 2), and ticket calls after 21 seconds (3 + 6 + 12). The run has then failed for good:
  * The next pull skips it, because it was already started.
  * Queueing the same workflow ID again does nothing.
  * The DBOS "resume" action also does nothing for a failed run.

  The Open list covers an email that could not be *read*, but not a run that *failed*.
* **Example:** ServiceNow is down for 30 minutes. At the average rate, about 20 emails fail and never get a
  ticket.
* **Rationale & Recommendation:**
  * Retry ticket calls for 10 to 15 minutes. For example, `maxAttempts: 9, intervalSeconds: 3,
    maxIntervalSeconds: 300` waits about 11 minutes in total.
  * Do not retry errors that can never succeed, such as a wrong password. DBOS has a `shouldRetry` option, and
    the demo already uses it.
  * Decide how an administrator retries a failed run, and add it to the brief. DBOS offers `rewindWorkflow`
    and `forkWorkflow` (see "Where reviewers disagree").
* **Evidence:** `SDK/dbos-executor.js:728-734` (waits), `SDK/system_database.js:1325` (same ID returns the old
  run), `SDK/system_database.js:2193-2201` (resume), `DEMO/worker/retries.ts:6-12` (`shouldRetry`).

### 5. Unfinished runs may not continue after a new release - Severity: 🟡 Major

* **Reviewer Lens:** `egm-design`, `egm-codebase-details`, `egm-structural` (Major);
  `egm-implementation-readiness`, `egm-inventive-catalyst` (Nit); also noted by `egm-comprehension` and
  `egm-zoom-out`
* **Affected Scope:** 2.7 item 5 (lines 236-237), Open list (line 310)
* **Discrepancy Description:** DBOS continues only the runs that have the same application version. If the
  worker does not set a version, DBOS calculates one from the source text of the functions registered with it.
  The brief does not mention this.
* **Example:**
  * **Adding a mailbox** registers more functions, so the version changes. Emails that were queued or half done
    stay waiting, with no error.
  * **Editing `workflow.ts`** may not change the version, if the worker registers one general handler as the
    demo does. Old runs then continue on the new code. If a step has a new name, the run fails. If the name is
    the same, DBOS silently uses the old saved result.
* **Rationale & Recommendation:** Add to 2.7: "The worker sets a fixed `applicationVersion` and a fixed
  `executorID`." Then make "pause pulling, let runs finish, deploy" the rule for any change to the order,
  number or names of steps, including changes in `durable.ts` and `steps/`. A check in the deploy script that
  stops while any run is unfinished would enforce it.
* **Evidence:** `SDK/dbos-executor.js:192` and `1338-1351`, `SDK/system_database.js:1822-1836`. The demo sets
  both values: `DEMO/worker/main.ts:54-55`. The brief does not show its registration code, so the
  `workflow.ts` case is an assumption.

### 6. The ticket key may be too long for ServiceNow - Severity: 🟡 Major

* **Reviewer Lens:** `egm-design`, `egm-codebase-details`, `egm-implementation-readiness` (Major);
  `egm-zoom-out` (Nit)
* **Affected Scope:** 2.4 (lines 141, 159), 2.6 (218-221)
* **Discrepancy Description:** The key is the channel name plus the full Outlook message ID, which can be very
  long. The brief does not say which ServiceNow field stores it.
* **Example:** ServiceNow cuts the key to fit its field. After a crash, `create` searches for the full key,
  finds nothing and makes a second ticket. This breaks the protection described in 2.9. A fake ticket system
  with no length limit would not show the problem.
* **Rationale & Recommendation:** Make a short hash (a fixed-length code) of the channel name and message ID
  inside `durableTickets`. Name the ServiceNow field. Add the environment name if test and production share one
  ServiceNow. Do this before go-live, because changing the key later breaks the search for old tickets.
  `egm-zoom-out` also suggests that workflows stop passing `key` at all, so a copied workflow cannot pass the
  wrong value.
* **Evidence:** `DEMO/support/steps.ts:12-13` hashes the ID "because message IDs can be very long".
  **Not checked:** the real field length and real ID lengths. Reviewers recalled a default of 100 characters
  for the `correlation_id` field. Confirm this on the real system.

### 7. The first pull could create a ticket for every old email - Severity: 🟡 Major

* **Reviewer Lens:** `egm-design`, `egm-codebase-details`, `egm-zoom-out`, `egm-implementation-readiness`
  (all Major)
* **Affected Scope:** 2.3 (lines 88, 92-94), 2.4 (126-132), 2.8 (244)
* **Discrepancy Description:** The brief does not say what `pull(null)` returns, which folder is read, or what
  happens when Outlook rejects an old bookmark.
* **Example:** A new mailbox already holds 5,000 emails. The first pull returns all of them, and Beacon creates
  5,000 tickets.
* **Rationale & Recommendation:** Add a required start date to the channel settings, such as
  `startFrom: "2027-01-10T00:00:00Z"`. Skip older emails on every pull, not only the first, so that an expired
  bookmark is also safe. Explain `null` in a comment on the interface, and name the folder that is read.
* **Evidence:** The demo reads the whole folder when there is no bookmark, and starts again from nothing when a
  bookmark expires: `DEMO/channels/outlook.ts:15-43`, `DEMO/channels/outlook-guard.ts:62-72` and `161`.

### 8. No rule for when `pull` throws and when it reports a failure - Severity: 🟡 Major

* **Reviewer Lens:** `egm-implementation-readiness`
* **Affected Scope:** 2.3 (line 87), 2.7 item 2 (232-233)
* **Discrepancy Description:** The bookmark is saved together with the failures, so a message in `failures` is
  not pulled again. That is safe only when the problem is permanent.
* **Example:** Outlook is busy for a moment while Beacon reads email 7. The developer adds it to `failures`.
  The bookmark moves on, and a healthy email is lost because of a short fault.
* **Rationale & Recommendation:** Add this comment next to `failures`: "Only for a message that arrived but
  cannot be understood. For a network, login, rate-limit or server error, throw. The bookmark then stays where
  it is and the next pull tries again."

### 9. `setCategory` and `move` do not say exactly what they do - Severity: 🟡 Major

* **Reviewer Lens:** `egm-implementation-readiness`, `egm-structural` (Major); `egm-design` (Nit)
* **Affected Scope:** 2.3 (lines 96-100), 2.4 (140-143)
* **Discrepancy Description:** An Outlook email can have several categories. The brief does not say whether
  `setCategory` adds one, replaces all, or replaces only Beacon's own. It also does not say whether `folder` is
  a name or a path, or what happens if the folder is missing.
* **Example:** The workflow sets "Beacon: Processing" and then the ticket number.
  * If the method adds, a finished email still says "Processing".
  * If it replaces everything, a "Finance" category added by a person is deleted.
  * If it replaces only names starting with `Beacon: `, a later call cannot recognise the bare ticket number.
* **Rationale & Recommendation:** Write the rule on the interface: "Replaces Beacon's own category and keeps
  all others. Beacon's categories always start with `Beacon: `." Change the example to
  `Beacon: ${ticket.number}`. For `move`, say how a folder is named and that moving an email that is already
  there does nothing.
* **Evidence:** `DEMO/channels/outlook.ts:60-65` keeps other people's categories by using the prefix.

### 10. The message ID "never changes", but the brief also says it can - Severity: 🟡 Major

* **Reviewer Lens:** `egm-comprehension`, `egm-structural` (Major); `egm-inventive-catalyst` (Nit)
* **Affected Scope:** 2.3 (line 69), 2.7 item 3 (234), weak point 6 (267)
* **Discrepancy Description:** The workflow ID, the ticket key and "safe to run twice" all need an ID that does
  not change. Line 69 states this as a fact. Weak point 6 says it is true only if Beacon asks for permanent
  IDs, and the brief does not say that Beacon will.
* **Example:** Outlook moves the email, and the worker crashes before the step is saved. After the restart,
  `move` runs again with the old ID. Outlook cannot find the email, so the run fails although the ticket
  exists.
* **Rationale & Recommendation:** Turn weak point 6 into a rule: "`OutlookChannel` must ask for permanent
  (immutable) IDs on every request." Test it when the real `OutlookChannel` is built.
* **Evidence:** The demo already asks for them: `DEMO/channels/outlook-guard.ts:149`. **Not checked:** real
  Outlook behaviour.

### 11. A ticket can exist while Beacon shows only an error - Severity: 🟡 Major

* **Reviewer Lens:** `egm-inventive-catalyst`
* **Affected Scope:** Weak point 3 (lines 262-263), Open list (308), 2.7 item 6 (238)
* **Discrepancy Description:** The outcome is saved only when the whole workflow finishes. A failed move, which
  is a small problem, hides the ticket. The brief lists this as open; the reviewer proposes an answer.
* **Example:** Ticket INC0012 is created, then Outlook refuses the move. The admin page shows only an error, so
  someone creates a second ticket by hand.
* **Rationale & Recommendation:** Answer the open question with "yes, save it at once". Do it in
  `durableTickets`, in the same step that creates the ticket, so workflow files do not change. If the save
  fails, the step runs again and `create` returns the existing ticket. The wrapper then needs the message ID,
  and the admin page must be able to show a ticket and an error together.

### 12. A failed run leaves "Beacon: Processing" on the email - Severity: 🟡 Major

* **Reviewer Lens:** `egm-inventive-catalyst`
* **Affected Scope:** Weak point 2 (line 261), Open list (307)
* **Discrepancy Description:** The mailbox says Beacon is still working on an email that it has given up on.
  The brief lists this as open; the reviewer proposes an answer.
* **Example:** Ticket creation fails for good. The support team sees "Processing" and leaves the email alone.
  Nobody handles it.
* **Rationale & Recommendation:** The worker already catches the error to save it. In the same place it can set
  the category "Beacon: Failed", using the existing `setCategory`. Save the error first. If a ticket was
  already made, use other wording, such as "Beacon: Check".

  This makes the worker decide one thing that the email shows. It is a small exception to "the workflow decides
  what", so the author should choose it on purpose.

### 13. The rules for writing a safe workflow are not explained - Severity: 🟡 Major

* **Reviewer Lens:** `egm-comprehension` (Major); `egm-inventive-catalyst` suggests a similar rule
* **Affected Scope:** 2.6 (lines 199-200, 207), 2.7 item 5 (235-237)
* **Discrepancy Description:** The brief says finished steps are not repeated. It does not say that the
  workflow function itself runs again from its first line. Line 207 warns only about renaming a step, so a
  reader will think that adding, removing or reordering steps is safe.
* **Example:** Someone writes "if it is after 18:00, move to Night". The worker crashes at 17:59 and restarts at
  18:01. The run takes the other path and no longer matches its saved steps.
* **Rationale & Recommendation:** Explain DBOS in one line in the overview. Then add to 2.6: "After a crash the
  workflow runs again from the top, and finished steps return their saved result. So it must make the same
  calls in the same order each time. Do not use the clock, random values, or direct database, network or AI
  calls in it."
* **Evidence:** `SDK/dbos-executor.js:693-704` matches steps by position and then compares only the name.

### 14. "Channel" names three things in the code - Severity: 🟢 Nit

* **Reviewer Lens:** `egm-comprehension` (raised as Major; lowered here, because the type check catches the
  mistake)
* **Affected Scope:** Lines 17-19, 30, 126-128, 183
* **Discrepancy Description:** It means the mailbox, the `OutlookChannel` object, and the settings object
  `appSupport`, which has its own `channel` field. A reader may write `appSupport.move(...)`, which does not
  exist.
* **Rationale & Recommendation:** Keep the names. Add one sentence after the table in 2.1: "`appSupport` holds a
  name, a schedule, a workflow, and an `OutlookChannel` object in its `channel` field."

### 15. Adding a mailbox needs one more change than the brief says - Severity: 🟢 Nit

* **Reviewer Lens:** `egm-comprehension`, `egm-structural`, `egm-zoom-out`
* **Affected Scope:** Lines 14-15, 244; compare 121 and 128
* **Discrepancy Description:** `channel.ts` reads the address from `shared/settings.ts`, so a new mailbox also
  needs a new setting there.
* **Rationale & Recommendation:** Add "and add its address to the settings" to 2.8 and correct lines 14-15. If
  the address is the same in test and production, it could be written directly in `channel.ts` instead.

### 16. The settings check misses the most likely copying mistake - Severity: 🟢 Nit

* **Reviewer Lens:** `egm-comprehension`, `egm-implementation-readiness`
* **Affected Scope:** Lines 41, 189-194
* **Discrepancy Description:** `defineChannel` checks only what the name looks like. If someone copies a folder
  and forgets to change the name, it does not notice. It also accepts a bad schedule.
* **Rationale & Recommendation:** Make the worker refuse to start when two channels have the same name. DBOS may
  catch this itself, but no reviewer confirmed that.

### 17. Weak point 1 does not give the likely cause of duplicate tickets - Severity: 🟢 Nit

* **Reviewer Lens:** `egm-comprehension`, `egm-inventive-catalyst`
* **Affected Scope:** Lines 259-260
* **Discrepancy Description:** With one run per message, two calls "at the same moment" sound impossible. The
  likely case is a slow answer: Beacon stops waiting, ServiceNow is still working, and the retry finds no ticket
  and makes a second one.
* **Rationale & Recommendation:** Describe that case. Wait longer than ServiceNow normally needs, and ask
  whether ServiceNow can enforce a unique key.

### 18. The start-up order is not quite right - Severity: 🟢 Nit

* **Reviewer Lens:** `egm-codebase-details`
* **Affected Scope:** 2.2 (line 55)
* **Discrepancy Description:** "Registers everything with DBOS, then starts it" does not work for queues and
  schedules. DBOS gives an error if they are set up before it has started.
* **Rationale & Recommendation:** Write: "registers the workflows, starts DBOS, then sets up the queues and
  schedules".
* **Evidence:** `SDK/dbos.js:2271-2272` and `2365-2366`; `DEMO/worker/main.ts:59-71`.

### 19. The test evidence cannot be found - Severity: 🟢 Nit

* **Reviewer Lens:** `egm-structural`; five other reviewers also said they could not check the test results
* **Affected Scope:** Lines 6-7, 248-255
* **Discrepancy Description:** The brief does not say where the test code is. It also does not say which parts of
  2.7 are untested, such as a crash between saving and queueing.
* **Rationale & Recommendation:** Say where the test code is, or that it was not kept. Mark the untested parts of
  2.7.

### 20. The crash tests have no expected results - Severity: 🟢 Nit

* **Reviewer Lens:** `egm-implementation-readiness`
* **Affected Scope:** Suggested order step 2 (line 315)
* **Rationale & Recommendation:** List a few cases with results:
  * Crash after the ticket is made but before the step is saved: one ticket.
  * Crash between saving and queueing: the next pull starts the message.
  * The same message pulled twice: one run.
  * One unreadable message: the failure is saved and the others are handled.
  * A short Outlook error during a pull: the bookmark does not move.

### 21. The brief does not say what to reuse from the demo - Severity: 🟢 Nit

* **Reviewer Lens:** `egm-zoom-out`, `egm-codebase-details`
* **Affected Scope:** Section 5, Suggested order
* **Rationale & Recommendation:** Add a short list of demo code that solves problems in this report:
  * `DEMO/worker/pull.ts`: skips overlapping pulls and finds messages that have not started.
  * `DEMO/shared/db.ts:94-154`: saves messages and the bookmark together.
  * `DEMO/channels/outlook-guard.ts`: permanent IDs, time limits and expired bookmarks.
  * `DEMO/channels/outlook.ts:45-65`: categories and moves that are safe to repeat.
  * `DEMO/tickets/servicenow.ts:19-31`: finds a ticket by key, and stops if ServiceNow ignores the filter.
  * `DEMO/worker/retries.ts`: does not retry permanent errors.

### 22. Section 5 does not carry over every loose end - Severity: 🟢 Nit

* **Reviewer Lens:** `egm-structural`
* **Affected Scope:** 2.10, section 5, line 182
* **Discrepancy Description:** Weak points 1, 4 and 6 have no decision or open item in section 5. Line 182 says
  the channel name is used in "queue and ticket names", but 2.7 gives no queue name, and the name goes into the
  ticket key.
* **Rationale & Recommendation:** Add the three weak points to section 5. Give the queue name, and say "ticket
  key".

### 23. Some code, terms and choices need a few more words - Severity: 🟢 Nit

* **Reviewer Lens:** `egm-comprehension`, `egm-structural`
* **Affected Scope:** Lines 5, 50, 80-83, 130, 183, 211-222, 278-290, 299
* **Rationale & Recommendation:**
  * Add short comments to the code. `|` means "one of these". `PullChannel & MailChannel` means "must do both".
    `...mail` copies in the retry settings. `*/2 * * * *` means every two minutes.
  * Explain "Goldfish review", "matching" and "lifecycle hooks" in a few words each.
  * Lines 280, 283, 284 and 290 reject an option without a real reason. A few words each would stop the question
    coming back. The reviewers do not question the choices themselves.

## Where reviewers disagree

| Topic | Views | Comment |
| --- | --- | --- |
| How shared work becomes saved steps (finding 2) | `egm-zoom-out` prefers letting `steps/` use DBOS directly. `egm-inventive-catalyst` prefers adding items to `use`; `egm-design`, `egm-structural` and `egm-implementation-readiness` suggest the same. | The first needs less code but changes the import rule on line 61. The second keeps the rule but needs a wrapper for each kind of work. The author should choose. |
| How to retry a failed run (finding 4) | `egm-inventive-catalyst` prefers `rewindWorkflow`. `egm-design` and `egm-implementation-readiness` suggest `forkWorkflow`, which the demo uses. `egm-codebase-details` lists both. | The DBOS type file (`SDK/dbos.d.ts:578-603`) says rewind keeps the same workflow ID, which fits line 234. Fork makes a new ID. Nobody has run a rewind, so test it first. |
| Messages handled at the same time (finding 3) | `egm-zoom-out` wants one at a time per channel. Others ask only for one at a time per conversation. | With one at a time and long retries, one bad message can hold up its channel for 10 to 15 minutes. |
| How serious the missing worker code is (finding 1) | `egm-implementation-readiness` says Blocker. `egm-comprehension` and `egm-structural` say Major. `egm-design` and `egm-zoom-out` call the overall design sound. | Kept as Blocker, because this is a stated goal and a wrong guess can lose emails. It blocks step 2 of the plan, not step 1. |
| Application version (finding 5) | Three say Major, two say Nit. | Kept as Major, because emails can stop with no error. The fix is one line. |
| Ticket key length (finding 6) | Three say Major, `egm-zoom-out` says Nit. | Kept as Major. `egm-zoom-out` said it would be Major if ServiceNow cuts long keys, which nobody could check. |
| Permanent message IDs (finding 10) | Two say Major, `egm-inventive-catalyst` says Nit. | Kept as Major, because three other parts of the design depend on it. |
| Categories (finding 9) | Two say Major, `egm-design` says Nit. | Kept as Major, because one reading deletes people's own categories. |

## What was checked and what was not

**Checked in the DBOS 5.9.0 code and found correct**

* Renaming a step breaks unfinished runs.
* The same workflow ID is handled once.
* Finished steps are not repeated after a crash.
* The `DBOS.runStep` options used in `durable.ts` are valid.

**Not checked**

* That the code passes the type check, and the test results in 2.9. `egm-codebase-details` saw no type errors by
  reading.
* Real Outlook and ServiceNow behaviour, including ID lengths, field lengths and unique keys.
* The DBOS behaviour in findings 4 and 5 was read in the code, not run.
