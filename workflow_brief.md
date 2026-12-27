# Workflow brief: modules, channels and their workflows

* **Author:** pjsaran
* **Date:** 2026-12-27
* **Status:** Working draft. The Goldfish review ([workflow_review.md](workflow_review.md)) covered the
  version before this one, not the structure in section 2.
* **Evidence:** the TypeScript shown here passes the type check, except the one marked as a sketch. It ran on
  DBOS 5.9.0 with fake Outlook, Twitter, Confluence, AI and ServiceNow. The service and knowledge modules
  were small stand-ins. The real systems have not been tried.

## 1. Overview

Beacon reads support messages and turns them into ServiceNow tickets: about 1,000 a day, on one
server, built by one developer. Phase 1 reads Outlook mailboxes only.

This brief decides how the code is organised, so that something new is added without changing Beacon's
own code. The main ideas:

* **Modules are what Beacon does.** There are three: `service`, `knowledge` and `support`.
* **Extensions are what you plug in:** mailboxes, and the code that talks to outside systems.
* **A channel** is a place support messages arrive, such as one mailbox.
* **The channel class knows how.** `OutlookChannel` is the only code that talks to an Outlook mailbox.
* **The workflow decides what and when.** It calls `channel.move(...)` and never mentions Outlook.
* **Each channel has its own workflow file,** even when two mailboxes use the same system.
* **DBOS saves each finished step.** After a crash, the workflow runs again from the top, and finished
  steps return their saved answer instead of running again.

## 2. Design

### 2.1 Folders

```
src/
  core/                        shared base: starts DBOS, queues, schedules, errors
  modules/                     what Beacon does
    service/                   the list of services and their identifiers
    knowledge/                 pages and knowledge
    support/                   messages to tickets
  extensions/                  everything you add
    index.ts                   the list of what is switched on
    channels/                  one folder per mailbox or account
      app-support/             channel.ts + workflow.ts
      data-alerts/             channel.ts + workflow.ts
    systems/                   one folder per outside system
      mail/types.ts            what Outlook and any later mail system share
      outlook/outlook-channel.ts
      servicenow/              servicenow-services.ts + servicenow-tickets.ts
      confluence/confluence-pages.ts
      openai/openai-triage.ts
  settings.ts                  addresses and account names
  app.ts                       joins the modules and the extensions
  main.ts                      starts everything
```

| | Module | Extension |
|---|---|---|
| What it is | A part of Beacon's own work | Something plugged into a module |
| Example | `support`: turn a message into a ticket | The `app-support` mailbox, `OutlookChannel` |
| How many | Three, and rarely a new one | Many, and growing |
| Knows about | Other modules, by their `index.ts` | The interfaces that modules publish |
| Changes when | Beacon must do something new | You connect something new |

### 2.2 Who may import what

| Folder | May use |
|---|---|
| `core` | No other folder |
| `modules/service` | `core` |
| `modules/knowledge` | `core`, `service` |
| `modules/support` | `core`, `service`, `knowledge` |
| `extensions` | The `index.ts` of `core` and of each module, but never DBOS or the database |
| `app.ts`, `main.ts` | Everything |

Lint rules (Oxlint `no-restricted-imports`) enforce this. A module's `index.ts` is its front door: other
modules call its functions and never read its tables. These are normal function calls, not HTTP.

### 2.3 Joining the modules

```ts
// app.ts
import type { Pool } from "pg";
import { extensions } from "./extensions/index.ts";
import { createKnowledgeModule } from "./modules/knowledge/index.ts";
import { createServiceModule } from "./modules/service/index.ts";
import { createSupportModule } from "./modules/support/index.ts";

/** Joins the three modules and the extensions. */
export function createModules(db: Pool) {
  const { serviceSources, knowledgeSources, channels, ticketSystem, ai } = extensions;
  const service = createServiceModule({ db, sources: serviceSources });
  const knowledge = createKnowledgeModule({ db, sources: knowledgeSources });
  const support = createSupportModule({ db, channels, ticketSystem, ai, service, knowledge });
  return [service, knowledge, support];
}
```

