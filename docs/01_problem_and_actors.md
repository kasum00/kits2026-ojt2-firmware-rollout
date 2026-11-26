# 1. Problem, scope and actors

Owner: **Vũ Thu Huyền** · Slides 1–3

## The real problem
- ISPs operate tens of thousands of network devices: switches in racks, routers at businesses, ONT/ONU at customers' homes.
- Firmware updates are still manual: an engineer uploads the image to each device and tracks progress in Excel.
- Nobody can quickly tell how many devices are already on the new version.
- One bad image pushed to everyone at once can take thousands of homes offline.

## Goals
1. Roll out in waves: 1% → 10% → 50% → 100%, widening only when the previous wave is healthy.
2. Pause automatically when the failure rate crosses a threshold, and alert the Operator.
3. Keep the old image on the device until the new one is verified.
4. Know where every device stands, and who did what (audit trail).

## Out of scope
Writing real firmware or a bootloader · a detailed web UI · billing · telecom network optimisation · a production implementation (this is a design exercise; the prototype only demonstrates the rules).

## Assumptions
| Item | Value |
|---|---|
| Fleet | 100,000 devices, ~20 models, 30 ISP customers |
| Check-in | every 5 minutes, devices only connect outbound |
| Firmware size | ~50 MB; a campaign targets 10,000–50,000 devices |
| Device storage | two banks (A/B); the bootloader falls back to the old image on its own |
| Customers | each may set a maintenance window in its own time zone |

The most important assumption is the A/B bank with bootloader fallback: without it, no promise to keep the old image can be kept on the device side.

## Actors
| Actor | Needs |
|---|---|
| Developer | Uploads firmware metadata and file reference, views results |
| QA | Approves firmware, but never an image they uploaded (four-eyes) |
| Operator | Creates, starts, pauses and aborts campaigns; receives alerts |
| Admin | Full control, deprecates bad firmware, reads the audit log |
| Device (system) | Checks in, downloads, installs, reports |
| Campaign Engine (system) | Picks waves, evaluates failures and timeouts, auto-pauses |

Automated actors are audited too: the actor is recorded as `SYSTEM` (or the device id).

## Team glossary
| Term | Meaning |
|---|---|
| Campaign | A rollout of one firmware to a selected set of devices |
| Wave | A slice of the campaign by cumulative percentage (1%, 10%, …) |
| Task | The update job for one device inside one campaign |
| Check-in | The device periodically asks the server "any work for me?" |
| Rollback | Return to the previous firmware |
| Four-eyes | The uploader and the approver must be different people |
| Soak | Observation time after a wave before the next one opens |
| Idempotent | Repeating a request does not change the result |
