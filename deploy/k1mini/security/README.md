# Kernel compatibility finding (2026-12-12)

Both deployed vendor kernels 6.1.141 explicitly disable NF_TABLES, NF_CONNTRACK, IP_NF_FILTER and IP6_NF_IPTABLES. The nft preflight failed before any firewall/service mutation. Installing userspace tools does not enable missing kernel features. `--apply` now rejects this kernel before package installation and reports a useful error.

Interim action: `sudo python3 ~/aiscale-security/harden.py --services-only`. This masks FTP, RPC, the USB ADB retry timer/service and USB gadget service, and verifies adbd is gone. **USB ADB is also disabled**, not just network ADB. USB host scale/scanner devices and normal SSH are not targeted; verify actual peripherals after execution. Service states are saved under /var/lib/aiscale-service-security. Failure attempts service restoration. This is service reduction, NOT a host firewall. Root SSH/password policy remains unchanged per user requirement.

For a real host firewall, obtain a vendor-supported kernel with required features and retest on spare hardware; alternatively enforce upstream router/VLAN IPv4/IPv6 filtering. Do not use a blanket OS/kernel upgrade on the live weighing board.

# Debug-friendly security baseline (scale001 / scale002)

User constraint: keep existing Mac SSH maintenance equally convenient. This supersedes the earlier strict draft, which was uploaded but never executed.

Run on one device at a time: `sudo python3 ~/aiscale-security/harden.py --apply`.

- SSH configuration/authentication is NOT modified. TCP 22 remains accessible over IPv4 and IPv6 without a source-address restriction; existing key and password login remain available. Root SSH is not fixed in this phase.
- nftables default-drop INPUT permits SSH, established replies, loopback, ICMP/ICMPv6, DHCP clients and camera NTP from 192.168.1.64/end1. No output policy is added, preserving cloud/camera requests. Non-SSH unsolicited inbound services are blocked.
- FTP/RPC services and RPC socket are masked. Network ADB TCP 5555 is blocked; USB ADB daemon remains for local recovery. Physical USB access remains outside this protection.
- Abort for existing nft rules or remote filesystem mounts. Only new nftables/libnftables1/libnftnl11 packages are permitted by the simulated installation plan; vendor holds remain unchanged.
- Back up hosts/service states; validate nft syntax before applying. On application failure restore prior services and remove only the dedicated table. A ten-minute transient rollback timer protects against interruption until COMMITTED. Do not reboot while applying. Once committed, the timer is canceled and firewall is enabled on boot.
- No per-login confirmation, extra authentication steps or broad sudo permission grants.

Acceptance: verify a fresh Mac SSH connection, firewall/service status, denied 21/111/5555, cloud heartbeat and camera route after root execution. Verify persistence during a separately coordinated reboot. Preparation and unit tests do not establish these live results.

Pending security work: root SSH and password policy, password rotation, physical access and system patch maintenance. Restoring convenient SSH does not imply those risks are resolved.

## Local vendor unit correction

KICKPI stores its ADB timer/service as regular files in /etc/systemd/system. The service-only mode now stops/disables each unit, preserves any local unit in a root-owned attempt backup, removes that local definition, then masks it. Failure restores definitions before re-enabling original services. Failed attempts can be retried, successful attempts are checked before returning. The scale002 hostname alias is also added to /etc/hosts if absent. SSH configuration remains untouched.
