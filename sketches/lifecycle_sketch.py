"""
Beacon: rough sketch of the task lifecycle, the worker, and the Outlook channel.

NOT production code. It shows the shape only:
  * how a worker runs a task through its stages,
  * what the two message tasks do,
  * where the Outlook channel's own rules live.

Database, Graph, Foundry and ServiceNow calls are stubbed with `...` or short
fake functions. Names follow the proposals in channel_interface.md:
three-part task names and Celery-style stage names.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal


# ─────────────────────────────────────────────────────────────────────────────
# 1. Data the pieces pass around
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class RawMessage:
    """Exactly what the channel gave us, stored once by the poller."""
    id: int                      # Beacon's own id, e.g. 5001
    channel_id: str              # "outlook-support"
    external_id: str             # Graph internetMessageId
    payload: dict                # full email as read from Graph (body, headers, to, cc ...)


@dataclass
class Message:
    """The cleaned message Beacon core works on. No email-specific fields."""
    subject: str
    body_text: str
    sender: str
    thread_key: str | None
    has_external_participant: bool


@dataclass
class Noise:
    rule: str                    # "out-of-office"


@dataclass
class Outcome:
    kind: Literal["incident", "request", "linked", "noise", "needs_a_person", "failed"]
    ticket: str | None = None    # "INC0012345"
    service: str | None = None   # "PayPortal"
    error: str | None = None


@dataclass
class TaskContext:
    """What a task gets while it runs."""
    task_id: int
    attempt: int                 # 1, 2, 3 ...
    payload: dict                # e.g. {"message": 5001}
    labels: dict = field(default_factory=dict)


# ─────────────────────────────────────────────────────────────────────────────
# 2. The Task base class: every task has the same stages
# ─────────────────────────────────────────────────────────────────────────────

class Task:
    name: str = ""               # "channel.message.process"
    queue: str = "inbox"
    tries: int = 5
    backoff: list[int] = [10, 60, 300, 900]     # seconds before retry 1, 2, 3, 4 ...
    timeout: int = 60                           # seconds; the lease is longer than this

    def on_start(self, ctx: TaskContext) -> None:
        """Start of every attempt. Optional."""

    def run(self, ctx: TaskContext) -> object:
        """The work. Required."""
        raise NotImplementedError

    def on_success(self, ctx: TaskContext, result: object) -> None:
        """run() finished without an error. Optional."""

    def on_retry(self, ctx: TaskContext, error: Exception, next_try_at: datetime) -> None:
        """run() failed, and another attempt will follow. Optional."""

    def on_failure(self, ctx: TaskContext, error: Exception) -> None:
        """run() failed and no attempts are left. Optional."""

    def on_finish(self, ctx: TaskContext) -> None:
        """Always, at the very end of an attempt that ended in success or failure."""


# ─────────────────────────────────────────────────────────────────────────────
# 3. The worker: claims a task and walks it through the stages
# ─────────────────────────────────────────────────────────────────────────────

TASKS: dict[str, Task] = {}      # filled by @register below


def register(task_cls: type[Task]) -> type[Task]:
    TASKS[task_cls.name] = task_cls()
    return task_cls


class Worker:
    def __init__(self, queue: str):
        self.queue = queue

    def loop(self) -> None:
        while True:
            row = db_claim_next_task(self.queue)      # SELECT ... FOR UPDATE SKIP LOCKED
            if row is None:
                sleep(1)
                continue
            self.run_one(row)

    def run_one(self, row: dict) -> None:
        task = TASKS[row["task_name"]]
        ctx = TaskContext(task_id=row["id"], attempt=row["attempts"],
                          payload=row["payload"], labels=row["labels"])

        # Overlap lock: two messages from the same thread never run at once.
        if row["overlap_key"] and not db_try_advisory_lock(row["overlap_key"]):
            db_release_without_attempt(row["id"], delay=10)   # try again in 10s
            return

        try:
            try:
                task.on_start(ctx)
            except Exception as e:                    # on_start is best effort
                log_warning(f"{task.name} on_start failed: {e}")

            result = task.run(ctx)                    # ← the work

            task.on_success(ctx, result)
            db_delete_task(row["id"])                 # finished: remove from queue
            task.on_finish(ctx)

        except Exception as error:
            if ctx.attempt < task.tries:
                delay = task.backoff[min(ctx.attempt, len(task.backoff)) - 1]
                next_try_at = now() + timedelta(seconds=delay)
                try:
                    task.on_retry(ctx, error, next_try_at)
                except Exception as e:                # on_retry is best effort
                    log_warning(f"{task.name} on_retry failed: {e}")
                db_release_for_retry(row["id"], available_at=next_try_at)
            else:
                task.on_failure(ctx, error)
                db_move_to_failed(row["id"], error)   # shows on the failed-tasks list
                task.on_finish(ctx)
        finally:
            if row["overlap_key"]:
                db_advisory_unlock(row["overlap_key"])


# ─────────────────────────────────────────────────────────────────────────────
# 4. The Channel interface: every channel implements this
# ─────────────────────────────────────────────────────────────────────────────

class Channel:
    id: str                      # "outlook-support"
    kind: str                    # "graph-mail"

    # Called by channel.message.process
    def prepare(self, raw: RawMessage) -> Message | Noise:
        """Required. All channel-specific rules: noise, thread, cleaning, external check."""
        raise NotImplementedError

    def on_process_start(self, raw: RawMessage) -> None:
        """Optional."""

    def on_process_retry(self, raw: RawMessage, error: Exception) -> None:
        """Optional."""

    # Called by channel.message.settle
    def settle(self, raw: RawMessage, outcome: Outcome) -> None:
        """Show the outcome in the channel. Does nothing unless the channel overrides it."""


class PolledChannel(Channel):
    poll_interval: int = 30

    def fetch(self, cursor: str) -> tuple[list[dict], str]:
        """Everything new since cursor, plus the next cursor. All or nothing."""
        raise NotImplementedError


# ─────────────────────────────────────────────────────────────────────────────
# 5. The Outlook channel: all Outlook rules live here, nowhere else
# ─────────────────────────────────────────────────────────────────────────────

class OutlookChannel(PolledChannel):
    kind = "graph-mail"

    def __init__(self, id: str, settings: dict):
        self.id = id
        self.settings = settings  # from YAML: mailbox, internal_domains, noise_rules, filing ...

    # ── reading ──────────────────────────────────────────────────────────────
    def fetch(self, cursor: str) -> tuple[list[dict], str]:
        ...                       # Graph delta query on the Inbox; full read of each new email

    # ── process stage ────────────────────────────────────────────────────────
    def prepare(self, raw: RawMessage) -> Message | Noise:
        email = raw.payload

        for rule in self.settings["noise_rules"]:              # e.g. out-of-office
            if self._matches(rule, email):
                return Noise(rule=rule["name"])

        return Message(
            subject=email["subject"],
            body_text=self._strip_quotes_and_signature(email["body"]),
            sender=email["from"],
            thread_key=email.get("conversationId"),
            has_external_participant=self._any_external(email["to"] + email["cc"]),
        )

    # ── settle stage ─────────────────────────────────────────────────────────
    def settle(self, raw: RawMessage, outcome: Outcome) -> None:
        graph_id = raw.payload["immutable_id"]

        # 1. Tags: remove Beacon's old tags, keep everyone else's, add the new ones.
        tags = {
            "incident":       [f"Beacon: {outcome.ticket}"],
            "request":        [f"Beacon: {outcome.ticket}"],
            "linked":         [f"Beacon: {outcome.ticket}"],
            "noise":          ["Beacon: Noise"],
            "needs_a_person": ["Beacon: Needs a person"] + ([f"Beacon: {outcome.ticket}"] if outcome.ticket else []),
            "failed":         ["Beacon: Error"],
        }[outcome.kind]
        self._set_beacon_tags(graph_id, tags)                  # one Graph PATCH; safe to repeat

        # 2. Folder: from the YAML template, or stay in the Inbox (template = None).
        template = self.settings["filing"]["folders"].get(outcome.kind)
        if template is None:
            return                                             # needs a person / failed
        folder = self._folder_path(template, raw.payload["receivedDateTime"])
        self._move(graph_id, folder)                           # creates folder if missing; safe to repeat

    # ── private Outlook helpers (not part of the Channel interface) ──────────
    def _matches(self, rule: dict, email: dict) -> bool: ...
    def _strip_quotes_and_signature(self, body: str) -> str: ...
    def _any_external(self, addresses: list[str]) -> bool: ...
    def _set_beacon_tags(self, graph_id: str, tags: list[str]) -> None: ...
    def _folder_path(self, template: str, received: str) -> str: ...   # "Incidents/2026/12-December"
    def _move(self, graph_id: str, folder: str) -> None: ...


# ─────────────────────────────────────────────────────────────────────────────
# 6. The two message tasks
# ─────────────────────────────────────────────────────────────────────────────

@register
class ProcessMessage(Task):
    name = "channel.message.process"

    def on_start(self, ctx):
        raw, channel = load_message_and_channel(ctx.payload["message"])
        channel.on_process_start(raw)

    def run(self, ctx) -> Outcome:
        raw, channel = load_message_and_channel(ctx.payload["message"])

        prepared = channel.prepare(raw)                        # channel rules
        if isinstance(prepared, Noise):
            return Outcome(kind="noise")

        return beacon_core(prepared, raw)                      # Beacon's own steps

    def on_success(self, ctx, outcome: Outcome):
        # One transaction: save the result AND queue the settle task.
        with db_transaction():
            db_save_outcome(ctx.payload["message"], outcome)
            dispatch(SettleMessage, {"message": ctx.payload["message"]},
                     labels={**ctx.labels, "outcome": outcome.kind})

    def on_retry(self, ctx, error, next_try_at):
        raw, channel = load_message_and_channel(ctx.payload["message"])
        channel.on_process_retry(raw, error)

    def on_failure(self, ctx, error):
        # Gave up: "failed" is just another outcome, so it is settled the same way.
        outcome = Outcome(kind="failed", error=str(error))
        with db_transaction():
            db_save_outcome(ctx.payload["message"], outcome)
            dispatch(SettleMessage, {"message": ctx.payload["message"]},
                     labels={**ctx.labels, "outcome": "failed"})


@register
class SettleMessage(Task):
    name = "channel.message.settle"

    def run(self, ctx) -> None:
        raw, channel = load_message_and_channel(ctx.payload["message"])
        outcome = db_load_outcome(ctx.payload["message"])
        channel.settle(raw, outcome)                           # Outlook: tags, then folder
    # on_failure not overridden: the worker puts it on the failed-tasks list
    # ("outcome saved, settling failed").


# ─────────────────────────────────────────────────────────────────────────────
# 7. Beacon core: knows nothing about email
# ─────────────────────────────────────────────────────────────────────────────

def beacon_core(msg: Message, raw: RawMessage) -> Outcome:
    claim = claim_thread(msg.thread_key, raw.id)               # unique thread row
    if claim.existing_ticket:
        return Outcome(kind="linked", ticket=claim.existing_ticket)

    service = match_service(msg)                               # identifiers only, no AI
    if service is None:
        ticket = create_ticket(msg, group="default-triage", kind="incident")
        return Outcome(kind="needs_a_person", ticket=ticket)

    kind = ai_incident_or_request(msg)                         # Foundry; unsure → incident
    ticket = create_ticket(msg, group=service.group, ci=service.source_key, kind=kind)
    claim.set_ticket(ticket)
    return Outcome(kind=kind, ticket=ticket, service=service.name)


# ─────────────────────────────────────────────────────────────────────────────
# 8. Stubs, so the sketch reads end to end
# ─────────────────────────────────────────────────────────────────────────────

def db_claim_next_task(queue): ...
def db_try_advisory_lock(key) -> bool: ...
def db_advisory_unlock(key): ...
def db_release_without_attempt(task_id, delay): ...
def db_release_for_retry(task_id, available_at): ...
def db_delete_task(task_id): ...
def db_move_to_failed(task_id, error): ...
def db_transaction(): ...
def db_save_outcome(message_id, outcome): ...
def db_load_outcome(message_id) -> Outcome: ...
def dispatch(task_cls, payload, labels=None): ...              # INSERT INTO queue_tasks ...
def load_message_and_channel(message_id) -> tuple[RawMessage, Channel]: ...
def claim_thread(thread_key, message_id): ...
def match_service(msg): ...
def ai_incident_or_request(msg) -> str: ...
def create_ticket(msg, group, kind, ci=None) -> str: ...      # looks up message id first
def log_warning(text): ...
def now() -> datetime: return datetime.now()
def sleep(seconds): ...
