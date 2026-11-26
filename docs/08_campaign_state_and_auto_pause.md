# 8. State machine: campaign, and auto-pause

Owner: **Bùi Công Hào** · Slides 8 (campaign) and 9 (auto-pause) · Code: `campaign_action`, `evaluate` in [`prototype/rollout/campaigns.py`](../prototype/rollout/campaigns.py)

![State machine: campaign](../diagrams/png/14_campaign.png)
![State machine: campaign wave](../diagrams/png/15_campaign_wave.png)

## Campaign states and triggers
| From | To | Trigger |
|---|---|---|
| (new) | DRAFT | Operator creates |
| DRAFT / SCHEDULED | RUNNING | Operator `start` (or the scheduler at `scheduledAt`) |
| RUNNING | PAUSED | Operator `pause` **or SYSTEM**: failure threshold exceeded, wave below target, critical error, firmware deprecated |
| PAUSED | RUNNING | Operator `resume` (firmware still APPROVED, no FAILED wave) |
| RUNNING | COMPLETED | SYSTEM, when the last wave passes its gate |
| DRAFT / SCHEDULED / RUNNING / PAUSED | ABORTED | Operator `abort`; PENDING tasks become CANCELLED |

There is no `COMPLETED → RUNNING`: an emergency rollback is a **new** campaign of type `ROLLBACK`, which keeps the history clean.
Wave states: `PLANNED → ACTIVE → PASSED / FAILED / CANCELLED`.

## Auto-pause (requirement 4)
**Failure rate** = tasks with an incident (FAILED, TIMEOUT, ROLLED_BACK) ÷ tasks with a result — not ÷ all tasks, so the first wave gives an early signal.

**When it is evaluated:** after every result, every timeout scan and before handing out a task, but only once a minimum sample exists: `max(30, 5% of the wave)` results (3 in the demo), so 1 failure out of 3 devices cannot stop a whole campaign.

**Rule:** `100 × incidents > failureThresholdPercent × results` (integer comparison, exact at the threshold) → campaign `PAUSED` with reason `AUTO_THRESHOLD`, audit by `SYSTEM`, alert to the Operator.

| Stop condition | Reason code | Effect |
|---|---|---|
| Failure rate over threshold | `AUTO_THRESHOLD` | PAUSED; Operator confirms the incident and gives a reason to resume; the rate restarts from that point |
| Critical error (bad signature, wrong model) | `CRITICAL_ERROR` | PAUSED immediately, no minimum sample; abort only |
| Wave success below target | `WAVE_SUCCESS_BELOW_TARGET` | wave FAILED, campaign PAUSED; abort and create a new campaign |
| Firmware deprecated | `FIRMWARE_DEPRECATED` | PAUSED, no new tasks |

Incidents are **latched**: a task that timed out and later reconciles to SUCCESS still counts once, so a campaign cannot pause and resume by itself. On pause, tasks already downloading or installing finish; tasks not yet handed out are not handed out.
