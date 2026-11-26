"""Campaigns: waves + device selection, wave gate, auto-pause, concurrency lock, download limit, progress (requirements 3, 4, 9, 10, 11, slides 7-9).

Owner: Hao. Part of the Firmware Rollout Platform demo (KITS 2026 OJT2, DASAN, Team 1)."""
import hashlib
import math
import uuid
from datetime import datetime, timedelta
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Header, Query

from .core import ApiError, CRITICAL_ERRORS, DB, MIN_SAMPLE, SETTLED, TIMEOUT_GIVEUP_HOURS, _nf, errs, iso, now, ok, paginate
from .schemas import CampaignIn
from .security import audit, current_user, require

router = APIRouter()


def locked_devices() -> set:
    """Device is locked by a task (invariant: at most one task with lockHeld = true per device)."""
    return {t["deviceId"] for t in DB["tasks"].values() if t["lockHeld"]}



def in_scope(user: Optional[dict], group_id: str) -> bool:
    """An OPERATOR only sees assigned groups; vendor-side roles (ADMIN, DEVELOPER, QA) are not limited."""
    return not isinstance(user, dict) or user["role"] != "OPERATOR" or group_id in DB["scopes"].get(user["id"], set())


def scoped_campaign(cid: str, user: Optional[dict]) -> dict:
    c = _campaign(cid)
    if not in_scope(user, c["targetGroupId"]):
        _nf("campaign")                                   # 404, not 403: do not reveal another customer's campaign
    return c


def _validate_campaign(body: CampaignIn, user: dict) -> dict:
    pcts = [w.percent for w in body.waves]
    if not pcts or pcts != sorted(set(pcts)) or pcts[-1] != 100:
        raise ApiError(400, "validation failed", [{"field": "waves", "reason": "percent must be strictly increasing and end at 100"}])
    if body.ignoreMaintenanceWindow and (body.campaignType != "ROLLBACK" or user["role"] != "ADMIN" or not body.reason):
        raise ApiError(403, "ignoreMaintenanceWindow requires ADMIN, campaignType ROLLBACK and a reason")
    fw = DB["firmware"].get(body.firmwareId) or _nf("firmware")
    if body.targetGroupId not in DB["groups"] or not in_scope(user, body.targetGroupId):
        _nf("device group")
    if fw["status"] != "APPROVED":
        raise ApiError(409, f"firmware is {fw['status']}, only APPROVED firmware can be deployed")
    if body.campaignType == "ROLLBACK":
        src = DB["firmware"].get(body.rollbackFromFirmwareId or "")
        if not src:
            raise ApiError(400, "validation failed", [{"field": "rollbackFromFirmwareId", "reason": "required for ROLLBACK"}])
        if src["status"] != "DEPRECATED":
            raise ApiError(409, "rollback source firmware must be DEPRECATED first")
        if src["model"] != fw["model"]:
            raise ApiError(400, "validation failed", [{"field": "firmwareId", "reason": "model differs from rollback source"}])
        if fw["securityVersion"] < src["securityVersion"]:     # a device that committed the faulty image refuses downgrades
            raise ApiError(409, "ANTI_ROLLBACK: target securityVersion is lower than the deprecated firmware; "
                                "release a fixed build and run an UPGRADE campaign (roll forward)")
    return fw


@router.post("/api/campaigns", tags=["Campaigns"], summary="Create a campaign (OPERATOR, ADMIN); only previews eligible devices", status_code=201,
          responses=errs(400, 401, 403, 404, 409))
