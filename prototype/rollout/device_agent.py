"""Device side: device auth, check-in (pull), task state machine, idempotent results, timeouts, retries, rollback, maintenance windows (requirements 5, 6, 8, 14, slides 5, 8, 9).

Owner: Lam. Part of the Firmware Rollout Platform demo (KITS 2026 OJT2, DASAN, Team 1)."""
from datetime import datetime, time as dtime, timedelta
from typing import Literal, Optional
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Security
from fastapi.security import APIKeyHeader

from .core import ACTIVE, ApiError, BACKOFF_MINUTES, BACKOFF_SCALE, DB, DEADLINE_MIN, DOWNLOAD_DEADLINE_MIN, FAILURES, IN_FLIGHT, MAX_ATTEMPTS, TERMINAL, URL_TTL_SECONDS, WINDOW_CUTOFF_MIN, _nf, errs, iso, now, ok, paginate
from .schemas import CheckInIn, ResultIn
from .security import audit, current_user

router = APIRouter()


device_key = APIKeyHeader(name="X-Device-Key", auto_error=False, description="Device key, demo: key-<serialNo>")

# ---------------------------------------------------------------- Devices
def dev_view(d: dict) -> dict:
    last = datetime.fromisoformat(d["lastCheckInAt"])
    return {**d, "currentVersion": DB["firmware"][d["currentFirmwareId"]]["versionNo"],
            "connectivity": "ONLINE" if now() - last < timedelta(minutes=10) else "OFFLINE"}   # derived from lastCheckInAt


@router.get("/api/devices", tags=["Devices"], summary="List devices (paged, filtered)", responses=errs(401))
def list_devices(groupId: Optional[str] = None, model: Optional[str] = None, firmwareId: Optional[str] = None,
                 connectivity: Optional[Literal["ONLINE", "OFFLINE"]] = None, page: int = Query(1, ge=1),
                 pageSize: int = Query(20, ge=1, le=100), user=Depends(current_user)):
    items = [dev_view(d) for d in DB["devices"].values() if in_scope(user, d["groupId"])]
    items = [d for d in items if (not groupId or d["groupId"] == groupId) and (not model or d["model"] == model)
             and (not firmwareId or d["currentFirmwareId"] == firmwareId) and (not connectivity or d["connectivity"] == connectivity)]
    return ok(paginate(items, page, pageSize))


@router.get("/api/devices/{id}/history", tags=["Devices"], summary="Firmware history of one device", responses=errs(401, 404))
def device_history(id: str, user=Depends(current_user)):
    if id not in DB["devices"] or not in_scope(user, DB["devices"][id]["groupId"]):
        _nf("device")
    rows = [{**h, "versionNo": DB["firmware"][h["firmwareId"]]["versionNo"]} for h in DB["history"] if h["deviceId"] == id]
    return ok(rows)



# ---------------------------------------------------------------- state machine and evaluation
def set_status(t: dict, new: str, error: Optional[str]) -> None:
    old = t["status"]
    t["status"] = new
    if error:
        t["errorCode"] = error
    if new in FAILURES:
        t["hadIncident"] = True
    if new in TERMINAL:
        t["finishedAt"] = iso()
    # The device lock is released only when the device is known to be in a stable state.
    # TIMEOUT does NOT release the lock: the device may still be installing; wait for a reconciling check-in.
    t["lockHeld"] = new in ACTIVE or new == "TIMEOUT"
    DB["events"].append({"id": len(DB["events"]) + 1, "taskId": t["id"], "attempt": t["attemptCount"], "fromStatus": old,
                         "toStatus": new, "errorCode": error, "createdAt": iso()})



def _task_view(t: dict) -> dict:
    fw = DB["firmware"][t["toFirmwareId"]]
    return {"taskId": t["id"], "status": t["status"], "attempt": t["attemptCount"], "toVersion": fw["versionNo"],
            "downloadUrl": fw["fileUrl"] + "?sig=demo", "urlExpiresInSeconds": URL_TTL_SECONDS, "sha256": fw["checksum"],
            "sizeBytes": 52428800, "deadlineSeconds": DEADLINE_MIN.get(t["status"], DOWNLOAD_DEADLINE_MIN) * 60,
            "signature": fw["signature"], "signingKeyId": fw["signingKeyId"], "securityVersion": fw["securityVersion"]}


