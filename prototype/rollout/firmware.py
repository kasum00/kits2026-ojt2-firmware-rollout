"""Firmware release, four-eyes approval, deprecation and compatibility rules (requirements 1, 2, slide 6).

Owner: Thao. Part of the Firmware Rollout Platform demo (KITS 2026 OJT2, DASAN, Team 1)."""
import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, Query

from .core import ApiError, DB, TRUSTED_KEYS, _nf, demo_sign, errs, iso, ok, paginate, vkey
from .schemas import FirmwareIn
from .security import audit, current_user, require

router = APIRouter()


# ---------------------------------------------------------------- Firmware
@router.post("/api/firmware", tags=["Firmware"], summary="Upload firmware metadata (DEVELOPER, ADMIN)", status_code=201,
          responses=errs(400, 401, 403, 409))
def upload_firmware(body: FirmwareIn, user=Depends(require("DEVELOPER", "ADMIN"))):
    if any(f["model"] == body.model and f["versionNo"] == body.versionNo for f in DB["firmware"].values()):
        raise ApiError(409, f"{body.model} {body.versionNo} already exists")
    if vkey(body.minRequiredVersion) > vkey(body.versionNo):
        raise ApiError(400, "validation failed", [{"field": "minRequiredVersion", "reason": "must not be greater than versionNo"}])
    if body.signingKeyId not in TRUSTED_KEYS:
        raise ApiError(400, "validation failed", [{"field": "signingKeyId", "reason": "UNTRUSTED_SIGNING_KEY"}])
    if body.signature.lower() != demo_sign(body.signingKeyId, body.checksum):     # SHA-256 only proves integrity; the signature proves origin
        raise ApiError(400, "validation failed", [{"field": "signature", "reason": "SIGNATURE_INVALID"}])
    same_model = [f for f in DB["firmware"].values() if f["model"] == body.model]
    max_sv = max((f["securityVersion"] for f in same_model if vkey(f["versionNo"]) < vkey(body.versionNo)), default=0)
    if body.securityVersion < max_sv:
        raise ApiError(400, "validation failed", [{"field": "securityVersion", "reason": f"must be >= {max_sv} (an older version already has it)"}])
    fid = "fw-" + uuid.uuid4().hex[:8]
    f = {"id": fid, **body.model_dump(), "status": "UPLOADED", "uploadedBy": user["id"], "approvedBy": None, "createdAt": iso()}
    DB["firmware"][fid] = f
    audit(user["id"], "FIRMWARE_UPLOAD", "firmware", fid, {"model": f["model"], "versionNo": f["versionNo"]})
    return ok(f, 201, "created")


@router.patch("/api/firmware/{id}/approve", tags=["Firmware"], summary="Approve firmware (QA, ADMIN; never the uploader)",
           responses=errs(401, 403, 404, 409))
def approve_firmware(id: str, user=Depends(require("QA", "ADMIN"))):
    f = DB["firmware"].get(id) or _nf("firmware")
    if f["uploadedBy"] == user["id"]:
        raise ApiError(403, "four-eyes: the uploader cannot approve their own firmware")
    if f["status"] != "UPLOADED":
        raise ApiError(409, f"invalid state transition {f['status']} -> APPROVED")
    f["status"], f["approvedBy"] = "APPROVED", user["id"]
    audit(user["id"], "FIRMWARE_APPROVE", "firmware", id)
    return ok(f)


@router.patch("/api/firmware/{id}/deprecate", tags=["Firmware"],
           summary="Deprecate faulty firmware (ADMIN): block new tasks, auto-pause campaigns using it, list affected devices",
           responses=errs(401, 403, 404, 409))
def deprecate_firmware(id: str, user=Depends(require("ADMIN"))):
    f = DB["firmware"].get(id) or _nf("firmware")
    if f["status"] == "DEPRECATED":
        raise ApiError(409, "already DEPRECATED")
    f["status"] = "DEPRECATED"
    paused = []
    for c in DB["campaigns"].values():
        if c["firmwareId"] == id and c["status"] in ("RUNNING", "SCHEDULED"):
            c["status"], c["pausedReason"] = "PAUSED", "FIRMWARE_DEPRECATED"
            audit(None, "CAMPAIGN_AUTO_PAUSE", "campaign", c["id"], {"reason": "FIRMWARE_DEPRECATED"})
            paused.append(c["id"])
    # affected devices include those from COMPLETED campaigns (bonus 13)
    affected = sorted(d["id"] for d in DB["devices"].values() if d["currentFirmwareId"] == id)
    audit(user["id"], "FIRMWARE_DEPRECATE", "firmware", id, {"pausedCampaigns": paused, "affectedDevices": len(affected)})
    return ok({**f, "pausedCampaigns": paused, "affectedDevices": {"count": len(affected), "deviceIds": affected[:50]}})


@router.get("/api/firmware", tags=["Firmware"], summary="List firmware (paged, filter by model and status)", responses=errs(401))
def list_firmware(model: Optional[str] = None, status: Optional[Literal["UPLOADED", "APPROVED", "DEPRECATED"]] = None,
                  page: int = Query(1, ge=1), pageSize: int = Query(20, ge=1, le=100), _=Depends(current_user)):
    items = [f for f in DB["firmware"].values() if (not model or f["model"] == model) and (not status or f["status"] == status)]
    return ok(paginate(items, page, pageSize))



def eligibility(fw: dict, group_id: str, campaign_type: str = "UPGRADE", rollback_from: Optional[str] = None):
    """UPGRADE: same model, version >= minRequiredVersion, not already on the target, not busy.
    ROLLBACK: running the faulty version and history shows it ran the target before (a known-safe way back)."""
    ok_devices = []
    excluded = {"MODEL_MISMATCH": 0, "BELOW_MIN_VERSION": 0, "ALREADY_ON_TARGET": 0, "BUSY_IN_OTHER_CAMPAIGN": 0}
    if campaign_type == "ROLLBACK":
        excluded = {"MODEL_MISMATCH": 0, "NOT_ON_DEPRECATED_FIRMWARE": 0, "NO_KNOWN_GOOD_PATH": 0, "BUSY_IN_OTHER_CAMPAIGN": 0}
    busy = locked_devices()
    for d in DB["devices"].values():
        if d["groupId"] != group_id:
            continue
        cur = DB["firmware"][d["currentFirmwareId"]]["versionNo"]
        if d["model"] != fw["model"]:
            excluded["MODEL_MISMATCH"] += 1
        elif campaign_type == "ROLLBACK":
            ran_target = any(h["deviceId"] == d["id"] and h["firmwareId"] == fw["id"] for h in DB["history"])
            if d["currentFirmwareId"] != rollback_from:
                excluded["NOT_ON_DEPRECATED_FIRMWARE"] += 1
            elif not ran_target:
                excluded["NO_KNOWN_GOOD_PATH"] += 1
            elif d["id"] in busy:
                excluded["BUSY_IN_OTHER_CAMPAIGN"] += 1
            else:
                ok_devices.append(d)
        elif vkey(cur) < vkey(fw["minRequiredVersion"]):
            excluded["BELOW_MIN_VERSION"] += 1
        elif vkey(cur) >= vkey(fw["versionNo"]):
            excluded["ALREADY_ON_TARGET"] += 1
        elif d["id"] in busy:
            excluded["BUSY_IN_OTHER_CAMPAIGN"] += 1
        else:
            ok_devices.append(d)
    return ok_devices, excluded


# Cross-module imports go last so the modules can call each other without circular-import errors.
from .campaigns import locked_devices  # noqa: E402
