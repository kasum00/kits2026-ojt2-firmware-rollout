# 7. State machine: device task

Owner: **Nguyễn Đức Lâm** · Slide 8 · Code: `set_status`, `apply_result`, `reconcile_timeout` in [`prototype/rollout/device_agent.py`](../prototype/rollout/device_agent.py)

![State machine: device task](../diagrams/png/13_device_task.png)

## States
The 8 states from the brief — `PENDING`, `DOWNLOADING`, `INSTALLING`, `VERIFYING`, `SUCCESS`, `FAILED`, `TIMEOUT`, `ROLLED_BACK` — plus `CANCELLED` for tasks not yet started when a campaign is aborted.

## Transitions and who triggers them
| From | To | Trigger |
|---|---|---|
| (new) | PENDING | Engine, when the campaign starts (tasks for all waves, device locked) |
| PENDING | DOWNLOADING | Device check-in receives the task |
| DOWNLOADING | INSTALLING | Device reports progress (download + SHA-256 OK) |
| DOWNLOADING | PENDING | Device reports `NETWORK_LOST`; retry after 5 / 15 / 45 min + jitter, max 3 attempts |
| DOWNLOADING | FAILED | Retries exhausted or bad checksum (nothing installed yet) |
| INSTALLING | VERIFYING | Device reports it rebooted into the new bank |
| INSTALLING | FAILED | Flash write failed; the active bank was never switched |
| VERIFYING | SUCCESS | Device reports SUCCESS with a passing health check and the new version |
| VERIFYING | ROLLED_BACK | Health check failed or boot loop: the bootloader returns to the old bank |
| DOWNLOADING / INSTALLING / VERIFYING | TIMEOUT | Engine deadline scan: 30 / 10 / 15 minutes without a report |
| TIMEOUT | SUCCESS / ROLLED_BACK / FAILED | Next check-in reconciles (see below) |
| PENDING | CANCELLED | Operator aborts the campaign |

## Keep the old firmware until verified
The image is written to the standby bank; the device only commits after the health check passes (boot stable ≥ 120 s, uplink up, check-in from the new image works, config migrated, services up, optical power −28…−8 dBm for ONT/ONU). A failed check needs no network: the bootloader falls back by itself.

## TIMEOUT keeps the device lock
TIMEOUT only means the server heard nothing; it does not prove the device stopped. So the lock is kept and the next check-in decides:
| Check-in says | Result |
|---|---|
| `agentState = BUSY` | still working, keep waiting (lock held) |
| new version | SUCCESS |
| `rolledBackFrom` set | ROLLED_BACK |
| old version and IDLE | FAILED |

Releasing the lock at TIMEOUT would let a device in the middle of an install receive another campaign's task — a bug we reproduced in a test and fixed. So that dead devices do not block a whole campaign, the wave gate treats a TIMEOUT silent for more than 24 h as a known bad result, while the lock stays.
