# 11. Concurrency, download limits and observability

Owner: **Bùi Công Hào** · Slides 7 and 9 · Requirements 9, 10, 11

## Two Operators start campaigns with the same device (requirement 9)
**Rule:** a device has at most one task holding the lock, whatever the number of campaigns or processes.
- Enforced by the database: `CREATE UNIQUE INDEX one_lock_per_device ON device_tasks (device_id) WHERE lock_held`.
- Tasks are created with `INSERT … ON CONFLICT DO NOTHING`: the second campaign simply skips busy devices and reports `skippedBusy`.
- The Engine inserts in ascending `device_id` order, so two Engines cannot deadlock (on `40P01`, retry the transaction).
- The lock is released only by a safe terminal state (SUCCESS, FAILED, ROLLED_BACK, CANCELLED) — **not** by TIMEOUT (see [07](07_device_task_state_machine.md)).
- Starting a campaign is a compare-and-set on `status` + `version`, so double-clicking Start is harmless.

Application-level locking was rejected: it is only correct if every code path goes through the same lock.

## Download limits (requirement 10)
- `maxConcurrentDevices` (default 500) caps devices in DOWNLOADING per campaign; extra check-ins get `task = null` and retry at the next check-in.
- The slot is granted inside `SELECT … FROM campaigns WHERE id = $1 FOR UPDATE`. Tested on real PostgreSQL: plain "count then hand out" let 30 concurrent check-ins take 30 slots with a limit of 5.
- `maxPerAccessNode` (default 8) caps ONUs updating at once behind one OLT/PON: OMCI is slow and they share a failure domain.
- Files come from a CDN with 15-minute signed URLs; devices resume with HTTP Range.

## Observability: what the Operator sees (requirement 11)
`GET /api/campaigns/{id}/progress` and the live dashboard `/api/demo/dashboard` show:
- task counts per status, per wave; success and failure rate vs threshold;
- the current wave and its gate decision (WAIT / PAUSE / ADVANCE) with the soak end time;
- download slots in use / maximum;
- failures by error code and by source version; unreconciled TIMEOUTs.

**Stop signals** (`stopSignals` in the progress response):
| Signal | Meaning |
|---|---|
| `FAILURE_RATE_NEAR_THRESHOLD` | failure rate ≥ 70% of the threshold — look closer before it pauses |
| `ERRORS_CONCENTRATED` | one source version fails at least twice as often as the rest |
| `TIMEOUT_RISING` | unreconciled TIMEOUTs reach 2% of the tasks handed out |
| `SILENT_AFTER_INSTALL` | devices silent after starting to install — suspected boot loop or lost management |
| `CRITICAL_ERROR` | bad signature or wrong model |
