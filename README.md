# Beacon

Beacon reads a shared Outlook support mailbox and turns user emails into correctly routed ServiceNow
tickets. It drops noise, works out which service each email is about, creates the ticket, then tags
and files the email.

**Status (2026-12-23):** design. Nothing is built yet except a DBOS trial.

| Read | For |
|---|---|
| [docs/requirements.md](docs/requirements.md) | The problem, Phase 1 scope, screens, going live, later phases |
| [docs/design.md](docs/design.md) | How it is built: channels, workflows, queues, failures, tests, open issues |
| [docs/services.md](docs/services.md) | How services are synced from ServiceNow |
| [docs/decisions.md](docs/decisions.md) | What was decided, why, and what was rejected |
| [dbos-trial/](dbos-trial/README.md) | Small project for testing DBOS, kept until its tests have run on Postgres |

Update the document that owns a topic instead of adding a new file, and add new decisions to
`docs/decisions.md`.

Older notes were merged into these files on 2026-12-23. They are in git history, up to commit
`0621870`.
