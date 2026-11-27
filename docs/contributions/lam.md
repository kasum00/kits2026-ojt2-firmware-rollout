# Nguyễn Đức Lâm — device side

**Area:** check-in (pull), device task state machine, idempotency, device authentication, failure handling and rollback.

| Task (team plan) | Output in this repo |
|---|---|
| Sequence: check-in & update + push/pull reasoning | `diagrams/source/seq_device_checkin.drawio`, `docs/06_device_checkin_push_pull.md` |
| State machine: device task (timeouts, retries, rollback) | `diagrams/source/state_device_task.drawio`, `docs/07_device_task_state_machine.md` |
| Failure & rollback table, retry policy, emergency rollback | `diagrams/source/seq_emergency_rollback.drawio`, `docs/09_failure_handling.md` |
| Idempotency + device authentication | `docs/10_idempotency_and_device_auth.md` |
| Prototype: device agent endpoints | `prototype/rollout/device_agent.py`, `prototype/tests/test_device_agent.py` |

## Lessons learned
- Devices are unreliable systems: every step needs a deadline, idempotency and a way back.
- TIMEOUT only means "we heard nothing"; releasing the lock at that point caused a real bug, which we reproduced in a test and fixed.
