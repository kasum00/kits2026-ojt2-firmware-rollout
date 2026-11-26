"""Shared core: demo parameters, clock, in-memory database + seed data, response envelope, paging.

Owner: Huyen. Part of the Firmware Rollout Platform demo (KITS 2026 OJT2, DASAN, Team 1)."""
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field


# ---------------------------------------------------------------- demo parameters
MIN_SAMPLE = 3                 # minimum finished tasks before auto-pause is evaluated (real system: max(30, 5% of wave))
BACKOFF_MINUTES = [5, 15, 45]  # retry policy for network errors while downloading
BACKOFF_SCALE = 0.0            # 0 = retry immediately for a fast demo; set 1.0 to use the real 5/15/45 minutes
DEADLINE_MIN = {"DOWNLOADING": 30, "INSTALLING": 10, "VERIFYING": 15}   # deadline per stage
DOWNLOAD_DEADLINE_MIN = DEADLINE_MIN["DOWNLOADING"]
URL_TTL_SECONDS = 900          # 15-min signed URL < 30-min download deadline: after a download TIMEOUT the URL is surely dead
MAX_ATTEMPTS = 3
TIMEOUT_GIVEUP_HOURS = 24      # after 24 h of silence the wave gate treats a TIMEOUT as a known bad result (the device lock is still held)
WINDOW_CUTOFF_MIN = 30         # no new tasks in the last 30 min of a maintenance window (one task takes ~6-10 min + margin)
ACTIVE = {"PENDING", "DOWNLOADING", "INSTALLING", "VERIFYING"}   # not yet finished
IN_FLIGHT = {"DOWNLOADING", "INSTALLING", "VERIFYING"}
TERMINAL = {"SUCCESS", "FAILED", "TIMEOUT", "ROLLED_BACK", "CANCELLED"}
SETTLED = {"SUCCESS", "FAILED", "TIMEOUT", "ROLLED_BACK"}           # has a result (TIMEOUT is a bad signal, so it counts)
FAILURES = {"FAILED", "TIMEOUT", "ROLLED_BACK"}
CRITICAL_ERRORS = {"SIGNATURE_INVALID", "MODEL_MISMATCH"}             # critical errors: stop at once, no minimum sample
CLOCK = {"offset": timedelta(0)}
TRUSTED_KEYS = {"dasan-release-2025", "dasan-release-2026"}               # devices trust a set of keys -> keys can be rotated
EXAMPLE_CHECKSUM = "9f2c" + "a" * 60


def demo_sign(key_id: str, checksum: str) -> str:
    """Simulates the build system's digital signature (real system: ECDSA/RSA signature with a key in an HSM, verified by the device
    with the public key in its bootloader). Demo: sha256(keyId|checksum), checkable without a crypto library."""
    return hashlib.sha256(f"{key_id}|{checksum.lower()}".encode()).hexdigest()


def now() -> datetime:
    return datetime.now(timezone.utc) + CLOCK["offset"]


def iso(dt: Optional[datetime] = None) -> str:
    return (dt or now()).isoformat(timespec="seconds")


def vkey(v: str):
    return tuple(int(x) for x in v.split("."))



# ---------------------------------------------------------------- in-memory "database"
DB: dict = {}


