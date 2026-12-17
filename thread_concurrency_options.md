# Stopping two emails from the same thread being processed at once

* **Author:** pjsaran
* **Date:** 2026-12-16
* **Context:** Queue design (`queue_design.md`, open question 1). Beacon runs
  on one EC2 instance with 2 `live` workers and Postgres on RDS (decision 32).

## 1. The problem

A user sends an email, then a follow-up on the same thread a minute later.
Or they reply-all and a colleague replies too. Two emails from one
conversation are now in the `live` queue. Two workers claim them at the same
moment:

```
time   worker 1 (email A)                 worker 2 (email B, same thread)
0s     claim A                            claim B
1s     look up ticket for thread → none   look up ticket for thread → none
2s     match service, ask AI type         match service, ask AI type
5s     create ticket INC001               create ticket INC002
6s     save thread → INC001               save thread → INC002  (or error)
```

Result: **two tickets for one conversation**, or one email whose ticket link is
lost. Either way, someone has to clean it up in ServiceNow.

This is a **race**: each worker's check ("is there a ticket?") is correct when
it runs, but out of date by the time it acts. The window is the 3–5 seconds
spent on AI and ServiceNow calls.

### How often will it happen?

Not often. Most threads get one email, and replies usually come minutes or
hours apart. But it happens on bad days:

* during an outage, when people reply-all to each other;
* when a user sends a message and then "sorry, forgot the screenshot";
* when Beacon restarts after downtime and the mail poller queues a backlog all
  at once, including several messages from the same thread.

The last case is the most likely: a backlog makes these "at the same moment"
claims routine.

### A problem underneath: what is "the same thread"?

Every option below needs a **thread key**: a value that is the same for every
email in one conversation. Graph gives three candidates:

| Candidate | Reliability |
| --- | --- |
| `conversationId` (Graph) | Usually stable within one mailbox. Can change if the subject is edited, and differs for mail that started in another system. |
| `In-Reply-To` / `References` headers | Standard and reliable when present. Some clients strip them. They point at a *message*, so finding the thread root takes a lookup. |
| A ticket token in the subject (e.g. `[INC0012345]`) | Strongest, but only exists after Beacon replies with it. Phase 1 sends no replies, so not available. |

**Rule for Phase 1:** thread key = Graph `conversationId`, with
`In-Reply-To`/`References` checked against stored message IDs as a fallback to
join a thread. This is good, not perfect. If two emails from one conversation
get different keys, **no lock can stop the race**, because the locks never
meet. That's why the recommendation below adds a second layer.

### What happens to the second email?

This depends on the open question about replies in Phase 1. Either way, the
race matters:

* If Phase 1 **links** a reply to the existing ticket (adds it as a work note
  or comment), the race creates a second ticket instead of a link.
* If Phase 1 **only records** the reply in Beacon (the ticket is never
  edited), the race still creates a second ticket for what should be a
  recorded reply.

## 2. The options

### Option 1: one `live` worker (no concurrency at all)

**How it works.** Run a single `live` worker process. Emails are processed one
at a time, in order. Two emails can never be processed at once, so there's no
race.

**Why consider it.** The volume is about 250 emails a day, of which about 100
are real. Each takes roughly 5–15 seconds (Graph fetch, AI call, ServiceNow
call). One worker can handle 250 emails in under an hour of total work spread
across the day. It is the simplest possible answer: no locks, no code.

**Costs.**

* **Head-of-line blocking.** One slow email holds up every email behind it. A
  ServiceNow call that hangs until the 60-second timeout delays everything.
* **Backlog after downtime.** 200 queued emails at ~10 s each take ~30 minutes
  to clear. With 2 workers, ~15.
* **Outage bursts.** 50 emails in 10 minutes means the last one waits ~8
  minutes.
* **It doesn't grow.** Later phases add more work per email (knowledge, AI
  drafts) and follow-up timers that also touch cases. Those need "one task per
  case" anyway, so this only delays the real solution.
* Retries don't block, because a failed task is released with a delay and the
  worker moves on.

**Verdict.** Acceptable as a Phase 1 fallback if you want zero lock code. Not
the long-term answer.

---

### Option 2: claim-time filter (the claim query skips busy threads)

**How it works.** Each task stores `overlap_key = 'thread:<key>'`. The claim
query only picks a task if no other task with the same `overlap_key` is
currently reserved with a live lease:

```sql
SELECT t.* FROM queue_tasks t
WHERE t.queue = 'live'
  AND t.reserved_at IS NULL AND t.available_at <= now()
  AND (t.overlap_key IS NULL OR NOT EXISTS (
        SELECT 1 FROM queue_tasks r
        WHERE r.overlap_key = t.overlap_key
          AND r.reserved_at IS NOT NULL
          AND r.reserved_at > now() - make_interval(secs => r.retry_after_s)))
ORDER BY t.id
LIMIT 1
FOR UPDATE SKIP LOCKED;
```

**Why consider it.**

* A worker never claims a task it can't run, so no attempt is wasted and the
  waiting email doesn't bounce in and out of the queue.