def create_campaign(body: CampaignIn, user=Depends(require("OPERATOR", "ADMIN")),
                    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key",
                                                            description="Same key + same body again -> returns the earlier result, no second campaign")):
    body_hash = hashlib.sha256(body.model_dump_json().encode()).hexdigest()
    if idempotency_key:
        prev = DB["idem"].get((user["id"], idempotency_key))
        if prev:
            if prev["hash"] != body_hash:
                raise ApiError(409, "Idempotency-Key reused with a different body")
            return ok(prev["data"], 201, "created")
    fw = _validate_campaign(body, user)
    eligible, excluded = eligibility(fw, body.targetGroupId, body.campaignType, body.rollbackFromFirmwareId)
    cid = "c-" + uuid.uuid4().hex[:8]
    DB["campaigns"][cid] = {"id": cid, "name": body.name, "firmwareId": fw["id"], "targetGroupId": body.targetGroupId,
                            "campaignType": body.campaignType, "rollbackFromFirmwareId": body.rollbackFromFirmwareId,
                            "status": "DRAFT", "pausedReason": None, "version": 1,
                            "failureThresholdPercent": body.failureThresholdPercent, "maxConcurrentDevices": body.maxConcurrentDevices,
                            "maxPerAccessNode": body.maxPerAccessNode,
                            "ignoreMaintenanceWindow": body.ignoreMaintenanceWindow,
                            "createdBy": user["id"], "scheduledAt": body.scheduledAt, "startedAt": None, "finishedAt": None,
                            "waveSpec": [w.model_dump() for w in body.waves]}
    audit(user["id"], "CAMPAIGN_CREATE", "campaign", cid, {"firmwareId": fw["id"], "group": body.targetGroupId,
                                                            "type": body.campaignType, "reason": body.reason})
    data = {"id": cid, "status": "DRAFT", "campaignType": body.campaignType,
            "eligiblePreview": {"matched": len(eligible), "excluded": excluded}}
    if idempotency_key:
        DB["idem"][(user["id"], idempotency_key)] = {"hash": body_hash, "data": data}
    return ok(data, 201, "created")


def _campaign(cid: str) -> dict:
    return DB["campaigns"].get(cid) or _nf("campaign")


def _tasks(cid: str) -> list:
    return [t for t in DB["tasks"].values() if t["campaignId"] == cid]


def _waves(cid: str) -> list:
    return sorted((w for w in DB["waves"].values() if w["campaignId"] == cid), key=lambda w: w["waveNo"])


def stratified_order(devices: list, campaign_id: str) -> list:
    """Stratified ordering. Each firmware targets ONE model, so the strata are the source version (running firmware) and
    hardware revision. Within a stratum devices are ordered by hash(deviceId + campaignId), then interleaved by relative position:
    every leading slice (1%, 10%...) has roughly the strata mix of the whole set, and the order is stable when recomputed."""
    by_stratum: dict = {}
    for d in devices:
        by_stratum.setdefault((d["currentFirmwareId"], d.get("hwRevision", "")), []).append(d)
    ranked = []
    for model, ds in by_stratum.items():
        ds.sort(key=lambda d: hashlib.sha256((d["id"] + campaign_id).encode()).hexdigest())
        ranked += [((i + 0.5) / len(ds), str(model), d["id"], d) for i, d in enumerate(ds)]
    ranked.sort(key=lambda x: x[:3])
    return [x[3] for x in ranked]


def do_start(c: dict, actor: Optional[str]):
    fw = DB["firmware"][c["firmwareId"]]
    if fw["status"] != "APPROVED":                   # re-check at start: the firmware may have just been deprecated
        raise ApiError(409, f"firmware is {fw['status']}, cannot start")
    eligible, excluded = eligibility(fw, c["targetGroupId"], c["campaignType"], c["rollbackFromFirmwareId"])
    if not eligible:
        raise ApiError(409, "no eligible devices", [{"field": "excluded", "reason": str(excluded)}])
    eligible = stratified_order(eligible, c["id"])
    n, prev, created, skipped = len(eligible), 0, 0, 0
    locked = locked_devices()
    for i, spec in enumerate(c["waveSpec"], start=1):
        wid = f"{c['id']}-w{i}"
        DB["waves"][wid] = {"id": wid, "campaignId": c["id"], "waveNo": i, "percent": spec["percent"],
                            "minSuccessPercent": spec["minSuccessPercent"], "soakMinutes": spec["soakMinutes"],
                            "status": "ACTIVE" if i == 1 else "PLANNED", "startedAt": iso() if i == 1 else None,
                            "soakUntil": None, "finishedAt": None}
        upto = math.ceil(n * spec["percent"] / 100)
        for d in eligible[prev:upto]:
            if d["id"] in locked:                    # equivalent to INSERT ... ON CONFLICT DO NOTHING on the partial unique index
                skipped += 1
                continue
            tid = "t-" + uuid.uuid4().hex[:8]
            DB["tasks"][tid] = {"id": tid, "campaignId": c["id"], "waveId": wid, "deviceId": d["id"],
                                "fromFirmwareId": d["currentFirmwareId"], "toFirmwareId": c["firmwareId"], "status": "PENDING",
                                "lockHeld": True, "hadIncident": False, "timedOutFrom": None,
                                "attemptCount": 0, "errorCode": None, "nextAttemptAt": iso(), "deadlineAt": None,
                                "startedAt": None, "finishedAt": None}
            locked.add(d["id"])
            created += 1
        prev = upto
    c["status"], c["startedAt"], c["pausedReason"] = "RUNNING", iso(), None
    c["version"] += 1
    audit(actor, "CAMPAIGN_START", "campaign", c["id"], {"tasksCreated": created, "skippedBusy": skipped, "excluded": excluded})
    return {"tasksCreated": created, "skippedBusy": skipped}