```ts
// extensions/index.ts
import { appSupport } from "./channels/app-support/channel.ts";
import { dataAlerts } from "./channels/data-alerts/channel.ts";
import { twitterSupport } from "./channels/twitter-support/channel.ts";
import { ConfluencePages } from "./systems/confluence/confluence-pages.ts";
import { OpenAiTriage } from "./systems/openai/openai-triage.ts";
import { ServiceNowServices } from "./systems/servicenow/servicenow-services.ts";
import { ServiceNowTickets } from "./systems/servicenow/servicenow-tickets.ts";

/** Everything that is switched on. */
export const extensions = {
  serviceSources: [new ServiceNowServices()],
  knowledgeSources: [new ConfluencePages()],
  channels: [appSupport, dataAlerts, twitterSupport],
  ticketSystem: new ServiceNowTickets(),
  ai: new OpenAiTriage(),
};
```

Phase 1 leaves out Twitter. It is in this brief as the example of a different kind of channel.

Core runs every module in the same way, without knowing what it does:

```ts
// core/module.ts
/** What every module gives to core, so that core can run it without knowing what it does. */
export type Module = {
  name: string;
  createTables(): Promise<void>;
  /** Stops the start-up with a clear message if something is wrong. */
  check?(): Promise<void>;
  queues: string[];
  schedules: { name: string; every: string; queue: string; job: (scheduledFor: Date, context: unknown) => Promise<void> }[];
};
```

`core/start.ts` creates the tables, runs each `check`, starts DBOS, adds queues and schedules, and deletes
schedules that no module asks for any more.

### 2.4 The interfaces of support

```ts
// modules/support/types.ts
import type { Service } from "../service/index.ts";

/** What every source has. The main code uses only this. */
export type Message = {
  id: string;                  // from the outside system; must never change
  sender: string;
  text: string;                // everything a person would read; for an email, the subject and the body
  receivedAt: string;
  conversationId?: string;     // the same for a message and its replies, if the source has this
};

export type Ticket = { id: string; number: string };
export type Outcome =
  | { kind: "ticket_created"; ticket: Ticket }
  | { kind: "reply"; ticket: Ticket }
  | { kind: "ignored"; reason: string };

export type PullResult<M extends Message> = {
  messages: M[];                                // always a list, even for one message
  failures: { id: string; reason: string }[];   // arrived, but cannot be read
  bookmark: string;                             // where the next pull starts
};

/** Runs one action as a saved DBOS step, with retries. The main code provides it. */
export type Step = <T>(name: string, action: () => Promise<T>) => Promise<T>;

export type Failure = { reason: string; failedAction: string | null; hasTicket: boolean };

/** The rule every channel class must follow. */
export interface Channel<M extends Message, Actions> {
  /** What a workflow may do with a message, such as move or reply. */
  actions(step: Step): Actions;
  /** Tells people in the outside system that Beacon gave up on this message. */
  showFailure(message: M, failure: Failure): Promise<void>;
}

/** A channel that Beacon asks for messages on a schedule. */
export interface PullChannel<M extends Message, Actions> extends Channel<M, Actions> {
  pull(bookmark: string | null): Promise<PullResult<M>>;
}

export type Advice = { isNoise: boolean; reason: string; title: string; description: string; serviceId: string | null };
export type NewTicket = { title: string; description: string; serviceId: string | null };

/** Tools the main code gives to every workflow. Each call is a saved step. */
export type Tools = {
  services: { match(message: Message): Promise<Service[]> };
  ai: { triage(message: Message, services: Service[]): Promise<Advice | null> };
  tickets: {
    findForConversation(message: Message): Promise<Ticket | null>;
    create(message: Message, ticket: NewTicket): Promise<Ticket>;
  };
};

export type ChannelWorkflow<M extends Message, Actions> =
  (message: M, use: Tools & { channel: Actions }) => Promise<Outcome>;

/** Outside systems that the main code itself needs. */
export interface TicketSystem { create(ticket: NewTicket & { key: string }): Promise<Ticket> }
export interface TriageAi { triage(message: Message, services: Service[], knowledge: string[]): Promise<Advice> }
```

