# 14. API outline

Owner: **Vũ Thu Huyền** · Slide 12 · Runnable version: [`prototype/`](../prototype) (Swagger UI at `/docs`)

Uniform response: `{ "status": <http>, "message": "success", "data": {...} }`; errors add `errors: [{ "field", "reason" }]`.
Status codes: 200 OK · 201 created · 400 invalid data · 401 not authenticated · 403 wrong role or four-eyes violation · 404 not found / out of scope · 409 invalid state transition, duplicate or busy device.

| # | Endpoint | Roles | Description |
|---|---|---|---|
| 1 | `POST /api/auth/login` | public | Log in, issue a token |
| 2 | `POST /api/firmware` | DEVELOPER, ADMIN | Upload metadata + file reference + signature |
| 3 | `PATCH /api/firmware/{id}/approve` | QA, ADMIN (≠ uploader) | UPLOADED → APPROVED |
| 4 | `PATCH /api/firmware/{id}/deprecate` | ADMIN | Block new tasks, auto-pause campaigns, list affected devices |
| 5 | `GET /api/firmware` | all | Paged, filter by model / status |
| 6 | `GET /api/devices` | all (Operator: own groups) | Paged, filter by group, model, firmware, connectivity |
| 7 | `GET /api/devices/{id}/history` | all | Every firmware the device has run |
| 8 | `POST /api/campaigns` (*) | OPERATOR, ADMIN | Create a campaign: firmware, target group, wave plan, thresholds |
| 9 | `PATCH /api/campaigns/{id}/start\|pause\|resume\|abort` | OPERATOR, ADMIN | Lifecycle control, invalid transitions → 409 |
| 10 | `GET /api/campaigns/{id}/progress` | all | Counts per task status, success rate, current wave, gate |
| 11 | `GET /api/campaigns/{id}/tasks` | all | Per-device results, paged, filter by status |
| 12 | `POST /api/device-agent/check-in` (*) | device (mTLS) | Returns a task or "no work" |
| 13 | `POST /api/device-agent/tasks/{taskId}/result` (*) | device (mTLS) | PROGRESS / SUCCESS / FAILED + error code |
| 14 | `GET /api/audit-logs` | ADMIN | Who did what, and when |

## (*) POST /api/campaigns
```json
{ "name": "MODEL-A 3.2.0 Hanoi", "firmwareId": "fw-…", "targetGroupId": "g-hanoi",
  "waves": [ {"percent": 1, "minSuccessPercent": 98, "soakMinutes": 60},
             {"percent": 10, "minSuccessPercent": 98, "soakMinutes": 60},
             {"percent": 50, "minSuccessPercent": 98, "soakMinutes": 30}, {"percent": 100} ],
  "failureThresholdPercent": 3, "maxConcurrentDevices": 500 }
```
→ `201` campaign in `DRAFT` + `eligiblePreview` (matched, excluded with reasons: `MODEL_MISMATCH`, `BELOW_MIN_VERSION`, `BUSY`).
`400` wave plan not increasing or not ending at 100 · `403` wrong role · `404` firmware/group not found or out of scope · `409` firmware not APPROVED. `Idempotency-Key` header: the same key returns the same campaign.

## (*) POST /api/device-agent/check-in
```json
{ "serialNo": "SN-A-001", "model": "MODEL-A", "currentVersion": "3.0.0", "agentState": "IDLE" }
```
→ `200` `{ "task": { "taskId", "attempt", "toVersion", "downloadUrl", "sha256", "urlExpiresInSeconds": 900 }, "nextCheckInSeconds": 60 }`
or `"task": null` with a reason (no work, outside maintenance window, no free slot). A repeated call returns the same task. `401` bad device identity.

## (*) POST /api/device-agent/tasks/{taskId}/result
```json
{ "attempt": 1, "outcome": "SUCCESS", "reportedVersion": "3.2.0",
  "health": { "bootOk": true, "uplinkUp": true, "mgmtReachable": true, "configMigrated": true } }
```
→ `200` new task status; a repeated report still returns `200` and writes nothing.
`400` FAILED without `errorCode`, or SUCCESS with a failing health check · `404` task not owned by this device · `409` `STALE_ATTEMPT` or invalid transition.

## RESTful principles and two kinds of authentication
- Plural nouns for resources (`/firmware`, `/campaigns`, `/devices`); lifecycle actions are `PATCH` requests that change status.
- Meaningful codes: 403 for four-eyes violations, 409 for invalid state transitions.
- Devices are machines, very numerous, and never log in with passwords: they use a hardware-bound identity (mTLS certificate) and per-device rate limits, not a user JWT.
