#!/usr/bin/env python3
"""Capacity estimate - every assumption lives here so the numbers can be checked. Run: python scale.py

Owner: Hao. Brief: 100,000 devices, ~20 models, 30 ISPs; check-in every 5 min; firmware 50 MB; campaigns of 10,000-50,000 devices.
Extra assumptions made by the team are marked ASSUMPTION.
"""
import math

DEVICES, INTERVAL_S, FW_MB = 100_000, 300, 50
CONC = 500                       # ASSUMPTION: default maxConcurrentDevices
DL_MBPS = 10                     # ASSUMPTION: average download speed per device
PICKUP_S = 150                   # wait for the next check-in: on average half of the 5-min interval
INSTALL_S = 180                  # ASSUMPTION: flash write + reboot + health check
WAVES = [1, 10, 50, 100]         # cumulative %
SOAK_MIN = [60, 60, 30, 0]       # as in the POST /campaigns example
WINDOW_MIN = 4 * 60 - 30         # 01:00-05:00 window, no new tasks in the last 30 min


def line(t=""):
    print(t)


line("== 1. Check-in traffic")
avg = DEVICES / INTERVAL_S
line(f"average           {avg:8.0f} req/s   (100,000 / 300 s)  = {DEVICES * 86400 / INTERVAL_S / 1e6:.1f} million/day")
line(f"daily peak        {avg * 3:8.0f} req/s   ASSUMPTION: uneven phases, factor 3")
line(f"herd in 60 s      {DEVICES / 60:8.0f} req/s   whole fleet reconnects within 60 s after an outage, no jitter")
line(f"herd in 10 s      {DEVICES / 10:8.0f} req/s   worst case -> why jitter + 503 Retry-After are mandatory")
line(f"during a campaign +{CONC / 30:7.1f} req/s   500 updating devices report progress every 30 s")
line("=> Do not store each check-in as a row (10.5 billion rows/year): only update lastCheckInAt, skip if the old value is < 60 s.")

line("\n== 2. Download volume")
for camp in (10_000, 50_000):
    prev = 0
    for pct in WAVES:
        n = camp * pct // 100
        line(f"campaign {camp:>6}: up to {pct:>3}% = {n:>6} devices = {n * FW_MB / 1000:>7.1f} GB "
             f"(this wave alone {(n - prev) * FW_MB / 1000:>7.1f} GB)")
        prev = n
line(f"peak bandwidth = {CONC} x {DL_MBPS} Mbps = {CONC * DL_MBPS / 1000:.1f} Gbps -> CDN + concurrency limit")

line("\n== 3. Time to complete")
slot = PICKUP_S + FW_MB * 8 / DL_MBPS + INSTALL_S
thr = CONC / slot
line(f"one slot = {PICKUP_S} s wait + {FW_MB * 8 / DL_MBPS:.0f} s download + {INSTALL_S} s install/verify = {slot:.0f} s; "
     f"throughput = {CONC}/{slot:.0f} = {thr:.2f} devices/s")


def campaign_time(n_total, slot_s, with_soak=True):
    """Waves run in sequence: wave k+1 opens only after wave k finished and its soak elapsed.
    Each wave takes ceil(n / CONC) rounds of slots (batch model)."""
    total, prev = 0.0, 0
    for pct, soak in zip(WAVES, SOAK_MIN):
        n = math.ceil(n_total * pct / 100) - prev
        prev += n
        total += math.ceil(n / CONC) * slot_s + (soak * 60 if with_soak else 0)
    return total / 3600


for n in (5_000, 10_000, 50_000):
    line(f"{n:>6} devices: continuous, no soak = {n / thr / 3600:5.1f} h | waves + soak = {campaign_time(n, slot):5.1f} h")
line("Sensitivity to slot time (50,000-device campaign, waves + soak):")
for s in (slot, 600, 1200):
    line(f"  slot {s:>4.0f} s -> {campaign_time(50_000, s):5.1f} h")
nights = math.ceil(campaign_time(50_000, slot, with_soak=False) * 60 / WINDOW_MIN)
line(f"Updates only inside 01:00-05:00 ({WINDOW_MIN} min of hand-outs per night): ~{nights} nights for 50,000 devices "
     "(soak can overlap daytime, so this is the lower bound of nights needed to run all slots)")

line("\n== 4. How much does a first wave prove?")
for n in (100, 300, 500, 1000):
    ub = 1 - 0.05 ** (1 / n)
    line(f"0 failures on {n:>4} devices -> the true failure rate can still be {100 * ub:.2f}% (95% upper bound, rule of ~3/n)")
line("=> A 1% wave of a 10,000-device campaign (100 devices) only rules out failure rates > ~3%; soak + a 10% wave are")
line("   needed before widening, and the sample must be stratified by source version / hardware (correlated faults")
line("   do not shrink with a bigger sample).")

line("\n== 5. Data growth per year")
for per_year, targets in ((4, 100_000), (6, 60_000)):
    rows = per_year * targets
    line(f"{per_year} campaigns x {targets}: device_tasks {rows / 1e3:.0f}k (~{rows * 300 / 1e6:.0f} MB), "
         f"device_task_events ~{rows * 6 / 1e6:.1f}M (~{rows * 6 * 150 / 1e6:.0f} MB), history {rows / 1e3:.0f}k")
line("=> Small for PostgreSQL. The fastest-growing table is device_task_events: partition by month, cold storage after 12 months.")

line("\n== 6. x10 scale (1 million devices)")
line(f"check-in {avg * 10:.0f} req/s on average; a 10% wave of a 500,000-device campaign = {50_000 * FW_MB / 1e6:.1f} TB")
line("Bottlenecks in order: (1) download egress -> multi-region CDN; (2) lastCheckInAt writes -> batched writes, "
     "longer interval when idle (15 min), shorter during a campaign; (3) a single PostgreSQL -> Device API reads through a cache, "
     "shard by customer (a campaign never crosses customers, so the shard key is natural).")
