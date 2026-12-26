# Workflow brief: channels and their workflows

* **Author:** pjsaran
* **Date:** 2026-12-26
* **Status:** Working draft, updated after the Goldfish review ([workflow_review.md](workflow_review.md)).
* **Evidence:** the code shown here passes the type check, except the short pull sketch in 2.7. It ran on
  DBOS 5.9.0 with fake Outlook, AI and ServiceNow. The real systems have not been tried.

## 1. Overview

Beacon reads support messages and turns them into ServiceNow tickets: about 1,000 a day, on one
server, built by one developer. Phase 1 reads Outlook mailboxes only.

This brief decides how the code for a mailbox is organised, so that adding one means two small files,
one line in a list, and its address in the settings. The main ideas:

* **A channel** is a place support messages arrive, such as one mailbox.
* **The channel class knows how.** `OutlookChannel` is the only code that talks to Outlook.
* **The workflow decides what and when.** It calls `channel.move(...)` and never mentions Outlook.
* **Each channel has its own workflow file,** even when two mailboxes use the same system.
* **DBOS saves each finished step.** After a crash, the workflow runs again from the top, and finished
  steps return their saved answer instead of running again.

## 2. Analysis

### 2.1 Three levels

| Level | Example | What it is |
|---|---|---|
| 1. The rules | `PullChannel`, `MailChannel` | Interfaces |
| 2. One class per outside system | `OutlookChannel` | Written once, used by every Outlook mailbox |
| 3. One object per real mailbox | `appSupport`, `dataAlerts` | Its own settings and workflow |

Two mailboxes are two objects, not two classes: only the address, start date and workflow differ.
`appSupport` holds a name, a schedule, a workflow, and an `OutlookChannel` in its `channel` field.

### 2.2 Folders

```
src/
  support/                       messages to tickets
    types.ts                     the interfaces and data types
    define-channel.ts            checks a channel's settings
    channels/
      index.ts                   the list of all channels
      app-support/
        channel.ts               settings: which mailbox, how often
        workflow.ts              its steps
      data-alerts/
        channel.ts
        workflow.ts
    steps/                       the work behind the helpers: match a service, ask AI
  systems/                       one folder per outside system
    outlook/outlook-channel.ts
    servicenow/servicenow-tickets.ts
  shared/errors.ts               TemporaryError
  worker/
    main.ts                      registers everything, starts DBOS, then adds queues and schedules
    pull.ts                      the pull job
    handle.ts                    the handle job
    durable.ts                   turns each helper call into a saved DBOS step
    store.ts                     Beacon's own tables
```

**Import rules:** `workflow.ts` files and `steps/` never import `systems/` or DBOS. `channel.ts` may
import its system's class. `systems/` imports only types from `support/`, and `shared/`.

### 2.3 Interfaces and data

```ts
// support/types.ts
export type Message = {
  id: string;                  // from the outside system; must never change, even after a move
  conversationId?: string;     // the same for an email and its replies
  subject: string;
  body: string;
  sender: string;
  receivedAt: string;
};

export type Ticket = { id: string; number: string };

export type Outcome =
  | { kind: "ticket_created"; ticket: Ticket }
  | { kind: "reply"; ticket: Ticket }         // its conversation already has a ticket
  | { kind: "ignored"; reason: string };      // a failure is a thrown error, not an outcome

export type PullResult = {
  messages: Message[];                        // always a list, even for one message
  /** Only messages that arrived but cannot be understood. For any other problem, throw:
   *  the bookmark then stays where it is, and the next pull tries again. */
  failures: { id: string; reason: string }[];
  bookmark: string;                           // where the next pull starts
};

/** How messages arrive: Beacon asks for them on a schedule. */
export interface PullChannel {
  /** `null` means there is no bookmark yet: start from the channel's start date. */
  pull(bookmark: string | null): Promise<PullResult>;
}

export type MailCategory =
  | "Beacon: Processing"
  | "Beacon: Ticket created"
  | "Beacon: Reply"
  | "Beacon: Ignored"
  | "Beacon: Needs ticket"     // Beacon gave up, and there is no ticket
  | "Beacon: Needs moving";    // only the last part failed

/** What a workflow can do with an email. Every method must be safe to run twice. */
export interface MailChannel {
  /** Replaces Beacon's own category and keeps the ones people added. */
  setCategory(message: Message, category: MailCategory): Promise<void>;
  /** Does nothing if the email is already in that folder. */
  move(message: Message, folder: string): Promise<void>;
}

/** The outside ticket system, such as ServiceNow. */
export interface TicketSystem {
  /** Returns the existing ticket if one with this key is already there. */
  create(ticket: { key: string; title: string; description: string; serviceId: string | null }): Promise<Ticket>;
}

export type Service = { id: string; name: string };
export type Advice = { isNoise: boolean; reason: string; title: string; description: string; serviceId: string | null };

/** Everything a workflow may use. Each call is saved, so a crash never repeats a finished one. */
export type Helpers = {
  channel: MailChannel;
  services: { match(message: Message): Promise<Service[]> };
  /** `null` when the AI does not answer. The ticket is then created without it. */
  ai: { triage(message: Message, services: Service[]): Promise<Advice | null> };
  tickets: {
    findForConversation(message: Message): Promise<Ticket | null>;
    create(message: Message, ticket: { title: string; description: string; serviceId: string | null }): Promise<Ticket>;
  };
};

export type ChannelWorkflow = (message: Message, use: Helpers) => Promise<Outcome>;
```

