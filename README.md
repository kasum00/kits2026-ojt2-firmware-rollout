# Firmware Rollout Platform – System Design

**2026 KITS Hanoi · OJT2 · SW Developer Track · DASAN Vietnam · Team 1**
Vũ Thu Huyền (lead) · Nguyễn Hương Thảo · Nguyễn Đức Lâm · Bùi Công Hào

A platform that rolls out firmware updates safely, wave by wave (1% → 10% → 50% → 100%), to 100,000 switches, routers and ONT/ONU devices, pauses automatically when failures cross a threshold, keeps the old image until the new one is verified, and records who did what.

## Deliverables
| What | Where |
|---|---|
| Presentation (16 slides, English, speaker notes) | [`slides/`](slides) |
| Diagram sources (draw.io) — one file per owner + merged file | [`diagrams/source/`](diagrams/source), [`diagrams/all_diagrams.drawio`](diagrams/all_diagrams.drawio) |
| Diagram images | [`diagrams/png/`](diagrams/png), [`diagrams/svg/`](diagrams/svg) |
| AI prompt log + LLM feature (option B) | [`ai/`](ai) |
| Design write-ups, one per topic | [`docs/`](docs) |
| PostgreSQL schema matching the ERD | [`db/schema.sql`](db/schema.sql) |
| Capacity calculations | [`scripts/scale.py`](scripts/scale.py) |
| Runnable API prototype with Swagger UI (bonus 15) | [`prototype/`](prototype) |

## Design documents
| # | Topic | Slide | Owner |
|---|---|---|---|
| 01 | [Problem, scope, actors, glossary](docs/01_problem_and_actors.md) | 1–3 | Huyền |
| 02 | [Architecture overview](docs/02_architecture.md) | 5 | Huyền |
| 03 | [Domain model / ERD](docs/03_erd_data_model.md) | 4 | Thảo |
| 04 | [Flow 1: release and approval](docs/04_release_and_approval.md) | 6 | Thảo |
| 05 | [Flow 2: starting a campaign, waves](docs/05_campaign_waves.md) | 7 | Hào |
| 06 | [Device check-in and update, push vs pull](docs/06_device_checkin_push_pull.md) | 5, 7 | Lâm |
| 07 | [State machine: device task](docs/07_device_task_state_machine.md) | 8 | Lâm |
| 08 | [State machine: campaign, auto-pause](docs/08_campaign_state_and_auto_pause.md) | 8, 9 | Hào |
| 09 | [Failure handling and rollback](docs/09_failure_handling.md) | 9 | Lâm |
| 10 | [Idempotency and device authentication](docs/10_idempotency_and_device_auth.md) | 9, 11 | Lâm |
| 11 | [Concurrency, download limits, observability](docs/11_concurrency_and_observability.md) | 7, 9 | Hào |
| 12 | [Scale and capacity](docs/12_scale_and_capacity.md) | 10 | Hào |
| 13 | [Security, roles and audit](docs/13_roles_and_audit.md) | 11 | Thảo |
| 14 | [API outline](docs/14_api_outline.md) | 12 | Huyền |
| 15 | [AI feature: campaign risk assessment](docs/15_ai_feature.md) | 13 | Huyền |
| 16 | [Trade-offs and MVP roadmap](docs/16_tradeoffs_and_mvp.md) | 14 | Huyền |

## Run the prototype
Python 3.10+. Windows: double-click `prototype/run_demo.bat`. macOS/Linux:
```
cd prototype
./run_demo.sh
```
Swagger UI opens at http://127.0.0.1:8000/docs (accounts `admin` / `dev` / `qa` / `op` `@demo.vn`, password `demo123`).
Tests: `python prototype/run_tests.py` → `ALL OK (17 scenarios)`. Details: [`prototype/README.md`](prototype/README.md).

## Team and contributions
| Member | Area | Details |
|---|---|---|
| Vũ Thu Huyền | Team lead: architecture, API outline, AI feature, slides, consistency review | [contributions/huyen.md](docs/contributions/huyen.md) |
| Nguyễn Hương Thảo | Data and release: ERD, release & approval, compatibility, roles, audit | [contributions/thao.md](docs/contributions/thao.md) |
| Nguyễn Đức Lâm | Device side: check-in (pull), task state machine, idempotency, failures and rollback | [contributions/lam.md](docs/contributions/lam.md) |
| Bùi Công Hào | Campaign engine: waves, auto-pause, concurrency, download limits, capacity | [contributions/hao.md](docs/contributions/hao.md) |

Commit history shows who wrote what: each member committed their own documents, diagrams and prototype modules.

## Diagram files by owner
| Diagram (brief, Step 2) | Source | Owner |
|---|---|---|
| ERD + relational schema | `diagrams/source/erd_and_schema.drawio` | Thảo |
| Component / architecture | `diagrams/source/component.drawio` | Huyền |
| Sequence: release & approval | `diagrams/source/seq_release_approval.drawio` | Thảo |
| Sequence: start a campaign | `diagrams/source/seq_start_campaign.drawio` | Hào |
| Sequence: device check-in & update | `diagrams/source/seq_device_checkin.drawio` | Lâm |
| Sequence: emergency rollback | `diagrams/source/seq_emergency_rollback.drawio` | Lâm |
| State machine: device task | `diagrams/source/state_device_task.drawio` | Lâm |
| State machine: campaign + wave | `diagrams/source/state_campaign.drawio` | Hào |

The scenario is a training assumption and does not describe DASAN's real systems.