* `M` is the channel's message type. `Actions` is what its workflow may call.
* `Message` has only what every source has. The mail types add `subject`, and Twitter adds `url`.
* `text` holds the subject **and** the body, because matching and AI read only `text`.
* A push channel can later extend `Channel` with its own method. It also needs a small web service.

The other modules publish one interface each: `ServiceSource` (`name`, `list()`) and `KnowledgeSource`
(`name`, `pull()`). Their details belong to their own design.

```ts
// modules/support/define-channel.ts
import type { ChannelWorkflow, Failure, Message, Outcome, PullChannel, PullResult, Step, Tools } from "./types.ts";

/** What the main code sees. It cannot tell a mailbox from Twitter. */
export type RegisteredChannel = {
  name: string;
  pullEvery: string;
  pull(bookmark: string | null): Promise<PullResult<Message>>;
  run(message: Message, tools: Tools, step: Step): Promise<Outcome>;
  showFailure(message: Message, failure: Failure): Promise<void>;
};

export function defineChannel<M extends Message, Actions>(settings: {
  name: string;                                      // used in job and queue names; never change it
  channel: PullChannel<M, Actions>;
  workflow: NoInfer<ChannelWorkflow<M, Actions>>;    // must fit the channel above
  pullEvery: string;
}): RegisteredChannel {
  const { name, channel, workflow, pullEvery } = settings;
  if (!/^[a-z][a-z0-9_]*$/.test(name)) throw new Error(`Channel name "${name}" must look like app_support`);
  // "as M" is safe: a channel only ever gets back the messages that it pulled itself.
  return {
    name,
    pullEvery,
    pull: (bookmark) => channel.pull(bookmark),
    run: (message, tools, step) => workflow(message as M, { ...tools, channel: channel.actions(step) }),
    showFailure: (message, failure) => channel.showFailure(message as M, failure),
  };
}
```

### 2.5 A system: Outlook

```ts
// extensions/systems/mail/types.ts
import type { ChannelWorkflow, Message } from "../../../modules/support/index.ts";

export type MailMessage = Message & { subject: string };
export type MailCategory =
  | "Beacon: Processing" | "Beacon: Ticket created" | "Beacon: Reply" | "Beacon: Ignored"
  | "Beacon: Needs ticket" | "Beacon: Needs moving";

/** What a mail workflow can do. Outlook and IMAP both provide this. */
export interface MailActions {
  setCategory(message: MailMessage, category: MailCategory): Promise<void>;
  move(message: MailMessage, folder: string): Promise<void>;
}
export type MailWorkflow = ChannelWorkflow<MailMessage, MailActions>;
```

```ts
// extensions/systems/outlook/outlook-channel.ts (a sketch: the calls to Outlook are left out)
export class OutlookChannel implements PullChannel<MailMessage, MailActions> {
  async pull(bookmark: string | null): Promise<PullResult<MailMessage>> { /* new emails since the bookmark */ }

  actions(step: Step): MailActions {
    return {
      setCategory: (message, category) => step("setCategory", () => this.#setCategory(message, category)),
      move: (message, folder) => step("move", () => this.#move(message, folder)),
    };
  }

  async showFailure(message: MailMessage, { hasTicket, failedAction }: Failure) {
    const onlyMovingLeft = hasTicket || failedAction === "move";
    await this.#setCategory(message, onlyMovingLeft ? "Beacon: Needs moving" : "Beacon: Needs ticket");
  }
}
```