* **How messages arrive** (`PullChannel`) is separate from **what you can do with one**
  (`MailChannel`). `OutlookChannel` implements both.
* `OutlookChannel` asks Outlook for permanent message IDs on every request, because normal IDs change
  when an email moves.
* It skips emails older than `startFrom` on every pull, so a new mailbox does not turn old emails into
  tickets.

### 2.4 One channel, two files

```ts
// support/channels/app-support/channel.ts
import { settings } from "../../../shared/settings.ts";
import { OutlookChannel } from "../../../systems/outlook/outlook-channel.ts";
import { defineChannel } from "../../define-channel.ts";
import { appSupportWorkflow } from "./workflow.ts";

export const appSupport = defineChannel({
  name: "app_support",
  channel: new OutlookChannel({ address: settings.appSupportMailbox, startFrom: "2027-01-10T00:00:00Z" }),
  workflow: appSupportWorkflow,
  pullEvery: "*/2 * * * *",
});
```

```ts
// support/channels/app-support/workflow.ts
import type { ChannelWorkflow } from "../../types.ts";

export const appSupportWorkflow: ChannelWorkflow = async (message, { channel, services, ai, tickets }) => {
  await channel.setCategory(message, "Beacon: Processing");

  const earlier = await tickets.findForConversation(message);
  if (earlier) {
    await channel.move(message, "Done");
    await channel.setCategory(message, "Beacon: Reply");
    return { kind: "reply", ticket: earlier };
  }

  const matches = await services.match(message);
  const advice = await ai.triage(message, matches);
  if (advice?.isNoise) {
    await channel.move(message, "Noise");
    await channel.setCategory(message, "Beacon: Ignored");
    return { kind: "ignored", reason: advice.reason };
  }

  const ticket = await tickets.create(message, {
    title: advice?.title ?? message.subject,
    description: advice?.description ?? message.body,
    serviceId: advice?.serviceId ?? null,
  });
  await channel.move(message, "Done");
  await channel.setCategory(message, "Beacon: Ticket created");
  return { kind: "ticket_created", ticket };
};
```

A second Outlook mailbox with a different workflow:

```ts
// support/channels/data-alerts/workflow.ts
import type { ChannelWorkflow } from "../../types.ts";

export const dataAlertsWorkflow: ChannelWorkflow = async (message, { channel, tickets }) => {
  if (message.subject.startsWith("Recovered:")) {
    await channel.move(message, "Recovered");
    await channel.setCategory(message, "Beacon: Ignored");
    return { kind: "ignored", reason: "The alert recovered" };
  }
  const ticket = await tickets.create(message, { title: message.subject, description: message.body, serviceId: null });
  await channel.move(message, "Alerts");
  await channel.setCategory(message, "Beacon: Ticket created");
  return { kind: "ticket_created", ticket };
};
```

**Rules for a workflow file**

* Make the same calls in the same order each time it runs. Do not use the clock, random values, or
  direct database, network or AI calls. Use the helpers.
* **Set the final category last,** after the move. A retry continues from the failed step, so a category
  set before the move would not be corrected.

### 2.5 The list and the settings check

