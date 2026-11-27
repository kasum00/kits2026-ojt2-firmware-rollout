# 9. Failure handling and rollback

Owner: **Nguyễn Đức Lâm** (auto-pause rules: Hào, see [08](08_campaign_state_and_auto_pause.md)) · Slide 9

| Situation | Detection | Recovery |
|---|---|---|
| Connection lost while downloading | Device reports `NETWORK_LOST` on reconnect; silent > 30 min → TIMEOUT | Resume with HTTP Range, up to 3 attempts (5 / 15 / 45 min + jitter), then FAILED; the old image is untouched |
| Device stops reporting | Engine scans the 30 / 10 / 15-min stage deadlines every minute | TIMEOUT, device lock kept; the next check-in reconciles → SUCCESS / ROLLED_BACK / FAILED |
| Verification fails | Wrong SHA-256, or failed health check | Bad SHA-256 → FAILED (not installed yet); failed health check → ROLLED_BACK to the old bank |
| Boot loop after update | Bootloader counts ≥ 3 boots without confirmation | Falls back to the old bank, reports ROLLED_BACK + `BOOT_LOOP` at the next check-in |
| Duplicate report | `(taskId, attempt, outcome, stage)` already recorded | Ignored, returns 200; a report from an old attempt → 409 `STALE_ATTEMPT` |
| Firmware found bad (even after the campaign finished) | Admin deprecates it | Running campaigns auto-PAUSE, no new tasks; devices already on it → ROLLBACK campaign in waves |

## Retry policy
- Only transient download errors are retried: at most **3 attempts**, **5, 15 and 45 minutes** apart plus random jitter (so a whole wave does not retry at the same second).
- Rollback only exists after the bank switch (after INSTALLING); a download failure has nothing to roll back.
- A FAILED wave is never resumed to widen the rollout: the Operator aborts and creates a new campaign.

## Emergency rollback after completion (bonus 13)
![Sequence: emergency rollback](../diagrams/png/12_Emergency_rollback.png)

1. Admin `PATCH /api/firmware/{id}/deprecate` → new tasks blocked, running campaigns paused, response lists `affectedDevices` from `device_firmware_history` (also for campaigns already COMPLETED).
2. Operator creates a campaign with `campaignType = ROLLBACK`, `rollbackFromFirmwareId` = the bad image, `firmwareId` = a safe image the devices ran before.
3. It runs in waves like any other campaign, so a bad rollback image cannot hit everyone at once. It may not target an image below the anti-downgrade level (409 `ANTI_ROLLBACK`): then the team releases a fix and rolls forward.
4. Device history shows e.g. 3.0.0 → 3.2.0 → 3.0.0.
