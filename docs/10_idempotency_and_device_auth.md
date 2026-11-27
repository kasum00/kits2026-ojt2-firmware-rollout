# 10. Idempotency and device authentication

Owner: **Nguyễn Đức Lâm** · Slides 9 and 11 · Requirement 8

## Why duplicates happen
Devices sit on unreliable networks: a response is lost, the device retries, the same check-in or result arrives twice. A duplicate must never create a second task, count a failure twice or move a task backwards.

## How the design stays correct
| Call | Rule |
|---|---|
| Check-in twice | Returns the **same** task (the device already holds the lock; no new task is created) |
| Same result twice | Unique key `(task_id, attempt, to_status)` in `device_task_events`; `INSERT … ON CONFLICT DO NOTHING`; the API returns 200 and writes nothing |
| Result from an old attempt | `409 STALE_ATTEMPT` — the task has already moved on to a new attempt |
| Invalid order (e.g. SUCCESS while PENDING) | `409` invalid transition; status updates use compare-and-set on the current status |
| Late report after TIMEOUT | Reconciled (e.g. to SUCCESS) but the incident is **latched** (`had_incident`), so it still counts once in the failure rate and the campaign does not pause/resume by itself |
| Create campaign twice | `Idempotency-Key` header: the same key returns the same campaign |

## Device authentication (different from admin authentication)
| | Admin API | Device API |
|---|---|---|
| Who | people (4 roles) | machines (100,000) |
| Identity | e-mail + password → short-lived JWT | per-device certificate issued at manufacturing, **mTLS** |
| Why | users log in interactively | devices cannot type passwords; serial numbers are not secrets and are never trusted alone |
| Limits | per user | per-device rate limit; a device sees only its own tasks (404 otherwise) |

Download URLs are signed for 15 minutes and bound to the task. The demo replaces mTLS with the header `X-Device-Key: key-<serialNo>`.
