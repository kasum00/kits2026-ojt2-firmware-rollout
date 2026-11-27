# Nguyễn Hương Thảo — data and release

**Area:** ERD, release and approval flow, compatibility rules, permission matrix, audit.

| Task (team plan) | Output in this repo |
|---|---|
| ERD (PK/FK, cardinality) + the 5 design questions | `diagrams/source/erd_and_schema.drawio`, `docs/03_erd_data_model.md`, `db/schema.sql` |
| Sequence: release & approval + compatibility rules | `diagrams/source/seq_release_approval.drawio`, `docs/04_release_and_approval.md` |
| Permission matrix, four-eyes approval, audit log design | `docs/13_roles_and_audit.md` |
| Prototype: roles, login, audit, firmware, compatibility | `prototype/rollout/security.py`, `prototype/rollout/firmware.py`, `prototype/tests/test_firmware_rbac.py` |

## Lessons learned
- Rules that must always hold (four-eyes, firmware matches the model) belong in the database, not only in the application.
- SHA-256 proves integrity, not origin: a signature is needed to know who produced an image.
