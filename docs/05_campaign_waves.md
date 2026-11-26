# 5. Flow 2: starting a campaign and selecting devices per wave

Owner: **Bùi Công Hào** · Slide 7 (left) · Code: `create_campaign`, `do_start`, `stratified_order`, `wave_gate` in [`prototype/rollout/campaigns.py`](../prototype/rollout/campaigns.py)

![Sequence: start campaign](../diagrams/png/10_Start_campaign.png)

## Steps
1. Operator `POST /api/campaigns`: firmware, target group, wave plan, `failureThresholdPercent`, `maxConcurrentDevices`. The campaign is created in `DRAFT` with an `eligiblePreview` (matched devices and excluded ones with reasons).
2. Operator `PATCH /campaigns/{id}/start`: compare-and-set on status and version (`DRAFT → RUNNING`), so two clicks give one success; the second gets 409.
3. The Engine re-checks compatibility, selects eligible devices and stratifies them.
4. It creates the tasks for **all** waves at once, each holding the device lock (`INSERT … ON CONFLICT DO NOTHING` on the one-lock-per-device index). Devices already locked by another campaign are skipped and reported as `skippedBusy`.
5. Wave 1 becomes `ACTIVE`; devices receive their tasks at their next check-in.

## How devices are chosen for each wave
- All devices in a campaign share the model (a firmware targets one model), so the meaningful **strata** are the source version (e.g. 3.0.0 vs 3.1.0) and the hardware revision.
- Inside each stratum, devices are ordered by `hash(deviceId + campaignId)` and the strata are interleaved. The 1% wave therefore represents every stratum, and the order is stable when recomputed.
- Waves are **cumulative** slices: 1% → 10% → 50% → 100%.

## When does the next wave start? (the wave gate)
| Decision | When |
|---|---|
| `WAIT` | tasks of the wave are still unresolved, or the soak time has not elapsed |
| `PAUSE` | the wave has its results but the success rate is below `minSuccessPercent` (default 98%), or the firmware was deprecated → wave `FAILED`, campaign `PAUSED` |
| `ADVANCE` | all results in, success ≥ target, soak elapsed → next wave `ACTIVE`, or campaign `COMPLETED` after the last wave |

Example: 488 of 500 succeeded = 97.6% < 98% → PAUSE, even though the 2.4% failure rate is under a 3% threshold.
Default soak: 60 / 60 / 30 minutes after the 1%, 10% and 50% waves.
