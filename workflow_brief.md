# Workflow brief: folders, interfaces and classes for Beacon channels

* **Author:** pjsaran
* **Date:** 2026-12-24
* **Status:** Working draft, before the Goldfish review. Only items marked "decided by the author" are
  decided. The code is a sketch and has not been compiled.

## 1. Overview

Beacon reads messages from channels and turns them into tickets. This brief proposes where that code
lives and which interfaces and classes it uses, so that adding a channel means adding one file for its
workflow and, if the system is new, one folder for that system.

The proposal in four lines:

* **A system is a class.** It talks to one outside system and knows nothing about Beacon's rules.
* **An interface is written in Beacon's words.** Workflows see `Mailbox`, never `OutlookMailbox`.
* **A step is a function** that calls a system or the database and is saved by DBOS.
* **A channel is one file:** its settings and its workflow, passed to `defineChannel`.

## 2. Analysis

### 2.1 Folders

```
src/
  support/                  messages to tickets
    types.ts                Message, Outcome, MessageSource, Mailbox, TicketSystem
    define-channel.ts       defineChannel: checks the settings, returns the definition
    register-channel.ts     the only file that registers a channel with DBOS
    pull.ts                 support.message.pull, shared by every channel
    channels/
      app-support.ts        settings + workflow of this one mailbox
    steps/
      mailbox.ts            setTag, moveTo
      match-service.ts
      ask-ai.ts
      create-ticket.ts
      save-outcome.ts
    rules/                  plain functions: noise, matching, ticket text, folder names
  service/                  the service list, sync, held changes; owns ServiceSource
  knowledge/                pages and approved knowledge; owns KnowledgeSource
  systems/                  one folder per outside system
    outlook/                mailbox.ts, guard.ts, auth.ts
    servicenow/             api.ts, tickets.ts, service-source.ts
    confluence/
    ai/
  worker/                   main.ts: builds the systems, registers everything, starts DBOS
  admin/                    API for the pages
  shared/                   settings, database connection, errors
```

**Who may import whom**

| Folder | May import | Must not import |
|---|---|---|
| `systems/*` | types from the modules, `shared` | DBOS, the database, workflows |
| `support`, `service`, `knowledge` | their own files, `shared` | `systems`, `worker`, `admin` |
| `support/rules` | types only | DBOS, the database, the network |
| `worker` | everything except `admin` | `admin` |
| `admin` | read functions of the modules, `shared` | `systems`, `worker` |

* An interface lives in the module that **uses** it. `TicketSystem` is in `support`, and
  `systems/servicenow/tickets.ts` implements it.
* `support` needs the service list. It calls one read function exported by `service`, not its tables.
  This is the one allowed import between modules.