def window_status(group: dict, at: Optional[datetime] = None):
    """Maintenance window in the customer's local time (IANA time zone, handles daylight saving).
    Returns (task may be handed out, seconds until the window next opens)."""
    if not group.get("maintenanceStart"):
        return True, 0
    tz = ZoneInfo(group["timezone"])
    local = (at or now()).astimezone(tz)
    start = dtime.fromisoformat(group["maintenanceStart"])
    end = dtime.fromisoformat(group["maintenanceEnd"])
    for day in (-1, 0, 1):                                   # supports windows across midnight, e.g. 22:00-04:00
        d = (local + timedelta(days=day)).date()
        s_dt = datetime.combine(d, start, tz)
        e_dt = datetime.combine(d if end > start else d + timedelta(days=1), end, tz)
        if s_dt <= local < e_dt - timedelta(minutes=WINDOW_CUTOFF_MIN):
            return True, 0
    for day in (0, 1):
        s_dt = datetime.combine((local + timedelta(days=day)).date(), start, tz)
        if s_dt > local:
            return False, int((s_dt - local).total_seconds())
    return False, 3600


def reconcile_timeout(t: dict, d: dict, body: "CheckInIn") -> None:
    """Reconcile a TIMEOUT task from what the device reports (the device is the source of truth for its running firmware)."""
    if body.agentState == "BUSY":
        return                                               # still working: keep the lock
    to_ver = DB["firmware"][t["toFirmwareId"]]["versionNo"]
    if body.currentVersion == to_ver:
        _mark_success(t, d)
        audit(None, "TASK_RECONCILE", "device_task", t["id"], {"result": "SUCCESS", "late": True})
    elif body.rolledBackFrom == to_ver:
        set_status(t, "ROLLED_BACK", t["errorCode"] or "ROLLED_BACK_AFTER_TIMEOUT")
        audit(None, "TASK_RECONCILE", "device_task", t["id"], {"result": "ROLLED_BACK"})
    else:                                                    # still on the old version and idle: safe, release the lock
        set_status(t, "FAILED", t["errorCode"] or "NO_REPORT")
        audit(None, "TASK_RECONCILE", "device_task", t["id"], {"result": "FAILED"})


def device_checkin(d: dict, body: "CheckInIn") -> dict:
    d["lastCheckInAt"] = iso()
    cur = DB["firmware"][d["currentFirmwareId"]]
    if body.currentVersion != cur["versionNo"]:      # the device is the source of truth for its running version
        fw = next((f for f in DB["firmware"].values() if f["model"] == d["model"] and f["versionNo"] == body.currentVersion), None)
        if fw:
            d["currentFirmwareId"] = fw["id"]
    mine = [t for t in DB["tasks"].values() if t["deviceId"] == d["id"]]
    stuck = next((t for t in mine if t["status"] == "TIMEOUT" and t["lockHeld"]), None)
    if stuck:
        reconcile_timeout(stuck, d, body)
        evaluate(DB["campaigns"][stuck["campaignId"]])
        if stuck["lockHeld"]:
            return {"task": None, "nextCheckInSeconds": 60, "reason": "RECONCILING_PREVIOUS_TASK"}
    live = next((t for t in mine if t["status"] in IN_FLIGHT), None)
    if live:                                       # idempotent: a repeated check-in returns the same task
        return {"task": _task_view(live), "nextCheckInSeconds": 60}
    for t in mine:
        if t["status"] != "PENDING":
            continue
        c = DB["campaigns"][t["campaignId"]]
        w = DB["waves"][t["waveId"]]
        evaluate(c)                                  # evaluate before handing out a task too
        if not (c["status"] == "RUNNING" and w["status"] == "ACTIVE" and datetime.fromisoformat(t["nextAttemptAt"]) <= now()):
            continue
        if DB["firmware"][t["toFirmwareId"]]["status"] != "APPROVED":
            continue                                 # firmware just deprecated: do not hand out
        allowed, wait_s = window_status(DB["groups"][d["groupId"]])
        if not allowed and not c["ignoreMaintenanceWindow"]:
            return {"task": None, "nextCheckInSeconds": max(60, min(300, wait_s)), "reason": "OUTSIDE_MAINTENANCE_WINDOW"}
        # The demo is single-threaded, so count-then-assign is safe. Real system: do it in a transaction with
        # SELECT ... FROM campaigns WHERE id = ? FOR UPDATE, otherwise the limit is exceeded (db/test_concurrency.mjs, case 7).
        downloading = sum(1 for x in DB["tasks"].values() if x["campaignId"] == c["id"] and x["status"] == "DOWNLOADING")
        if downloading >= c["maxConcurrentDevices"]:        # concurrent download limit
            return {"task": None, "nextCheckInSeconds": 300, "reason": "NO_SLOT"}
        if d.get("accessNodeId"):                          # ONUs sharing an OLT/PON: OMCI is slow, same failure domain
            busy = sum(1 for x in DB["tasks"].values() if x["status"] in IN_FLIGHT
                       and DB["devices"][x["deviceId"]].get("accessNodeId") == d["accessNodeId"])
            if busy >= c.get("maxPerAccessNode", 8):
                return {"task": None, "nextCheckInSeconds": 300, "reason": "ACCESS_NODE_BUSY"}
        t["attemptCount"] += 1
        t["startedAt"] = t["startedAt"] or iso()
        set_status(t, "DOWNLOADING", None)
        t["deadlineAt"] = iso(now() + timedelta(minutes=DEADLINE_MIN["DOWNLOADING"]))
        return {"task": _task_view(t), "nextCheckInSeconds": 60}
    return {"task": None, "nextCheckInSeconds": 300}