```ts
// support/channels/index.ts
import { appSupport } from "./app-support/channel.ts";
import { dataAlerts } from "./data-alerts/channel.ts";

export const channels = [appSupport, dataAlerts];
```

```ts
// support/define-channel.ts
import type { ChannelWorkflow, MailChannel, PullChannel } from "./types.ts";

export type ChannelDefinition = {
  name: string;                        // used in job, queue and ticket names; never change it
  channel: PullChannel & MailChannel;
  workflow: ChannelWorkflow;
  pullEvery: string;                   // cron
};

export function defineChannel(definition: ChannelDefinition): ChannelDefinition {
  if (!/^[a-z][a-z0-9_]*$/.test(definition.name)) {
    throw new Error(`Channel name "${definition.name}" must look like app_support`);
  }
  return definition;
}
```

The worker refuses to start if two channels have the same name.

### 2.6 Making each call a saved step

```ts
// worker/durable.ts
import { createHash } from "node:crypto";
import { DBOS } from "@dbos-inc/dbos-sdk";
import type { Advice, Helpers, MailChannel, Message, Service, Ticket, TicketSystem } from "../support/types.ts";

// Checked by name, so it also works for an error that DBOS saved and loaded again.
const shouldRetry = (e: unknown) => (e as Error).name === "TemporaryError";
// One try and 5 retries, after 15s, 45s, 2m 15s, 6m 45s and 20m 15s: about 30 minutes.
const patient = { retriesAllowed: true, maxAttempts: 6, intervalSeconds: 15, backoffRate: 3, shouldRetry };
const quick = { retriesAllowed: true, maxAttempts: 3, intervalSeconds: 2, shouldRetry };

/** Beacon's own database. */
export interface TicketStore {
  find(channelName: string, message: Message): Promise<Ticket | null>;   // by message or conversation
  save(channelName: string, message: Message, ticket: Ticket): Promise<void>;
}
export type Parts = {
  match(message: Message): Promise<Service[]>;
  triage(message: Message, services: Service[]): Promise<Advice>;
  ticketSystem: TicketSystem;
  store: TicketStore;
};

/** A short code, because message IDs can be too long for a ServiceNow field. */
const ticketKey = (channelName: string, message: Message) =>
  createHash("sha256").update(`${channelName}:${message.id}`).digest("hex").slice(0, 32);

// The step names are written by hand. Renaming one breaks runs that have not finished.
export function durableHelpers(channelName: string, channel: MailChannel, parts: Parts, onMoveFailed: () => void): Helpers {
  return {
    channel: {
      setCategory: (m, category) => DBOS.runStep(() => channel.setCategory(m, category), { name: "setCategory", ...patient }),
      move: async (m, folder) => {
        try {
          await DBOS.runStep(() => channel.move(m, folder), { name: "move", ...patient });
        } catch (e) {
          onMoveFailed();
          throw e;
        }
      },
    },
    services: { match: (m) => DBOS.runStep(() => parts.match(m), { name: "matchServices", ...quick }) },
    ai: {
      triage: async (m, services) => {
        try {
          return await DBOS.runStep(() => parts.triage(m, services), { name: "askAI", ...quick });
        } catch {
          return null;
        }
      },
    },
    tickets: {
      findForConversation: (m) => DBOS.runStep(() => parts.store.find(channelName, m), { name: "findTicket", ...quick }),
      create: (m, ticket) =>
        DBOS.runStep(async () => {
          // Look again: when an old email is retried, a reply may already have made the ticket.
          const existing = await parts.store.find(channelName, m);
          if (existing) return existing;
          const made = await parts.ticketSystem.create({ ...ticket, key: ticketKey(channelName, m) });
          await parts.store.save(channelName, m, made);   // at once, so a later problem cannot hide it
          return made;
        }, { name: "createTicket", ...patient }),
    },
  };
}
```

### 2.7 The two jobs

Every channel has two DBOS jobs: `support.<name>.pull` and `support.<name>.handle`.

**The pull job** (`worker/pull.ts`, a sketch):

```
if an earlier pull of this channel is still running, stop
result  = channel.pull(bookmark)                     a saved step
save messages, failures and bookmark                 one database transaction
waiting = messages in the database not yet started
for each, oldest first: put it in the queue          workflow ID = <name>:<message id>
mark them as started                                 only after they are in the queue
```

