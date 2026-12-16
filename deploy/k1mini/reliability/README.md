# v1.3.21 — durable load cycles and capture/weight consistency

Scope: first two reliability fixes approved 2026-12-12. No security service/firewall changes, camera HTTP migration, clock configuration or daemon-supervision changes are included.

## Behavior and invariants

| Invariant | Implementation | Verification |
| --- | --- | --- |
| One stored event per observed load cycle | Durable UUID before sampling; same ID and prepared bytes reused across enqueue retries/restarts | Lost-success and pre-commit timeout tests, real enqueue CLI replay |
| UI success follows confirmed local commit | Read back original metadata/photo hash from outbox before returning success | Post-commit lost-response and incomplete-save tests |
| Restart cannot assume the bin was unloaded | Start in REMOVE BIN; require 3 consecutive valid readings <=1000 g before accepting scans | Controller recovery/invalid-reading tests |
| Prepared data is never discarded to unblock UI | Staging photo/metadata fsynced before prepared marker; reconcile before clearing cycle | Corrupt stage blocks clear; unresolved commit blocks next scan |
| Weight must exceed 1 kg through measurement/capture | 3 readings >1000 g and within identity max, spanning at most 300 g; lock the median. Precheck, camera-time monitor and 3 postchecks use ±300 g against that fixed reference and still enforce both load limits. | Removal/replacement and after-photo change tests |
| No simultaneous display/transaction owners | Nonblocking process flock for screen, cycle lock across record/clear, serial lock within app | Contended cycle lock test; runtime startup check |

The SQLite outbox schema is unchanged. Original metadata and JPEG remain together in one durable row. Staging lives at `~/.local/share/aiscale-edge/weighing/current-cycle/`; do not delete it to clear an error. The screen process lock is `weighing/screen.lock`.

At initial launch/restart/upgrade, REMOVE BIN may appear even if no interrupted transaction exists. Clear the scale to <=1 kg for three polls. Loading also requires three consecutive >1 kg polls; unload/reset requires three <=1 kg polls. At the normal 750 ms polling interval this adds about 1.5–2.25 seconds. A read failure resets the confirmation counts, never counts as empty. Saved weight remains on screen until unloading is confirmed.

If a cycle has durable prepared data but enqueue failed or its result is uncertain, show red SAVE ERROR and inhibit normal rescan. Upon confirmed unload, reconciliation replays exactly that event ID/metadata/photo; failure retains staging and the inhibited state. A later successful recovery can upload the recovered event even if the previous UI did not display success; operators must not manually recreate the record without checking the queue.

Capture monitoring samples every 250 ms when reads succeed, with serial-read timeout 4 seconds. Read failure, any different rounded weight, removal, cancellation or a changed post-capture reading rejects the new record. This preserves the prior exact-reading stability criterion; no new tolerance/calibration is invented. Marginally noisy installations may need an instrument-specific tolerance after measurement and approval.

## Limits

Polling cannot prove physical identity: swapping equal-weight bins or a remove/replace transition wholly between samples may be invisible. Extra occupancy/identity sensors would be required for stronger guarantees. This release detects observable weight changes and inhibits inconsistent records; it does not claim perfect physical association.

Synthetic/fault-injection tests are not power-loss or physical hardware acceptance. Actual load/capture/unload, restart-with-bin, disconnection and long-duration tests remain site checks. No synthetic event is submitted to the cloud.

Corrupt or unreadable cycle state fails closed. A failed durable write is not reported as success. Diagnose disk health/permissions and retain evidence instead of deleting state. SQLite FULL/WAL protects normal commit durability subject to actual storage/power behavior; no storage device guarantees are assumed.

## Deployment and rollback

Deploy to a new release directory preserving device-local credentials, SDK and data. Verify build-source equality before reusing binaries. Run all replay unit tests and `python3 tests/replay/cycle_cli_check.py build/aiscale-edge` in each staged release. The CLI check uses a temporary DB only.

Before switching, back up the current DB via SQLite backup API and device configuration with mode 600 in a mode-700 directory. Stop the old display, switch `current`, launch and verify 1024x600 window, cloud heartbeat and exact source hashes. Do not stop or modify security services.

Rolling back to pre-1.3.21 bypasses cycle safeguards. Only do so with the scale empty and no prepared/unreconciled cycle. Preserve current-cycle and database backups. Do not overwrite the live database with a pre-upgrade copy after new transactions have been created.