* Whether Oxlint can enforce this table has not been checked. If not, a small test can.
* **Weak point:** `service` (Beacon's service list) and `systems` (outside systems) are easy to mix up.
  `service` matches the job names already chosen, so `systems` is the one to rename if this confuses
  people.

### 2.2 Interfaces

```ts
// support/types.ts
export interface Message {
  id: string;                 // from the source system; never changes
  conversationId?: string;
  subject: string;
  body: string;
  sender: string;
  receivedAt: string;
}

export type Outcome =
  | { kind: "ticket_created"; ticket: Ticket }
  | { kind: "reply"; ticketNumber: string }   // its conversation already has a ticket
  | { kind: "ignored"; reason: string };

/** All that the shared pull job needs to know about a channel. */
export interface MessageSource {
  fetch(bookmark: string | null): Promise<{ messages: Message[]; bookmark: string }>;
}

/** What a mailbox workflow can do. Every action is safe to run twice. */
export interface Mailbox extends MessageSource {
  setTag(messageId: string, tag: string): Promise<void>;   // replaces Beacon's own tag only
  moveTo(messageId: string, folder: string[]): Promise<void>;
}

export interface TicketSystem {
  findByKey(key: string): Promise<Ticket | null>;
  create(ticket: NewTicket): Promise<Ticket>;
}
```

* `MessageSource` replaces the proposed `Channel` and `PulledChannel`. A channel is a definition (name,
  settings, workflow), not something with methods, so one word had two meanings.
* `Mailbox` is worth having now: tests use a fake one, and workflow code must not name Outlook.
* `PushedChannel` and `Chat` wait until a pushed channel is really built. Nothing in Phase 1 uses them.

### 2.3 One channel, one file

```ts
// support/channels/app-support.ts
export const appSupport = (mailbox: Mailbox, tickets: TicketSystem) =>
  defineChannel({
    name: "app_support",                 // gives support.app_support.handle and both queue names
    source: mailbox,
    pullEveryMinutes: 2,
    concurrency: 2,
    retries: { attempts: 3, firstWaitSeconds: 2 },   // for fetching

    async handle(message): Promise<Outcome> {
      await setTag(mailbox, message, "Beacon: Processing");

      const noise = findNoise(message);              // a plain rule, not a step
      if (noise) {
        const ignored: Outcome = { kind: "ignored", reason: noise };
        await saveOutcome(message, ignored);
        await setTag(mailbox, message, "Beacon: Noise");
        return ignored;
      }

      const services = await matchService(message);
      const ai = await askAI(message, services);     // null if the AI fails
      const ticket = await createTicket(tickets, message, services, ai);

      const outcome: Outcome = { kind: "ticket_created", ticket };
      await saveOutcome(message, outcome);           // before the email moves
      await setTag(mailbox, message, ticket.number);
      await moveTo(mailbox, message, folderFor(message, ticket));
      return outcome;
    },
  });
```

Replies in a conversation are left out to keep the example short.

A step hides the DBOS call, so the workflow stays readable:

```ts
// support/steps/mailbox.ts
export const setTag = (mailbox: Mailbox, message: Message, tag: string) =>
  DBOS.runStep(() => mailbox.setTag(message.id, tag), { name: "setTag", ...retries.mailbox });
```

### 2.4 Starting it

```ts
// worker/main.ts
const outlook = new OutlookMailbox(settings.appSupport);
const tickets = new ServiceNowTickets(serviceNowApi);

const channels = [appSupport(outlook, tickets)];     // a new channel is one more entry

const registered = channels.map(registerChannel);    // before launch, so old runs can continue
await DBOS.launch();
await startQueuesAndSchedules(registered);
```

`registerChannel` does two things: it calls `DBOS.registerWorkflow` with the right name, and it records
an error when a workflow throws, or returns without a saved outcome.

### 2.5 Class or function

| Part | Form | Why |
|---|---|---|
| `OutlookMailbox`, `ServiceNowTickets` | Class | Holds a login and a connection |
| Workflow | Function | DBOS workflows on class instances need `ConfiguredInstance`, and can't be scheduled |
| Step, rule | Function | Holds nothing between calls |
| Channel | Plain object from `defineChannel` | It is settings plus one function |

There is no base class. Mailboxes share steps, not a parent.

### 2.6 Weak points to test in the review

1. **The order "save, then move" is only a convention.** The wrapper notices an outcome that was never
   saved, but not one saved too late. Shared tests must cover this for every channel.
2. **It may be too much for one mailbox.** Phase 1 could work with one workflow file and no
   `defineChannel`. The case for it rests on chat and ServiceNow channels really being built.
3. **Similar workflows can drift apart.** Two mailboxes with nearly the same workflow need every fix
   twice. If that happens, they should share a function.
4. **Changing the steps of a live workflow** needs a DBOS patch, because unfinished runs replay the old
   order. Moving files is safe; renaming workflows, or adding, removing or reordering steps, is not.
5. **Runs that die without running code** (cancelled, or given up after crashes) keep the "Processing"
   tag. A separate job must find them. Whether the tag must also be repaired is open.

## 3. Goals vs. Non-Goals

* **In-Scope Goals:** folders, import rules, interfaces, classes, the shape of one channel file, and how
  the worker registers it. Phase 1 builds only the Outlook mailbox.
* **Out-of-Scope Non-Goals:** chat, ServiceNow as a channel, pushed messages, matching rules, AI prompts,
  screens, and moving the trial code.

## 4. Alternatives Weighed

* **`onStart`, `onSuccess` and `onFail` on the channel.** Rejected by author: each channel has its own
  workflow, so the workflow does these actions itself.
* **ESLint.** Rejected by author: Oxlint and Oxfmt are used.
* **Python.** Rejected by author: Beacon stays with TypeScript.
* **Two functions per channel, `handle` and then `file`, with the outcome saved between them.** Not
  decided. It makes the order impossible to get wrong, but `file` is close to `onSuccess` again.
* **Channel settings in YAML.** Proposed for rejection: code in git is reviewed the same way, and
  TypeScript checks it. Mailbox addresses stay in settings.
* **DBOS decorators.** Proposed for rejection: Node runs the TypeScript directly and does not support
  them.
* **A `BaseChannel` class.** Proposed for rejection: it hides steps in a parent class, and a workflow
  should read from top to bottom.

## 5. Key Decisions & Staging for Next Steps

**Decided by the author (2026-12-24)**

* TypeScript, with Oxlint and Oxfmt.
* Each channel has its own workflow, and there are no lifecycle hooks.
* Tagging and moving are ordinary workflow steps. If one fails for good, the run fails.

**Open**

* The folder layout and interface names above.
* Whether `handle` stays one function or is split in two.
* Whether the "Error" and stale "Processing" tags must be kept right in Outlook.

**Suggested order**

1. Agree on `support/types.ts` and the import rules.
2. Build `app-support.ts` with a fake mailbox, and the shared channel tests.
3. Add `systems/outlook`.
4. Look at the interfaces again when the second channel is built, not before.
