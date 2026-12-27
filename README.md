# Proxmox Backup Server for Home Assistant

A custom integration for Proxmox Backup Server (PBS). It uses the REST API of PBS. It
shows the host, datastore usage, garbage collection and verification. Each backup group
has its own device.

## What this integration cannot do

**PBS cannot start a backup.** Only the client can start a backup: Proxmox VE
(`vzdump`) or `proxmox-backup-client`. The PBS API has no endpoint for this.

The integration controls only operations of PBS: garbage collection, verify, prune,
forget, protect, maintenance mode and configured jobs.

## Installation

1. In HACS, add this repository under *Custom repositories* with the category
   *Integration*.
2. Download "Proxmox Backup Server" and restart Home Assistant.
3. Go to *Settings → Devices & services → Add integration → Proxmox Backup Server*.

To remove the integration, delete it in *Devices & services*. The PBS stays the same.
Then delete the API token on the PBS.

## Creating an API token

A token has only the privileges that its user also has. Thus, you must set each ACL
**two times**, for the user and for the token:

```bash
proxmox-backup-manager user create ha@pbs
proxmox-backup-manager user generate-token ha@pbs homeassistant
# The "value" field is the secret. PBS shows it only one time.

proxmox-backup-manager acl update /datastore/<datastore> DatastoreAdmin --auth-id 'ha@pbs!homeassistant'
proxmox-backup-manager acl update /datastore/<datastore> DatastoreAdmin --auth-id 'ha@pbs'
proxmox-backup-manager acl update /system Audit --auth-id 'ha@pbs!homeassistant'
proxmox-backup-manager acl update /system Audit --auth-id 'ha@pbs'
```

`Audit` on `/system` provides node status, services, certificates, tasks, updates
and the disk list with SMART. Without it, only these entities are unavailable. The log
shows the endpoint one time.

If you do not want to use actions, set `DatastoreAudit` and not `DatastoreAdmin`. All
sensors then operate, but the actions fail.

## Configuration

| Field | Meaning |
|---|---|
| Host / Port | Address of the PBS, default port 8007 |
| Token ID | The full ID, for example `ha@pbs!homeassistant` |
| Token secret | The `value` from `generate-token` |
| Verify TLS certificate | Turn off for the default self-signed certificate of PBS |

Then select the datastores that you want to monitor. Only these datastores get entities.
You can change the options later: datastore selection, the staleness threshold,
the usage warning and critical thresholds, the garbage collection warning, and the
two switches for write and destructive actions (both off by default).

## Data updates

Three separate polling intervals, because the data changes at very different rates:

| Interval | Contents |
|---|---|
| 60 s | Host load, datastore usage, active reads and writes, running tasks |
| 5 min | Backup groups, snapshots, garbage collection, jobs, failed tasks |
| 6 h | Version, services, certificates, updates, disks and SMART |

With more than approximately 1500 snapshots, the integration reads the snapshots only
one time each hour. Numbers and groups then come from the totals of PBS.

## Entities

**PBS instance device:** CPU, IO wait, load (1/5/15), memory, swap, root
filesystem, boot time, running tasks, failed tasks (24 h / 7 d), last failed task,
version, available updates, certificate expiry, subscription, connectivity,
service problem, disk problem.

**One device for each backup group** (LXC, VM or host): last backup, backup age in
days, snapshot count, size, verification state, owner, and a problem sensor for a
stale backup. PVE writes the guest name into the snapshot comment
(`notes-template`). The device uses this name, for example `vaultwarden (CT 107)`.
Without the comment, the name is, for example, `Host pbs`. New groups appear at the
next poll without a restart.

**One device for each datastore:** used / free / total, usage percentage, estimated
full date, active reads and writes, backup groups, snapshots, verified / failed /
unverified snapshots, oldest and newest snapshot, deduplication factor, garbage
collection time / state / duration / freed / pending / schedule, GC running,
maintenance mode, and an aggregated problem sensor listing its reasons as an
attribute.

**Overall status:** one enum sensor folds usage, garbage collection, verification,
backup freshness, jobs, services and disks into `ok`, `warning` or `critical`,
with the individual findings in the `findings` attribute. Alongside it a problem
binary sensor for automations, plus counters for stale groups and the oldest
backup.