* It's all in one table: what's running is visible with one query.
* Order within a thread is natural: the older email (lower `id`) runs first.

**Costs.**

* **A subtle hole under `SKIP LOCKED`.** Two workers can run the claim query at
  the same instant. Each sees the other's candidate as "not reserved yet"
  (the reservation isn't committed), so both claim tasks from the same thread.
  Closing this needs extra locking (for example a lock on the thread key during
  the claim), which brings back what this option was meant to avoid.
* The claim query runs every poll, on every worker, forever. It's harder to
  read, harder to index well, and it's the most important query in the queue.
* It only protects tasks **in the queue**. Something that acts on a thread
  outside the queue (an admin action in the UI later) isn't covered.

**Verdict.** Attractive on paper. The race inside the claim makes it harder to
get right than it looks.

---

### Option 3: Postgres advisory lock while the task runs (Laravel's `WithoutOverlapping`)

**How it works.** Before running `handle()`, the worker takes a Postgres
**advisory lock** on the task's `overlap_key`:

```sql
SELECT pg_try_advisory_lock(hashtextextended('thread:<key>', 0));
```

* **Got it:** run the task, then release the lock (`pg_advisory_unlock`).
* **Didn't get it:** another email from the same thread is running. **Release
  the task** back to the queue with a short delay (for example 10 seconds).
  Don't count this as a failed attempt. This is what Laravel's
  `WithoutOverlapping` middleware does with `releaseAfter`.

An advisory lock is a lock on a number, not on a row. Postgres holds it for
the database session that took it.

**Why consider it.**

* **Can't leak.** If the worker crashes, is killed on timeout, or loses its
  connection (RDS failover), Postgres releases the lock automatically when the
  session ends. There's no expiry to tune and no cleanup task.
* **No race in the check.** Taking the lock is atomic. Two workers can't both
  get it.
* **The claim query stays simple:** Laravel's plain query, unchanged.
* **Works for more than threads.** The same mechanism gives "one task per
  case" later (follow-ups and user replies on the same ticket), and anything
  outside the queue that acts on a case can take the same lock.
* Small volume plus 2 workers means a "didn't get it" release is rare and
  cheap.

**Costs.**

* **The worker holds one database connection for the whole task.** It's a
  session lock, so it must stay on the same connection. With 3 worker
  processes that's 3 connections; RDS allows far more. The code must not hand
  that connection back to a pool mid-task.
* **A wasted claim** when the thread is busy: the task is claimed, bounced and
  claimed again 10 seconds later. Harmless at this volume.
* **Order within a thread isn't guaranteed.** If email B bounces while A runs,
  and email C (same thread) arrives, C could run before B. For Phase 1
  (create or link a ticket) order doesn't matter much. If it ever does, the
  task can process "all unprocessed messages of the thread, oldest first"
  instead of one message.
* The release must not count as an attempt. Otherwise a busy thread could push
  a task to "failed" for no fault of its own.

**Verdict.** Simple, leak-proof, reusable. The best fit for the queue.

---

### Option 4: lanes (route each thread to a fixed worker)

**How it works.** Split the `live` queue into N lanes (`live-0`, `live-1`).
A thread always goes to lane `hash(thread key) mod N`, and each lane has
exactly one worker. Two emails from one thread always land in the same lane,
so they run one after the other. This is how Kafka partitions work.

**Why consider it.** No locks at all, and order within a thread is kept.

**Costs.**

* **Head-of-line blocking per lane.** A slow email blocks every other thread
  that happens to hash to the same lane.
* **Uneven load.** One busy lane while the other sits idle.
* **Changing N moves threads between lanes.** During a deploy that changes
  the number of lanes, two emails from one thread can briefly be in different
  lanes, so the race comes back exactly when you scale.
* More queues to configure, watch and pause.

**Verdict.** Over-built for 250 emails a day, and weak when scaling, which is
when you'd want it.

---

### Option 5: protect the data, not the queue (a unique thread record)

**How it works.** Beacon keeps a `mail_threads` table with a **unique** thread
key. Before creating a ticket, the task **claims the thread** in its own short
transaction:

```sql
INSERT INTO mail_threads (thread_key, state, claimed_by, claimed_at)
VALUES (:key, 'creating', :task_uuid, now())
ON CONFLICT (thread_key) DO NOTHING
RETURNING thread_key;
```

* **Row inserted:** this task owns the thread. Create the ticket, then set
  `state = 'ticketed', ticket = 'INC001'`.
* **Nothing inserted:** the thread already exists. If it has a ticket, link
  the email to it. If it's still `creating`, another task is mid-creation.
  Release this task with a short delay and try again.

Ticket creation itself also stays idempotent (decision 31): the message ID is
stored on the ticket (correlation ID) and looked up before creating.

**Why consider it.**

* **Correct even if the queue is wrong.** It doesn't matter how the email
  arrived: a retry, a replay by an admin, a manual "create ticket" on dropped
  noise, or a future second Beacon instance. The database refuses a second
  "creating" claim for the same thread.
* This table is needed anyway: it's where Beacon stores "this thread belongs
  to this ticket" (decision 24).
* No long transaction. The claim commits at once, before any slow ServiceNow
  call.

**Costs.**

* **It's an application lock with a state column**, so it needs a rule for a
  task that dies while the thread says `creating`. For example: a `creating`
  claim older than the task's `retry_after` can be taken over, and the
  idempotent ticket lookup stops a duplicate ticket.
* It only covers the **create-or-link step**. Other things a task does to a
  thread (later: follow-ups, AI drafts) need their own protection, which is
  what Option 3 gives in general.
* Same thread-key weakness as every option: two emails with different keys
  are two threads.

**Verdict.** The strongest guarantee for the one step that really matters
(don't create two tickets). Not a general "one task per case" tool.

---

### Option 6: one task per thread instead of one per email (coalescing)

**How it works.** The mail poller doesn't queue "process email A". It stores
the email and queues "process thread X", with `unique_key = 'thread:X'`
(unique while waiting). If B arrives while "process thread X" is still
waiting, no new task is added: the waiting task will pick B up too. The task
processes every unprocessed email in the thread, oldest first. This is close to
Laravel 13's new `DebounceFor`.

**Why consider it.** Fewer tasks during bursts, and emails in a thread are
always handled in order by one task.

**Costs.**

* It needs **"unique while waiting"**, a second uniqueness mode beside the
  "unique until finished" index already designed.
* It doesn't remove the need for a lock. If B arrives *while* thread X's task
  is **running**, a new waiting task is created and can be claimed by the
  second worker at once. So you still need Option 3 or 5 to stop that one
  running in parallel.
* The task is about a thread, not an email, so retries, failures and the
  decision record per email get more complicated.

**Verdict.** A useful optimisation later, not a solution on its own.

## 3. Comparison

| | Stops the race | Leak-proof after crash | Simple | Reusable for "one task per case" | Keeps order | Covers work outside the queue |
| --- | --- | --- | --- | --- | --- | --- |
| 1. One worker | Yes | Yes | Simplest | No | Yes | No |
| 2. Claim filter | Mostly (hole under `SKIP LOCKED`) | Yes | No | Yes | Yes | No |
| 3. Advisory lock | Yes | Yes (Postgres frees it) | Yes | **Yes** | Not strictly | Yes, if it takes the same lock |
| 4. Lanes | Yes, until N changes | Yes | No | Partly | Yes | No |
| 5. Unique thread row | Yes, for ticket creation | Needs a takeover rule | Medium | No | No | **Yes** |
| 6. Coalescing | Only with 3 or 5 | n/a | No | No | Yes | No |

## 4. Recommendation

**Use Option 3 (advisory lock) in the queue, plus Option 5 (unique thread row)
at the point of ticket creation.** Two layers, each covering a different
failure.

**Why Option 3 for the queue:**

* It's Laravel's `WithoutOverlapping`, done with the tool Postgres already
  provides, so it matches the queue's design source.
* It can't leak. Crash, timeout exit or RDS failover all end the session, and
  Postgres releases the lock. Beacon has no cache to hold Laravel-style locks,
  and an advisory lock is the natural Postgres replacement.
* The claim query stays the plain, well-understood Laravel query. Option 2
  makes the most important query in the system harder, and still has a race
  inside it.
* The same mechanism handles "one task per case" in later phases. You build it
  once.
* Holding one connection per worker costs nothing at 3 workers.

**Why add Option 5 as well:**

* The thread key isn't perfect. When a lock can't see that two emails belong
  together, the unique thread record and the idempotent ticket lookup are what
  stop a duplicate ticket.
* It also covers paths that don't go through the same lock: an admin replaying
  a failed task, a dropped email turned into a ticket by hand, or a second
  Beacon instance later.
* Beacon needs the thread → ticket table anyway (decision 24), so the extra
  cost is one unique index and one "creating" state.

**Why not the others:**

* **Option 1** works today and is the fallback if you want no lock code at
  all. But it trades correctness for latency on bad days (outages and
  backlogs) and has to be replaced in a later phase.
* **Option 2** has a subtle race and a complex hot query.
* **Option 4** is built for much higher volume and breaks down when you scale.
* **Option 6** is an optimisation that still needs 3 or 5 underneath.

**Rules to write into the design if you accept this:**

1. Mail tasks set `overlap_key = 'thread:<conversationId>'`.
2. A task that can't get its overlap lock is released after 10 seconds and
   **doesn't** use up an attempt. It has its own limit (for example, give up
   and alert after 30 minutes of bouncing).
3. The worker keeps one dedicated database connection for the whole task while
   it holds the lock.
4. `mail_threads.thread_key` is unique. A `creating` claim older than the
   task's `retry_after` can be taken over.
5. Ticket creation always looks up the message ID on ServiceNow first
   (decision 31).
6. Tests: two tasks for the same thread run at the same time, and exactly one
   ticket results; the same with a worker killed mid-task; the same after an
   RDS connection drop.