Marking after queueing means a crash in between loses nothing: the next pull queues the message again,
and DBOS ignores the repeated workflow ID.

**The handle job** runs the channel's workflow for one message:

```ts
// worker/handle.ts
import { DBOS } from "@dbos-inc/dbos-sdk";
import type { ChannelDefinition } from "../support/define-channel.ts";
import type { Message, Outcome } from "../support/types.ts";
import { durableHelpers, type Parts } from "./durable.ts";

export interface MessageStore {
  saveOutcome(channelName: string, message: Message, outcome: Outcome): Promise<void>;
  saveError(channelName: string, message: Message, reason: string): Promise<void>;
}

/** Runs the channel's own workflow for one message, and records how it ended. */
export function registerHandle({ name, channel, workflow }: ChannelDefinition, parts: Parts, messages: MessageStore) {
  async function handle(message: Message): Promise<Outcome> {
    let moveFailed = false;
    const use = durableHelpers(name, channel, parts, () => { moveFailed = true; });
    try {
      const outcome = await workflow(message, use);
      await DBOS.runStep(() => messages.saveOutcome(name, message, outcome), { name: "saveOutcome" });
      return outcome;
    } catch (e) {
      await DBOS.runStep(() => messages.saveError(name, message, (e as Error).message), { name: "saveError" });
      try {
        await DBOS.runStep(async () => {
          const done = moveFailed || (await parts.store.find(name, message));
          await channel.setCategory(message, done ? "Beacon: Needs moving" : "Beacon: Needs ticket");
        }, { name: "showFailure" });
      } catch { /* Outlook may be down too. The admin page still shows the error. */ }
      throw e;   // so DBOS shows the run as failed
    }
  }
  return DBOS.registerWorkflow(handle, { name: `support.${name}.handle` });
}
```

**Rules for the worker**

* Each channel has its own queue and handles **one message at a time, oldest first**. Otherwise an email
  and its quick reply could each create a ticket.
* All workflows are registered before `DBOS.launch()`. Queues and schedules are added after it.
* `applicationVersion` and `executorID` are fixed values. Otherwise unfinished runs may wait for ever
  after a release.

**Tables**

| Table | Main columns |
|---|---|
| `messages` | channel, message ID (unique together), conversation ID, message, started at, outcome, ticket, error |
| `bookmarks` | channel, bookmark |

An unreadable message is a row in `messages` with an error and no content.

### 2.8 When something fails

**Retries**

| Call | Retries | Then |
|---|---|---|
| Outlook, ServiceNow | 5, waiting 15s and then three times longer each time: about 30 minutes | The run fails |
| AI | 2 quick ones | The ticket is created without AI |
| Beacon's database, matching | 2 quick ones | The run fails |

Only a `TemporaryError` is retried: no connection, a timeout, "too busy" or a server error. A wrong
password or a rejected field fails at once.

**What people see**

| Case | Outlook category | Admin page |
|---|---|---|
| No ticket was created | **Beacon: Needs ticket** | "No ticket", the error, and Retry |
| Only the last part failed, such as the move | **Beacon: Needs moving** | The ticket number, the error, and Retry |

The ticket number is never a category, because the list of categories would keep growing.

**Retry and "Retry all failed"** use DBOS `rewindWorkflow` from the step that failed. Finished steps are
not repeated, and the workflow ID stays the same. The create step first looks for a ticket in the same
conversation, because a reply may have made one in the meantime.

### 2.9 Adding something new

| New | Work |
|---|---|
| Another Outlook mailbox | Copy a folder, change both files, add one line to `index.ts` and its address to the settings |
| Another mail system | The same, plus one class that implements `PullChannel` and `MailChannel` |
| Chat, or messages pushed to Beacon | New interfaces, a change to `defineChannel` and the worker, and a small web service for push. Existing workflows stay as they are |

### 2.10 What was tested

| Test | Result |
|---|---|
| An email and its reply queued together | One ticket. The reply is linked to it |
| Moving fails | "Needs moving". The retry ran only the move and what follows, and corrected the category |
| Moving a noise email fails | "Needs moving", no ticket |
| AI and ServiceNow both fail | "Needs ticket" |
| A reply made the ticket, then the first email was retried | Still one ticket |
| Process killed while creating a ticket (earlier version) | The run finished, but the ticket call was made twice. `create` must look for an existing key first |
| Restarted with another application version | The unfinished run kept waiting. It finished with the old version |
| A step renamed while a run was unfinished | DBOS refused to continue that run |