def _mark_success(t: dict, d: dict) -> None:
    set_status(t, "SUCCESS", None)
    for h in DB["history"]:
        if h["deviceId"] == d["id"] and h["removedAt"] is None:
            h["removedAt"] = iso()                          # close the old row and open the new one in one step (one transaction)
    d["currentFirmwareId"] = t["toFirmwareId"]
    DB["history"].append({"id": len(DB["history"]) + 1, "deviceId": d["id"], "firmwareId": t["toFirmwareId"],
                          "sourceTaskId": t["id"], "installedAt": iso(), "removedAt": None})


def apply_result(t: dict, body: ResultIn) -> dict:
    st = t["status"]
    c = DB["campaigns"][t["campaignId"]]
    if body.attempt != t["attemptCount"]:                       # fencing: reports from an old attempt are rejected
        raise ApiError(409, f"STALE_ATTEMPT: report for attempt {body.attempt}, current attempt is {t['attemptCount']}")
    if body.outcome == "PROGRESS":
        if not body.stage:
            raise ApiError(400, "validation failed", [{"field": "stage", "reason": "required when outcome is PROGRESS"}])
        want_from, want_to = ("DOWNLOADING", "INSTALLING") if body.stage == "INSTALLING" else ("INSTALLING", "VERIFYING")
        if st == want_to or (want_to == "INSTALLING" and st in ("VERIFYING", "SUCCESS")) or (want_to == "VERIFYING" and st == "SUCCESS"):
            return t                                            # duplicate report: no change
        if st != want_from:
            raise ApiError(409, f"invalid state transition {st} -> {want_to}")
        set_status(t, want_to, None)
        t["deadlineAt"] = iso(now() + timedelta(minutes=DEADLINE_MIN[want_to]))
    elif body.outcome == "SUCCESS":
        if not body.reportedVersion:
            raise ApiError(400, "validation failed", [{"field": "reportedVersion", "reason": "required when outcome is SUCCESS"}])
        to_ver = DB["firmware"][t["toFirmwareId"]]["versionNo"]
        if body.reportedVersion != to_ver:
            raise ApiError(400, "validation failed", [{"field": "reportedVersion", "reason": f"must equal target version {to_ver}"}])
        if st == "SUCCESS":
            return t
        if st not in ("VERIFYING", "TIMEOUT"):                  # TIMEOUT -> SUCCESS: a late report is still reconciled
            raise ApiError(409, f"invalid state transition {st} -> SUCCESS")
        if body.health:
            h = body.health
            bad = [k for k in ("bootOk", "uplinkUp", "mgmtReachable", "configMigrated", "servicesUp") if not getattr(h, k)]
            if h.opticalRxDbm is not None and not (-28 <= h.opticalRxDbm <= -8):
                bad.append("opticalRxDbm")
            if bad:                                             # a device may not commit an image that failed the health check
                raise ApiError(400, "validation failed", [{"field": "health", "reason": f"failed checks {bad}: report FAILED "
                                                           "with errorCode HEALTH_CHECK_FAILED (bootloader returns to old bank)"}])
            t["health"] = h.model_dump()
        _mark_success(t, DB["devices"][t["deviceId"]])
    else:  # FAILED
        if not body.errorCode:
            raise ApiError(400, "validation failed", [{"field": "errorCode", "reason": "required when outcome is FAILED"}])
        if st in ("FAILED", "ROLLED_BACK"):
            return t
        if st == "DOWNLOADING":
            if body.errorCode == "NETWORK_LOST" and t["attemptCount"] < MAX_ATTEMPTS:
                wait = BACKOFF_MINUTES[t["attemptCount"] - 1] * BACKOFF_SCALE
                t["nextAttemptAt"] = iso(now() + timedelta(minutes=wait))
                set_status(t, "PENDING", "NETWORK_LOST")          # retry with backoff, keep the device lock
            else:
                set_status(t, "FAILED", "RETRY_EXHAUSTED" if body.errorCode == "NETWORK_LOST" else body.errorCode)
        elif st == "INSTALLING":
            set_status(t, "FAILED", body.errorCode)             # bank not switched yet: old image intact
        elif st == "VERIFYING" or (st == "TIMEOUT" and t["timedOutFrom"] in ("INSTALLING", "VERIFYING")):
            set_status(t, "ROLLED_BACK", body.errorCode)        # bootloader returns to the old bank
        elif st == "TIMEOUT":
            set_status(t, "FAILED", body.errorCode)
        else:
            raise ApiError(409, f"invalid state transition {st} -> FAILED")
    evaluate(c)
    return t


