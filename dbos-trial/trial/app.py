"""
Workflows and steps for the DBOS trial.

handle_item     one "message": classify (slow) -> create record (idempotent) -> notify (flaky)
nightly_sync    a long job that must never run twice at the same time
wait_for_reply  waits for a message from outside, with a timeout
"""
import random
import sqlite3
import time

from dbos import DBOS

from .settings import FAIL_RATE, RECORDS_DB, SLOW_SECONDS

def register_queues() -> None:
    """Call after DBOS.launch()."""
    # One workflow per partition key at a time (Beacon: one email per thread at a time),
    # up to 4 at once in this process.
    DBOS.register_queue("items", worker_concurrency=4, partition_concurrency=1)
    # Long batch jobs and waits.
    DBOS.register_queue("batch", worker_concurrency=2)


def log(text: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} [{DBOS.workflow_id}] {text}", flush=True)


# ── steps ────────────────────────────────────────────────────────────────────

@DBOS.step()
def classify(text: str) -> str:
    log(f"classify: start (takes {SLOW_SECONDS}s) -- kill the worker now to test recovery")
    time.sleep(SLOW_SECONDS)
    kind = "incident" if "error" in text.lower() else "request"
    log(f"classify: done -> {kind}")
    return kind


@DBOS.step()
def create_record(key: str, kind: str, text: str) -> int:
    """Side effect outside DBOS. Uses the item's own ID as an idempotency key, so
    running this step twice (crash after insert, before DBOS saved the result)
    never creates a second record.

    Don't use DBOS.workflow_id as the key: a forked workflow (e.g. moved to a
    new version after a deploy) gets a NEW workflow ID, and would create a
    second record."""
    with sqlite3.connect(RECORDS_DB) as db:
        db.execute("CREATE TABLE IF NOT EXISTS records "
                   "(id INTEGER PRIMARY KEY, key TEXT UNIQUE, kind TEXT, text TEXT)")
        db.execute("INSERT OR IGNORE INTO records (key, kind, text) VALUES (?, ?, ?)",
                   (key, kind, text))
        record_id = db.execute("SELECT id FROM records WHERE key = ?", (key,)).fetchone()[0]
    log(f"create_record: record #{record_id}")
    return record_id


@DBOS.step(retries_allowed=True, max_attempts=5, interval_seconds=1, backoff_rate=2)
def notify(record_id: int) -> None:
    if random.random() < FAIL_RATE:
        log(f"notify: failed for record #{record_id}, DBOS will retry")
        raise RuntimeError("notification service unavailable")
    log(f"notify: sent for record #{record_id}")


# ── workflows ────────────────────────────────────────────────────────────────

@DBOS.workflow()
def handle_item(item_id: str, text: str) -> dict:
    log(f"handle_item: start '{text}'")
    kind = classify(text)
    record_id = create_record(f"item:{item_id}", kind, text)
    notify(record_id)
    log("handle_item: finished")
    return {"item": item_id, "kind": kind, "record": record_id}


@DBOS.step()
def sync_step() -> int:
    log(f"nightly_sync: syncing (takes {SLOW_SECONDS * 3}s)")
    time.sleep(SLOW_SECONDS * 3)
    return 42


@DBOS.workflow()
def nightly_sync() -> int:
    count = sync_step()
    log(f"nightly_sync: done, {count} records")
    return count


@DBOS.workflow()
def wait_for_reply(item_id: str, timeout_seconds: float) -> str:
    log(f"wait_for_reply: waiting up to {timeout_seconds}s for a reply to {item_id}")
    reply = DBOS.recv("reply", timeout_seconds=timeout_seconds)   # survives restarts
    if reply is None:
        log("wait_for_reply: no reply, would send a follow-up")
        return "timed out"
    log(f"wait_for_reply: got reply '{reply}'")
    return f"replied: {reply}"