**Not tested:** the 30-minute waits, the pull job with real tables, and the real systems.

### 2.11 Weak points

1. **A slow ServiceNow can still cause two tickets.** Beacon stops waiting, tries again, and the first
   ticket is not visible yet. Wait longer than ServiceNow normally needs, and ask whether it can enforce
   a unique key.
2. **One email can hold up its mailbox for about 30 minutes** if its error looks temporary but is not.
3. **After an outage Beacon can be slow to notice.** The longest wait is about 20 minutes.
4. **If Outlook itself is down, the category cannot be corrected.** Only the admin page is right.
5. **If only the last `setCategory` fails,** Beacon tries to show "Needs moving" for an email that has
   already moved.
6. **Copied workflows drift apart.** Keep only the order of steps in them, and the work in `steps/`.
7. **The worker sets the category when a run fails.** This is an exception to "the workflow decides", so
   that no copied workflow can forget it.

## 3. Goals vs. Non-Goals

* **In-Scope Goals:** names, folders, interfaces, the two files of a channel, how the worker runs them,
  and what happens when a run fails. Phase 1 builds pull channels for Outlook only.
* **Out-of-Scope Non-Goals:** chat, IMAP, ServiceNow as a channel, pushed messages, matching rules, AI
  prompts and screens.

## 4. Alternatives Weighed

* **`onStart`, `onSuccess` and `onFail` on the channel.** Rejected by author: each channel has its own
  workflow, so the workflow does these actions itself.
* **Settings and workflow in one file per channel.** Rejected by author: they should be separate files.
* **Tagging and moving as separate step files.** Rejected by author: they belong to the channel.
* **The names `Inbox` and `SupportChannel`.** Rejected by author in favour of "channel".
* **`fetch`, `onPull` and `receive` instead of `pull`.** Rejected by author.
* **A JavaScript Proxy that turns every method into a step.** Rejected by author: renaming a method would
  break unfinished runs, and all steps would share one retry setting.
* **DBOS calls inside workflow files or `steps/`.** Rejected: DBOS stays in one place, the worker.
* **`PushChannel` and `ChatChannel` interfaces now.** Rejected by author: Phase 1 does not use them.
* **One shared workflow with settings per mailbox.** Rejected by author: each mailbox has its own file.
* **A class per mailbox, or a `BaseChannel` parent class.** Not needed: mailboxes on one system differ
  only in settings, and different systems share almost no code.
* **Ticket numbers as Outlook categories.** Rejected by author: the list would become too long.
* **One "Beacon: Failed" category.** Rejected by author: it does not say what a person must do.
* **Two messages at a time per mailbox.** Rejected by author: an email and its reply could make two
  tickets. One at a time per conversation is faster but more complicated, and can come later.
* **Retrying for 21 seconds, 11 minutes, or 7 times.** Rejected by author in favour of 5 retries over
  about 30 minutes.

## 5. Key Decisions & Staging for Next Steps

**Decided by the author**

* The word "channel", and the names in section 2.
* One workflow file per channel, with no lifecycle hooks. Only the channel talks to the outside system.
* `pull` always returns a list, and a workflow handles one message.
* Every call a workflow makes is a saved step, written by hand in `worker/durable.ts`.
* One message at a time per channel.
* 5 retries, starting at 15 seconds and tripling, plus Retry in admin.
* Outlook categories show only a status, from a fixed list.
* Phase 1 has pull channels only.

**Proposed, waiting for the author**

* The two category names "Beacon: Needs ticket" and "Beacon: Needs moving".
* The worker, not the workflow, sets that category when a run fails.
* When a person has created a missing ticket by hand, they remove "Needs ticket". Retry checks for that
  category first and stops if it is gone. This needs one more method on `MailChannel`.
* Changing the order, number or names of steps: pause pulling, let running messages finish, then deploy.

**Open**

* How an administrator retries an email that could not be read.
* Which ServiceNow field stores the ticket key, and how long it may be.

**Suggested order**

1. `support/types.ts`, `define-channel.ts`, and the worker files with a fake Outlook and ServiceNow.
2. The `app-support` channel, with tests for a crash and a failure at each step.
3. The real `OutlookChannel` and `ServiceNowTickets`.
4. The second mailbox.