* `step` comes from support. It saves the action in DBOS and retries it, so an extension never imports DBOS.
* Step names are written by hand. Renaming one breaks runs that have not finished.
* Every action must be safe to run twice. `move` does nothing if the email is already in that folder.
  `setCategory` replaces only Beacon's own category and keeps the ones people added.
* `OutlookChannel` asks Outlook for permanent message IDs on every request, because normal IDs change when
  an email moves. It skips emails older than `startFrom` on every pull.

### 2.6 A channel: two files

```ts
// extensions/channels/app-support/channel.ts
import { defineChannel } from "../../../modules/support/index.ts";
import { OutlookChannel } from "../../systems/outlook/outlook-channel.ts";
import { settings } from "../../../settings.ts";
import { appSupportWorkflow } from "./workflow.ts";

export const appSupport = defineChannel({
  name: "app_support",
  channel: new OutlookChannel({ address: settings.appSupportMailbox, startFrom: "2027-01-10T00:00:00Z" }),
  workflow: appSupportWorkflow,
  pullEvery: "*/2 * * * *",
});
```

```ts
// extensions/channels/app-support/workflow.ts
import type { MailWorkflow } from "../../systems/mail/types.ts";

export const appSupportWorkflow: MailWorkflow = async (message, { channel, services, ai, tickets }) => {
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
    description: advice?.description ?? message.text,
    serviceId: advice?.serviceId ?? null,
  });
  await channel.move(message, "Done");
  await channel.setCategory(message, "Beacon: Ticket created");
  return { kind: "ticket_created", ticket };
};
```

A second Outlook mailbox with a different workflow:

```ts
// extensions/channels/data-alerts/workflow.ts
import type { MailWorkflow } from "../../systems/mail/types.ts";

export const dataAlertsWorkflow: MailWorkflow = async (message, { channel, tickets }) => {
  if (message.subject.startsWith("Recovered:")) {
    await channel.move(message, "Recovered");
    await channel.setCategory(message, "Beacon: Ignored");
    return { kind: "ignored", reason: "The alert recovered" };
  }
  const ticket = await tickets.create(message, { title: message.subject, description: message.text, serviceId: null });
  await channel.move(message, "Alerts");
  await channel.setCategory(message, "Beacon: Ticket created");
  return { kind: "ticket_created", ticket };
};
```

A different kind of channel. It has `reply`, and `channel.move` here fails the type check:

```ts
// extensions/channels/twitter-support/workflow.ts
import type { TwitterWorkflow } from "../../systems/twitter/twitter-channel.ts";

export const twitterSupportWorkflow: TwitterWorkflow = async (message, { channel, services, ai, tickets }) => {
  const earlier = await tickets.findForConversation(message);
  if (earlier) return { kind: "reply", ticket: earlier };

  const matches = await services.match(message);
  const advice = await ai.triage(message, matches);
  if (advice?.isNoise) return { kind: "ignored", reason: advice.reason };

  const ticket = await tickets.create(message, {
    title: advice?.title ?? `Post from ${message.sender}`,
    description: `${message.text}\n\n${message.url}`,
    serviceId: advice?.serviceId ?? null,
  });
  await channel.reply(message, "Thanks, we are looking into it.");
  return { kind: "ticket_created", ticket };
};
```

**Rules for a workflow file**

* Make the same calls in the same order each time it runs. Do not use the clock, random values, or
  direct database, network or AI calls. Use the tools it is given.
* **Set the final category last,** after the move. A retry continues from the failed step, so a category
  set before the move would not be corrected.

### 2.7 How a message travels

Every channel has two DBOS jobs, each with its own queue: `support.<name>.pull` and `support.<name>.handle`.

```
every 2 minutes    support.app_support.pull
                     channel.pull(bookmark)          2 new emails
                     save emails and bookmark        one database transaction
                     start one handle job per email  ID = app_support:<message id>
                          |
                          v
one at a time      support.app_support.handle        email 1: the steps in workflow.ts
                   support.app_support.handle        email 2: the steps in workflow.ts
```

