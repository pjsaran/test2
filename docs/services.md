# Beacon: services and service sync

* **Author:** pjsaran
* **Updated:** 2026-12-23
* **Status:** Rules agreed; not built yet. How it maps to code is in [design.md](design.md) section 9.

## 1. What a service is

A **service** is Beacon's record of one thing users report problems about. It used to be called an
"app". Each service has a name, a support group, and identifiers that help Beacon recognise it in
an email.

| Term | Meaning |
|---|---|
| Source | The system services come from. ServiceNow CMDB now; others later. |
| `source_key` | The record's stable ID in the source (`sys_id` in ServiceNow). |
| Held change | A change from the source that waits for an admin. |
| Retired | View-only history. Never used for matching, routing or anything else. |

**Who owns what**

| Field | Owner |
|---|---|
| Name, support group, active or not, any extra mapped field | The source. Changed only by sync. |
| Identifiers | Beacon. Edited by an admin in the UI. |

* Services are **only created by sync**, never by hand or CSV.
* Services are **never deleted**, only retired. There is no manual "Retire" button: to stop a service
  matching, remove its identifiers.
* Beacon's code never uses ServiceNow's words. Each source implements the `ServiceSource`
  interface (`check`, `fetch_all`), and the YAML maps its fields to Beacon's.

## 2. Matching an email to a service

* Matching uses identifiers and no AI. Types: URL or host, server name, service name, keyword.
* **No match, or more than one match,** goes to the default triage group.
* Match whole words in the new text only, not in quoted history or signatures. Normalise URLs and
  host names.
* Generic words such as "portal" or "login" can't match a service on their own.
* Two active services can't share the same strong identifier. Retired services don't count.
* The synced name is for display only. A rename in the CMDB never changes matching; the service shows
  "renamed in source" so an admin can add the new name as an identifier.
* A service with no identifiers matches nothing. The list shows "0 identifiers" as a warning.
* Each email's record keeps the service and identifier that matched, and their state at that moment.
* The identifier list is reloaded after every applied sync or approval.

**Routing:** the ticket goes to the service's support group. If the group is missing, empty or
invalid, it goes to the default triage group and the reason is recorded. There is no "Route to"
override in Beacon: a wrong but valid group is used until the CMDB is fixed.

## 3. Settings

Settings live in `config/services.yaml` in git and change only through a deployment. There is no live
reload and no settings page; the UI shows the settings in effect, read-only.

```yaml
# Example. Table, filter and field names must be confirmed with the ServiceNow team.
source: servicenow
table: cmdb_ci_business_app        # the table incidents already use as CI
filter: "..."
active_when: "..."                 # what "in use" means for this table
schedule_enabled: false            # ships off
schedule: "0 0 1 * * *"            # 01:00, in a stated time zone
max_risky_changes: 10              # more than this holds the whole sync
mapping:
  name:          { field: name,          on_change: apply }
  routing_group: { field: support_group, on_change: hold }
```

* The pull request checks only the YAML's format and allowed values. It has no ServiceNow access.
* Before fetching, Beacon checks every filter and mapping field against the source's own field list.
  ServiceNow may ignore a condition on a field that doesn't exist and return the whole table *(to
  check)*.
* **Invalid settings** switch off only the service sync and show a banner. Mail keeps flowing on the
  stored services.
* **Changing the source or the table** is refused, because every key would change. A real move is a
  one-off migration that carries the identifiers across.

**Locked in code, not configurable:** removals are held, reactivation is held, and retired services
never match.

## 4. What a sync does

1. Fetch every record. The source returns the complete set or fails. **Zero rows, or a sharp drop
   since the last run, is a failed run,** never a list of removals.
2. Compare with the stored services.
3. Apply the safe changes, hold the risky ones.

| Change | What happens |
|---|---|
| New service | Added automatically. It matches nothing until someone adds identifiers. |
| Low-risk field (name) | Applied automatically and logged. |
| Support group | Held. Tickets keep going to the old group until it is approved. |
| Missing from the source, or inactive | Held as a removal on the first run it is missing. Approving it retires the service. |
| A retired service comes back | Held. Approving it brings back the same record and identifiers. |

A pending value does nothing until it is approved. For a removal, Beacon looks the record up and shows
why it disappeared: inactive, no longer matching the filter, or deleted.

**When the whole sync is held.** Nothing from that run is applied, not even safe changes:

* **More than N risky changes** (support groups and removals). N is in the YAML.
* **The settings changed since the last approved run.** Beacon compares a fingerprint of the source,
  table, filter, mapping, `active_when` and change rules. The schedule and N are not part of it.
* **The first sync ever,** approved once as a set.

Only one held batch exists at a time; the next run replaces it with fresh data.

## 5. Approving changes

* An admin approves or rejects each change, with filters such as "all renames". There is no "accept
  all" button.
* One held change per service and field. A newer value replaces it. If the source changes back, the
  held change is cancelled.
* Approving checks that the value is still current. If not, the admin reviews the new one.
* A rejected value is remembered and raised again only if the source moves to a different value. The
  service shows "differs from source".
* Held changes show names, not IDs: "HR Systems → HR Platform".

## 6. Running the sync

* **The first sync is run by hand:** `beacon sync run`. After it is reviewed, a deployment turns the
  schedule on.
* `--no-limit` skips the N limit. It exists only on the command line.
* Only one sync runs at a time. A second request is refused and recorded.
* After downtime it runs once to catch up, not once per missed night.
* A switch in the UI pauses service sync only. Held changes can still be approved while it is paused.

**Status line** at the top of the Services page: running normally, paused (by whom and why), held
(settings changed, or too many changes), or failed.

**Banner in Beacon** (no email, no Teams) when:

* a run fails, or none has succeeded in two scheduled intervals;
* a whole sync is held;
* a support-group change has waited more than 1 working day, or any other held change more than 2;
* the sync has been paused for more than 3 days.

**History.** Every run (settings used, rows fetched, counts, outcome) and every applied change
(before, after, who, when, why) is kept for a set period; 2 years is suggested.

## 7. Tests

* One set of tests that every source must pass, plus a fake source.
* Comparison cases: new, renamed, group changed, removed, reappeared, changed back while held, raised
  again after rejection, over N, empty fetch, duplicate key.
* Retired services never match. A settings change holds the next run.
* Rolling back the code never applies a held batch.

## 8. Still open

1. **Extra fields.** Recommended: name, support group and active are fixed; anything else, such as
   owner, is declared in the YAML under a Beacon name. Not confirmed yet.
2. **Pausing.** This document assumes a switch for service sync alone, as recommended. Not confirmed
   yet.
3. **`--no-limit`.** Does it skip only the N limit, or the settings-changed hold as well? This
   document assumes only N.
4. **With the ServiceNow team:** which table incidents use as CI, which field means "active", whether
   unknown filter fields are ignored, and which login the API account uses.