def reset_db() -> None:
    DB.clear()
    CLOCK["offset"] = timedelta(0)
    DB.update(users={}, tokens={}, groups={}, devices={}, firmware={}, history=[], campaigns={}, waves={},
              tasks={}, events=[], audit=[], idem={})
    for uid, role, mail in (("u-admin", "ADMIN", "admin"), ("u-dev", "DEVELOPER", "dev"), ("u-qa", "QA", "qa"),
                            ("u-op", "OPERATOR", "op"), ("u-op2", "OPERATOR", "op2")):
        DB["users"][uid] = {"id": uid, "email": mail + "@demo.vn", "name": mail.upper(), "role": role, "password": "demo123", "createdAt": iso()}
    # Operator scope (multi-tenant): op works for all groups, op2 only for ISP Gamma (Tokyo)
    DB["scopes"] = {"u-op": {"g-hanoi", "g-hcm", "g-tokyo", "g-danang"}, "u-op2": {"g-tokyo"}}
    # maintenance* = None means updates are allowed at any time (keeps the main demo flow unblocked)
    DB["groups"] = {"g-hanoi": {"id": "g-hanoi", "name": "Ha Noi", "customerName": "ISP Alpha", "region": "North",
                                "timezone": "Asia/Ho_Chi_Minh", "maintenanceStart": None, "maintenanceEnd": None},
                    "g-hcm": {"id": "g-hcm", "name": "TP HCM", "customerName": "ISP Beta", "region": "South",
                              "timezone": "Asia/Ho_Chi_Minh", "maintenanceStart": None, "maintenanceEnd": None},
                    "g-tokyo": {"id": "g-tokyo", "name": "Tokyo", "customerName": "ISP Gamma", "region": "JP",
                                "timezone": "Asia/Tokyo", "maintenanceStart": "01:00", "maintenanceEnd": "05:00"},
                    "g-danang": {"id": "g-danang", "name": "Da Nang", "customerName": "ISP Delta", "region": "Central",
                                 "timezone": "Asia/Ho_Chi_Minh", "maintenanceStart": None, "maintenanceEnd": None}}
    # baseline firmware currently running on devices
    for fid, model, ver in (("fw-a-300", "MODEL-A", "3.0.0"), ("fw-a-310", "MODEL-A", "3.1.0"), ("fw-a-290", "MODEL-A", "2.9.0"),
                            ("fw-b-200", "MODEL-B", "2.0.0")):
        DB["firmware"][fid] = {"id": fid, "model": model, "versionNo": ver, "releaseNotes": "baseline", "checksum": "0" * 64,
                               "signature": demo_sign("dasan-release-2025", "0" * 64), "signingKeyId": "dasan-release-2025",
                               "securityVersion": 0,
                               "fileUrl": f"https://cdn.demo/fw/{model}-{ver}.bin", "minRequiredVersion": "0.0.0",
                               "status": "APPROVED", "uploadedBy": "u-dev", "approvedBy": "u-qa", "createdAt": iso()}

    def add_device(serial, model, dtype, group, fid, channel="HTTPS_AGENT", access_node=None):
        did = f"d-{serial}"
        DB["devices"][did] = {"id": did, "serialNo": serial, "model": model, "deviceType": dtype, "groupId": group,
                              "mgmtChannel": channel, "accessNodeId": access_node,
                              "currentFirmwareId": fid, "lastCheckInAt": iso()}
        DB["history"].append({"id": len(DB["history"]) + 1, "deviceId": did, "firmwareId": fid, "sourceTaskId": None,
                              "installedAt": iso(), "removedAt": None})

    for i in range(1, 21):  # 20 MODEL-A devices on 3.0.0, split across two groups
        add_device(f"SN-A-{i:03d}", "MODEL-A", "ONT", "g-hanoi" if i <= 10 else "g-hcm", "fw-a-300")
    for i in range(1, 5):   # 4 MODEL-A devices on 3.1.0 in HCMC (second source-version stratum)
        add_device(f"SN-A-31-{i}", "MODEL-A", "ONT", "g-hcm", "fw-a-310")
    for i in range(1, 4):   # 3 MODEL-A devices on 2.9.0 (below minRequiredVersion 3.0.0)
        add_device(f"SN-A-OLD-{i}", "MODEL-A", "ONT", "g-hanoi", "fw-a-290")
    for i in range(1, 6):   # 5 MODEL-B devices (wrong model for MODEL-A firmware)
        add_device(f"SN-B-{i:03d}", "MODEL-B", "ROUTER", "g-hanoi", "fw-b-200")
    for i in range(1, 5):   # 4 MODEL-A devices at a customer that only allows updates 01:00-05:00 Tokyo time
        add_device(f"SN-T-{i:03d}", "MODEL-A", "ONT", "g-tokyo", "fw-a-300")
    for i in range(1, 7):   # 6 ONUs behind an OLT, updated over OMCI: 4 on PON-1, 2 on PON-2 (per-node concurrency limit)
        add_device(f"SN-ONU-{i}", "MODEL-A", "ONU", "g-danang", "fw-a-300", "OMCI_VIA_OLT", f"OLT-DN-1/PON-{1 if i <= 4 else 2}")


reset_db()



# ---------------------------------------------------------------- uniform response envelope
class ApiError(Exception):
    def __init__(self, status: int, message: str, errors: Optional[list] = None):
        self.status, self.message, self.errors = status, message, errors


def ok(data: Any = None, status: int = 200, message: str = "success"):
    return JSONResponse(status_code=status, content={"status": status, "message": message, "data": data})


class Envelope(BaseModel):
    status: int = Field(examples=[200])
    message: str = Field(examples=["success"])
    data: Any = None


class ErrorEnvelope(BaseModel):
    status: int = Field(examples=[409])
    message: str = Field(examples=["invalid state transition"])
    errors: Optional[list] = None


def errs(*codes: int):
    desc = {400: "Invalid data", 401: "Not logged in or authentication failed", 403: "Not allowed or four-eyes violation",
            404: "Not found", 409: "State conflict"}
    return {c: {"model": ErrorEnvelope, "description": desc[c]} for c in codes}



def paginate(items: list, page: int, size: int) -> dict:
    return {"items": items[(page - 1) * size: page * size], "page": page, "pageSize": size, "total": len(items)}



# ---------------------------------------------------------------- Campaigns
def _nf(what: str):
    raise ApiError(404, f"{what} not found")
