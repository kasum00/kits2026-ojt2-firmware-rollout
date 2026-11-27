# 3. Domain model / ERD

Owner: **Nguyễn Hương Thảo** · Slide 4 · SQL: [`db/schema.sql`](../db/schema.sql)

![ERD overview](../diagrams/png/01_ERD_overview_entities_and_relationships.png)

Detailed views: [all attributes](../diagrams/png/02_ERD_with_all_attributes.png) ·
[users & firmware](../diagrams/png/03_ERD_users_and_firmware.png) ·
[devices & groups](../diagrams/png/04_ERD_devices_and_device_groups.png) ·
[campaigns & waves](../diagrams/png/05_ERD_campaigns_and_waves.png) ·
[device tasks](../diagrams/png/06_ERD_device_update_tasks.png) ·
[relational schema](../diagrams/png/07_Relational_schema.png)

## Entities
The 7 entities from the brief (`members`, `device_groups`, `devices`, `firmware_versions`, `campaigns`, `device_tasks`, `audit_logs`) plus 3 we added:

| Added entity | Why |
|---|---|
| `campaign_waves` | Each wave has its own percentage, success target, soak time and status |
| `device_task_events` | Append-only record of every task state change (who/what triggered it, when) |
| `device_firmware_history` | Every firmware a device has ever run, needed for emergency rollback |
| `member_group_scopes` | M:N "Operator manages device group" for multi-tenancy (30 ISPs) |

Key relationships: a group has many devices (1:N); a firmware is uploaded by one member and approved by another (two FKs to `members`); a campaign targets one firmware and one group and has 1..N waves; a task belongs to one campaign, one wave and one device, and points to `from_firmware` and `to_firmware`; `(firmware_id, model)` composite foreign keys make "firmware must match the device model" a database rule.

## The five design questions
| # | Question | Our decision |
|---|---|---|
| 1 | Waves: separate table or part of the campaign? | **Separate `campaign_waves` table.** Each wave has its own status (PLANNED → ACTIVE → PASSED/FAILED/CANCELLED), threshold and soak; a JSON column could not be constrained or queried |
| 2 | Where is campaign status vs device status stored? Are they the same? | **No.** `campaigns.status` is a control status (DRAFT, RUNNING, PAUSED, COMPLETED, ABORTED) triggered by people and the Engine; `device_tasks.status` is the device lifecycle (PENDING … SUCCESS/FAILED/TIMEOUT/ROLLED_BACK) triggered by devices and deadlines |
| 3 | Which fields are derived and not stored? | Success rate, progress, counts per status (from `device_tasks`), connectivity ONLINE/OFFLINE (from `lastCheckInAt` < 2 intervals). Stored values would drift on duplicate or late reports; they can be cached |
| 4 | How do we keep every firmware a device ever ran? | `device_firmware_history` is append-only: on SUCCESS, close the old row (`removed_at`) and open a new one in the same transaction as the task update |
| 5 | Which tables grow fastest? | `device_task_events` (~2.4 M rows/year) and `device_tasks` (~0.4 M rows/year): index `(campaign_id, wave_id, status)` for progress, `(device_id, started_at)` for history; partition events by month, cold storage after 12 months |

## Invariants enforced in the database
- `UNIQUE INDEX one_lock_per_device ON device_tasks (device_id) WHERE lock_held` — a device never has two active tasks (requirement 9).
- `CHECK (approved_by <> uploaded_by)` — four-eyes, even for an Admin.
- Composite FKs `(to_firmware_id, model)` and `(current_firmware_id, model)` — compatibility by model.
- Trigger: never insert a task towards firmware that is not `APPROVED`.
- `UNIQUE (task_id, attempt, to_status)` on events — duplicate reports are written once.
- Audit rows are append-only (trigger blocks UPDATE/DELETE).