@router.patch("/api/campaigns/{id}/{action}", tags=["Campaigns"],
           summary="Lifecycle control: start | pause | resume | abort (invalid transitions return 409)",
           responses=errs(400, 401, 403, 404, 409))
def campaign_action(id: str, action: Literal["start", "pause", "resume", "abort"], user=Depends(require("OPERATOR", "ADMIN"))):
    c = scoped_campaign(id, user)
    st = c["status"]
    extra = {}
    if action == "start":
        if st not in ("DRAFT", "SCHEDULED"):
            raise ApiError(409, f"invalid state transition {st} -> RUNNING")
        extra = do_start(c, user["id"])
    elif action == "pause":
        if st != "RUNNING":
            raise ApiError(409, f"invalid state transition {st} -> PAUSED")
        c["status"], c["pausedReason"] = "PAUSED", "MANUAL"
        audit(user["id"], "CAMPAIGN_PAUSE", "campaign", id)
    elif action == "resume":
        if st != "PAUSED":
            raise ApiError(409, f"invalid state transition {st} -> RUNNING")
        if DB["firmware"][c["firmwareId"]]["status"] != "APPROVED":
            raise ApiError(409, "firmware is no longer APPROVED, cannot resume")
        failed_wave = next((w for w in _waves(id) if w["status"] == "FAILED"), None)
        if failed_wave:                              # a failed wave: no further expansion; abort and create a new campaign
            raise ApiError(409, f"wave {failed_wave['waveNo']} failed its success gate; abort and create a new campaign")
        c["status"], c["pausedReason"] = "RUNNING", None
        audit(user["id"], "CAMPAIGN_RESUME", "campaign", id)
        evaluate(c)
    else:
        if st not in ("DRAFT", "SCHEDULED", "RUNNING", "PAUSED"):
            raise ApiError(409, f"invalid state transition {st} -> ABORTED")
        c["status"], c["finishedAt"] = "ABORTED", iso()
        cancelled = 0
        for t in _tasks(id):
            if t["status"] == "PENDING":
                set_status(t, "CANCELLED", None)
                cancelled += 1
        for w in _waves(id):
            if w["status"] in ("PLANNED", "ACTIVE"):
                w["status"] = "CANCELLED"
        audit(user["id"], "CAMPAIGN_ABORT", "campaign", id, {"cancelledTasks": cancelled})
    c["version"] += 1
    return ok({"id": id, "status": c["status"], "pausedReason": c["pausedReason"], **extra})


STATUSES = ("PENDING", "DOWNLOADING", "INSTALLING", "VERIFYING", "SUCCESS", "FAILED", "TIMEOUT", "ROLLED_BACK", "CANCELLED")


def _counts(tasks: list) -> dict:
    out = {s: 0 for s in STATUSES}
    for t in tasks:
        out[t["status"]] += 1
    return out


def _rates(tasks: list) -> dict:
    """Derived from tasks, not stored. Incidents latch (hadIncident): a TIMEOUT later reconciled to SUCCESS still counts as
    an incident, so the failure rate does not oscillate and flip the campaign between paused and running."""
    settled = [t for t in tasks if t["status"] in SETTLED]
    incidents = sum(1 for t in settled if t["hadIncident"])
    success = sum(1 for t in settled if t["status"] == "SUCCESS")
    unresolved = sum(1 for t in tasks if t["lockHeld"])                 # PENDING, in flight, unreconciled TIMEOUT
    return {"finished": len(settled), "unresolved": unresolved, "incidents": incidents,
            "successRatePercent": round(100 * success / len(settled), 1) if settled else None,
            "failureRatePercent": round(100 * incidents / len(settled), 1) if settled else None}


@router.get("/api/campaigns/{id}/progress", tags=["Campaigns"], summary="Progress: task counts by status, rates, current wave (derived from device_tasks)",
         responses=errs(401, 404))
