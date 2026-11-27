# 4. Flow 1: firmware release and approval

Owner: **Nguyễn Hương Thảo** · Slide 6 · Code: [`prototype/rollout/firmware.py`](../prototype/rollout/firmware.py)

![Sequence: release and approval](../diagrams/png/09_Firmware_release_and_approval.png)

## Steps
1. The Developer uploads metadata (model, versionNo, releaseNotes, checksum, fileUrl, minRequiredVersion, signature, signingKeyId).
2. The server validates: SHA-256 format and match with the stored file, the model exists, `versionNo` is new for that model, the signature verifies against a trusted key. Status = `UPLOADED`, audit written in the same transaction.
3. QA (or Admin) approves. Rules: `approvedBy ≠ uploadedBy` (403, also a DB `CHECK`), only `UPLOADED → APPROVED` (anything else 409), compare-and-set `WHERE status = 'UPLOADED'` so two QAs clicking at once give one success.
4. The firmware is now available for campaigns.

## Compatibility rules
| Rule | Where it is checked |
|---|---|
| Same device model as the firmware | create, start, every task hand-out; composite FK in the DB |
| Current version ≥ `minRequiredVersion` (semver compare) | create (preview `BELOW_MIN_VERSION`), hand-out |
| Never a `DEPRECATED` or not-yet-`APPROVED` image | create (409), start, hand-out; DB trigger on task insert |

## Integrity vs origin
- SHA-256 only proves the file was not corrupted; anyone who can change the file can change the checksum.
- Each image is signed by the build system with a key held in an HSM (not by the uploader). The server checks the signature at upload; the bootloader checks it again before booting (secure boot). `signingKeyId` allows key rotation.

## Anti-downgrade (`securityVersion`)
A security fix bumps `securityVersion`. The device raises its stored counter only **after** committing the new image, so A/B fallback before commit still works; after commit the bootloader refuses older images. Consequence: a ROLLBACK campaign may not target an image below that level (409 `ANTI_ROLLBACK`); the fix is to release a new version and roll forward.