```ts
// modules/support/pull.ts
import { DBOS } from "@dbos-inc/dbos-sdk";
import type { RegisteredChannel } from "./define-channel.ts";
import type { HandleJob } from "./handle.ts";
import type { MessageStore } from "./store.ts";

/** support.<name>.pull: gets new messages and starts one handle job for each. */
export function registerPull(channel: RegisteredChannel, handle: HandleJob, store: MessageStore) {
  const { name } = channel;
  async function pull(_scheduledFor: Date, _context: unknown): Promise<void> {
    await DBOS.runStep(async () => store.savePulled(name, await channel.pull(await store.bookmark(name))), { name: "pullAndSave" });
    const waiting = await DBOS.runStep(() => store.notStarted(name), { name: "findNotStarted" });
    for (const message of waiting) {
      await DBOS.startWorkflow(handle, { workflowID: `${name}:${message.id}`, queueName: `support.${name}.handle` })(message);
    }
    await DBOS.runStep(() => store.markStarted(name, waiting.map((m) => m.id)), { name: "markStarted" });
  }
  return DBOS.registerWorkflow(pull, { name: `support.${name}.pull` });
}
```

Marking as started comes last. After a crash in between, the next pull queues the message again, and DBOS
ignores the repeated workflow ID. If a pull is still running, the next one waits in the queue.

```ts
// modules/support/handle.ts
import { DBOS } from "@dbos-inc/dbos-sdk";
import type { RegisteredChannel } from "./define-channel.ts";
import type { MessageStore } from "./store.ts";
import { patient, type ToolParts, tools } from "./tools.ts";
import type { Message, Outcome, Step } from "./types.ts";

export type HandleJob = (message: Message) => Promise<Outcome>;

/** support.<name>.handle: runs the channel's own workflow for one message. */
export function registerHandle(channel: RegisteredChannel, parts: ToolParts, store: MessageStore): HandleJob {
  const { name } = channel;
  async function handle(message: Message): Promise<Outcome> {
    let failed: { action: string; error: unknown } | null = null;
    const step: Step = async (action, work) => {
      try {
        return await DBOS.runStep(work, { name: action, ...patient });
      } catch (error) {
        failed = { action, error };
        throw error;
      }
    };
    try {
      const outcome = await channel.run(message, tools(name, parts, store), step);
      await DBOS.runStep(() => store.saveOutcome(name, message, outcome), { name: "saveOutcome" });
      return outcome;
    } catch (error) {
      const reason = (error as Error).message;
      const last = failed as { action: string; error: unknown } | null;
      const failedAction = last && last.error === error ? last.action : null;
      await DBOS.runStep(() => store.saveError(name, message, reason), { name: "saveError" });
      try {
        await DBOS.runStep(async () => {
          const hasTicket = (await store.findTicket(name, message)) !== null;
          await channel.showFailure(message, { reason, failedAction, hasTicket });
        }, { name: "showFailure" });
      } catch { /* The outside system may be down too. The admin page still shows the error. */ }
      throw error;
    }
  }
  return DBOS.registerWorkflow(handle, { name: `support.${name}.handle` });
}
```

* Each channel handles **one message at a time, oldest first**. Otherwise an email and its quick reply
  could each create a ticket.
* All jobs are registered before `DBOS.launch()`. Queues and schedules are added after it.
* `applicationVersion` and `executorID` are fixed values. Otherwise unfinished runs may wait for ever after
  a release.
* Beacon refuses to start if two channels have the same name, or if a removed channel still has unfinished
  messages.

| Table | Main columns |
|---|---|
| `messages` | channel, message ID (unique together), conversation ID, message, started at, outcome, ticket, error |
| `bookmarks` | channel, bookmark |

An unreadable message is a row in `messages` with an error and no content.

### 2.8 The tools every workflow gets

