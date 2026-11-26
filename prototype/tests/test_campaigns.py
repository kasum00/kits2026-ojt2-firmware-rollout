"""Waves, wave gate, auto-pause, concurrency, download limits, observability (requirements 3, 4, 9, 10, 11).

Owner: Hao. Run all tests with: python run_tests.py"""
from tests.helpers import DB, MIN_SAMPLE, approved_fw, c, campaign, checkin, fresh, result, run_device


def test_stratified_first_wave():
    dev, qa, op, adm = fresh()
    fid = approved_fw(dev, qa)
    cid = campaign(op, fid, "g-hcm", waves=[{"percent": 30}, {"percent": 100}])
    c.patch(f"/api/campaigns/{cid}/start", headers=op)
    w1 = [t for t in DB["tasks"].values() if t["waveId"].endswith("-w1")]
    assert {t["fromFirmwareId"] for t in w1} == {"fw-a-300", "fw-a-310"}                 # the first wave contains both source versions


def test_wave_gate_pause_below_success_target():
    """A wave ends with success below minSuccessPercent while the failure rate is under the threshold: it must still stop
    (the 488/500 case scaled down: 4/5 succeed, failure threshold 50%)."""
    dev, qa, op, adm = fresh()
    fid = approved_fw(dev, qa)
    cid = campaign(op, fid, "g-hanoi", waves=[{"percent": 50, "minSuccessPercent": 99}, {"percent": 100}],
                   failureThresholdPercent=50)
    c.patch(f"/api/campaigns/{cid}/start", headers=op)
    wave1 = [DB["devices"][t["deviceId"]]["serialNo"] for t in DB["tasks"].values() if t["waveId"].endswith("-w1")]
    assert len(wave1) == 5
    for i, sn in enumerate(wave1):
        run_device(sn, fail=(i == 0))
        if i < 4:   # unresolved tasks remain: the wave gate must WAIT, no verdict yet
            assert c.get(f"/api/campaigns/{cid}/progress", headers=op).json()["data"]["status"] == "RUNNING"
    p = c.get(f"/api/campaigns/{cid}/progress", headers=op).json()["data"]
    assert p["status"] == "PAUSED" and p["pausedReason"] == "WAVE_SUCCESS_BELOW_TARGET", p
    assert p["failureRatePercent"] == 20.0 and p["waves"][0]["status"] == "FAILED"
    assert c.patch(f"/api/campaigns/{cid}/resume", headers=op).status_code == 409         # must not expand further


def test_soak_blocks_next_wave():
    dev, qa, op, adm = fresh()
    fid = approved_fw(dev, qa)
    cid = campaign(op, fid, "g-hanoi", waves=[{"percent": 20, "soakMinutes": 60}, {"percent": 100}])
    c.patch(f"/api/campaigns/{cid}/start", headers=op)
    p = c.post("/api/demo/simulate", json={"campaignId": cid, "fastForwardSoak": False}, headers=op).json()["data"]["progress"]
    assert p["status"] == "RUNNING" and p["currentWave"] == 1 and p["waves"][0]["gate"][1]["reason"] == "SOAKING", p
    c.post("/api/demo/tick?minutes=61", headers=op)
    assert c.get(f"/api/campaigns/{cid}/progress", headers=op).json()["data"]["currentWave"] == 2


def test_auto_pause_and_deprecate():
    dev, qa, op, adm = fresh()
    fid = approved_fw(dev, qa)
    cid = campaign(op, fid, "g-hcm", waves=[{"percent": 50}, {"percent": 100}], failureThresholdPercent=5)
    c.patch(f"/api/campaigns/{cid}/start", headers=op)
    p = c.post("/api/demo/simulate", json={"campaignId": cid, "failurePercent": 100}, headers=op).json()["data"]["progress"]
    assert p["status"] == "PAUSED" and p["pausedReason"] == "AUTO_THRESHOLD", p
    assert p["counts"]["ROLLED_BACK"] == MIN_SAMPLE                                 # stops as soon as the minimum sample is reached
    assert c.patch(f"/api/campaigns/{cid}/abort", headers=op).status_code == 200
    cid2 = campaign(op, fid, "g-hanoi")
    c.patch(f"/api/campaigns/{cid2}/start", headers=op)
    r = c.patch(f"/api/firmware/{fid}/deprecate", headers=adm).json()["data"]
    assert cid2 in r["pausedCampaigns"]
    assert c.patch(f"/api/campaigns/{cid2}/resume", headers=op).status_code == 409
    assert checkin("SN-A-001")["task"] is None                                            # deprecated firmware: no task


