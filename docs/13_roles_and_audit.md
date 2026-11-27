# 13. Security, roles and audit

Owner: **Nguyễn Hương Thảo** (device authentication part: Lâm, see [10_idempotency_and_device_auth.md](10_idempotency_and_device_auth.md)) · Slide 11 · Code: [`prototype/rollout/security.py`](../prototype/rollout/security.py)

## Permission matrix
| Capability | ADMIN | DEV | QA | OP | Device |
|---|---|---|---|---|---|
| Upload firmware | ✓ | ✓ | – | – | – |
| Approve firmware (not the uploader) | ✓ | – | ✓ | – | – |
| Deprecate firmware | ✓ | – | – | – | – |
| Create / control campaigns | ✓ | – | – | ✓ | – |
| View firmware, devices, progress | ✓ | ✓ | ✓ | ✓ | – |
| Read audit log | ✓ | – | – | – | – |
| Check in, report results (own tasks only) | – | – | – | – | ✓ |
| Data scope | all | all | all | own ISP groups | own tasks |

## Four-eyes approval
The uploader can never approve their own image, not even an Admin: the API returns 403 and the database has `CHECK (approved_by <> uploaded_by)`.

## Multi-tenancy (30 ISPs)
`member_group_scopes` assigns Operators to device groups. Enforced twice: the API returns **404** (not 403) for out-of-scope groups so their existence is not revealed, and the database enables Row-Level Security on `campaigns`, `devices` and `device_tasks` using the session's `app.member_id`. Developer, QA and Admin are manufacturer-side roles and are not restricted.

## Audit trail (requirement 7)
| Recorded | Examples |
|---|---|
| Approvals | `FIRMWARE_UPLOAD`, `FIRMWARE_APPROVE`, `FIRMWARE_DEPRECATE` |
| Campaign actions | `CAMPAIGN_CREATE`, `CAMPAIGN_START`, `CAMPAIGN_PAUSE`, `CAMPAIGN_RESUME`, `CAMPAIGN_ABORT`, `CAMPAIGN_COMPLETE` |
| Automated decisions (actor `SYSTEM`) | `CAMPAIGN_AUTO_PAUSE`, `WAVE_ADVANCE`, `TASK_RECONCILE` |
| Sign-in | `LOGIN` |

Every task state change is also recorded in `device_task_events` (from, to, trigger, time).

Each row: `actorId` (member, `SYSTEM` or device), `action`, `targetType`, `targetId`, `detail` (JSON), `createdAt`.
Written in the **same transaction** as the change; a DB trigger blocks UPDATE and DELETE, so the log is append-only.
