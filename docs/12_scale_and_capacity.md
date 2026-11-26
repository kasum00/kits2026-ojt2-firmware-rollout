# 12. Scale and capacity estimate

Owner: **Bùi Công Hào** · Slide 10 · Calculations: [`scripts/scale.py`](../scripts/scale.py) (`python scripts/scale.py`)

Brief: 100,000 devices, ~20 models, 30 ISPs · check-in every 5 min · firmware ~50 MB · campaigns of 10,000–50,000 devices.
Team assumptions: maxConcurrentDevices 500 · 10 Mbps per device · install + reboot + health check 180 s · ~4 updates/year · ~6 state changes per task · peak = 3× average · soak 60/60/30 min.

| Question | Estimate | Reasoning |
|---|---|---|
| Average check-ins | **333 req/s** | 100,000 ÷ 300 s = 28.8 M/day |
| Peak check-ins | ~1,000 req/s; 1,667–10,000 req/s if the whole fleet reconnects in 60–10 s | → jitter and `503 Retry-After` are mandatory |
| Data for one 10% wave (50,000-device campaign) | **250 GB** | 5,000 × 50 MB |
| Peak bandwidth | 5 Gbps | 500 slots × 10 Mbps → CDN |
| Time to finish 50,000 devices | **~10.3 h** continuous, **~13 h** with waves + soak, **~3 nights** if only 01:00–05:00 | one slot = 150 s wait for check-in + 40 s download + 180 s install = 370 s → 1.35 devices/s |
| `device_tasks` growth | **~0.4 M rows/year** (+ ~2.4 M `device_task_events`) | 4 campaigns × 100,000 devices; a few hundred MB — small for PostgreSQL |

Slot time is the most sensitive variable: 10 min per task → ~19 h, 20 min → ~36 h.
Statistics: a clean 1% wave of a 10,000-device campaign (100 devices) only rules out failure rates above ~3%, so the 10% wave and soak are still needed.

## Bottlenecks
1. **Download egress** — 500 × 10 Mbps = 5 Gbps → CDN, `maxConcurrentDevices`.
2. **`lastCheckInAt` writes** — 333 writes/s, thundering herd after an outage → batched writes, skip if updated < 60 s ago, jitter, 503 Retry-After.
3. **One PostgreSQL** — at larger scale, Device API reads through a cache.

## At 10× (1 million devices)
3,333 check-ins/s, 2.5 TB per 10% wave → multi-region CDN, longer check-in interval when idle (15 min) and shorter during a campaign, shard by customer (a campaign never crosses customers, so the shard key is natural).
