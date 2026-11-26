"""Shared test helpers: API client, logins, firmware/campaign/device shortcuts.

Owner: Huyen."""
from fastapi.testclient import TestClient

import main
from rollout.core import DB, MIN_SAMPLE, demo_sign  # noqa: F401
from rollout.device_agent import window_status  # noqa: F401

c = TestClient(main.app)
FW = {"model": "MODEL-A", "versionNo": "3.2.0", "releaseNotes": "n", "checksum": "a" * 64,
      "fileUrl": "https://cdn.demo/x.bin", "minRequiredVersion": "3.0.0",
      "signingKeyId": "dasan-release-2026", "signature": demo_sign("dasan-release-2026", "a" * 64)}


def login(e):
    r = c.post("/api/auth/login", json={"email": e, "password": "demo123"})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["data"]["token"]}


def fresh():
    c.post("/api/demo/reset")
    return tuple(login(x + "@demo.vn") for x in ("dev", "qa", "op", "admin"))


def approved_fw(dev, qa, version="3.2.0", **extra):
    r = c.post("/api/firmware", json={**FW, "versionNo": version, **extra}, headers=dev)
    assert r.status_code == 201, r.text
    fid = r.json()["data"]["id"]
    assert c.patch(f"/api/firmware/{fid}/approve", headers=qa).status_code == 200
    return fid


def campaign(op, fid, group, waves=None, **kw):
    body = {"name": "t", "firmwareId": fid, "targetGroupId": group,
            "waves": waves or [{"percent": 100}], "failureThresholdPercent": 50, **kw}
    r = c.post("/api/campaigns", json=body, headers=op)
    assert r.status_code == 201, r.text
    return r.json()["data"]["id"]


def checkin(sn, version="3.0.0", **kw):
    h = {"X-Device-Key": "key-" + sn}
    r = c.post("/api/device-agent/check-in", json={"serialNo": sn, "model": "MODEL-A", "currentVersion": version, **kw}, headers=h)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def result(sn, tid, **body):
    h = {"X-Device-Key": "key-" + sn}
    return c.post(f"/api/device-agent/tasks/{tid}/result?serialNo={sn}", json=body, headers=h)


def run_device(sn, fail=False):
    """Walk one device through the task lifecycle: check-in → INSTALLING → VERIFYING → SUCCESS or FAILED(BOOT_LOOP)."""
    task = checkin(sn)["task"]
    tid = task["taskId"]
    result(sn, tid, outcome="PROGRESS", stage="INSTALLING"); result(sn, tid, outcome="PROGRESS", stage="VERIFYING")
    if fail:
        return result(sn, tid, outcome="FAILED", errorCode="BOOT_LOOP")
    return result(sn, tid, outcome="SUCCESS", reportedVersion=task["toVersion"])