def progress(id: str, user=Depends(current_user)):
    c = scoped_campaign(id, user)
    ts = _tasks(id)
    waves = []
    for w in _waves(id):
        wt = [t for t in ts if t["waveId"] == w["id"]]
        waves.append({"waveNo": w["waveNo"], "percent": w["percent"], "status": w["status"], "soakUntil": w["soakUntil"],
                      "gate": wave_gate(c, w, peek=True) if w["status"] == "ACTIVE" else None,
                      "tasks": len(wt), "counts": _counts(wt), **_rates(wt)})
    cur = next((w["waveNo"] for w in waves if w["status"] == "ACTIVE"), None)
    slots = sum(1 for t in ts if t["status"] == "DOWNLOADING")
    return ok({"campaignId": id, "campaignType": c["campaignType"], "status": c["status"], "pausedReason": c["pausedReason"],
               "currentWave": cur, "failureThresholdPercent": c["failureThresholdPercent"],
               "downloadSlots": {"used": slots, "max": c["maxConcurrentDevices"]},
               "totalTasks": len(ts), "counts": _counts(ts), **_rates(ts), "waves": waves,
               "observability": observability(c, ts)})


def observability(c: dict, ts: list) -> dict:
    """Requirement 11: what the Operator sees on the dashboard and the signals that say stop.
    Every number is derived from device_tasks (not stored), so duplicate or late reports cannot skew it."""
    settled = [t for t in ts if t["status"] in SETTLED]
    overall = _rates(ts)
    errors: dict = {}
    for t in ts:
        if t["hadIncident"] and t["errorCode"]:
            errors[t["errorCode"]] = errors.get(t["errorCode"], 0) + 1
    strata = []
    for fid in sorted({t["fromFirmwareId"] for t in ts}):
        st = [t for t in ts if t["fromFirmwareId"] == fid]
        r = _rates(st)
        strata.append({"fromVersion": DB["firmware"][fid]["versionNo"], "tasks": len(st), **r})
    timeouts = [t for t in ts if t["status"] == "TIMEOUT" and t["lockHeld"]]
    silent = [t for t in timeouts if t["timedOutFrom"] in ("INSTALLING", "VERIFYING")]
    signals = []
    thr = c["failureThresholdPercent"]
    if overall["failureRatePercent"] is not None and overall["failureRatePercent"] >= 0.7 * thr:
        signals.append({"code": "FAILURE_RATE_NEAR_THRESHOLD", "detail": f"{overall['failureRatePercent']}% / threshold {thr}%"})
    for fid, s in zip(sorted({t["fromFirmwareId"] for t in ts}), strata):
        rest = _rates([t for t in ts if t["fromFirmwareId"] != fid])   # compare with the rest, not with the total
        if (s["incidents"] >= 2 and s["failureRatePercent"] is not None and rest["failureRatePercent"] is not None
                and s["failureRatePercent"] >= 2 * max(rest["failureRatePercent"], 1.0)):
            signals.append({"code": "ERRORS_CONCENTRATED",
                            "detail": f"source {s['fromVersion']}: {s['failureRatePercent']}% failures vs {rest['failureRatePercent']}% for the rest"})
    issued = sum(1 for t in ts if t["attemptCount"] > 0)
    if timeouts and 100 * len(timeouts) >= 2 * max(issued, 1):
        signals.append({"code": "TIMEOUT_RISING", "detail": f"{len(timeouts)} unreconciled TIMEOUTs / {issued} tasks handed out"})
    if silent:
        signals.append({"code": "SILENT_AFTER_INSTALL", "detail": f"{len(silent)} devices silent after starting to install (possible boot loop / lost management)"})
    if any(t["errorCode"] in CRITICAL_ERRORS for t in ts):
        signals.append({"code": "CRITICAL_ERROR", "detail": "bad signature or wrong model"})
    return {"settled": len(settled), "issued": issued,
            "topErrors": sorted(({"code": k, "count": v} for k, v in errors.items()), key=lambda x: -x["count"])[:5],
            "byFromVersion": strata, "timeoutsUnresolved": len(timeouts), "silentAfterInstall": len(silent),
            "stopSignals": signals}


@router.get("/api/campaigns/{id}/tasks", tags=["Campaigns"], summary="Per-device results (paged, filter by status)", responses=errs(401, 404))
def campaign_tasks(id: str, status: Optional[str] = None, page: int = Query(1, ge=1), pageSize: int = Query(20, ge=1, le=100),
                   user=Depends(current_user)):
    scoped_campaign(id, user)
    ts = [{**t, "serialNo": DB["devices"][t["deviceId"]]["serialNo"]} for t in _tasks(id) if not status or t["status"] == status]
    return ok(paginate(ts, page, pageSize))