def test_critical_error_pauses_immediately():
    dev, qa, op, adm = fresh()
    fid = approved_fw(dev, qa)
    cid = campaign(op, fid, "g-hanoi")
    c.patch(f"/api/campaigns/{cid}/start", headers=op)
    sn = next(f"SN-A-{i:03d}" for i in range(1, 11) if checkin(f"SN-A-{i:03d}")["task"])
    tid = next(t["id"] for t in DB["tasks"].values() if t["deviceId"] == "d-" + sn)
    result(sn, tid, outcome="FAILED", errorCode="SIGNATURE_INVALID")
    p = c.get(f"/api/campaigns/{cid}/progress", headers=op).json()["data"]
    assert p["status"] == "PAUSED" and p["pausedReason"] == "CRITICAL_ERROR"


def test_two_operators_same_device():
    dev, qa, op, adm = fresh()
    fid = approved_fw(dev, qa)
    c1, c2 = campaign(op, fid, "g-hanoi"), campaign(op, fid, "g-hanoi")
    r1 = c.patch(f"/api/campaigns/{c1}/start", headers=op).json()["data"]
    r2 = c.patch(f"/api/campaigns/{c2}/start", headers=adm)
    assert r1["tasksCreated"] == 10
    assert r2.status_code == 409                                                          # every device is already locked
    owners = [t["deviceId"] for t in DB["tasks"].values() if t["lockHeld"]]
    assert len(owners) == len(set(owners))                                                # invariant: one lock per device


def test_access_node_limit_for_onu_via_olt():
    """ONUs updated over OMCI pushed by the OLT: limit concurrent ONU updates per PON."""
    dev, qa, op, adm = fresh()
    fid = approved_fw(dev, qa)
    cid = campaign(op, fid, "g-danang", maxPerAccessNode=2)
    c.patch(f"/api/campaigns/{cid}/start", headers=op)
    assert checkin("SN-ONU-1")["task"] and checkin("SN-ONU-2")["task"]                    # PON-1: 2/2
    d = checkin("SN-ONU-3")
    assert d["task"] is None and d["reason"] == "ACCESS_NODE_BUSY"
    assert checkin("SN-ONU-5")["task"]                                                    # PON-2 still has room


def test_observability_stop_signals_and_dashboard():
    """Requirement 11: failures concentrated in one source stratum and devices silent after install must show as stop signals."""
    dev, qa, op, adm = fresh()
    fid = approved_fw(dev, qa)
    cid = campaign(op, fid, "g-hcm", failureThresholdPercent=40)
    c.patch(f"/api/campaigns/{cid}/start", headers=op)
    for i in range(11, 15):                                 # 3.0.0: 4 pass
        run_device(f"SN-A-{i:03d}")
    for i in range(1, 5):                                   # 3.1.0: 2 fail, 2 pass
        run_device(f"SN-A-31-{i}", fail=(i <= 2))
    sn = "SN-A-015"
    tid = checkin(sn)["task"]["taskId"]
    result(sn, tid, outcome="PROGRESS", stage="INSTALLING")
    c.post("/api/demo/tick?minutes=11", headers=op)         # silent while installing → TIMEOUT
    o = c.get(f"/api/campaigns/{cid}/progress", headers=op).json()["data"]["observability"]
    codes = {s["code"] for s in o["stopSignals"]}
    assert {"ERRORS_CONCENTRATED", "SILENT_AFTER_INSTALL", "FAILURE_RATE_NEAR_THRESHOLD"} <= codes, o
    assert o["topErrors"][0] == {"code": "BOOT_LOOP", "count": 2}
    by = {s["fromVersion"]: s for s in o["byFromVersion"]}
    assert by["3.1.0"]["incidents"] == 2 and by["3.0.0"]["incidents"] == 1
    r = c.get(f"/api/demo/dashboard?campaignId={cid}")
    assert r.status_code == 200 and "Stop signals" in r.text and "ERRORS_CONCENTRATED" in r.text
