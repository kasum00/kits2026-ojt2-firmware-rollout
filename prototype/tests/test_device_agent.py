"""Device task lifecycle: idempotency, timeouts, reconcile, health check, rollback, maintenance windows (requirements 5, 6, 8, 13, 14).

Owner: Lam. Run all tests with: python run_tests.py"""
from tests.helpers import DB, approved_fw, c, campaign, checkin, fresh, result, window_status


def test_idempotency_key():
    dev, qa, op, adm = fresh()
    fid = approved_fw(dev, qa)
    body = {"name": "t", "firmwareId": fid, "targetGroupId": "g-hanoi", "waves": [{"percent": 100}]}
    h = {**op, "Idempotency-Key": "k-1"}
    a = c.post("/api/campaigns", json=body, headers=h).json()["data"]["id"]
    b = c.post("/api/campaigns", json=body, headers=h).json()["data"]["id"]
    assert a == b and len(DB["campaigns"]) == 1
    assert c.post("/api/campaigns", json={**body, "name": "khac"}, headers=h).status_code == 409


def test_timeout_keeps_device_lock():
    """Bug found in review: TIMEOUT used to release the lock, so a device mid-install could get a second task."""
    dev, qa, op, adm = fresh()
    fid = approved_fw(dev, qa)
    c1 = campaign(op, fid, "g-hcm")
    c.patch(f"/api/campaigns/{c1}/start", headers=op)
    sn = "SN-A-011"
    tid = checkin(sn)["task"]["taskId"]
    assert result(sn, tid, outcome="PROGRESS", stage="INSTALLING").status_code == 200
    r = c.post("/api/demo/tick?minutes=11", headers=op).json()["data"]                    # INSTALLING for more than 10 min
    assert tid in r["timedOut"]
    t = DB["tasks"][tid]; assert t["status"] == "TIMEOUT" and t["lockHeld"]
    assert c.patch(f"/api/campaigns/{c1}/abort", headers=op).status_code == 200           # other PENDING tasks cancelled, locks released
    fid2 = approved_fw(dev, qa, "3.3.0")
    r = c.post("/api/campaigns", json={"name": "B", "firmwareId": fid2, "targetGroupId": "g-hcm",
                                       "waves": [{"percent": 100}]}, headers=op).json()["data"]
    assert r["eligiblePreview"]["excluded"]["BUSY_IN_OTHER_CAMPAIGN"] == 1                 # the TIMEOUT device is still locked
    c2 = r["id"]
    assert c.patch(f"/api/campaigns/{c2}/start", headers=op).json()["data"]["tasksCreated"] == 13
    assert not [x for x in DB["tasks"].values() if x["deviceId"] == "d-" + sn and x["campaignId"] == c2]
    d = checkin(sn, agentState="BUSY")                                                    # still installing: keep the lock
    assert d["task"] is None and d["reason"] == "RECONCILING_PREVIOUS_TASK" and t["lockHeld"]
    checkin(sn, version="3.2.0")                                                          # check-in reports the new version: late SUCCESS
    assert t["status"] == "SUCCESS" and not t["lockHeld"] and t["hadIncident"]           # the incident is latched
    assert DB["devices"]["d-" + sn]["currentFirmwareId"] == fid


def test_timeout_reconcile_rollback_and_failed():
    dev, qa, op, adm = fresh()
    fid = approved_fw(dev, qa)
    cid = campaign(op, fid, "g-hcm")
    c.patch(f"/api/campaigns/{cid}/start", headers=op)
    a, b = "SN-A-012", "SN-A-013"
    ta = checkin(a)["task"]["taskId"]; tb = checkin(b)["task"]["taskId"]
    result(a, ta, outcome="PROGRESS", stage="INSTALLING"); result(a, ta, outcome="PROGRESS", stage="VERIFYING")
    c.post("/api/demo/tick?minutes=31", headers=op)
    checkin(a, version="3.0.0", rolledBackFrom="3.2.0")                                  # bootloader went back to the old image
    checkin(b, version="3.0.0")                                                           # download unfinished, still on the old version
    assert DB["tasks"][ta]["status"] == "ROLLED_BACK" and not DB["tasks"][ta]["lockHeld"]
    assert DB["tasks"][tb]["status"] == "FAILED" and not DB["tasks"][tb]["lockHeld"]


