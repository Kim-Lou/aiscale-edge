# AIScale Edge reliability through v1.3.30

The durable cycle introduced in v1.3.21 is unchanged. Version 1.3.30 adds local authorization for previously granted identities and specific bilingual operator messages. No outbox migration, new cloud endpoint, camera setting or calibration change is required.

## Behavior and invariants

| Invariant | Implementation | Verification |
| --- | --- | --- |
| One stored event per observed load cycle | Durable UUID before sampling; same ID and prepared bytes reused across enqueue retries/restarts | Lost-success and pre-commit timeout tests, real enqueue CLI replay |
| UI success follows confirmed local commit | Read back original metadata/photo hash from outbox before returning success | Post-commit lost-response and incomplete-save tests |
| Restart cannot assume the bin was unloaded | Start in REMOVE BIN; require 3 consecutive valid readings <=1000 g before accepting scans | Controller recovery/invalid-reading tests |
| Prepared data is never discarded to unblock UI | Staging photo/metadata fsynced before prepared marker; reconcile before clearing cycle | Corrupt stage blocks clear; unresolved commit blocks next scan |
| Weight must exceed 1 kg through measurement/capture | 3 readings >1000 g and within identity max, spanning at most 300 g; lock the median. Precheck, camera-time monitor and 3 postchecks use ±300 g against that fixed reference and still enforce both load limits. | Removal/replacement and after-photo change tests |
| No simultaneous display/transaction owners | Nonblocking process flock for screen, cycle lock across record/clear, serial lock within app | Contended cycle lock test; runtime startup check |
| Known operators can work without Internet | `Weighing.verify` reads the last valid, device-scoped snapshot before any network lock. RFID and QR grants have no time limit. | `rfid_test.py` and `offline_weighing_test.py` cover stalled refresh, restart, long outage, credential change and revocation |
| A delayed lookup cannot start a second weighing | `FieldScreen.weighing_started` checks the current scan generation on the GTK thread before scheduling capture | `field_screen_flow_test.py` covers superseded scans and late cloud replies |
| Upload can stall while the next cycle is saved | SQLite enqueue and cloud upload run independently. A lost receipt leaves the same event pending. | `offline_cli_check.py` uses a temporary SQLite database and loopback receiver |
| Bilingual messages distinguish sensor, load, camera and storage faults | `WeightValidationError.code`, screen translations and recovery state | `cycle_reliability_test.py` and `field_screen_flow_test.py` cover fault mapping, retry and the 300/301 g boundary |

The SQLite outbox schema is unchanged. Original metadata and JPEG remain together in one durable row. Staging lives at `~/.local/share/aiscale-edge/weighing/current-cycle/`; do not delete it to clear an error. The screen process lock is `weighing/screen.lock`.

At initial launch/restart/upgrade, REMOVE BIN may appear even if no interrupted transaction exists. Clear the scale to <=1 kg for three polls. Loading also requires three consecutive >1 kg polls; unload/reset requires three <=1 kg polls. At the normal 750 ms polling interval this adds about 1.5–2.25 seconds. A read failure resets the confirmation counts, never counts as empty. Saved weight remains on screen until unloading is confirmed.

If a cycle has durable prepared data but enqueue failed or its result is uncertain, show red SAVE FAILED and inhibit normal rescan. Upon confirmed unload, reconciliation replays the original event ID, metadata and photo. Failure retains staging and blocks new scans. A later successful recovery can upload the recovered event even if the previous UI did not display success. Check the queue before manually recreating a record.

Capture monitoring waits 250 ms between reads, with a serial-read timeout of 4 seconds. A deviation of exactly 300 g is allowed within the load limits. A deviation of 301 g or more, removal, failed read or cancellation rejects the new record. Stabilization times out after 25 seconds.

## Offline verification

Run these checks from the repository root with the local CLI built. The second CLI replay binds only to a temporary loopback port and uses synthetic credentials, readings and JPEG bytes.

```sh
python3 -B -m unittest discover -s tests/replay -p '*_test.py'
python3 -B tests/replay/cycle_cli_check.py build/aiscale-edge
python3 -B tests/replay/offline_cli_check.py build/aiscale-edge
```

Cloud manages grants and revocations. Existing grants remain usable until the device validates and atomically installs a replacement list, even when Cloud has disabled a card. A valid empty list withdraws all grants of that kind. Failed syncs, including HTTP 401/403, leave both lists intact. A disabled device can therefore continue local weighing with its previous credentials while uploads remain pending. Monitor free storage during long outages. Unknown cards may be queued for reporting and cannot start a cycle without a grant. Keep the camera's direct link, scale and local storage available when testing an Internet outage. The [field procedure](../../../README.md#现场屏断网称重与补传) covers both devices.

## Limits

Polling cannot prove physical identity: swapping equal-weight bins or a remove/replace transition wholly between samples may be invisible. Extra occupancy/identity sensors would be required for stronger guarantees. This release detects observable weight changes and inhibits inconsistent records; it does not claim perfect physical association.

Synthetic/fault-injection tests are not power-loss or physical hardware acceptance. Actual load/capture/unload, restart-with-bin, disconnection and long-duration tests remain site checks. No synthetic event is submitted to the cloud.

Corrupt or unreadable cycle state fails closed. A failed durable write is not reported as success. Diagnose disk health/permissions and retain evidence instead of deleting state. SQLite FULL/WAL protects normal commit durability subject to actual storage/power behavior; no storage device guarantees are assumed.

## Deployment and rollback

Deploy to a new release directory preserving device-local credentials, SDK and data. Verify build-source equality before reusing binaries. Run all replay unit tests and `python3 tests/replay/cycle_cli_check.py build/aiscale-edge` in each staged release. The CLI check uses a temporary DB only.

Before switching, back up the current DB via SQLite backup API and device configuration with mode 600 in a mode-700 directory. Stop the old display, switch `current`, launch and verify 1024x600 window, cloud heartbeat and exact source hashes. Do not stop or modify security services.

Rolling back to pre-1.3.21 bypasses cycle safeguards. Only do so with the scale empty and no prepared/unreconciled cycle. Preserve current-cycle and database backups. Do not overwrite the live database with a pre-upgrade copy after new transactions have been created.

Rolling back to v1.3.29 restores online-first verification and the 24-hour card limit. Card files retain the timestamp that version expects. Confirm a recent authorization refresh before testing offline on that release.