```ts
// modules/support/tools.ts
import { createHash } from "node:crypto";
import { DBOS } from "@dbos-inc/dbos-sdk";
import type { MessageStore } from "./store.ts";
import type { KnowledgeModule } from "../knowledge/index.ts";
import type { ServiceModule } from "../service/index.ts";
import type { Message, TicketSystem, Tools, TriageAi } from "./types.ts";

const shouldRetry = (e: unknown) => (e as Error).name === "TemporaryError";
// One try and 5 retries, after 15s, 45s, 2m 15s, 6m 45s and 20m 15s: about 30 minutes.
export const patient = { retriesAllowed: true, maxAttempts: 6, intervalSeconds: 15, backoffRate: 3, shouldRetry };
const quick = { retriesAllowed: true, maxAttempts: 3, intervalSeconds: 2, shouldRetry };

export type ToolParts = { ai: TriageAi; ticketSystem: TicketSystem; service: ServiceModule; knowledge: KnowledgeModule };

const ticketKey = (channel: string, m: Message) => createHash("sha256").update(`${channel}:${m.id}`).digest("hex").slice(0, 32);

export function tools(channel: string, parts: ToolParts, store: MessageStore): Tools {
  return {
    services: { match: (m) => DBOS.runStep(() => parts.service.match(m.text), { name: "matchServices", ...quick }) },
    ai: {
      triage: async (m, services) => {
        try { return await DBOS.runStep(async () => parts.ai.triage(m, services, await parts.knowledge.forServices(services.map((s) => s.id))), { name: "askAI", ...quick }); }
        catch { return null; }
      },
    },
    tickets: {
      findForConversation: (m) => DBOS.runStep(() => store.findTicket(channel, m), { name: "findTicket", ...quick }),
      create: (m, ticket) => DBOS.runStep(async () => {
        const existing = await store.findTicket(channel, m);
        if (existing) return existing;
        const made = await parts.ticketSystem.create({ ...ticket, key: ticketKey(channel, m) });
        await store.saveTicket(channel, m, made);
        return made;
      }, { name: "createTicket", ...patient }),
    },
  };
}
```

### 2.9 When something fails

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

A failure is shown by the channel's own `showFailure`. Twitter's does nothing, because errors must never
be public.

**Retry and "Retry all failed"** use DBOS `rewindWorkflow` from the step that failed. Finished steps are
not repeated, and the workflow ID stays the same. The create step first looks for a ticket in the same
conversation, because a reply may have made one in the meantime.

### 2.10 Adding something new

| New | What you create | Interface | Also change |
|---|---|---|---|
| Another Outlook mailbox | `channels/<name>/` | None, it reuses `OutlookChannel` | Extensions list, address in the settings |
| SharePoint pages | `systems/sharepoint/` | `KnowledgeSource` | Extensions list |
| Another list of services | `systems/<name>/` | `ServiceSource` | Extensions list |
| Slack | `systems/slack/` and `channels/<name>/` | `PullChannel` | Extensions list, account in the settings |

None of these change `core` or `modules`. Something that every channel needs, such as attachments, does.

### 2.11 What was tested

| Test | Result |
|---|---|
| An email whose subject mentions an identifier | Its service was found, its knowledge was used, and a ticket was created |
| `core` and `modules` without `extensions` | Pass the type check |
| Five imports that break the rules in 2.2 | Lint caught each one |
| `channel.move` in a Twitter workflow, or a mail workflow on a Twitter channel | Rejected by the type check |
| One mailbox has a wrong password | Only that mailbox stops |
| Moving fails | "Needs moving" |
| ServiceNow rejects the ticket (previous folder layout) | "Needs ticket" |
| Process killed during a Twitter reply | The message finished after a restart |
| A channel removed with unfinished messages | Beacon refused to start, and named the channel |
| An email and its reply queued together (earlier version) | One ticket. The reply is linked to it |
| Retry after a failed move (earlier version) | Ran only the move and what follows, and corrected the category |
| A reply made the ticket, then the first email was retried (earlier version) | Still one ticket |
| Process killed while creating a ticket (earlier version) | The run finished, but the ticket call was made twice. `create` must look for an existing key first |
| Restarted with another application version (earlier version) | The unfinished run kept waiting. It finished with the old version |
| A step renamed while a run was unfinished (earlier version) | DBOS refused to continue that run |

