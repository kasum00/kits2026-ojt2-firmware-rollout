"""Roles, four-eyes approval, compatibility/signature rules, operator scope (requirements 1, 2).

Owner: Thao. Run all tests with: python run_tests.py"""
from tests.helpers import FW, approved_fw, c, campaign, checkin, fresh, login, result


def test_signature_and_anti_rollback():
    """The signature proves origin; a security fix cannot be undone by ROLLBACK, you roll forward instead."""
    dev, qa, op, adm = fresh()
    r = c.post("/api/firmware", json={**FW, "signature": "b" * 64}, headers=dev)
    assert r.status_code == 400 and "SIGNATURE_INVALID" in r.text
    r = c.post("/api/firmware", json={**FW, "signingKeyId": "unknown-key"}, headers=dev)
    assert r.status_code == 400 and "UNTRUSTED_SIGNING_KEY" in r.text
    fid = approved_fw(dev, qa, securityVersion=2)                                       # 3.2.0 fixes a vulnerability
    cid = campaign(op, fid, "g-hanoi")
    c.patch(f"/api/campaigns/{cid}/start", headers=op)
    task = checkin("SN-A-001")["task"]
    assert task["signature"] == FW["signature"] and task["securityVersion"] == 2         # the device checks the signature itself
    for st in ("INSTALLING", "VERIFYING"):
        result("SN-A-001", task["taskId"], outcome="PROGRESS", stage=st)
    result("SN-A-001", task["taskId"], outcome="SUCCESS", reportedVersion="3.2.0")
    assert c.post("/api/demo/simulate", json={"campaignId": cid}, headers=op).json()["data"]["progress"]["status"] == "COMPLETED"
    c.patch(f"/api/firmware/{fid}/deprecate", headers=adm)
    rb = {"name": "rb", "campaignType": "ROLLBACK", "firmwareId": "fw-a-300", "rollbackFromFirmwareId": fid,
          "targetGroupId": "g-hanoi", "waves": [{"percent": 100}]}
    r = c.post("/api/campaigns", json=rb, headers=op)
    assert r.status_code == 409 and "ANTI_ROLLBACK" in r.text
    r = c.post("/api/firmware", json={**FW, "versionNo": "3.2.1", "securityVersion": 1}, headers=dev)
    assert r.status_code == 400                                                          # a new release may not lower the counter
    fixed = approved_fw(dev, qa, "3.2.1", securityVersion=2)
    r = c.post("/api/campaigns", json={"name": "roll forward", "firmwareId": fixed, "targetGroupId": "g-hanoi",
                                       "waves": [{"percent": 100}]}, headers=op).json()["data"]
    assert r["eligiblePreview"]["matched"] == 10                                         # devices on the faulty version move forward to 3.2.1


def test_operator_scope_multi_tenant():
    dev, qa, op, adm = fresh()
    op2 = login("op2@demo.vn")                                                           # ISP Gamma only (g-tokyo)
    devs = c.get("/api/devices?pageSize=100", headers=op2).json()["data"]
    assert devs["total"] == 4 and all(d["groupId"] == "g-tokyo" for d in devs["items"])
    fid = approved_fw(dev, qa)
    r = c.post("/api/campaigns", json={"name": "x", "firmwareId": fid, "targetGroupId": "g-hanoi", "waves": [{"percent": 100}]}, headers=op2)
    assert r.status_code == 404                                                          # does not reveal another customer's group
    cid = campaign(op, fid, "g-hanoi")
    assert c.get(f"/api/campaigns/{cid}/progress", headers=op2).status_code == 404
    assert c.patch(f"/api/campaigns/{cid}/start", headers=op2).status_code == 404
    assert c.get("/api/devices/d-SN-A-001/history", headers=op2).status_code == 404
    assert c.get(f"/api/campaigns/{cid}/progress", headers=adm).status_code == 200        # vendor-side roles are not limited
    assert campaign(op2, fid, "g-tokyo")