def test_health_check_gates_success():
    dev, qa, op, adm = fresh()
    fid = approved_fw(dev, qa)
    cid = campaign(op, fid, "g-hanoi")
    c.patch(f"/api/campaigns/{cid}/start", headers=op)
    sn = next(f"SN-A-{i:03d}" for i in range(1, 11) if checkin(f"SN-A-{i:03d}")["task"])
    tid = next(t["id"] for t in DB["tasks"].values() if t["deviceId"] == "d-" + sn)
    result(sn, tid, outcome="PROGRESS", stage="INSTALLING"); result(sn, tid, outcome="PROGRESS", stage="VERIFYING")
    bad = {"bootOk": True, "uplinkUp": True, "mgmtReachable": True, "configMigrated": True, "opticalRxDbm": -31.5}
    r = result(sn, tid, outcome="SUCCESS", reportedVersion="3.2.0", health=bad)
    assert r.status_code == 400 and "opticalRxDbm" in r.text                              # must not commit
    assert result(sn, tid, outcome="FAILED", errorCode="HEALTH_CHECK_FAILED").json()["data"]["status"] == "ROLLED_BACK"


def test_emergency_rollback_after_completion():
    dev, qa, op, adm = fresh()
    fid = approved_fw(dev, qa)
    cid = campaign(op, fid, "g-hanoi")
    c.patch(f"/api/campaigns/{cid}/start", headers=op)
    assert c.post("/api/demo/simulate", json={"campaignId": cid}, headers=op).json()["data"]["progress"]["status"] == "COMPLETED"
    body = {"name": "rb", "campaignType": "ROLLBACK", "firmwareId": "fw-a-300", "rollbackFromFirmwareId": fid,
            "targetGroupId": "g-hanoi", "waves": [{"percent": 20}, {"percent": 100}]}
    assert c.post("/api/campaigns", json=body, headers=op).status_code == 409             # no rollback before the firmware is deprecated
    r = c.patch(f"/api/firmware/{fid}/deprecate", headers=adm).json()["data"]
    assert r["affectedDevices"]["count"] == 10                                            # includes the COMPLETED campaign
    assert c.post("/api/campaigns", json={**body, "ignoreMaintenanceWindow": True}, headers=op).status_code == 403
    r = c.post("/api/campaigns", json=body, headers=op).json()["data"]
    assert r["eligiblePreview"]["matched"] == 10
    c.patch(f"/api/campaigns/{r['id']}/start", headers=op)
    p = c.post("/api/demo/simulate", json={"campaignId": r["id"]}, headers=op).json()["data"]["progress"]
    assert p["status"] == "COMPLETED", p
    assert all(d["currentFirmwareId"] == "fw-a-300" for d in DB["devices"].values() if d["groupId"] == "g-hanoi" and d["model"] == "MODEL-A" and not d["serialNo"].startswith("SN-A-OLD"))
    assert len(c.get("/api/devices/d-SN-A-001/history", headers=op).json()["data"]) == 3


def test_maintenance_window_timezone():
    dev, qa, op, adm = fresh()
    fid = approved_fw(dev, qa)
    cid = campaign(op, fid, "g-tokyo")
    c.patch(f"/api/campaigns/{cid}/start", headers=op)
    c.post("/api/demo/clock?at=2026-11-30T05:00:00%2B00:00", headers=op)                 # 14:00 Tokyo
    d = checkin("SN-T-001")
    assert d["task"] is None and d["reason"] == "OUTSIDE_MAINTENANCE_WINDOW"
    c.post("/api/demo/clock?at=2026-11-30T19:45:00%2B00:00", headers=op)                 # 04:45 Tokyo: last 15 minutes
    assert checkin("SN-T-001")["task"] is None
    c.post("/api/demo/clock?at=2026-11-30T16:30:00%2B00:00", headers=op)                 # 01:30 Tokyo
    assert checkin("SN-T-001")["task"] is not None
    g = {"maintenanceStart": "22:00", "maintenanceEnd": "04:00", "timezone": "Asia/Ho_Chi_Minh"}   # window across midnight
    from datetime import datetime
    assert window_status(g, datetime.fromisoformat("2026-11-30T16:00:00+00:00"))[0]       # 23:00 VN
    assert window_status(g, datetime.fromisoformat("2026-11-30T19:00:00+00:00"))[0]       # 02:00 VN
    assert not window_status(g, datetime.fromisoformat("2026-11-30T05:00:00+00:00"))[0]   # 12:00 VN
