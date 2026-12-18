"""
Beacon: rough sketch of the task lifecycle, the worker, and the Outlook channel.

NOT production code. It shows the shape only:
  * how a worker runs a task through its stages,
  * what the two message tasks do,
  * where the Outlook channel's own rules live.

Database, Graph, Foundry and ServiceNow calls are stubbed with `...` or short
fake functions. Names follow channel_interface.md section 15:
  * Task (framework) has lifecycle hooks with Celery names: on_start, run,
    on_success, on_retry, on_failure, on_finish.
  * Channel (adapter) has verbs only: check, fetch, normalize, update_status.
  * One AI call per email, after service matching: kind + title + summary.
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
    """Whatever a channel received, stored once, exactly as it arrived.
    Beacon never looks inside payload. Only the channel that produced it does."""
    id: int                      # Beacon's own id, e.g. 5001
    channel_id: str              # which configured channel: "outlook-support", "partner-api"
    external_id: str             # the channel's own id for it; with channel_id, unique
                                 #   Outlook: internetMessageId
                                 #   API:     the caller's idempotency key
    received_at: datetime
    payload: dict                # the original, any shape:
                                 #   Outlook: the email as Graph returned it
                                 #   API:     the JSON body that was posted


@dataclass
class Message:
    """What Beacon core works on. The same for every channel: no email fields."""
    title: str | None            # email subject; an API's "summary" field
    text: str                    # cleaned text Beacon matches against
    original_text: str           # as received, for the ticket and for people
    reporter: str                # email address, or a user id from the API
    conversation_key: str | None # email conversation; an API's case id; None if no threads
    has_external_party: bool     # the channel decides what "external" means
    hints: dict = field(default_factory=dict)   # optional facts, e.g. {"service": "PayPortal"}


@dataclass
class Noise:
    rule: str                    # "out-of-office"


@dataclass
class Outcome:
    kind: Literal["incident", "request", "linked", "noise", "needs_a_person", "failed"]
    ticket: str | None = None    # "INC0012345"
    service: str | None = None   # "PayPortal"
    error: str | None = None


Status = Literal["processing", "retrying", "finished"]


@dataclass
class Triage:
    """What the single AI call returns."""
    kind: Literal["incident", "request"]
    short_description: str       # ticket title, e.g. "PayPortal returns error 500 on login"
    summary: str                 # the user's problem, without signatures or history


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
    """Adapter interface. Verbs only: the Task classes own the lifecycle hooks."""
    id: str                      # "outlook-support"
    kind: str                    # "graph-mail"

    def check(self) -> None:
        """Test the connection and permissions. Raises with a clear message if not OK.
        Used by `beacon channel:check` and the health screen."""
        raise NotImplementedError

    def normalize(self, raw: RawMessage) -> Message | Noise:
        """Required. Channel rules: noise, thread key, clean-up, external check.
        Deterministic: no AI here."""
        raise NotImplementedError

    def update_status(self, raw: RawMessage, status: Status,
                      outcome: Outcome | None = None) -> None:
        """Show where the message is, inside the channel (tags, folders ...).
        outcome is given only when status == "finished".
        Default: do nothing, for channels that cannot show status."""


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

    def check(self) -> None:
        ...                       # read the mailbox's Inbox and its folders; fail clearly if not allowed

    # ── normalize ────────────────────────────────────────────────────────────
    def normalize(self, raw: RawMessage) -> Message | Noise:
        email = raw.payload

        for rule in self.settings["noise_rules"]:              # e.g. out-of-office
            if self._matches(rule, email):
                return Noise(rule=rule["name"])

        text = self._html_to_text(email["body"])
        return Message(
            title=email["subject"],
            text=self._strip_quotes_and_signature(text),
            original_text=text,
            reporter=email["from"],
            conversation_key=email.get("conversationId"),
            has_external_party=self._any_external([email["from"]] + email["to"] + email["cc"]),
        )

    # ── update_status ────────────────────────────────────────────────────────
    def update_status(self, raw, status, outcome=None) -> None:
        graph_id = raw.payload["immutable_id"]

        if status == "processing":
            self._set_beacon_tags(graph_id, ["Beacon: Processing"])
            return
        if status == "retrying":
            self._set_beacon_tags(graph_id, ["Beacon: Retrying"])
            return

        # status == "finished": show the outcome.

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
    def _html_to_text(self, html: str) -> str: ...
    def _strip_quotes_and_signature(self, body: str) -> str: ...
    def _any_external(self, addresses: list[str]) -> bool: ...
    def _set_beacon_tags(self, graph_id: str, tags: list[str]) -> None: ...
    def _folder_path(self, template: str, received: str) -> str: ...   # "Incidents/2026/12-December"
    def _move(self, graph_id: str, folder: str) -> None: ...


class PartnerApiChannel(Channel):
    """A pushed channel: another system POSTs JSON to Beacon. Same Message out."""
    kind = "http-api"

    def __init__(self, id: str, settings: dict):
        self.id = id
        self.settings = settings

    def check(self) -> None:
        ...                       # nothing to connect to; check the API key is configured

    def normalize(self, raw: RawMessage) -> Message | Noise:
        body = raw.payload        # e.g. {"case_id": "C-88", "user": "u123",
                                  #       "summary": "Report export fails", "details": "..."}
        return Message(
            title=body["summary"],
            text=body["details"],
            original_text=body["details"],
            reporter=body["user"],
            conversation_key=body.get("case_id"),
            has_external_party=False,
            hints={"service": body["service"]} if "service" in body else {},
        )
    # update_status not overridden: the API has nowhere to show status.


# ─────────────────────────────────────────────────────────────────────────────
# 5b. Channel registry: built once at start-up from the YAML
# ─────────────────────────────────────────────────────────────────────────────

CHANNEL_KINDS: dict[str, type[Channel]] = {     # "kind" in YAML -> class
    "graph-mail": OutlookChannel,
    "http-api":   PartnerApiChannel,
}
CHANNELS: dict[str, Channel] = {}               # channel id -> object


def load_channels(yaml_settings: dict) -> None:
    """Called once when a worker process starts."""
    for entry in yaml_settings["channels"]:
        cls = CHANNEL_KINDS[entry["kind"]]                 # "graph-mail" -> OutlookChannel
        CHANNELS[entry["id"]] = cls(entry["id"], entry)    # "outlook-support" -> OutlookChannel(...)


def load_message_and_channel(message_id: int) -> tuple[RawMessage, Channel]:
    raw = db_load_raw_message(message_id)       # SELECT * FROM raw_messages WHERE id = 5001
    return raw, CHANNELS[raw.channel_id]        # "outlook-support" -> that OutlookChannel


# ─────────────────────────────────────────────────────────────────────────────
# 6. The two message tasks
# ─────────────────────────────────────────────────────────────────────────────

@register
class ProcessMessage(Task):
    name = "channel.message.process"

    def on_start(self, ctx):
        raw, channel = load_message_and_channel(ctx.payload["message"])
        channel.update_status(raw, "processing")

    def run(self, ctx) -> Outcome:
        raw, channel = load_message_and_channel(ctx.payload["message"])

        msg = channel.normalize(raw)                           # channel rules, no AI
        if isinstance(msg, Noise):
            return Outcome(kind="noise")

        return beacon_core(msg, raw)                      # Beacon's own steps

    def on_success(self, ctx, outcome: Outcome):
        # One transaction: save the result AND queue the settle task.
        with db_transaction():
            db_save_outcome(ctx.payload["message"], outcome)
            dispatch(SettleMessage, {"message": ctx.payload["message"]},
                     labels={**ctx.labels, "outcome": outcome.kind})

    def on_retry(self, ctx, error, next_try_at):
        raw, channel = load_message_and_channel(ctx.payload["message"])
        channel.update_status(raw, "retrying")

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
        channel.update_status(raw, "finished", outcome)       # Outlook: tags, then folder
    # on_failure not overridden: the worker puts it on the failed-tasks list
    # ("outcome saved, settling failed").


# ─────────────────────────────────────────────────────────────────────────────
# 7. Beacon core: knows nothing about email
# ─────────────────────────────────────────────────────────────────────────────

def beacon_core(msg: Message, raw: RawMessage) -> Outcome:
    claim = claim_thread(msg.conversation_key, raw.id)               # unique thread row
    if claim.existing_ticket:
        return Outcome(kind="linked", ticket=claim.existing_ticket)

    service = match_service(msg)                               # identifiers only, no AI
    if service is None:
        ticket = create_ticket(msg, group="default-triage", kind="incident")   # title = msg.title
        return Outcome(kind="needs_a_person", ticket=ticket)

    triage = ai_triage(msg, service)                           # the ONE AI call; unsure → incident
    ticket = create_ticket(msg, group=service.group, ci=service.source_key,
                           kind=triage.kind,
                           title=triage.short_description,
                           description=triage.summary
                               + "\n\n--- Original message ---\n" + msg.original_text)
    claim.set_ticket(ticket)
    return Outcome(kind=triage.kind, ticket=ticket, service=service.name)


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
def db_load_raw_message(message_id) -> RawMessage: ...
def claim_thread(conversation_key, message_id): ...
def match_service(msg): ...
def ai_triage(msg, service) -> Triage: ...                    # Foundry; JSON output checked by pydantic
def create_ticket(msg, group, kind, ci=None, title=None, description=None) -> str: ...
    # looks up external id first; with no title, uses msg.title
def log_warning(text): ...
def now() -> datetime: return datetime.now()
def sleep(seconds): ...
