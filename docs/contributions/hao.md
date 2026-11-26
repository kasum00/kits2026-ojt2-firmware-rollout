# Bùi Công Hào — campaign engine

**Area:** rollout waves, campaign state machine, auto-pause, concurrency, download limits, observability, capacity estimate.

| Task (team plan) | Output in this repo |
|---|---|
| Sequence: start campaign + device selection per wave | `diagrams/source/seq_start_campaign.drawio`, `docs/05_campaign_waves.md` |
| State machine: campaign + auto-pause rules | `diagrams/source/state_campaign.drawio`, `docs/08_campaign_state_and_auto_pause.md` |
| Concurrency, maxConcurrentDevices, observability | `docs/11_concurrency_and_observability.md` |
| Capacity estimate | `docs/12_scale_and_capacity.md`, `scripts/scale.py` |
| Prototype: campaigns, wave gate, dashboard | `prototype/rollout/campaigns.py`, `prototype/rollout/dashboard.py`, `prototype/tests/test_campaigns.py` |

## Lessons learned
- A count-then-act check is not safe under concurrency: the download limit only held once slots were granted under a row lock.
- Estimates need their assumptions written next to them; slot time turned out to be the most sensitive variable.