def _device_auth(serial: str, key: Optional[str]) -> dict:
    if key != f"key-{serial}":
        raise ApiError(401, "invalid device key")
    d = next((x for x in DB["devices"].values() if x["serialNo"] == serial), None)
    if not d:
        raise ApiError(404, "device not registered")
    return d


# ---------------------------------------------------------------- Device Agent
@router.post("/api/device-agent/check-in", tags=["Device Agent"], summary="Device check-in: get a task or 'no work' (header X-Device-Key)",
          responses=errs(400, 401, 404, 409))
def check_in(body: CheckInIn, key: Optional[str] = Security(device_key)):
    d = _device_auth(body.serialNo, key)
    if d["model"] != body.model:
        raise ApiError(409, f"model mismatch: registered as {d['model']}")
    return ok(device_checkin(d, body))


@router.post("/api/device-agent/tasks/{taskId}/result", tags=["Device Agent"],
          summary="Device reports progress or result: PROGRESS(INSTALLING|VERIFYING) | SUCCESS | FAILED (idempotent)",
          responses=errs(400, 401, 403, 404, 409))
def task_result(taskId: str, body: ResultIn, serialNo: str = Query(description="Serial number of the calling device (demo; real system takes it from the certificate)", examples=["SN-A-001"]),
                key: Optional[str] = Security(device_key)):
    d = _device_auth(serialNo, key)
    t = DB["tasks"].get(taskId) or _nf("task")
    if t["deviceId"] != d["id"]:
        raise ApiError(403, "task does not belong to this device")
    if t["status"] == "CANCELLED":
        raise ApiError(409, "task was cancelled (campaign aborted)")
    apply_result(t, body)
    return ok({"taskId": t["id"], "status": t["status"], "lockHeld": t["lockHeld"]})



# ---------------------------------------------------------------- Demo helpers
def sweep_timeouts() -> list:
    """Job that runs every minute: tasks past their stage deadline -> TIMEOUT (lock kept), then re-evaluate campaigns."""
    out = []
    for t in DB["tasks"].values():
        if t["status"] in IN_FLIGHT and t["deadlineAt"] and datetime.fromisoformat(t["deadlineAt"]) <= now():
            t["timedOutFrom"] = t["status"]
            set_status(t, "TIMEOUT", "NO_REPORT")
            out.append(t["id"])
    for c in DB["campaigns"].values():
        evaluate(c)
    return out


# Cross-module imports go last so the modules can call each other without circular-import errors.
from .campaigns import evaluate, in_scope  # noqa: E402