Each configured prune, verify and sync job adds two sensors to its datastore
device: the result of the last run and when it finished, with the schedule and the
next run as attributes.

By default, these entities are off: load 5/15, total memory, IO wait, failed tasks 7 d,
GC pending. You can enable them in the entity settings.

Entity IDs use the language of Home Assistant. An example is
`sensor.…_overall_status` in English and `sensor.…_gesamtstatus` in German.

## Actions

By default, the integration has **no** controls. Two switches in the options add them:

| Switch | Permits |
|---|---|
| Allow write actions | Garbage collection, verify, job runs, maintenance mode |
| Allow destructive actions | Prune and forget (requires write actions) |

Write actions add these controls:

- Datastore: buttons to start garbage collection and to verify the datastore
- Datastore: a select for the maintenance mode (`none`, `read-only`, `offline`)
- Backup group: a button to verify the group
- Job: a button to run the job

Destructive operations have **no button**. One accidental tap on a dashboard can delete
backups, because Home Assistant does not ask for a confirmation. They are available only
as actions with necessary parameters:

| Action | Device | Note |
|---|---|---|
| `pbs.run_garbage_collection` | Datastore | |
| `pbs.verify` | Datastore or group | can ignore verified snapshots |
| `pbs.prune` | Group | `dry_run` defaults to **on**, returns the result |
| `pbs.forget_group` | Group | requires `confirm: true` |
| `pbs.forget_snapshot` | Group | requires `confirm: true` and a timestamp |
| `pbs.set_protected` | Group | protects against pruning |

Other protection:

- If a backup is in progress on the datastore, the action does not delete data.
- The action does not delete a group that has protected snapshots.
- Prune needs a minimum of one `keep_*` value. Without a value, prune deletes all
  snapshots.

### Dry run first

```yaml
action: pbs.prune
data:
  device_id: <device id of the backup group>
  dry_run: true
  keep_last: 3
  keep_daily: 7
response_variable: result
```

For each group, `result` shows the snapshots that a real run deletes. If the result is
correct, do the action again with `dry_run: false`.

### Events

The integration does not wait for long operations. It polls the task every 15 seconds.
When the task is completed, it sends the event `pbs_task_finished` with `action`,
`target`, `state` and `status`. The action-running binary sensor is on during the task.
The last-action sensor shows `running`, `ok` or `error`.

Each destructive operation also sends the event `pbs_destructive_action`. It contains
the datastore, the target, the snapshots and the ID of the user. You can use it for an
audit automation.

## Troubleshooting

| Symptom | Cause |
|---|---|
| "No datastore visible" during setup | The ACL is missing on the user behind the token. Run both lines from the section above. |
| Disk problem sensor unavailable | `Audit` on `/system` is missing. `/system/status` alone does not cover `/system/disks`. |
| Host unreachable | TLS verification is on while PBS uses its self-signed certificate. |
| Token rejected | Home Assistant asks for a new secret automatically. |

Add the diagnostics file to a bug report. It contains the answers of the API, but no
secrets and no identifiers.

## Icon

The icon lives at `custom_components/pbs/brand/icon.svg` with rendered `icon.png`
(256 px) and `icon@2x.png` (512 px). It shows restore points with a check
mark. It is not the Proxmox logo, because this logo is a trademark.

The official HACS list also needs the icon in `home-assistant/brands`, in
`custom_integrations/pbs/`. For a custom repository, the local folder is sufficient.

## A note on sizes

The size of a backup group is the **logical** sum of all its snapshots, not the space on
the disk. Equal snapshots share their chunks. Thus, the sum of all groups is much larger
than the used space. The deduplication factor of the datastore shows the ratio.

## Status

- **M1 – done:** API client, config flow with datastore selection, reauth and
  reconfigure, three coordinators, instance and datastore entities, diagnostics.
- **M2 – done:** a device per backup group with resolved guest names, dynamic
  discovery of new groups, removal of orphaned devices, job entities, overall
  status.
- **M3 – done:** actions (GC, verify, prune, forget, protect, jobs, maintenance
  mode), task tracking via UPIDs, events, safety switches.
- **M4:** repair issues for missing permissions, icon translations, custom CA path.
- **M5:** tests against the fixtures, CI, example dashboard.
