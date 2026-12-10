# scale002 commissioning

## Current configuration and evidence

- Hardware: K1 MINI, aarch64, Ubuntu Python 3.8; management address observed as 192.168.1.137.
- Scale: `/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0`, 19200 8N1, Modbus unit 1, function 3, offset 518, count 2; big-endian IEEE754 float32 kg. User confirmed same instrument/settings as scale001.
- 2026-12-10: kickpi dialout access verified. Zero raw `00000000`; three loaded samples `409ccccd` decode to 4.9 kg, matching operator's display. Operator confirmed >1 kg switches to SCAN CODE and removal restores PLACE BIN.
- Camera not connected at this commissioning stage. Credentials are held only in the device configuration/password file; do not copy scale001's host/MAC-bound capture helper.

## Screen 1.3.20 contract

- Cursor is visible while a real mouse is attached, hidden otherwise, refreshed every 500 ms for application windows (including settings). Live Linux input/udev classification excludes touchscreens, touchpads, virtual devices and keyboard scanners. Native system dialogs retain their own cursor behavior.
- First boot and the first start of each new release default to English, including devices previously set to Chinese. Manual language selection is preserved across restarts of that same release.
- Header language button switches Chinese/English immediately and persists the choice. It changes wording, not transaction state or the >1 kg gate. The adjacent gear button and F1 (also F2) open the same six-digit PIN-protected settings. The language button displays the current language (EN / 中文).
- Settings → Wi-Fi setup uses `network-manager-gnome` / `nm-connection-editor` to add or edit SSID/security/password; then refresh, select a saved Wi-Fi profile and connect. Existing Ethernet/camera profiles cannot be selected for activation here. NetworkManager retains secrets; application commands/logs do not contain passwords. System authorization remains enforced. Requires a local keyboard for entry; no on-screen keyboard or enterprise provisioning is supplied by this application.
- Connecting a different Wi-Fi network can interrupt SSH. Failed connection is displayed; no connection profiles are deleted. The current uplink is not explicitly disconnected before activation.
- LAN/WIFI/4G priority unchanged. A check mark means the Internet probe reported online, × means disconnected/limited/captive portal, ? means unknown. Cloud authentication is independent.
- Cloud heartbeat timestamps ending in UTC `Z` are normalized before parsing, compatible with Python 3.8. Cloud check mark still requires a valid, device-matched, timezone-aware recent heartbeat; invalid credentials are not bypassed.
- Local save before weight display, background upload, identity gating, duplicate-scan protection and unload reset remain unchanged.

## Release checks

Run `python3 -m unittest discover -s tests/replay -p '*_test.py'` on both development host and board. Verify a real cloud heartbeat, full-screen window, network indicator, and that the system Wi-Fi editor opens. Changing network/password requires an operator-approved target network and was not part of the read-only connectivity verification. No photo or complete transaction test is claimed while the camera is disconnected.

Keep the previous release for rollback; preserve device-local configuration and credentials when switching `current` to the new release. Only scale002 is targeted by this update.
