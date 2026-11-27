# 6. Device check-in and update (push or pull?)

Owner: **Nguyễn Đức Lâm** · Slides 5 (push/pull) and 7 (right) · Code: [`prototype/rollout/device_agent.py`](../prototype/rollout/device_agent.py)

![Sequence: device check-in and firmware update](../diagrams/png/11_Device_check_in_and_firmware_update.png)

## Mandatory question: push, pull or both?
The server usually cannot open a connection into a customer's network (NAT, firewall). So **pull is the main mechanism**: the device checks in periodically and the task comes back in the response. Push is only a hint.

| Device type | Channel | Mechanism |
|---|---|---|
| ONT, routers behind NAT | HTTPS agent / TR-069 / USP | **Pull**: periodic check-in (like TR-069 Periodic Inform); the task is in the reply |
| Switches on the ISP management network | SSH/NETCONF | Push a "check in now" hint, then the normal pull |
| ONU behind an OLT | OMCI via OLT | The OLT checks in on behalf of its ONUs and pushes the image over OMCI (two images active/committed = A/B); max 8 ONUs per PON at once |

All channels feed **one task state machine**. Worst-case delay = the check-in interval (5 min), reduced to `nextCheckInSeconds = 60` while a device is in a campaign.

Mapping to TR-069 (CWMP): Periodic Inform ≈ check-in · Download RPC with FileType "1 Firmware Upgrade Image" ≈ task · TransferComplete + Inform with the new version ≈ result report.

## Steps
1. Device → `POST /api/device-agent/check-in` with serialNo, model, currentVersion, agentState (mTLS identity).
2. The server first reconciles any old TIMEOUT task of this device (see [07](07_device_task_state_machine.md)).
3. It looks for a PENDING task in the ACTIVE wave and hands it out only if: the firmware is still APPROVED, the device is inside its customer's maintenance window (not in the last 30 min), and a download slot is free. Otherwise `task = null` with a reason.
4. The device downloads with a 15-minute signed URL, checks SHA-256 and the signature, writes the standby bank, reports `PROGRESS/INSTALLING`.
5. It reboots into the new bank, runs the health check, reports `PROGRESS/VERIFYING`, then `SUCCESS` (or `FAILED` + errorCode).
6. The server updates task status, releases the device lock, writes firmware history, audit and outbox **in one transaction**, then re-evaluates the wave gate and auto-pause.

## Maintenance windows (bonus 14)
Each device group has a time zone (IANA name) and an optional window, e.g. 01:00–05:00 Asia/Tokyo; windows may cross midnight. Tasks are handed out only inside the window and never in its last 30 minutes, so an install does not run into business hours.
