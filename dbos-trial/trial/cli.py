"""
Send work to the workers and look at what happened. Doesn't run workflows itself.

    python -m trial.cli items                 # 5 items: 3 share key "thread-A", 2 share "thread-B"
    python -m trial.cli item ITEM-1 "Login error" --key thread-A
    python -m trial.cli sync                  # run twice quickly: second one is refused
    python -m trial.cli wait ITEM-9 --timeout 120
    python -m trial.cli reply ITEM-9 "It works now"
    python -m trial.cli list
    python -m trial.cli steps item:ITEM-1
    python -m trial.cli stuck --version 2     # move PENDING runs from older versions onto v2
"""
import argparse

from dbos import DBOSClient, EnqueueOptions

from .settings import DB_URL


def enqueue_item(client: DBOSClient, item_id: str, text: str, key: str, version: str | None) -> None:
    options: EnqueueOptions = {
        "queue_name": "items",
        "workflow_name": "handle_item",
        "workflow_id": f"item:{item_id}",          # same ID twice = same workflow, not a new one
        "queue_partition_key": key,               # one at a time per key
    }
    if version:
        options["app_version"] = version
    client.enqueue(options, item_id, text)
    print(f"queued item:{item_id} (key {key})")


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("items"); p.add_argument("--version")
    p = sub.add_parser("item"); p.add_argument("item_id"); p.add_argument("text")
    p.add_argument("--key", default="thread-A"); p.add_argument("--version")
    sub.add_parser("sync")
    p = sub.add_parser("wait"); p.add_argument("item_id"); p.add_argument("--timeout", type=float, default=120)
    p = sub.add_parser("reply"); p.add_argument("item_id"); p.add_argument("text")
    sub.add_parser("list")
    p = sub.add_parser("steps"); p.add_argument("workflow_id")
    p = sub.add_parser("stuck"); p.add_argument("--version", required=True)
    args = parser.parse_args()

    client = DBOSClient(system_database_url=DB_URL)
    try:
        if args.cmd == "items":
            for n, (text, key) in enumerate([
                ("Login error on portal", "thread-A"),
                ("Re: still an error", "thread-A"),
                ("Re: error again", "thread-A"),
                ("Need access to reports", "thread-B"),
                ("Re: access please", "thread-B"),
            ], start=1):
                enqueue_item(client, f"ITEM-{n}", text, key, args.version)

        elif args.cmd == "item":
            enqueue_item(client, args.item_id, args.text, args.key, args.version)

        elif args.cmd == "sync":
            try:
                client.enqueue({"queue_name": "batch", "workflow_name": "nightly_sync",
                                "deduplication_id": "nightly-sync"})
                print("sync queued")
            except Exception as e:                  # DBOSQueueDeduplicatedError
                print(f"sync refused: {type(e).__name__}: {e}")

        elif args.cmd == "wait":
            client.enqueue({"queue_name": "batch", "workflow_name": "wait_for_reply",
                            "workflow_id": f"wait:{args.item_id}"}, args.item_id, args.timeout)
            print(f"wait:{args.item_id} started")

        elif args.cmd == "reply":
            client.send(f"wait:{args.item_id}", args.text, "reply")
            print(f"reply sent to wait:{args.item_id}")

        elif args.cmd == "list":
            for w in client.list_workflows(sort_desc=True, limit=30):
                print(f"{w.workflow_id:22} {w.name:16} {w.status:10} v={w.app_version} "
                      f"executor={w.executor_id} output={w.output}")

        elif args.cmd == "steps":
            for s in client.list_workflow_steps(args.workflow_id):
                print(s)
        elif args.cmd == "stuck":
            for w in client.list_workflows(status=["PENDING", "ENQUEUED"]):
                if w.app_version == args.version:
                    continue
                done = [s for s in client.list_workflow_steps(w.workflow_id) if s["error"] is None
                        and s["completed_at_epoch_ms"] is not None]
                # Keep finished steps, restart from the first unfinished one, on the new version.
                new = client.fork_workflow(w.workflow_id, len(done) + 1,
                                           application_version=args.version)
                client.cancel_workflow(w.workflow_id)
                print(f"{w.workflow_id} (v{w.app_version}) -> {new.workflow_id} (v{args.version}), "
                      f"from step {len(done) + 1}")
    finally:
        client.destroy()


if __name__ == "__main__":
    main()