**Not tested:** the 30-minute waits and the real systems.

### 2.12 Weak points

1. **A slow ServiceNow can still cause two tickets.** Beacon stops waiting, tries again, and the first
   ticket is not visible yet. Wait longer than ServiceNow normally needs, and ask whether it can enforce
   a unique key.
2. **One email can hold up its mailbox for about 30 minutes** if its error looks temporary but is not.
3. **After an outage Beacon can be slow to notice.** The longest wait is about 20 minutes.
4. **If Outlook itself is down, the category cannot be corrected.** Only the admin page is right.
5. **If only the last `setCategory` fails,** Beacon tries to show "Needs moving" for an email that has
   already moved.
6. **Copied workflows drift apart.** Keep only the order of steps in them, and the work in the tools and channels.
7. **Support, not the workflow, asks the channel to show a failure.** This is an exception to "the workflow
   decides", so that no copied workflow can forget it.
8. **`modules/support` will be the largest module.** It grows when support learns to do something new, not
   when a channel is added. Group it into subfolders if it passes about 15 files.
9. **Extensions run in the same process.** One that crashes the process stops every channel, and adding one
   needs a deploy.

## 3. Goals vs. Non-Goals

* **In-Scope Goals:** names, folders, modules and extensions, the interfaces of support, the two files of
  a channel, how DBOS runs them, and what happens when a run fails. Phase 1 builds pull channels for Outlook only.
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
* **DBOS calls inside workflow files or extensions.** Rejected: only `core` and `modules` use DBOS.
* **Channels inside the support module.** Rejected by author: adding one must not touch Beacon's own code.
* **The support module inside `core`.** Rejected by author: it is a module like the other two.
* **`core` also joins the modules.** Rejected: it would import the modules while they import `core`.
* **A `kind` ("mail", "social") on each channel.** Dropped: one interface does the same job.
* **Finding extensions by scanning folders.** Rejected: a half-finished folder could go live. A list shows
  what is on.
* **A separate package or service per module or extension.** Not needed for one developer and one server.
* **`PushChannel` and chat channels now.** Rejected by author: Phase 1 does not use them.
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
* Three folders: `core`, `modules` and `extensions`. Anything new goes into `extensions`.
* One workflow file per channel, with no lifecycle hooks. Only the channel talks to the outside system.
* `pull` always returns a list, and a workflow handles one message.
* Every call a workflow makes is a saved step with a name written by hand.
* One message at a time per channel.
* 5 retries, starting at 15 seconds and tripling, plus Retry in admin.
* Outlook categories show only a status, from a fixed list.
* Phase 1 has pull channels only.

**Proposed, waiting for the author**

* The two category names "Beacon: Needs ticket" and "Beacon: Needs moving".
* Support, not the workflow, asks the channel to show a failure.
* When a person has created a missing ticket by hand, they remove "Needs ticket". Retry checks for that
  category first and stops if it is gone. This needs one more method on
  `Channel`.
* Changing the order, number or names of steps: pause pulling, let running messages finish, then deploy.

**Open**

* How an administrator retries an email that could not be read.
* Which ServiceNow field stores the ticket key, and how long it may be.

**Suggested order**

1. `core`, and the interfaces and jobs of `support`, with a fake Outlook and ServiceNow.
2. The `app-support` channel, with tests for a crash and a failure at each step.
3. The real `OutlookChannel` and `ServiceNowTickets`.
4. The second mailbox.

This is the order inside support. The author's order for Phase 1 stays: DBOS and services first, then
knowledge, then email.