def _pause(c: dict, reason: str, detail: dict) -> None:
    c["status"], c["pausedReason"] = "PAUSED", reason
    c["version"] += 1
    audit(None, "CAMPAIGN_AUTO_PAUSE", "campaign", c["id"], {"reason": reason, **detail})   # actor = SYSTEM


def _unresolved_for_gate(t: dict) -> bool:
    """Task without a known result. A TIMEOUT silent for more than TIMEOUT_GIVEUP_HOURS counts as a bad result for the wave gate
    (still an incident) so one dead device cannot block a campaign; the device lock is STILL held until it checks in."""
    if not t["lockHeld"]:
        return False
    if t["status"] == "TIMEOUT" and t["finishedAt"]:
        return now() - datetime.fromisoformat(t["finishedAt"]) < timedelta(hours=TIMEOUT_GIVEUP_HOURS)
    return True


def wave_gate(c: dict, w: dict, peek: bool = False):
    """Wave gate, 3 outcomes: WAIT (unresolved tasks or soak not over) | PAUSE (enough results but below target) | ADVANCE.
    peek=True: read only (for the dashboard), does not start the soak timer."""
    wt = [t for t in _tasks(c["id"]) if t["waveId"] == w["id"] and t["status"] != "CANCELLED"]
    if not wt:
        return "ADVANCE", {"reason": "EMPTY_WAVE"}
    r = _rates(wt)
    pending = sum(1 for t in wt if _unresolved_for_gate(t))
    if pending:
        return "WAIT", {"reason": "UNRESOLVED_TASKS", "unresolved": pending}
    if r["successRatePercent"] < w["minSuccessPercent"]:
        return "PAUSE", {"reason": "WAVE_SUCCESS_BELOW_TARGET", "successRatePercent": r["successRatePercent"],
                         "minSuccessPercent": w["minSuccessPercent"]}
    if w["soakUntil"] is None:
        if peek:
            return "WAIT", {"reason": "SOAK_NOT_STARTED"}
        w["soakUntil"] = iso(now() + timedelta(minutes=w["soakMinutes"]))
    if now() < datetime.fromisoformat(w["soakUntil"]):
        return "WAIT", {"reason": "SOAKING", "soakUntil": w["soakUntil"]}
    if DB["firmware"][c["firmwareId"]]["status"] != "APPROVED":
        return "PAUSE", {"reason": "FIRMWARE_DEPRECATED"}
    return "ADVANCE", {"successRatePercent": r["successRatePercent"]}


def evaluate(c: dict) -> None:
    """Called after every result, every timeout scan and before handing out a task.
    1) Auto-pause when the campaign failure rate EXCEEDS the threshold (minimum sample reached) or on a critical error.
    2) Wave gate for the ACTIVE wave."""
    if c["status"] != "RUNNING":
        return
    ts = _tasks(c["id"])
    r = _rates(ts)
    critical = [t["id"] for t in ts if t["errorCode"] in CRITICAL_ERRORS]
    if critical:
        _pause(c, "CRITICAL_ERROR", {"tasks": critical[:5]})
        return
    if r["finished"] >= MIN_SAMPLE and 100 * r["incidents"] > c["failureThresholdPercent"] * r["finished"]:   # integer comparison, exact at the threshold
        _pause(c, "AUTO_THRESHOLD", {"failureRatePercent": r["failureRatePercent"], "threshold": c["failureThresholdPercent"],
                                     "finished": r["finished"]})
        return
    while c["status"] == "RUNNING":
        waves = _waves(c["id"])
        cur = next((w for w in waves if w["status"] == "ACTIVE"), None)
        if not cur:
            return
        decision, detail = wave_gate(c, cur)
        if decision == "WAIT":
            return
        cur["finishedAt"] = iso()
        if decision == "PAUSE":
            cur["status"] = "FAILED"
            _pause(c, detail["reason"], {"wave": cur["waveNo"], **detail})
            return
        cur["status"] = "PASSED"
        nxt = next((w for w in waves if w["waveNo"] == cur["waveNo"] + 1), None)
        if nxt:
            nxt["status"], nxt["startedAt"] = "ACTIVE", iso()
            audit(None, "WAVE_ADVANCE", "campaign", c["id"], {"wave": nxt["waveNo"]})
        else:
            c["status"], c["finishedAt"] = "COMPLETED", iso()
            c["version"] += 1
            audit(None, "CAMPAIGN_COMPLETE", "campaign", c["id"])


# Cross-module imports go last so the modules can call each other without circular-import errors.
from .device_agent import set_status  # noqa: E402
from .firmware import eligibility  # noqa: E402
